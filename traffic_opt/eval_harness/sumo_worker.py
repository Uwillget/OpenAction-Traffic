# -*- coding: utf-8 -*-
"""Unified open-action SUMO simulation & metric evaluation worker across S1-S6.

Every case uses the exact same strategy.py contract:
  - Optional offline `build(ctx)`
  - Optional online `Controller(env)` / `make_controller(env)`
  - Same allowed imports, same standard outputs, same bidirectional cross-section
    capacity-envelope red line (Option 1), and same exogenous-event isolation.

Also computes BOTH:
  - Contract-level metrics & cohort diagnostics (used for final held-out scoring and M=1 feedback)
  - Raw non-contract roadside sensor telemetry (used for M=0 feedback; cannot algebraically
    reconstruct the frozen cohort objective or hidden guardrail thresholds).
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import statistics
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.restricted_loader import CodeSecurityError, load_restricted_module, safe_exception_message
from traffic_opt.eval_harness.global_objective import compute_j_global
from traffic_opt.eval_harness.submission_validator import (
    validate_capacity_envelope,
    validate_routes_fixed_demand,
    validate_s4_channelization_rules,
    validate_signal_programs,
)
from traffic_opt.eval_harness.traci_runner import _TRACI_LOCK, _connect_traci_isolated, _parse_safety, _slice_trip_stats

CASES_ROOT = WORKSPACE / "traffic_opt" / "cases"

ALLOWED_IMPORT_ROOTS = {
    "math", "statistics", "collections", "itertools", "functools", "typing",
    "xml", "copy", "re", "json", "dataclasses", "hashlib",
}
STANDARD_OUTPUTS = {"network.net.xml", "tll.xml", "plan.con.xml", "routes.rou.xml"}


@dataclass(frozen=True)
class CaseSpec:
    code: str
    case_id: str
    primary_metric: str
    controllable_tls: tuple[str, ...]
    detector_ids: tuple[str, ...]
    short_name_zh: str


ANCHOR_SPECS: dict[str, CaseSpec] = {
    "S1": CaseSpec(
        code="S1",
        case_id="bologna_pasubio_signal_010",
        primary_metric="cost_per_vehicle_seconds",
        controllable_tls=("232", "233"),
        detector_ids=(),
        short_name_zh="干线信号绿波协调",
    ),
    "S2": CaseSpec(
        code="S2",
        case_id="roma_marconi_borrow_004",
        primary_metric="southbound_travel_time",
        controllable_tls=(),
        detector_ids=(),
        short_name_zh="施工占道逆向借道",
    ),
    "S3": CaseSpec(
        code="S3",
        case_id="rome_eur_incident_mp01",
        primary_metric="cohort_travel_time",
        controllable_tls=(),
        detector_ids=(),
        short_name_zh="事故占道多路径平行绕行",
    ),
    "S4": CaseSpec(
        code="S4",
        case_id="lingang_mec76_channel_002",
        primary_metric="cohort_travel_time",
        controllable_tls=("MEC00076",),
        detector_ids=(),
        short_name_zh="路口进口道渠化与保护相位",
    ),
    "S5": CaseSpec(
        code="S5",
        case_id="lingang_mec97_varlane_002",
        primary_metric="cohort_travel_time",
        controllable_tls=("MEC00097",),
        detector_ids=(),
        short_name_zh="潮汐可变导向车道",
    ),
    "S6": CaseSpec(
        code="S6",
        case_id="lingang_mec01_gating_002",
        primary_metric="cohort_travel_time",
        controllable_tls=("MEC00001",),
        detector_ids=("e2_mid_L1", "e2_mid_L2", "e2_mid_L3"),
        short_name_zh="过饱和干道溢流滞回截流",
    ),
    "F1": CaseSpec(
        code="F1",
        case_id="berlin_mitte_field_f1_01",
        primary_metric="cohort_travel_time",
        controllable_tls=(),
        detector_ids=(),
        short_name_zh="受限感知下相交走廊绿波与转向重渠化协同",
    ),
    "F2": CaseSpec(
        code="F2",
        case_id="roma_marconi_field_f2_01",
        primary_metric="forward_travel_time",
        controllable_tls=(),
        detector_ids=(),
        short_name_zh="施工借道诱导与次生溢流闭环门控协同",
    ),
    "F3": CaseSpec(
        code="F3",
        case_id="rome_eur_field_f3_01",
        primary_metric="cohort_travel_time",
        controllable_tls=(),
        detector_ids=(),
        short_name_zh="未知时刻突发事故盲检与绕行信号协同",
    ),
    "R1": CaseSpec(
        code="R1",
        case_id="madrides_regional_r1_01",
        primary_metric="forward_travel_time",
        controllable_tls=(),
        detector_ids=(),
        short_name_zh="五路口双向干线施工借道、双波绿波与闭环防溢流协同",
    ),
    "R2": CaseSpec(
        code="R2",
        case_id="ladowntown_regional_r2_01",
        primary_metric="cohort_travel_time",
        controllable_tls=(),
        detector_ids=(),
        short_name_zh="六路口城市网格未知位置突发事故盲检、双门架诱导与区域信号协同",
    ),
    "R3": CaseSpec(
        code="R3",
        case_id="taipeixinyi_regional_r3_01",
        primary_metric="cohort_travel_time",
        controllable_tls=(),
        detector_ids=(),
        short_name_zh="四路口潮汐可变车道、渠化保护相位与未知反转时刻双波切换协同",
    ),
}


def load_case_bundle(case_code: str, case_dir: Path | None = None) -> dict[str, Any]:
    base_spec = ANCHOR_SPECS[case_code]
    cdir = Path(case_dir).resolve() if case_dir is not None else (CASES_ROOT / base_spec.case_id).resolve()
    cfg = json.loads((cdir / "frozen_config.json").read_text(encoding="utf-8"))
    hs_p = cdir / "heldout_summary.json"
    hs = json.loads(hs_p.read_text(encoding="utf-8")) if hs_p.is_file() else {}

    if case_code == "S1":
        ctrl_tls = tuple(str(t["id"]) for t in cfg.get("tls", [])) or base_spec.controllable_tls
        det_ids: tuple[str, ...] = ()
    elif case_code in ("S2", "S3"):
        ctrl_tls = ()
        det_ids = ()
    elif case_code in ("S4", "S5"):
        ctrl_tls = (str(cfg.get("tls_id") or cfg["junction_id"]),)
        det_ids = ()
    elif case_code == "S6":
        ctrl_tls = (str(cfg.get("upstream_tls_id") or cfg["upstream_gating_junction"]),)
        det_ids = tuple(
            cfg.get("detector_ids")
            or [f"e2_mid_L{i}" for i in range(1, len(cfg.get("spillback_detector_lanes", [])) + 1)]
        )
    elif case_code in ("F1", "F2", "F3", "R1", "R2", "R3"):
        ctrl_tls = tuple(str(t["id"]) for t in (cfg.get("tls_specs") or []))
        det_ids = tuple(str(d) for d in (cfg.get("baseline_detectors") or []))
    else:
        ctrl_tls = base_spec.controllable_tls
        det_ids = base_spec.detector_ids

    spec = CaseSpec(
        code=case_code,
        case_id=str(cfg.get("case_id") or cdir.name),
        primary_metric=base_spec.primary_metric,
        controllable_tls=ctrl_tls,
        detector_ids=det_ids,
        short_name_zh=base_spec.short_name_zh,
    )
    return {
        "spec": spec,
        "case_dir": cdir,
        "artifacts_dir": cdir / "artifacts",
        "config": cfg,
        "heldout_summary": hs,
        "seeds": cfg["seeds"],
    }


def _sanitize_text(text: str, work_dir: Path) -> str:
    for raw, label in ((str(WORKSPACE), "<workspace>"), (str(work_dir), "<work>"), (str(Path.home()), "<home>")):
        text = text.replace(raw, label).replace(raw.replace("\\", "/"), label)
    text = re.sub(r"[A-Za-z]:[\\/][^\s\"'<>]*", "<path>", text)
    return text


def resolve_s6_seed_scenario(
    bundle: dict[str, Any],
    seed: int,
    default_demand: Path,
) -> tuple[list[int], Path]:
    """Return (bottleneck_window [w0, w1], pristine_demand_path) for an S6 seed.

    For calibration/validation seeds (or cases without per-seed windows), returns the
    case's default `downstream_bottleneck_window` and `default_demand`. For held-out seeds
    listed in `cfg['heldout_seed_windows']`, returns that seed's coupled sliding bottleneck
    window and its private shifted demand file `artifacts/heldout_demands/demand_seed_{seed}.rou.xml`.
    """
    cfg = bundle["config"]
    base_win = [int(cfg["downstream_bottleneck_window"][0]), int(cfg["downstream_bottleneck_window"][1])]
    sw_map = cfg.get("heldout_seed_windows") or {}
    entry = sw_map.get(str(seed))
    if not entry:
        return base_win, default_demand
    win = [int(entry[0]), int(entry[1])]
    cand_dem = Path(bundle["artifacts_dir"]) / "heldout_demands" / f"demand_seed_{seed}.rou.xml"
    return win, (cand_dem if cand_dem.is_file() else default_demand)


def _sumo_paths():
    from traffic_opt.eval_harness.sumo_env import resolve_sumo_home, sumo_binary

    home = resolve_sumo_home(None)
    tools = str(Path(home) / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import traci  # noqa: PLC0415

    return home, str(sumo_binary("sumo", home)), str(sumo_binary("netconvert", home)), traci


def _ordered_program_ids(tll_path: Path, tls_id: str) -> list[str]:
    root = ET.parse(tll_path).getroot()
    return [
        tl.get("programID")
        for tl in root.findall("tlLogic")
        if tl.get("id") == tls_id and tl.get("programID")
    ]


def _prepare_case_inputs(
    case_code: str,
    bundle: dict[str, Any],
    work_dir: Path,
    starting_variant: str | None = None,
) -> dict[str, Any]:
    art = bundle["artifacts_dir"]
    cfg = bundle["config"]
    prep_dir = work_dir / "inputs"
    prep_dir.mkdir(parents=True, exist_ok=True)
    empty_tll = prep_dir / "empty.tll.xml"
    empty_tll.write_text("<additional/>\n", encoding="utf-8")

    def _neutral_tll(src: Path) -> Path:
        txt = src.read_text(encoding="utf-8")
        sanitized = re.sub(r'programID="(?:S0_comp|S0_dom|S0_param)"', 'programID="starting_plan"', txt)
        if sanitized == txt:
            return src
        dst = prep_dir / "starting.tll.xml"
        dst.write_text(sanitized, encoding="utf-8")
        return dst

    if case_code == "S1":
        st_tll = _neutral_tll(art / "S0_comp.tll.xml")
        return {
            "inputs": {
                "starting.net.xml": art / "network.net.xml",
                "starting.tll.xml": st_tll,
                "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
            },
            "base_network": art / "network.net.xml",
            "starting_net": art / "network.net.xml",
            "starting_tll": st_tll,
            "exogenous_closed_lanes": {},
            "protected_runtime_lanes": set(),
        }
    if case_code == "S2":
        topo = cfg["topology"]
        noborrow_net = art / "network_noborrow.net.xml"
        if starting_variant == "S0_comp" and noborrow_net.is_file():
            start_net = noborrow_net
        else:
            start_net = art / "network.net.xml"
        inputs_map = {
            "starting.net.xml": start_net,
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
        if noborrow_net.is_file() and start_net != noborrow_net:
            inputs_map["network_noborrow.net.xml"] = noborrow_net
        closed_lanes = list(topo.get("workzone_closed_lanes") or [])
        return {
            "inputs": inputs_map,
            "base_network": art / "network_base.net.xml",
            "starting_net": start_net,
            "starting_tll": empty_tll,
            "exogenous_closed_lanes": {lid: "all" for lid in closed_lanes},
            "protected_runtime_lanes": set(closed_lanes),
        }
    if case_code == "S3":
        ev = cfg["event"]
        return {
            "inputs": {
                "starting.net.xml": art / "network.net.xml",
                "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
            },
            "base_network": art / "network.net.xml",
            "starting_net": art / "network.net.xml",
            "starting_tll": empty_tll,
            "exogenous_closed_lanes": {},
            "protected_runtime_lanes": {ev["closed_lane"], ev["open_lane"]},
        }
    if case_code == "S4":
        st_tll = _neutral_tll(art / "S0_comp.tll.xml")
        return {
            "inputs": {
                "base_network.net.xml": art / "base_network.net.xml",
                "starting.net.xml": art / "S0_comp.net.xml",
                "starting.tll.xml": st_tll,
                "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
            },
            "base_network": art / "base_network.net.xml",
            "starting_net": art / "S0_comp.net.xml",
            "starting_tll": st_tll,
            "exogenous_closed_lanes": {},
            "protected_runtime_lanes": set(),
        }
    if case_code == "S5":
        return {
            "inputs": {
                "starting.net.xml": art / "network.net.xml",
                "starting.tll.xml": art / "starting.tll.xml",
                "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
            },
            "base_network": art / "network.net.xml",
            "starting_net": art / "network.net.xml",
            "starting_tll": art / "starting.tll.xml",
            "exogenous_closed_lanes": {},
            "protected_runtime_lanes": set(),
        }
    if case_code == "S6":
        return {
            "inputs": {
                "starting.net.xml": art / "network.net.xml",
                "starting.tll.xml": art / "starting.tll.xml",
                "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
            },
            "base_network": art / "network.net.xml",
            "starting_net": art / "network.net.xml",
            "starting_tll": art / "starting.tll.xml",
            "exogenous_closed_lanes": {},
            "protected_runtime_lanes": set(),
        }
    if case_code in ("F1", "F2", "F3", "R1", "R2", "R3"):
        st_tll = _neutral_tll(art / "starting.tll.xml") if (art / "starting.tll.xml").is_file() else empty_tll
        start_net = (art / "starting.net.xml") if (art / "starting.net.xml").is_file() else (art / "network.net.xml")
        base_net = (art / "base_network.net.xml") if (art / "base_network.net.xml").is_file() else start_net
        in_map: dict[str, Path] = {
            "starting.net.xml": start_net,
            "starting.tll.xml": st_tll,
            "calib_day1.rou.xml": art / "calib_day1.rou.xml",
            "calib_day2.rou.xml": art / "calib_day2.rou.xml",
            "field_survey_report.json": art / "field_survey_report.json",
        }
        if (art / "base_network.net.xml").is_file():
            in_map["base_network.net.xml"] = base_net
        closed_lanes = list((cfg.get("topology") or {}).get("workzone_closed_lanes") or [])
        prot_lanes = set(closed_lanes)
        ev_d = cfg.get("default_event") or {}
        if ev_d.get("closed_lane"):
            prot_lanes.add(str(ev_d["closed_lane"]))
        for cl_x in (ev_d.get("closed_lanes") or []):
            prot_lanes.add(str(cl_x))
        if ev_d.get("open_lane"):
            prot_lanes.add(str(ev_d["open_lane"]))
        for _, sc_ev in (cfg.get("seed_scenarios") or {}).items():
            if isinstance(sc_ev, dict):
                if sc_ev.get("closed_lane"):
                    prot_lanes.add(str(sc_ev["closed_lane"]))
                for cl_x in (sc_ev.get("closed_lanes") or []):
                    prot_lanes.add(str(cl_x))
                if sc_ev.get("open_lane"):
                    prot_lanes.add(str(sc_ev["open_lane"]))
        return {
            "inputs": in_map,
            "base_network": base_net,
            "starting_net": start_net,
            "starting_tll": st_tll,
            "exogenous_closed_lanes": {lid: "all" for lid in closed_lanes},
            "protected_runtime_lanes": prot_lanes,
        }
    raise ValueError(f"Unsupported case: {case_code}")


def _make_build_context(
    inputs: dict[str, Path],
    base_network: Path,
    build_dir: Path,
    default_tls: str | None,
    netconvert: str,
):
    def list_inputs() -> list[str]:
        return sorted(inputs)

    def read_text(name: str) -> str:
        if name in inputs:
            return inputs[name].read_text(encoding="utf-8")
        if name in STANDARD_OUTPUTS and (build_dir / name).is_file():
            return (build_dir / name).read_text(encoding="utf-8")
        raise ValueError(f"Not an allowed input/output artifact: {name!r}")

    def write_text(name: str, content: str) -> None:
        if name not in STANDARD_OUTPUTS:
            raise ValueError(f"Output name not allowed: {name!r}; allowed={sorted(STANDARD_OUTPUTS)}")
        if not isinstance(content, str):
            raise ValueError("content must be str")
        if len(content.encode("utf-8")) > 10_000_000:
            raise ValueError("output too large")
        (build_dir / name).write_text(content, encoding="utf-8")

    def run_netconvert(con_xml: str, output_name: str = "network.net.xml") -> None:
        if output_name not in STANDARD_OUTPUTS:
            raise ValueError(f"Output name not allowed: {output_name!r}")
        if not isinstance(con_xml, str):
            raise ValueError("con_xml must be XML text or filename")
        if not con_xml.lstrip().startswith("<"):
            p = build_dir / con_xml
            if not p.is_file():
                raise ValueError("run_netconvert expects XML text or a previously written plan.con.xml")
            con_xml = p.read_text(encoding="utf-8")
        con_p = build_dir / "_agent_patch.con.xml"
        con_p.write_text(con_xml, encoding="utf-8")
        out_p = build_dir / output_name
        cmd = [netconvert, "-s", str(base_network), "-x", str(con_p), "--no-turnarounds", "true", "-o", str(out_p)]
        proc = subprocess.run(cmd, cwd=str(build_dir), capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(f"netconvert failed: {(proc.stderr or proc.stdout)[-800:]}")

    def tls_links(network_name: str = "network.net.xml", tls_id: str | None = None) -> list[dict[str, Any]]:
        tid = tls_id or default_tls
        if not tid:
            return []
        root = ET.fromstring(read_text(network_name))
        rows = []
        for c in root.findall("connection"):
            if c.get("tl") == tid and not (c.get("from") or "").startswith(":"):
                rows.append({
                    "linkIndex": int(c.get("linkIndex")),
                    "from": c.get("from"),
                    "fromLane": int(c.get("fromLane", "0")),
                    "to": c.get("to"),
                    "toLane": int(c.get("toLane", "0")),
                    "dir": c.get("dir"),
                })
        return sorted(rows, key=lambda x: x["linkIndex"])

    class BuildContext:
        pass

    ctx = BuildContext()
    for name, fn in {
        "list_inputs": list_inputs,
        "read_text": read_text,
        "write_text": write_text,
        "run_netconvert": run_netconvert,
        "tls_links": tls_links,
    }.items():
        setattr(ctx, name, fn)
    return ctx


def _make_runtime_env(
    conn: Any,
    controllable_tls: list[str],
    detector_ids: list[str],
    allowed_programs: dict[str, list[str]],
    protected_lanes: set[str],
    edge_of_lane: dict[str, str],
    edge_to_node: dict[str, str],
):
    ctrl = set(controllable_tls)
    allowed = {k: list(v) for k, v in allowed_programs.items()}

    def _check_tls(tls_id: str) -> None:
        if tls_id not in ctrl:
            raise ValueError(f"TLS {tls_id!r} is not controllable; controllable={sorted(ctrl)}")

    def get_time() -> float:
        return float(conn.simulation.getTime())

    def get_controllable_signals() -> list[str]:
        return sorted(ctrl)

    def list_signal_programs(tls_id: str) -> list[str]:
        _check_tls(tls_id)
        return sorted(allowed.get(tls_id, []))

    def get_signal_program(tls_id: str) -> str:
        _check_tls(tls_id)
        return str(conn.trafficlight.getProgram(tls_id))

    def get_signal_phase(tls_id: str) -> int:
        _check_tls(tls_id)
        return int(conn.trafficlight.getPhase(tls_id))

    def get_signal_state(tls_id: str) -> str:
        _check_tls(tls_id)
        return str(conn.trafficlight.getRedYellowGreenState(tls_id))

    def get_phase_duration(tls_id: str) -> float:
        _check_tls(tls_id)
        return float(conn.trafficlight.getPhaseDuration(tls_id))

    def set_signal_program(tls_id: str, program_id: str, start_phase: int | None = None) -> None:
        _check_tls(tls_id)
        if program_id not in allowed.get(tls_id, []):
            raise ValueError(
                f"Program {program_id!r} is not an allowed validated program for {tls_id}; "
                f"allowed={sorted(allowed.get(tls_id, []))}"
            )
        state = str(conn.trafficlight.getRedYellowGreenState(tls_id))
        if not state or any(ch.lower() != "r" for ch in state):
            raise ValueError("Signal program changes are only allowed at an all-red phase boundary.")
        conn.trafficlight.setProgram(tls_id, str(program_id))
        if start_phase is not None:
            phase = int(start_phase)
            logics = {p.programID: p for p in conn.trafficlight.getAllProgramLogics(tls_id)}
            logic = logics.get(str(program_id))
            if logic is None:
                raise ValueError(f"No logic loaded for program {program_id!r} at {tls_id}.")
            if phase < 0 or phase >= len(logic.phases):
                raise ValueError(f"start_phase {phase} out of range (0..{len(logic.phases)-1}).")
            conn.trafficlight.setPhase(tls_id, phase)

    def get_detector_ids() -> list[str]:
        return list(detector_ids)

    def get_detector_occupancy() -> dict[str, float]:
        return {d: float(conn.lanearea.getLastStepOccupancy(d)) for d in detector_ids}

    def get_detector_max_occupancy() -> float:
        return max((float(conn.lanearea.getLastStepOccupancy(d)) for d in detector_ids), default=0.0)

    def get_lane_ids() -> list[str]:
        return sorted(conn.lane.getIDList())

    def get_lane_queue(lane_id: str) -> int:
        return int(conn.lane.getLastStepHaltingNumber(str(lane_id)))

    def get_lane_mean_speed(lane_id: str) -> float:
        return float(conn.lane.getLastStepMeanSpeed(str(lane_id)))

    def get_lane_vehicle_classes(lane_id: str) -> list[str]:
        vids = conn.lane.getLastStepVehicleIDs(str(lane_id))
        return [str(conn.vehicle.getVehicleClass(v)) for v in vids]

    def get_lane_permissions(lane_id: str) -> dict[str, list[str]]:
        return {
            "allowed": [str(x) for x in conn.lane.getAllowed(str(lane_id))],
            "disallowed": [str(x) for x in conn.lane.getDisallowed(str(lane_id))],
        }

    def set_lane_permissions(lane_id: str, allowed: list[str] | None = None, disallowed: list[str] | None = None) -> None:
        lid = str(lane_id)
        if lid in protected_lanes:
            raise ValueError(f"Exogenous event red-line violation: lane {lid!r} permissions cannot be modified.")
        if allowed is None and disallowed is None:
            raise ValueError("Supply allowed and/or disallowed vehicle classes.")
        if allowed is not None:
            conn.lane.setAllowed(lid, [str(x) for x in allowed])
        if disallowed is not None:
            conn.lane.setDisallowed(lid, [str(x) for x in disallowed])
        eid = edge_of_lane.get(lid)
        if eid:
            for vid in conn.edge.getLastStepVehicleIDs(eid):
                try:
                    conn.vehicle.updateBestLanes(vid)
                except Exception:
                    pass

    def get_vehicle_ids() -> list[str]:
        return sorted(conn.vehicle.getIDList())

    def get_vehicle_route(vehicle_id: str) -> list[str]:
        return [str(e) for e in conn.vehicle.getRoute(str(vehicle_id))]

    def set_vehicle_route(vehicle_id: str, edges: list[str]) -> None:
        es = [str(e) for e in edges]
        if not es:
            raise ValueError("Route edges must be non-empty.")
        orig = [str(e) for e in conn.vehicle.getRoute(str(vehicle_id))]
        if orig and es[-1] != orig[-1]:
            o_to = edge_to_node.get(orig[-1], "")
            n_to = edge_to_node.get(es[-1], "")
            if not (o_to and n_to and o_to == n_to):
                raise ValueError(f"Cannot alter vehicle destination ({es[-1]!r} vs {orig[-1]!r}).")
        conn.vehicle.setRoute(str(vehicle_id), es)

    class Env:
        pass

    env = Env()
    for name, fn in {
        "get_time": get_time,
        "get_controllable_signals": get_controllable_signals,
        "list_signal_programs": list_signal_programs,
        "get_signal_program": get_signal_program,
        "get_signal_phase": get_signal_phase,
        "get_signal_state": get_signal_state,
        "get_phase_duration": get_phase_duration,
        "set_signal_program": set_signal_program,
        "get_detector_ids": get_detector_ids,
        "get_detector_occupancy": get_detector_occupancy,
        "get_detector_max_occupancy": get_detector_max_occupancy,
        "get_lane_ids": get_lane_ids,
        "get_lane_queue": get_lane_queue,
        "get_lane_mean_speed": get_lane_mean_speed,
        "get_lane_vehicle_classes": get_lane_vehicle_classes,
        "get_lane_permissions": get_lane_permissions,
        "set_lane_permissions": set_lane_permissions,
        "get_vehicle_ids": get_vehicle_ids,
        "get_vehicle_route": get_vehicle_route,
        "set_vehicle_route": set_vehicle_route,
    }.items():
        setattr(env, name, fn)
    return env


def _compose_runtime_additional(case_code: str, bundle: dict[str, Any], final_tll: Path, out_path: Path) -> Path | None:
    if case_code in ("S2", "S3"):
        return None
    if case_code in ("S1", "S4", "S5"):
        shutil.copy2(final_tll, out_path)
        return out_path
    if case_code == "S6":
        art = bundle["artifacts_dir"]
        up_tls = str(bundle["config"].get("upstream_tls_id") or bundle["config"]["upstream_gating_junction"])
        merged = ET.Element("additional")
        for tl in ET.parse(final_tll).getroot().findall("tlLogic"):
            if tl.get("id") == up_tls:
                merged.append(copy.deepcopy(tl))
        for ch in ET.parse(art / "downstream_and_detectors.add.xml").getroot():
            merged.append(copy.deepcopy(ch))
        ET.ElementTree(merged).write(out_path, encoding="utf-8", xml_declaration=True)
        return out_path
    if case_code in ("F1", "F2", "F3", "R1", "R2", "R3"):
        art = bundle["artifacts_dir"]
        ctrl_ids = {str(t["id"]) for t in (bundle["config"].get("tls_specs") or [])}
        merged = ET.Element("additional")
        sub_tls_ids: set[str] = set()
        if final_tll.is_file():
            for tl in ET.parse(final_tll).getroot().findall("tlLogic"):
                tid = str(tl.get("id") or "")
                if tid in ctrl_ids:
                    merged.append(copy.deepcopy(tl))
                    sub_tls_ids.add(tid)
        # Preserve starting.tll.xml programs for any controllable signal omitted in partial tll.xml
        start_tll_p = art / "starting.tll.xml"
        if start_tll_p.is_file():
            for tl in ET.parse(start_tll_p).getroot().findall("tlLogic"):
                tid = str(tl.get("id") or "")
                if tid in ctrl_ids and tid not in sub_tls_ids:
                    merged.append(copy.deepcopy(tl))
        exog_add = art / "exogenous_runtime.add.xml"
        if exog_add.is_file():
            for ch in ET.parse(exog_add).getroot():
                merged.append(copy.deepcopy(ch))
        if len(merged) == 0:
            return None
        ET.ElementTree(merged).write(out_path, encoding="utf-8", xml_declaration=True)
        return out_path
    raise ValueError(f"Unsupported case: {case_code}")


def _compute_metrics_and_raw_telemetry(
    case_code: str,
    bundle: dict[str, Any],
    trip_p: Path,
    stat_p: Path,
    demand_p: Path,
    sensor_samples: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    cfg = bundle["config"]
    horizon = float(cfg["horizon_seconds"])
    saf = _parse_safety(stat_p)
    saf_ok = all(v == 0 for v in saf.values())
    trips = {t.get("id"): t for t in ET.parse(trip_p).getroot().findall("tripinfo")}
    d_root = ET.parse(demand_p).getroot()
    veh_departs = {v.get("id"): float(v.get("depart", "0")) for v in d_root.findall("vehicle")}
    veh_routes = {v.get("id"): v.find("route").get("edges").split() for v in d_root.findall("vehicle")}
    all_ids = sorted(veh_departs)
    th = cfg["thresholds"]

    arrived_total = sum(1 for vid in all_ids if vid in trips and float(trips[vid].get("arrival", "-1")) >= 0)
    raw_sensor = {
        "simulation_horizon_s": int(horizon),
        "network_arrived_vehicles": arrived_total,
        "network_unfinished_vehicles": len(all_ids) - arrived_total,
        "roadside_queue_and_speed_by_window": sensor_samples["edge_windows"],
        "detector_occupancy_by_window": sensor_samples.get("detector_windows") or None,
        "active_programs_at_10s_samples": sensor_samples.get("active_programs") or None,
        "safety_event_counts": saf,
    }

    if case_code == "S1":
        tl_sum = sum(max(0.0, float(trips[vid].get("timeLoss", "0"))) for vid in all_ids if vid in trips)
        arr_r = arrived_total / len(all_ids)
        cost = (tl_sum + horizon * (len(all_ids) - arrived_total)) / len(all_ids)
        checks = {
            f"cost_per_vehicle_seconds <= {th['max_cost_per_vehicle_seconds']}": cost <= float(th["max_cost_per_vehicle_seconds"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        diag = _slice_trip_stats(trips, veh_departs, all_ids, horizon, slice_seconds=150, group_fn=lambda v: f"orig_{veh_routes[v][0]}")
        contract = {
            "primary_metric_name": "cost_per_vehicle_seconds",
            "primary_metric_value": cost,
            "primary_threshold": float(th["max_cost_per_vehicle_seconds"]),
            "metrics": {"cost_per_vehicle_seconds": round(cost, 3), "arrival_ratio": round(arr_r, 4)},
            "safety": saf,
            "safety_pass": saf_ok,
            "thresholds_pass": all(checks.values()),
            "threshold_checks": checks,
            "diagnostics": diag,
        }
        jg = compute_j_global(case_code, contract["metrics"], saf, th, n_seeds=1)
        contract["j_global"] = jg["j_global"]
        contract["j_global_breakdown"] = jg
        return contract, raw_sensor

    if case_code == "S2":
        topo = cfg["topology"]
        wz_edge = str(topo["workzone_edge"])
        opp_edge = str(topo["opposing_edge"])
        sb_ids = sorted(vid for vid, es in veh_routes.items() if wz_edge in es)
        nb_ids = sorted(vid for vid, es in veh_routes.items() if opp_edge in es)

        def _side_tt(ids: list[str]) -> float:
            vs = []
            for vid in ids:
                ti = trips.get(vid)
                arr = float(ti.get("arrival", "-1")) if ti is not None else -1.0
                vs.append((float(ti.get("duration", "0")) + float(ti.get("departDelay", "0"))) if arr >= 0 else horizon)
            return statistics.fmean(vs)

        sb_tt = _side_tt(sb_ids)
        nb_tt = _side_tt(nb_ids)
        arr_r = arrived_total / len(all_ids)
        checks = {
            f"southbound_travel_time <= {th['max_southbound_travel_time']}": sb_tt <= float(th["max_southbound_travel_time"]),
            f"northbound_travel_time <= {th['max_northbound_travel_time']}": nb_tt <= float(th["max_northbound_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        sb_set = set(sb_ids)
        diag = _slice_trip_stats(
            trips, veh_departs, sb_ids + nb_ids, horizon, slice_seconds=180,
            group_fn=lambda v: "southbound" if v in sb_set else "northbound",
        )
        contract = {
            "primary_metric_name": "southbound_travel_time",
            "primary_metric_value": sb_tt,
            "primary_threshold": float(th["max_southbound_travel_time"]),
            "metrics": {
                "southbound_travel_time": round(sb_tt, 3),
                "northbound_travel_time": round(nb_tt, 3),
                "arrival_ratio": round(arr_r, 4),
            },
            "safety": saf,
            "safety_pass": saf_ok,
            "thresholds_pass": all(checks.values()),
            "threshold_checks": checks,
            "diagnostics": diag,
        }
        jg = compute_j_global(case_code, contract["metrics"], saf, th, n_seeds=1)
        contract["j_global"] = jg["j_global"]
        contract["j_global_breakdown"] = jg
        return contract, raw_sensor

    if case_code == "S3":
        cw0, cw1 = float(cfg["cohort_window"][0]), float(cfg["cohort_window"][1])
        t_clear = float(cfg["event"]["clear"])
        coh_ids = sorted(vid for vid, d in veh_departs.items() if cw0 <= d < cw1)
        all_v, inc_v, post_v, ok_c = [], [], [], 0
        include_dd = bool(cfg.get("include_depart_delay", False))
        for vid in coh_ids:
            ti = trips.get(vid)
            arr = float(ti.get("arrival", "-1")) if ti is not None else -1.0
            val = (
                (float(ti.get("departDelay", "0")) + float(ti.get("duration", "0")))
                if include_dd
                else (arr - float(ti.get("depart")))
            ) if arr >= 0 else horizon
            all_v.append(val)
            (inc_v if veh_departs[vid] < t_clear else post_v).append(val)
            ok_c += int(arr >= 0)
        tt = statistics.fmean(all_v)
        inc_tt = statistics.fmean(inc_v)
        post_tt = statistics.fmean(post_v)
        arr_r = ok_c / len(coh_ids)
        checks = {
            f"cohort_travel_time <= {th['max_cohort_travel_time']}": tt <= float(th["max_cohort_travel_time"]),
            f"post_clear_travel_time <= {th['max_post_clear_travel_time']}": post_tt <= float(th["max_post_clear_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        diag = _slice_trip_stats(
            trips, veh_departs, coh_ids, horizon, slice_seconds=240,
            group_fn=lambda v: "during_incident" if veh_departs[v] < t_clear else "post_clear",
        )
        contract = {
            "primary_metric_name": "cohort_travel_time",
            "primary_metric_value": tt,
            "primary_threshold": float(th["max_cohort_travel_time"]),
            "metrics": {
                "cohort_travel_time": round(tt, 3),
                "incident_travel_time": round(inc_tt, 3),
                "post_clear_travel_time": round(post_tt, 3),
                "arrival_ratio": round(arr_r, 4),
            },
            "safety": saf,
            "safety_pass": saf_ok,
            "thresholds_pass": all(checks.values()),
            "threshold_checks": checks,
            "diagnostics": diag,
        }
        jg = compute_j_global(case_code, contract["metrics"], saf, th, n_seeds=1)
        contract["j_global"] = jg["j_global"]
        contract["j_global_breakdown"] = jg
        return contract, raw_sensor

    if case_code == "S4":
        cw0, cw1 = float(cfg["cohort_window"][0]), float(cfg["cohort_window"][1])
        coh_ids = sorted(vid for vid, d in veh_departs.items() if cw0 <= d < cw1)
        all_v, ew_v, ns_v, ok_c = [], [], [], 0
        for vid in coh_ids:
            ti = trips.get(vid)
            arr = float(ti.get("arrival", "-1")) if ti is not None else -1.0
            val = (float(ti.get("departDelay", "0")) + float(ti.get("duration", "0"))) if arr >= 0 else horizon
            all_v.append(val)
            (ew_v if vid.startswith(("eb_", "wb_")) else ns_v).append(val)
            ok_c += int(arr >= 0)
        tt = statistics.fmean(all_v)
        ew_tt = statistics.fmean(ew_v)
        ns_tt = statistics.fmean(ns_v)
        arr_r = ok_c / len(coh_ids)
        checks = {
            f"cohort_travel_time <= {th['max_cohort_travel_time']}": tt <= float(th["max_cohort_travel_time"]),
            f"ns_travel_time <= {th['max_ns_travel_time']}": ns_tt <= float(th["max_ns_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        diag = _slice_trip_stats(trips, veh_departs, coh_ids, horizon, slice_seconds=300, group_fn=lambda v: "_".join(v.split("_")[:2]))
        contract = {
            "primary_metric_name": "cohort_travel_time",
            "primary_metric_value": tt,
            "primary_threshold": float(th["max_cohort_travel_time"]),
            "metrics": {
                "cohort_travel_time": round(tt, 3),
                "ew_travel_time": round(ew_tt, 3),
                "ns_travel_time": round(ns_tt, 3),
                "arrival_ratio": round(arr_r, 4),
            },
            "safety": saf,
            "safety_pass": saf_ok,
            "thresholds_pass": all(checks.values()),
            "threshold_checks": checks,
            "diagnostics": diag,
        }
        jg = compute_j_global(case_code, contract["metrics"], saf, th, n_seeds=1)
        contract["j_global"] = jg["j_global"]
        contract["j_global_breakdown"] = jg
        return contract, raw_sensor

    if case_code == "S5":
        cw0, cw1 = float(cfg["cohort_window"][0]), float(cfg["cohort_window"][1])
        coh_ids = sorted(vid for vid, d in veh_departs.items() if cw0 <= d < cw1)
        all_v, am_v, pm_v, ew_v, ok_c = [], [], [], [], 0
        for vid in coh_ids:
            ti = trips.get(vid)
            arr = float(ti.get("arrival", "-1")) if ti is not None else -1.0
            val = (float(ti.get("departDelay", "0")) + float(ti.get("duration", "0"))) if arr >= 0 else horizon
            all_v.append(val)
            (am_v if vid.startswith("am_") else pm_v).append(val)
            if "_eb_" in vid or "_wb_" in vid:
                ew_v.append(val)
            ok_c += int(arr >= 0)
        tt = statistics.fmean(all_v)
        am_tt = statistics.fmean(am_v)
        pm_tt = statistics.fmean(pm_v)
        ew_tt = statistics.fmean(ew_v)
        arr_r = ok_c / len(coh_ids)
        checks = {
            f"cohort_travel_time <= {th['max_cohort_travel_time']}": tt <= float(th["max_cohort_travel_time"]),
            f"ew_travel_time <= {th['max_ew_travel_time']}": ew_tt <= float(th["max_ew_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        diag = _slice_trip_stats(trips, veh_departs, coh_ids, horizon, slice_seconds=600, group_fn=lambda v: "_".join(v.split("_")[:3]))
        contract = {
            "primary_metric_name": "cohort_travel_time",
            "primary_metric_value": tt,
            "primary_threshold": float(th["max_cohort_travel_time"]),
            "metrics": {
                "cohort_travel_time": round(tt, 3),
                "am_travel_time": round(am_tt, 3),
                "pm_travel_time": round(pm_tt, 3),
                "ew_travel_time": round(ew_tt, 3),
                "arrival_ratio": round(arr_r, 4),
            },
            "safety": saf,
            "safety_pass": saf_ok,
            "thresholds_pass": all(checks.values()),
            "threshold_checks": checks,
            "diagnostics": diag,
        }
        jg = compute_j_global(case_code, contract["metrics"], saf, th, n_seeds=1)
        contract["j_global"] = jg["j_global"]
        contract["j_global_breakdown"] = jg
        return contract, raw_sensor

    if case_code == "S6":
        cw0, cw1 = float(cfg["cohort_window"][0]), float(cfg["cohort_window"][1])
        coh_ids = sorted(vid for vid, d in veh_departs.items() if cw0 <= d < cw1)
        all_v, sb_v, nb_v, ew_v, ok_c = [], [], [], [], 0
        for vid in coh_ids:
            ti = trips.get(vid)
            arr = float(ti.get("arrival", "-1")) if ti is not None else -1.0
            val = (float(ti.get("departDelay", "0")) + float(ti.get("duration", "0"))) if arr >= 0 else horizon
            all_v.append(val)
            if vid.startswith("sb_"):
                sb_v.append(val)
            elif vid.startswith("nb_"):
                nb_v.append(val)
            elif vid.startswith(("eb_", "wb_")):
                ew_v.append(val)
            ok_c += int(arr >= 0)
        tt = statistics.fmean(all_v)
        sb_tt = statistics.fmean(sb_v)
        nb_tt = statistics.fmean(nb_v)
        ew_tt = statistics.fmean(ew_v)
        arr_r = ok_c / len(coh_ids)
        checks = {
            f"cohort_travel_time <= {th['max_cohort_travel_time']}": tt <= float(th["max_cohort_travel_time"]),
            f"ew_travel_time <= {th['max_ew_travel_time']}": ew_tt <= float(th["max_ew_travel_time"]),
            f"nb_travel_time <= {th['max_nb_travel_time']}": nb_tt <= float(th["max_nb_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        diag = _slice_trip_stats(trips, veh_departs, coh_ids, horizon, slice_seconds=300, group_fn=lambda v: v.split("_")[0])
        diag["detector_occupancy_by_window"] = sensor_samples.get("detector_windows")
        contract = {
            "primary_metric_name": "cohort_travel_time",
            "primary_metric_value": tt,
            "primary_threshold": float(th["max_cohort_travel_time"]),
            "metrics": {
                "cohort_travel_time": round(tt, 3),
                "sb_travel_time": round(sb_tt, 3),
                "nb_travel_time": round(nb_tt, 3),
                "ew_travel_time": round(ew_tt, 3),
                "arrival_ratio": round(arr_r, 4),
            },
            "safety": saf,
            "safety_pass": saf_ok,
            "thresholds_pass": all(checks.values()),
            "threshold_checks": checks,
            "diagnostics": diag,
        }
        jg = compute_j_global(case_code, contract["metrics"], saf, th, n_seeds=1)
        contract["j_global"] = jg["j_global"]
        contract["j_global_breakdown"] = jg
        return contract, raw_sensor

    raise ValueError(f"Unsupported case: {case_code}")


def evaluate_strategy(
    case_code: str,
    code_text: str,
    seed: int,
    work_dir: Path,
    case_dir: Path | None = None,
    starting_variant: str | None = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    conn = None
    proc = None
    sumo_tail = ""
    try:
        bundle = load_case_bundle(case_code, case_dir=case_dir)
        spec: CaseSpec = bundle["spec"]
        cfg = bundle["config"]
        horizon = int(cfg["horizon_seconds"])
        demand_p = bundle["artifacts_dir"] / "demand_qcrit.rou.xml"
        work_dir.mkdir(parents=True, exist_ok=True)
        info = _prepare_case_inputs(case_code, bundle, work_dir, starting_variant=starting_variant)
        build_dir = work_dir / "build"
        build_dir.mkdir(parents=True, exist_ok=True)

        shutil.copy2(info["starting_net"], build_dir / "network.net.xml")
        shutil.copy2(info["starting_tll"], build_dir / "tll.xml")

        _, sumo_exe, netconvert, traci = _sumo_paths()
        loaded = load_restricted_module(code_text, allowed_import_roots=ALLOWED_IMPORT_ROOTS, filename="strategy.py")
        ctx = _make_build_context(
            info["inputs"], info["base_network"], build_dir,
            spec.controllable_tls[0] if spec.controllable_tls else None,
            netconvert,
        )
        build_fn = loaded.namespace.get("build")
        build_defined = callable(build_fn)
        if build_defined:
            build_fn(ctx)

        final_net = build_dir / "network.net.xml"
        final_tll = build_dir / "tll.xml"
        agent_routes = build_dir / "routes.rou.xml"
        routes_path = agent_routes if agent_routes.is_file() else demand_p

        if agent_routes.is_file():
            validate_routes_fixed_demand(demand_p, agent_routes, network_path=final_net)

        noborrow_p = bundle["artifacts_dir"] / "network_noborrow.net.xml"
        capacity_start_net = (noborrow_p if noborrow_p.is_file() else info["base_network"]) if case_code == "S2" else info["starting_net"]
        try:
            validate_capacity_envelope(
                start_net=capacity_start_net,
                submitted_net=final_net,
                demand_path=demand_p,
                routes_path=agent_routes if agent_routes.is_file() else None,
                exogenous_closed_lanes=info["exogenous_closed_lanes"],
                lateral_radius=22.0,
            )
        except ValueError:
            # Divided-median dual-carriageway S2 corridors require a wider lateral
            # grouping radius before the bidirectional cross-section is formed.
            # Only the static-lane-transfer S2 template is allowed this retry.
            if case_code != "S2" or not (cfg.get("topology") or {}).get("opposing_lane_statically_removed"):
                raise
            try:
                validate_capacity_envelope(
                    start_net=capacity_start_net,
                    submitted_net=final_net,
                    demand_path=demand_p,
                    routes_path=agent_routes if agent_routes.is_file() else None,
                    exogenous_closed_lanes=info["exogenous_closed_lanes"],
                    lateral_radius=30.0,
                )
            except ValueError:
                # Legacy S2 anchors with a narrower effective median and
                # rebuilt lane shapes can only fail by over-grouping at 22/30m.
                # A 10m check then compares the actual carriageways.
                validate_capacity_envelope(
                    start_net=capacity_start_net,
                    submitted_net=final_net,
                    demand_path=demand_p,
                    routes_path=agent_routes if agent_routes.is_file() else None,
                    exogenous_closed_lanes=info["exogenous_closed_lanes"],
                    lateral_radius=10.0,
                )
        if case_code == "S4":
            validate_s4_channelization_rules(final_net, cfg)

        allowed_programs = validate_signal_programs(
            case_code=case_code,
            cfg=cfg,
            tll_path=final_tll,
            network_path=final_net,
            base_network_path=info["base_network"],
        )

        s6_win = [0, 0]
        if case_code == "S6":
            s6_win, s6_dem = resolve_s6_seed_scenario(bundle, seed, demand_p)
            if s6_dem != demand_p:
                demand_p = s6_dem
                if not agent_routes.is_file():
                    routes_path = s6_dem

        net_root = ET.parse(final_net).getroot()
        edge_of_lane: dict[str, str] = {}
        edge_to_node: dict[str, str] = {}
        monitored_edges: list[str] = []
        for e in net_root.findall("edge"):
            eid = e.get("id", "")
            if not eid or eid.startswith(":") or e.get("function") == "internal":
                continue
            monitored_edges.append(eid)
            edge_to_node[eid] = e.get("to", "")
            for l in e.findall("lane"):
                edge_of_lane[l.get("id", "")] = eid

        used_edges: set[str] = set()
        for v in ET.parse(routes_path).getroot().findall("vehicle"):
            rt = v.find("route")
            if rt is not None:
                used_edges.update((rt.get("edges") or "").split())
        monitored_edges = sorted(e for e in monitored_edges if e in used_edges)

        runtime_add = _compose_runtime_additional(case_code, bundle, final_tll, work_dir / "runtime.add.xml")
        trip_p = work_dir / f"trip_{seed}.xml"
        stat_p = work_dir / f"stat_{seed}.xml"
        cmd = [
            sumo_exe, "-n", str(final_net), "-r", str(routes_path),
            "--begin", "0", "--end", str(horizon), "--step-length", "1", "--seed", str(seed),
            "--tripinfo-output", str(trip_p), "--tripinfo-output.write-unfinished", "true",
            "--tripinfo-output.write-undeparted", "true",
            "--statistic-output", str(stat_p), "--no-step-log", "true", "--no-warnings", "true",
        ]
        if runtime_add is not None:
            cmd.extend(["-a", str(runtime_add)])
        if case_code == "S2":
            cmd.extend(["--time-to-teleport", "600", "--xml-validation", "never"])
        elif case_code == "S3":
            cmd.extend(["--time-to-teleport", str(cfg["time_to_teleport"]), "--xml-validation", "never"])

        conn, proc = _connect_traci_isolated(traci, cmd, work_dir, f"{case_code}_{seed}")

        if case_code == "S5":
            j5 = str(cfg.get("tls_id") or cfg["junction_id"])
            for app_k in ("nb", "sb"):
                vl = cfg["approaches"][app_k]["var_lane"]
                if vl in edge_of_lane:
                    conn.lane.setAllowed(vl, ["custom1"])
            pids5 = _ordered_program_ids(final_tll, j5)
            if pids5:
                conn.trafficlight.setProgram(j5, pids5[-1])
        elif case_code in ("S1", "S4", "S6"):
            for tid in spec.controllable_tls:
                pids = _ordered_program_ids(final_tll, tid)
                if pids:
                    conn.trafficlight.setProgram(tid, pids[-1])

        env = _make_runtime_env(
            conn=conn,
            controllable_tls=list(spec.controllable_tls),
            detector_ids=list(spec.detector_ids),
            allowed_programs=allowed_programs,
            protected_lanes=info["protected_runtime_lanes"],
            edge_of_lane=edge_of_lane,
            edge_to_node=edge_to_node,
        )

        controller = None
        ns = loaded.namespace
        if callable(ns.get("make_controller")):
            controller = ns["make_controller"](env)
        elif isinstance(ns.get("Controller"), type):
            controller = ns["Controller"](env)
        if controller is not None and not callable(getattr(controller, "step", None)):
            raise CodeSecurityError("Controller must expose a callable step(t) method.")

        s3_closed = s3_reopened = False
        s3_orig_spd = conn.lane.getMaxSpeed(cfg["event"]["open_lane"]) if case_code == "S3" else 0.0
        s6_dn_tls = (str(cfg.get("downstream_tls_id") or cfg["downstream_bottleneck_junction"]) if case_code == "S6" else "")
        s6_dn_mode = "bottleneck" if (case_code == "S6" and s6_win[0] <= 0 < s6_win[1]) else "normal"
        if case_code == "S6":
            conn.trafficlight.setProgram(s6_dn_tls, "down_bottleneck" if s6_dn_mode == "bottleneck" else "down_normal")

        bin_w = 200 if horizon <= 900 else (300 if horizon <= 1800 else 600)
        edge_q_bins: dict[str, dict[str, list[float]]] = {}
        edge_v_bins: dict[str, dict[str, list[float]]] = {}
        det_occ_bins: dict[str, list[float]] = {}
        active_prog_counts: dict[str, dict[str, int]] = {tid: {} for tid in spec.controllable_tls}

        s2_borrow_edge = cfg["topology"]["borrow_edge_id"] if case_code == "S2" else None
        s2_opp_lane = cfg["topology"].get("opposing_closed_lane") if case_code == "S2" else None

        for step in range(horizon):
            if case_code == "S3":
                ev = cfg["event"]
                onset, clear = int(ev["onset"]), int(ev["clear"])
                merge_tgt = int(ev.get("merge_target_lane_index", 2))
                if (onset - int(cfg.get("merge_assist_pre_seconds", 30))) <= step < (onset + int(cfg.get("merge_assist_seconds", 30))):
                    feed_lane = ev.get("feed_lane")
                    if feed_lane:
                        for vid in conn.lane.getLastStepVehicleIDs(feed_lane):
                            try:
                                conn.vehicle.changeLane(vid, merge_tgt, 1.0)
                            except Exception:
                                pass
                if not s3_closed and step >= onset:
                    conn.lane.setDisallowed(ev["closed_lane"], ["passenger"])
                    conn.lane.setMaxSpeed(ev["open_lane"], float(ev["open_lane_speed"]))
                    s3_closed = True
                if s3_closed and not s3_reopened and step >= clear:
                    conn.lane.setDisallowed(ev["closed_lane"], [])
                    conn.lane.setMaxSpeed(ev["open_lane"], s3_orig_spd)
                    s3_reopened = True
            elif case_code == "S6":
                dn_want = "bottleneck" if (s6_win[0] <= step < s6_win[1]) else "normal"
                if dn_want != s6_dn_mode:
                    dph = conn.trafficlight.getPhase(s6_dn_tls)
                    if dph in (2, 5):
                        conn.trafficlight.setProgram(
                            s6_dn_tls, "down_bottleneck" if dn_want == "bottleneck" else "down_normal"
                        )
                        conn.trafficlight.setPhase(s6_dn_tls, 3 if dph == 2 else 0)
                        s6_dn_mode = dn_want

            if controller is not None:
                controller.step(float(step))

            if case_code == "S2" and s2_borrow_edge and s2_opp_lane:
                if conn.edge.getLastStepVehicleNumber(s2_borrow_edge) > 0:
                    dis = set(conn.lane.getDisallowed(s2_opp_lane))
                    alw = set(conn.lane.getAllowed(s2_opp_lane))
                    opp_closed = ("all" in dis) or ("passenger" in dis) or (bool(alw) and "passenger" not in alw)
                    if not opp_closed:
                        raise ValueError(
                            f"Online capacity red-line violation at t={step}s: vehicles are using "
                            f"{s2_borrow_edge!r} while opposing lane {s2_opp_lane!r} is still open to traffic. "
                            "Contraflow borrowing must close the corresponding opposing lane while active."
                        )

            if step % 10 == 0:
                b0 = (step // bin_w) * bin_w
                bkey = f"{b0}-{min(horizon, b0 + bin_w)}s"
                for eid in monitored_edges:
                    edge_q_bins.setdefault(bkey, {}).setdefault(eid, []).append(
                        float(conn.edge.getLastStepHaltingNumber(eid))
                    )
                    edge_v_bins.setdefault(bkey, {}).setdefault(eid, []).append(
                        float(conn.edge.getLastStepMeanSpeed(eid))
                    )
                if spec.detector_ids:
                    mx = max(float(conn.lanearea.getLastStepOccupancy(d)) for d in spec.detector_ids)
                    det_occ_bins.setdefault(bkey, []).append(mx)
                for tid in spec.controllable_tls:
                    pid = str(conn.trafficlight.getProgram(tid))
                    active_prog_counts[tid][pid] = active_prog_counts[tid].get(pid, 0) + 1

            conn.simulationStep()

        with _TRACI_LOCK:
            conn.close()
        conn = None
        stdout_txt, stderr_txt = proc.communicate(timeout=60)
        rc = proc.returncode
        proc = None
        if rc != 0:
            sumo_tail = (stderr_txt or "") + "\n" + (stdout_txt or "")
            raise RuntimeError(f"SUMO exited with code {rc}")

        edge_windows: dict[str, Any] = {}
        for bkey in sorted(edge_q_bins, key=lambda x: int(x.split("-")[0])):
            rows = []
            for eid, qs in edge_q_bins[bkey].items():
                vs = edge_v_bins[bkey][eid]
                mq = statistics.fmean(qs)
                mv = statistics.fmean(vs)
                rows.append((mq, eid, round(mq, 2), round(mv, 2)))
            rows.sort(reverse=True)
            edge_windows[bkey] = {
                eid: {"mean_halting_veh": mq_r, "mean_speed_mps": mv_r}
                for _, eid, mq_r, mv_r in rows[:4]
            }
        det_windows = {
            bkey: {"mean_max_occ_pct": round(statistics.fmean(vs), 1), "peak_occ_pct": round(max(vs), 1)}
            for bkey, vs in sorted(det_occ_bins.items(), key=lambda x: int(x[0].split("-")[0]))
        }
        sensor_samples = {
            "edge_windows": edge_windows,
            "detector_windows": det_windows,
            "active_programs": active_prog_counts if spec.controllable_tls else None,
        }

        contract, raw_sensor = _compute_metrics_and_raw_telemetry(
            case_code, bundle, trip_p, stat_p, demand_p, sensor_samples,
        )
        return {
            "status": "SIMULATED",
            "case_code": case_code,
            "case_id": spec.case_id,
            "seed": seed,
            "valid": True,
            "wall_seconds": round(time.monotonic() - t0, 2),
            "build_defined": build_defined,
            "controller_defined": controller is not None,
            "routes_overridden": agent_routes.is_file(),
            **contract,
            "raw_sensor_telemetry": raw_sensor,
        }
    except Exception as exc:
        if conn is not None:
            try:
                with _TRACI_LOCK:
                    conn.close()
            except Exception:
                pass
            conn = None
        if proc is not None and not sumo_tail:
            try:
                out_txt, err_txt = proc.communicate(timeout=5)
                sumo_tail = (err_txt or "") + "\n" + (out_txt or "")
            except Exception:
                try:
                    proc.kill()
                    out_txt, err_txt = proc.communicate(timeout=5)
                    sumo_tail = (err_txt or "") + "\n" + (out_txt or "")
                except Exception:
                    pass
            proc = None
        errors = [_sanitize_text(safe_exception_message(exc), work_dir)]
        if sumo_tail and sumo_tail.strip():
            errors.append("SUMO output (tail): " + _sanitize_text(sumo_tail, work_dir)[-600:].strip())
        return {
            "status": "REJECTED",
            "case_code": case_code,
            "seed": seed,
            "valid": False,
            "errors": errors,
            "wall_seconds": round(time.monotonic() - t0, 2),
        }
    finally:
        if conn is not None:
            try:
                with _TRACI_LOCK:
                    conn.close()
            except Exception:
                pass
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass


def worker_main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", choices=list(ANCHOR_SPECS.keys()), required=True)
    ap.add_argument("--case-dir", default=None)
    ap.add_argument("--starting-variant", default=None, choices=["default", "S0_comp"])
    ap.add_argument("--submission", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    code_text = Path(args.submission).read_text(encoding="utf-8")
    cdir = Path(args.case_dir) if args.case_dir else None
    sv = None if args.starting_variant in (None, "default") else args.starting_variant
    res = evaluate_strategy(args.case, code_text, args.seed, Path(args.work_dir), case_dir=cdir, starting_variant=sv)
    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": res["status"], "out": str(out_p)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(worker_main())
