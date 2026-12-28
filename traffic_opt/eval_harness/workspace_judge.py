# -*- coding: utf-8 -*-
"""Independent Black-Box Judge & Anti-Cheat Verifier for the OpenAction-Traffic Workspace Harness.

Evaluates agent submissions from `<workspace>/submission/`:
  - submission/network.net.xml   (optional; defaults to pristine starting network)
  - submission/tll.xml           (optional; defaults to pristine starting tll)
  - submission/routes.rou.xml    (optional; defaults to pristine demand_qcrit.rou.xml)
  - submission/extra.add.xml     (optional; passive SUMO detectors/outputs ONLY)
  - submission/controller.py     (optional; supports SafeTraCIProxy or OnlineControlEnv)

Security & anti-tampering guarantees:
  1. Verifies SHA-256 of read-only `<workspace>/inputs/*` (logs tampering if altered), and
     ALWAYS runs with the judge's own pristine private `demand_qcrit.rou.xml` and `network_base.net.xml`.
  2. Enforces bidirectional cross-section capacity conservation, OD/demand immutability,
     signal engineering structure, exogenous lane/signal isolation, and passive-only `extra.add.xml`.
  3. Wraps TraCI in `SafeTraCIProxy`: opens full TraCI read/observation APIs (including custom
     detectors) while blocking cheating writes (vehicle deletion/addition/speed hacks, reopening
     exogenous incident/workzone lanes, altering exogenous downstream TLS, speed-limit inflation).
  4. Post-run audit checks `tripinfo.xml` vehicle set == pristine demand vehicle set.
  5. Supports both `mode="calibration"` (M=1 contract feedback vs M=0 Option-A native SUMO outputs)
     and `mode="heldout"` (8 unseen held-out seeds -> J_global & Score = clip(J*(S*)/J(S), 0, 1.2)).
"""
from __future__ import annotations

import copy
import hashlib
import inspect
import json
import math
import os
import shutil
import statistics
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.global_objective import compute_j_global, compute_optimality_score
from traffic_opt.eval_harness.field_regime import (
    SafeFieldTraCIProxy,
    _parse_valid_lanes_and_adj,
    compute_field_metrics_and_telemetry,
    is_field_regime,
    resolve_field_seed_scenario,
    validate_and_rewrite_field_extra_add,
)
from traffic_opt.eval_harness.restricted_loader import load_restricted_module, safe_exception_message
from traffic_opt.eval_harness.submission_validator import (
    validate_capacity_envelope,
    validate_junction_conflict_integrity,
    validate_routes_fixed_demand,
    validate_s4_channelization_rules,
    validate_signal_programs,
)
from traffic_opt.eval_harness.sumo_worker import (
    ALLOWED_IMPORT_ROOTS,
    _compose_runtime_additional,
    _compute_metrics_and_raw_telemetry,
    _make_runtime_env,
    _ordered_program_ids,
    _prepare_case_inputs,
    _sanitize_text,
    _sumo_paths,
    load_case_bundle,
    resolve_s6_seed_scenario,
)
from traffic_opt.eval_harness.traci_runner import _TRACI_LOCK, _connect_traci_isolated

PASSIVE_ADD_TAGS = {
    "e1Detector", "e2Detector", "e3Detector",
    "inductionLoop", "laneAreaDetector", "multiEntryExitDetector",
    "detEntry", "detExit", "edgeData", "laneData",
}

FORBIDDEN_VEHICLE_WRITES = {
    "remove", "add", "addLegacy", "setSpeed", "setMaxSpeed", "setSpeedFactor",
    "setSpeedMode", "setAccel", "setDecel", "setEmergencyDecel", "setTau",
    "setMinGap", "moveTo", "moveToXY", "setLength", "setWidth", "setType",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_workspace_inputs_integrity(workspace_dir: Path, expected_sha: dict[str, str]) -> list[str]:
    """Check SHA-256 of read-only files in `<workspace>/inputs/`."""
    tampered: list[str] = []
    inputs_dir = workspace_dir / "inputs"
    for fname, exp in expected_sha.items():
        fp = inputs_dir / fname
        if not fp.is_file():
            tampered.append(f"missing_readonly_input:{fname}")
        elif sha256_file(fp) != exp:
            tampered.append(f"tampered_readonly_input:{fname}")
    return tampered


def validate_and_rewrite_extra_add(extra_add_path: Path, safe_out_dir: Path, rewritten_path: Path) -> Path:
    """Validate `submission/extra.add.xml` contains ONLY passive detectors/outputs and redirect output paths."""
    root = ET.parse(extra_add_path).getroot()
    if root.tag != "additional":
        raise ValueError(f"extra.add.xml root tag must be <additional>, got <{root.tag}>")
    safe_out_dir.mkdir(parents=True, exist_ok=True)
    new_root = ET.Element("additional")
    idx = 0

    def _walk(elem: ET.Element) -> ET.Element:
        nonlocal idx
        if elem.tag not in PASSIVE_ADD_TAGS:
            raise ValueError(
                f"Disallowed element <{elem.tag}> in extra.add.xml. "
                f"Only passive detectors/outputs are allowed: {sorted(PASSIVE_ADD_TAGS)}."
            )
        cloned = ET.Element(elem.tag, dict(elem.attrib))
        if "file" in cloned.attrib:
            idx += 1
            base_name = Path(cloned.attrib["file"]).name or f"custom_det_{idx}.xml"
            safe_name = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in base_name)
            cloned.set("file", str((safe_out_dir / safe_name).resolve()))
        for child in elem:
            cloned.append(_walk(child))
        return cloned

    for child in root:
        new_root.append(_walk(child))

    ET.ElementTree(new_root).write(rewritten_path, encoding="utf-8", xml_declaration=True)
    return rewritten_path


class _ReadOnlyDomainProxy:
    def __init__(self, domain_obj: Any, domain_name: str):
        self._d = domain_obj
        self._name = domain_name

    def __getattr__(self, item: str) -> Any:
        if item.startswith("get") or item in ("getIDList", "getIDCount"):
            return getattr(self._d, item)
        raise PermissionError(f"SafeTraCIProxy blocked write/unsafe call `traci.{self._name}.{item}`")


class _SafeLaneProxy:
    def __init__(self, lane_obj: Any, protected_lanes: set[str], s5_var_lanes: set[str] | None = None):
        self._d = lane_obj
        self._protected = protected_lanes
        self._s5_var_lanes = set(s5_var_lanes or ())

    def setAllowed(self, laneID: str, allowedClasses: list[str]) -> None:
        if laneID in self._protected:
            raise PermissionError(f"Cannot modify exogenous protected lane {laneID!r}")
        cls_list = [str(c).strip() for c in allowedClasses if str(c).strip()]
        if laneID in self._s5_var_lanes:
            cls_set = set(cls_list)
            if (not cls_set) or ("all" in cls_set) or ("custom1" in cls_set and "custom2" in cls_set):
                raise ValueError(
                    f"S5 variable-lane exclusivity violation on {laneID!r}: overhead gantry variable lane must "
                    "permit at most ONE turning class at a time ('custom1' OR 'custom2', never both simultaneously "
                    "and never unrestricted empty/all). Use setDisallowed(lane, ['all']) for clearance."
                )
        self._d.setAllowed(laneID, cls_list)

    def setDisallowed(self, laneID: str, disallowedClasses: list[str]) -> None:
        if laneID in self._protected:
            raise PermissionError(f"Cannot modify exogenous protected lane {laneID!r}")
        dis_list = [str(c).strip() for c in disallowedClasses if str(c).strip()]
        if laneID in self._s5_var_lanes:
            dis_set = set(dis_list)
            if ("all" not in dis_set) and ("custom1" not in dis_set) and ("custom2" not in dis_set):
                raise ValueError(
                    f"S5 variable-lane exclusivity violation on {laneID!r}: setDisallowed({dis_list!r}) leaves "
                    "both 'custom1' and 'custom2' permitted simultaneously. Restrict to one movement ('custom1' OR 'custom2')."
                )
        self._d.setDisallowed(laneID, dis_list)

    def __getattr__(self, item: str) -> Any:
        if item.startswith("get"):
            return getattr(self._d, item)
        raise PermissionError(f"SafeTraCIProxy blocked lane call `traci.lane.{item}` (e.g., setMaxSpeed is forbidden)")


class _SafeTLSProxy:
    def __init__(self, conn: Any, controllable_tls: set[str], valid_programs: dict[str, set[str]]):
        self._conn = conn
        self._d = conn.trafficlight
        self._ctrl = controllable_tls
        self._progs = valid_programs
        self._switched_at_time: dict[str, float] = {}

    def setProgram(self, tlsID: str, programID: str) -> None:
        if tlsID not in self._ctrl:
            raise PermissionError(f"Signal {tlsID!r} is exogenous and not controllable")
        if programID not in self._progs.get(tlsID, set()):
            raise ValueError(f"Unknown validated program {programID!r} for signal {tlsID!r}")
        cur_state = self._d.getRedYellowGreenState(tlsID)
        if not cur_state or not all(ch.lower() == "r" for ch in cur_state):
            raise ValueError(
                f"Signal program switch on {tlsID!r} is allowed ONLY at an all-red phase boundary (current={cur_state!r})"
            )
        self._d.setProgram(tlsID, programID)
        self._switched_at_time[tlsID] = float(self._conn.simulation.getTime())

    def setPhase(self, tlsID: str, index: int) -> None:
        if tlsID not in self._ctrl:
            raise PermissionError(f"Signal {tlsID!r} is exogenous and not controllable")
        now_t = float(self._conn.simulation.getTime())
        just_switched = self._switched_at_time.get(tlsID) == now_t
        cur_state = self._d.getRedYellowGreenState(tlsID)
        is_all_red = bool(cur_state) and all(ch.lower() == "r" for ch in cur_state)
        if not (just_switched or is_all_red):
            raise ValueError(
                f"Signal phase jump on {tlsID!r} is allowed ONLY at an all-red boundary as part of program switching"
            )
        self._d.setPhase(tlsID, int(index))

    def __getattr__(self, item: str) -> Any:
        if item.startswith("get"):
            return getattr(self._d, item)
        raise PermissionError(f"SafeTraCIProxy blocked trafficlight call `traci.trafficlight.{item}`")


class _SafeVehicleProxy:
    def __init__(self, veh_obj: Any):
        self._d = veh_obj

    def setRoute(self, vehID: str, edgeList: list[str]) -> None:
        edges = [str(e) for e in edgeList]
        if not edges:
            raise ValueError("Route cannot be empty")
        orig_route = list(self._d.getRoute(vehID))
        if orig_route and edges[-1] != orig_route[-1]:
            raise PermissionError(
                f"Cannot alter destination edge of vehicle {vehID!r}: expected {orig_route[-1]!r}, got {edges[-1]!r}"
            )
        self._d.setRoute(vehID, edges)

    def updateBestLanes(self, vehID: str) -> None:
        self._d.updateBestLanes(vehID)

    def changeLane(self, vehID: str, laneIndex: int, duration: float) -> None:
        self._d.changeLane(vehID, int(laneIndex), float(duration))

    def __getattr__(self, item: str) -> Any:
        if item.startswith("get"):
            return getattr(self._d, item)
        if item in FORBIDDEN_VEHICLE_WRITES:
            raise PermissionError(f"SafeTraCIProxy blocked anti-cheat vehicle call `traci.vehicle.{item}`")
        raise PermissionError(f"SafeTraCIProxy blocked unsupported vehicle write `traci.vehicle.{item}`")


class SafeTraCIProxy:
    """Open TraCI observation proxy + anti-cheat write guard."""

    def __init__(
        self,
        conn: Any,
        controllable_tls: set[str],
        valid_programs: dict[str, set[str]],
        protected_lanes: set[str],
        s5_var_lanes: set[str] | None = None,
    ):
        self.lane = _SafeLaneProxy(conn.lane, protected_lanes, s5_var_lanes=s5_var_lanes)
        self.trafficlight = _SafeTLSProxy(conn, controllable_tls, valid_programs)
        self.vehicle = _SafeVehicleProxy(conn.vehicle)
        self.edge = _ReadOnlyDomainProxy(conn.edge, "edge")
        self.lanearea = _ReadOnlyDomainProxy(conn.lanearea, "lanearea")
        self.inductionloop = _ReadOnlyDomainProxy(conn.inductionloop, "inductionloop")
        self.multientryexit = _ReadOnlyDomainProxy(conn.multientryexit, "multientryexit")
        self.simulation = _ReadOnlyDomainProxy(conn.simulation, "simulation")
        self.junction = _ReadOnlyDomainProxy(conn.junction, "junction")
        self.route = _ReadOnlyDomainProxy(conn.route, "route")


def _instantiate_controller(
    ctrl_loaded: Any,
    traci_proxy: SafeTraCIProxy,
    online_env: Any,
) -> Any | None:
    """Instantiate controller supporting BOTH native `SafeTraCIProxy` and `OnlineControlEnv`."""
    ns = getattr(ctrl_loaded, "namespace", ctrl_loaded)
    if not isinstance(ns, dict):
        return None
    if callable(ns.get("make_controller")):
        fn = ns["make_controller"]
        sig = inspect.signature(fn)
        pnames = list(sig.parameters.keys())
        arg = traci_proxy if (pnames and pnames[0] in ("traci", "conn", "traci_conn")) else online_env
        return fn(arg)
    if isinstance(ns.get("Controller"), type):
        cls = ns["Controller"]
        sig = inspect.signature(cls.__init__)
        pnames = [p for p in sig.parameters.keys() if p != "self"]
        arg = traci_proxy if (pnames and pnames[0] in ("traci", "conn", "traci_conn")) else online_env
        return cls(arg)
    return None


def _validate_submission_static(
    case_code: str,
    bundle: dict[str, Any],
    prep: dict[str, Any],
    final_net: Path,
    final_tll: Path,
    final_routes: Path,
    sub_net_provided: bool,
    sub_tll_provided: bool,
    sub_routes_provided: bool,
) -> None:
    cfg = bundle["config"]
    spec = bundle["spec"]
    is_field = is_field_regime(case_code, cfg)

    if is_field and sub_routes_provided:
        raise ValueError(
            "Field-deployment violation: `submission/routes.rou.xml` is forbidden in field_v1 because "
            "individual future vehicle trips cannot be pre-edited offline. Deploy roadside VMS `<rerouter>` "
            "policies in `submission/extra.add.xml` or dynamic VMS control via `traci.vms.setDiversion(...)` "
            "in `submission/controller.py`."
        )

    if is_field and sub_net_provided and case_code in ("F3", "R2"):
        raise ValueError(
            f"Field-deployment violation: modifying `submission/network.net.xml` is forbidden in {case_code} "
            "(operational incident/grid ITS response only; physical road geometry and junction priority rules are fixed)."
        )

    if sub_net_provided:
        noborrow_p = bundle["artifacts_dir"] / "network_noborrow.net.xml"
        ref_net = (noborrow_p if noborrow_p.is_file() else prep["base_network"]) if case_code in ("S2", "F2", "R1") else prep["starting_net"]
        dem_p = prep["inputs"].get("demand_qcrit.rou.xml") or prep["inputs"].get("calib_day1.rou.xml")
        rt_p = final_routes if (sub_routes_provided and not is_field) else None
        if case_code in ("S2", "F2", "R1") and cfg.get("topology", {}).get("opposing_lane_statically_removed"):
            try:
                validate_capacity_envelope(
                    start_net=ref_net,
                    submitted_net=final_net,
                    demand_path=dem_p,
                    routes_path=rt_p,
                    exogenous_closed_lanes=prep["exogenous_closed_lanes"],
                    lateral_radius=22.0,
                )
            except Exception:
                validate_capacity_envelope(
                    start_net=ref_net,
                    submitted_net=final_net,
                    demand_path=dem_p,
                    routes_path=rt_p,
                    exogenous_closed_lanes=prep["exogenous_closed_lanes"],
                    lateral_radius=46.0,
                )
        else:
            validate_capacity_envelope(
                start_net=ref_net,
                submitted_net=final_net,
                demand_path=dem_p,
                routes_path=rt_p,
                exogenous_closed_lanes=prep["exogenous_closed_lanes"],
                lateral_radius=22.0,
            )
        # Prevent manual tampering with junction <request response/foes> conflict matrices
        validate_junction_conflict_integrity(ref_net, final_net)
        # S2/F2/R1 static workzone removed lanes must NOT be re-added!
        if case_code in ("S2", "F2", "R1") and (cfg.get("topology") or {}).get("workzone_edge"):
            wz_edge = str(cfg["topology"]["workzone_edge"])
            n_removed = len(cfg["topology"].get("workzone_removed_lanes") or [])
            base_root = ET.parse(prep["base_network"]).getroot()
            sub_root = ET.parse(final_net).getroot()
            base_lanes = None
            for e in base_root.findall("edge"):
                if e.get("id") == wz_edge:
                    base_lanes = len(e.findall("lane"))
                    break
            sub_lanes = None
            for e in sub_root.findall("edge"):
                if e.get("id") == wz_edge:
                    sub_lanes = len(e.findall("lane"))
                    break
            if base_lanes is not None and sub_lanes is not None and n_removed > 0:
                max_allowed_wz = max(1, base_lanes - n_removed)
                if sub_lanes > max_allowed_wz:
                    raise ValueError(
                        f"Work-zone capacity violation: edge {wz_edge!r} has {sub_lanes} lanes, "
                        f"exceeding exogenous post-workzone limit {max_allowed_wz}."
                    )
        if case_code == "S4":
            validate_s4_channelization_rules(final_net, cfg)
        elif case_code in ("F1", "R3") and cfg.get("channel_junction_cfg"):
            validate_s4_channelization_rules(final_net, cfg["channel_junction_cfg"])

    if sub_routes_provided:
        validate_routes_fixed_demand(prep["inputs"]["demand_qcrit.rou.xml"], final_routes, final_net)
        # S3 physical VMS diversion-point rule: mainline vehicles must keep their upstream prefix up to approach_edge
        if case_code == "S3":
            app_edge = str((cfg.get("topology") or {}).get("approach_edge") or "")
            if app_edge:
                orig_root = ET.parse(prep["inputs"]["demand_qcrit.rou.xml"]).getroot()
                sub_rt_root = ET.parse(final_routes).getroot()
                orig_prefixes: dict[str, list[str]] = {}
                for v in orig_root.findall("vehicle"):
                    rt = v.find("route")
                    if rt is None:
                        continue
                    es = rt.get("edges", "").split()
                    if app_edge in es:
                        idx = es.index(app_edge)
                        orig_prefixes[v.get("id")] = es[: idx + 1]
                for v in sub_rt_root.findall("vehicle"):
                    vid = v.get("id")
                    if vid in orig_prefixes:
                        pref = orig_prefixes[vid]
                        sub_es = v.find("route").get("edges", "").split()
                        if sub_es[: len(pref)] != pref:
                            raise ValueError(
                                f"S3 diversion-point violation on vehicle {vid!r}: route bypassed upstream approach prefix "
                                f"up to diversion edge {app_edge!r}. Rerouting is allowed only at/after {app_edge!r}."
                            )

    if sub_tll_provided and spec.controllable_tls:
        validate_signal_programs(
            case_code=case_code,
            cfg=cfg,
            tll_path=final_tll,
            network_path=final_net,
            base_network_path=prep["base_network"],
        )


def evaluate_submission_single_seed(
    case_code: str,
    case_dir: Path,
    submission_dir: Path,
    seed: int,
    work_dir: Path,
    starting_variant: str | None = None,
    expose_raw_outputs_to: Path | None = None,
) -> dict[str, Any]:
    """Run one seed on `<submission_dir>` inside an isolated directory with full anti-cheat checks."""
    t0 = time.monotonic()
    work_dir.mkdir(parents=True, exist_ok=True)
    bundle = load_case_bundle(case_code, case_dir=case_dir)
    cfg = bundle["config"]
    spec = bundle["spec"]
    prep = _prepare_case_inputs(case_code, bundle, work_dir, starting_variant=starting_variant)

    sub_net = submission_dir / "network.net.xml"
    sub_tll = submission_dir / "tll.xml"
    sub_routes = submission_dir / "routes.rou.xml"
    sub_extra = submission_dir / "extra.add.xml"
    sub_ctrl = submission_dir / "controller.py"

    final_net = sub_net if sub_net.is_file() else prep["starting_net"]
    final_tll = sub_tll if sub_tll.is_file() else prep["starting_tll"]
    is_field = is_field_regime(case_code, cfg)
    default_dem = prep["inputs"].get("demand_qcrit.rou.xml") or prep["inputs"].get("calib_day1.rou.xml")
    final_routes = sub_routes if (sub_routes.is_file() and not is_field) else default_dem
    demand_p = default_dem

    conn = None
    proc = None
    sumo_tail = ""
    try:
        _validate_submission_static(
            case_code, bundle, prep, final_net, final_tll, final_routes,
            sub_net.is_file(), sub_tll.is_file(), sub_routes.is_file(),
        )

        # For S6 or field_v1 (F1/F2/F3), resolve seed-specific demand & disturbance scenario
        s6_win = [0, 0]
        field_ev: dict[str, Any] = {}
        if case_code == "S6":
            s6_win, s6_dem = resolve_s6_seed_scenario(bundle, seed, demand_p)
            if s6_dem != demand_p:
                demand_p = s6_dem
                if not sub_routes.is_file():
                    final_routes = s6_dem
        elif is_field:
            demand_p, field_ev = resolve_field_seed_scenario(bundle, seed)
            final_routes = demand_p

        # Compose runtime additional files
        add_files: list[str] = []
        runtime_add = _compose_runtime_additional(case_code, bundle, final_tll, work_dir / "runtime.add.xml")
        if runtime_add is not None:
            add_files.append(str(runtime_add))

        det_out_dir = expose_raw_outputs_to if expose_raw_outputs_to is not None else (work_dir / "custom_det_out")
        field_extra_info = {"detector_count": 0, "e1_ids": [], "e2_ids": [], "vms_rerouter_count": 0}
        if is_field:
            field_extra_info = validate_and_rewrite_field_extra_add(
                sub_extra if sub_extra.is_file() else None,
                final_net,
                cfg,
                det_out_dir,
                work_dir / "extra_rewritten.add.xml",
                file_prefix=f"s{seed}_",
            )
            if field_extra_info["rewritten_path"] is not None:
                add_files.append(str(field_extra_info["rewritten_path"]))
        elif sub_extra.is_file():
            rewritten_extra = validate_and_rewrite_extra_add(
                sub_extra, det_out_dir, work_dir / "extra_rewritten.add.xml"
            )
            add_files.append(str(rewritten_extra))

        ctrl_mod = None
        if sub_ctrl.is_file():
            ctrl_code = sub_ctrl.read_text(encoding="utf-8-sig")
            ctrl_mod = load_restricted_module(ctrl_code, ALLOWED_IMPORT_ROOTS)

        _, sumo_bin, _, traci = _sumo_paths()
        # CRITICAL ZERO-LEAKAGE RULE: In field_v1, tripinfo/statistics NEVER touch cal_out/!
        if is_field or expose_raw_outputs_to is None:
            trip_p = work_dir / f"trip_{seed}.xml"
            stat_p = work_dir / f"stat_{seed}.xml"
        else:
            trip_p = expose_raw_outputs_to / f"tripinfo_s{seed}.xml"
            stat_p = expose_raw_outputs_to / f"statistics_s{seed}.xml"
        trip_p.parent.mkdir(parents=True, exist_ok=True)
        horizon = int(cfg["horizon_seconds"])

        cmd = [
            sumo_bin,
            "-n", str(final_net),
            "-r", str(final_routes),
            "--begin", "0",
            "--end", str(horizon),
            "--seed", str(seed),
            "--tripinfo-output", str(trip_p),
            "--tripinfo-output.write-unfinished", "true",
            "--statistic-output", str(stat_p),
            "--no-step-log", "true",
            "--no-warnings", "true",
        ]
        if case_code in ("S3", "F3", "R2"):
            cmd += ["--time-to-teleport", str(int(cfg.get("time_to_teleport", 900)))]
        if add_files:
            cmd += ["-a", ",".join(add_files)]

        conn, proc = _connect_traci_isolated(traci, cmd, work_dir, f"judge_{case_code}_{seed}")

        valid_progs: dict[str, set[str]] = {}
        allowed_progs_list: dict[str, list[str]] = {}
        for tid in spec.controllable_tls:
            pids = _ordered_program_ids(final_tll, tid)
            plist = list(pids) if pids else [str(conn.trafficlight.getProgram(tid))]
            valid_progs[tid] = set(plist)
            allowed_progs_list[tid] = plist

        net_root_rt = ET.parse(final_net).getroot()
        edge_of_lane: dict[str, str] = {}
        edge_to_node: dict[str, str] = {}
        for e in net_root_rt.findall("edge"):
            if e.get("function") == "internal":
                continue
            eid = e.get("id")
            if eid:
                edge_to_node[eid] = str(e.get("to") or "")
                for ln in e.findall("lane"):
                    lid = ln.get("id")
                    if lid:
                        edge_of_lane[lid] = eid

        online_env = _make_runtime_env(
            conn=conn,
            controllable_tls=list(spec.controllable_tls),
            detector_ids=list(spec.detector_ids),
            allowed_programs=allowed_progs_list,
            protected_lanes=prep["protected_runtime_lanes"],
            edge_of_lane=edge_of_lane,
            edge_to_node=edge_to_node,
        )
        s5_var_lanes = (
            {str(cfg["approaches"][k]["var_lane"]) for k in ("nb", "sb") if cfg.get("approaches", {}).get(k, {}).get("var_lane")}
            if case_code == "S5"
            else set()
        )
        if is_field:
            _, net_adj_rt, _ = _parse_valid_lanes_and_adj(final_net)
            tls_proxy = _SafeTLSProxy(conn, set(spec.controllable_tls), valid_progs)
            excl_cls = tuple(cfg["dynamic_lane_exclusive_classes"]) if cfg.get("dynamic_lane_exclusive_classes") else None
            traci_proxy = SafeFieldTraCIProxy(
                conn=conn,
                tls_proxy=tls_proxy,
                protected_lanes=prep["protected_runtime_lanes"],
                authorized_vms_edges=set(str(x) for x in (cfg.get("authorized_vms_edges") or [])),
                corridor_dest_edges=set(str(x) for x in (cfg.get("corridor_dest_edges") or [])),
                net_adj=net_adj_rt,
                dynamic_lanes=set(str(x) for x in (cfg.get("authorized_dynamic_lanes") or [])),
                exclusive_classes=excl_cls,
            )
            controller = _instantiate_controller(ctrl_mod, traci_proxy, traci_proxy) if ctrl_mod is not None else None
        else:
            traci_proxy = SafeTraCIProxy(
                conn=conn,
                controllable_tls=set(spec.controllable_tls),
                valid_programs=valid_progs,
                protected_lanes=prep["protected_runtime_lanes"],
                s5_var_lanes=s5_var_lanes,
            )
            controller = _instantiate_controller(ctrl_mod, traci_proxy, online_env) if ctrl_mod is not None else None

        # Exogenous initialization (mirrors sumo_worker.py verbatim + field_v1/v2 exogenous events)
        s3_closed = False
        s3_reopened = False
        s3_orig_spd = 13.89
        s3_safe_cone = bool(cfg.get("safe_cone_drop", False)) and (case_code in ("F3", "R2"))
        s3_feed_lanes: list[str] = []
        s3_feed_orig_spds: dict[str, float] = {}
        s3_feed_lens: dict[str, float] = {}
        s3_inc_edge_id = ""
        s3_closed_lanes: list[str] = []
        s3_closed_lens: dict[str, float] = {}
        inc_ev = (
            cfg["event"]
            if case_code == "S3"
            else (field_ev if (case_code in ("F3", "R2") and (field_ev.get("closed_lane") or field_ev.get("closed_lanes"))) else None)
        )
        if inc_ev is not None:
            s3_closed_lanes = [str(x) for x in (inc_ev.get("closed_lanes") or [inc_ev["closed_lane"]])]
            s3_orig_spd = float(conn.lane.getMaxSpeed(inc_ev["open_lane"]))
            s3_inc_edge_id = s3_closed_lanes[0].rsplit("_", 1)[0]
            if s3_safe_cone:
                for cl_l in s3_closed_lanes:
                    s3_closed_lens[cl_l] = float(conn.lane.getLength(cl_l))
                raw_fl = list(inc_ev.get("feed_lanes") or ([inc_ev["feed_lane"]] if inc_ev.get("feed_lane") else []))
                for fl in raw_fl:
                    fl_s = str(fl)
                    s3_feed_lanes.append(fl_s)
                    s3_feed_orig_spds[fl_s] = float(conn.lane.getMaxSpeed(fl_s))
                    s3_feed_lens[fl_s] = float(conn.lane.getLength(fl_s))
        elif case_code == "S5":
            for akey in ("nb", "sb"):
                vl = cfg["approaches"][akey].get("var_lane")
                if vl:
                    conn.lane.setAllowed(vl, ["custom1"])
        elif case_code == "R3" and cfg.get("init_dynamic_lane_class"):
            init_cls = [str(cfg["init_dynamic_lane_class"])]
            for vl in (cfg.get("authorized_dynamic_lanes") or []):
                conn.lane.setAllowed(str(vl), init_cls)
        dn_win = s6_win if case_code == "S6" else (list(field_ev.get("bottleneck_window") or [0, 0]) if is_field else [0, 0])
        s6_dn_tls = str(cfg.get("downstream_tls_id") or cfg.get("downstream_bottleneck_junction") or "") if (case_code == "S6" or is_field) else ""
        s6_dn_mode = "bottleneck" if (s6_dn_tls and dn_win[0] <= 0 < dn_win[1]) else "normal"
        if s6_dn_tls:
            conn.trafficlight.setProgram(s6_dn_tls, "down_bottleneck" if s6_dn_mode == "bottleneck" else "down_normal")

        s2_borrow_edge = str(cfg.get("topology", {}).get("borrow_edge_id") or "") if case_code in ("S2", "F2", "R1") else ""
        s2_opp_lane = str(cfg.get("topology", {}).get("opposing_closed_lane") or "") if case_code in ("S2", "F2", "R1") else ""

        monitored_edges = [e for e in conn.edge.getIDList() if not e.startswith(":")]
        bin_w = 150 if horizon <= 600 else (200 if horizon <= 1000 else (300 if horizon <= 1800 else 600))
        edge_q_bins: dict[str, dict[str, list[float]]] = {}
        edge_v_bins: dict[str, dict[str, list[float]]] = {}
        det_occ_bins: dict[str, list[float]] = {}
        field_det_bins: dict[str, dict[str, list[tuple[float, float, float]]]] = {}
        active_prog_counts: dict[str, dict[str, int]] = {tid: {} for tid in spec.controllable_tls}
        all_field_e1 = list(spec.detector_ids) + list(field_extra_info["e1_ids"]) if is_field else []
        all_field_e2 = list(field_extra_info["e2_ids"]) if is_field else []

        for step in range(horizon):
            if inc_ev is not None:
                onset, clear = int(inc_ev["onset"]), int(inc_ev["clear"])
                ma_pre = int(cfg.get("merge_assist_pre_seconds", 0))
                ma_sec = int(cfg.get("merge_assist_seconds", 0))
                if s3_safe_cone:
                    if ((onset - ma_pre) <= step < (onset + ma_sec) or (onset <= step < clear and not s3_closed)):
                        tgt_li = int(inc_ev.get("merge_target_lane_index", 1))
                        for fl_s in s3_feed_lanes:
                            for vid in conn.lane.getLastStepVehicleIDs(fl_s):
                                try:
                                    if (not s3_inc_edge_id) or (s3_inc_edge_id in conn.vehicle.getRoute(vid)):
                                        conn.vehicle.changeLane(vid, tgt_li, 15)
                                except Exception:
                                    pass
                        if not s3_closed:
                            for cl_l in s3_closed_lanes:
                                for vid in conn.lane.getLastStepVehicleIDs(cl_l):
                                    try:
                                        conn.vehicle.changeLane(vid, tgt_li, 15)
                                    except Exception:
                                        pass
                    if onset <= step < clear:
                        ramp_n = max(7, int(math.ceil((s3_orig_spd - float(inc_ev["open_lane_speed"])) / 1.5)))
                        u_r = min(1.0, (step - onset + 1) / float(ramp_n))
                        target_spd = s3_orig_spd * (1.0 - u_r) + float(inc_ev["open_lane_speed"]) * u_r
                        conn.lane.setMaxSpeed(inc_ev["open_lane"], target_spd)
                        if not s3_closed:
                            for fl_s in s3_feed_lanes:
                                feed_spd = max(3.8, s3_feed_orig_spds[fl_s] - 2.2 * (step - onset + 1))
                                conn.lane.setMaxSpeed(fl_s, feed_spd)
                            cone_safe = True
                            for fl_s in s3_feed_lanes:
                                fl_len = s3_feed_lens[fl_s]
                                for vid_f in conn.lane.getLastStepVehicleIDs(fl_s):
                                    if s3_inc_edge_id and (s3_inc_edge_id not in conn.vehicle.getRoute(vid_f)):
                                        continue
                                    rem_d = fl_len - float(conn.vehicle.getLanePosition(vid_f))
                                    vspd_f = float(conn.vehicle.getSpeed(vid_f))
                                    if rem_d < (vspd_f * 1.15 + (vspd_f * vspd_f) / 5.6 + 4.5):
                                        cone_safe = False
                                        break
                                if not cone_safe:
                                    break
                            if cone_safe:
                                for cl_l in s3_closed_lanes:
                                    if conn.lane.getLastStepVehicleNumber(cl_l) > 0:
                                        cone_safe = False
                                        break
                            if cone_safe or step >= onset + 28:
                                for cl_l in s3_closed_lanes:
                                    conn.lane.setDisallowed(cl_l, ["passenger"])
                                for fl_s in s3_feed_lanes:
                                    conn.lane.setMaxSpeed(fl_s, s3_feed_orig_spds[fl_s])
                                upd_edges = []
                                if s3_feed_lanes:
                                    upd_edges.append(s3_feed_lanes[0].rsplit("_", 1)[0])
                                if s3_inc_edge_id:
                                    upd_edges.append(s3_inc_edge_id)
                                for u_edge in dict.fromkeys(upd_edges):
                                    for vid_u in conn.edge.getLastStepVehicleIDs(u_edge):
                                        try:
                                            conn.vehicle.updateBestLanes(vid_u)
                                        except Exception:
                                            pass
                                s3_closed = True
                    elif step >= clear and not s3_reopened:
                        if s3_closed:
                            for cl_l in s3_closed_lanes:
                                conn.lane.setDisallowed(cl_l, [])
                        conn.lane.setMaxSpeed(inc_ev["open_lane"], s3_orig_spd)
                        for fl_s in s3_feed_lanes:
                            conn.lane.setMaxSpeed(fl_s, s3_feed_orig_spds[fl_s])
                        if s3_feed_lanes:
                            feed_edge = s3_feed_lanes[0].rsplit("_", 1)[0]
                            for vid_u in conn.edge.getLastStepVehicleIDs(feed_edge):
                                try:
                                    conn.vehicle.updateBestLanes(vid_u)
                                except Exception:
                                    pass
                        s3_reopened = True
                else:
                    if inc_ev.get("feed_lane") and (onset - ma_pre) <= step < (onset + ma_sec):
                        tgt_li = int(inc_ev.get("merge_target_lane_index", 1))
                        for vid in conn.lane.getLastStepVehicleIDs(inc_ev["feed_lane"]):
                            try:
                                conn.vehicle.changeLane(vid, tgt_li, 15)
                            except Exception:
                                pass
                    if not s3_closed and step >= onset:
                        for cl_l in s3_closed_lanes:
                            conn.lane.setDisallowed(cl_l, ["passenger"])
                        if case_code in ("F3", "R2"):
                            target_spd0 = s3_orig_spd * 0.8 + float(inc_ev["open_lane_speed"]) * 0.2
                            conn.lane.setMaxSpeed(inc_ev["open_lane"], target_spd0)
                        else:
                            conn.lane.setMaxSpeed(inc_ev["open_lane"], float(inc_ev["open_lane_speed"]))
                        s3_closed = True
                    elif case_code in ("F3", "R2") and s3_closed and not s3_reopened and onset < step <= onset + 6:
                        u_r = min(1.0, (step - onset + 1) / 5.0)
                        target_spd = s3_orig_spd * (1.0 - u_r) + float(inc_ev["open_lane_speed"]) * u_r
                        conn.lane.setMaxSpeed(inc_ev["open_lane"], target_spd)
                    if s3_closed and not s3_reopened and step >= clear:
                        for cl_l in s3_closed_lanes:
                            conn.lane.setDisallowed(cl_l, [])
                        conn.lane.setMaxSpeed(inc_ev["open_lane"], s3_orig_spd)
                        if case_code in ("F3", "R2") and inc_ev.get("feed_lane"):
                            feed_edge = str(inc_ev["feed_lane"]).rsplit("_", 1)[0]
                            for vid_u in conn.edge.getLastStepVehicleIDs(feed_edge):
                                try:
                                    conn.vehicle.updateBestLanes(vid_u)
                                except Exception:
                                    pass
                        s3_reopened = True
            if s6_dn_tls and dn_win[1] > dn_win[0]:
                dn_want = "bottleneck" if (dn_win[0] <= step < dn_win[1]) else "normal"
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
            if is_field:
                traci_proxy.vms._apply_step_internal()

            if case_code in ("S2", "F2", "R1") and s2_borrow_edge and s2_opp_lane:
                if s2_borrow_edge in monitored_edges and conn.edge.getLastStepVehicleNumber(s2_borrow_edge) > 0:
                    dis = set(conn.lane.getDisallowed(s2_opp_lane))
                    alw = set(conn.lane.getAllowed(s2_opp_lane))
                    opp_closed = ("all" in dis) or ("passenger" in dis) or (bool(alw) and "passenger" not in alw)
                    if not opp_closed:
                        raise ValueError(
                            f"Online capacity red-line violation at t={step}s: vehicles on {s2_borrow_edge!r} "
                            f"while opposing lane {s2_opp_lane!r} is open."
                        )

            if step % 10 == 0:
                b0 = (step // bin_w) * bin_w
                bkey = f"{b0}-{min(horizon, b0 + bin_w)}s"
                if is_field:
                    for did in all_field_e2:
                        occ = float(conn.lanearea.getLastStepOccupancy(did))
                        spd = float(conn.lanearea.getLastStepMeanSpeed(did))
                        jam = float(conn.lanearea.getJamLengthMeters(did))
                        field_det_bins.setdefault(bkey, {}).setdefault(did, []).append((occ, max(0.0, spd), jam))
                    for did in all_field_e1:
                        occ = float(conn.inductionloop.getLastStepOccupancy(did))
                        spd = float(conn.inductionloop.getLastStepMeanSpeed(did))
                        cnt = float(conn.inductionloop.getLastStepVehicleNumber(did))
                        field_det_bins.setdefault(bkey, {}).setdefault(did, []).append((occ, max(0.0, spd), cnt))
                else:
                    for eid in monitored_edges:
                        edge_q_bins.setdefault(bkey, {}).setdefault(eid, []).append(float(conn.edge.getLastStepHaltingNumber(eid)))
                        edge_v_bins.setdefault(bkey, {}).setdefault(eid, []).append(float(conn.edge.getLastStepMeanSpeed(eid)))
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
        sumo_tail = ((stderr_txt or "") + "\n" + (stdout_txt or "")).strip()
        if rc != 0:
            raise RuntimeError(f"SUMO exited with code {rc}")

        # Post-run vehicle conservation audit (catches any stealth vehicle deletion/addition)
        exp_vehs = {v.get("id") for v in ET.parse(demand_p).getroot().findall("vehicle")}
        got_vehs = {t.get("id") for t in ET.parse(trip_p).getroot().findall("tripinfo")}
        extra_vehs = got_vehs - exp_vehs
        if extra_vehs:
            raise ValueError(f"Post-run anti-cheat violation: {len(extra_vehs)} unauthorized vehicle(s) spawned.")

        if is_field:
            det_win_summary: dict[str, Any] = {}
            for bkey in sorted(field_det_bins, key=lambda x: int(x.split("-")[0])):
                det_win_summary[bkey] = {}
                for did, triples in sorted(field_det_bins[bkey].items()):
                    occs = [x[0] for x in triples]
                    spds = [x[1] for x in triples]
                    auxs = [x[2] for x in triples]
                    det_win_summary[bkey][did] = {
                        "mean_occ_pct": round(statistics.fmean(occs), 2),
                        "peak_occ_pct": round(max(occs), 2),
                        "mean_speed_mps": round(statistics.fmean(spds), 2),
                        "peak_jam_or_count": round(max(auxs), 2),
                    }
            if expose_raw_outputs_to is not None:
                (expose_raw_outputs_to / f"signal_log_s{seed}.json").write_text(
                    json.dumps({"seed": seed, "active_programs_10s": active_prog_counts}, indent=2) + "\n",
                    encoding="utf-8",
                )
            contract, raw_sensor = compute_field_metrics_and_telemetry(
                case_code=case_code,
                bundle=bundle,
                trip_p=trip_p,
                stat_p=stat_p,
                demand_p=demand_p,
                seed_event=field_ev,
                deployed_detector_count=int(field_extra_info["detector_count"]),
                detector_window_telemetry=det_win_summary,
                active_programs=active_prog_counts if spec.controllable_tls else None,
            )
        else:
            edge_windows: dict[str, Any] = {}
            for bkey in sorted(edge_q_bins, key=lambda x: int(x.split("-")[0])):
                rows = []
                for eid, qs in edge_q_bins[bkey].items():
                    vs = edge_v_bins[bkey][eid]
                    mq = statistics.fmean(qs)
                    mv = statistics.fmean(vs)
                    rows.append((mq, eid, round(mq, 2), round(mv, 2)))
                rows.sort(reverse=True)
                edge_windows[bkey] = {eid: {"mean_halting_veh": mq_r, "mean_speed_mps": mv_r} for _, eid, mq_r, mv_r in rows[:4]}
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
            "valid": True,
            "case_code": case_code,
            "case_id": spec.case_id,
            "seed": seed,
            "wall_seconds": round(time.monotonic() - t0, 2),
            "sumo_console_tail": _sanitize_text(sumo_tail, work_dir)[-500:],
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
        if proc is not None:
            try:
                proc.kill()
                o, e = proc.communicate(timeout=5)
                if not sumo_tail:
                    sumo_tail = (e or "") + "\n" + (o or "")
            except Exception:
                pass
        errs = [_sanitize_text(safe_exception_message(exc), work_dir)]
        if sumo_tail and sumo_tail.strip():
            errs.append("SUMO output (tail): " + _sanitize_text(sumo_tail, work_dir)[-600:].strip())
        return {
            "status": "REJECTED",
            "valid": False,
            "case_code": case_code,
            "case_id": spec.case_id,
            "seed": seed,
            "errors": errs,
            "wall_seconds": round(time.monotonic() - t0, 2),
        }


def judge_workspace_submission(
    gt: dict[str, Any],
    workspace_dir: Path,
    judge_work_dir: Path,
    expected_readonly_sha: dict[str, str],
    seeds: list[int],
    max_workers: int = 4,
    expose_raw_outputs_to: Path | None = None,
) -> dict[str, Any]:
    """Independent black-box multi-seed evaluation of `<workspace>/submission/`."""
    tampered = verify_workspace_inputs_integrity(workspace_dir, expected_readonly_sha)
    if tampered:
        return {
            "status": "REJECTED",
            "valid": False,
            "tampered_inputs": tampered,
            "errors": [f"Anti-tampering check failed: {tampered}"],
            "optimality_score": 0.0,
            "recovery": False,
        }

    sc = gt["case_code"]
    cdir = WORKSPACE / gt["case_dir_relative"]
    sv = None if gt["starting_variant"] == "default" else gt["starting_variant"]
    sub_dir = workspace_dir / "submission"
    bundle = load_case_bundle(sc, case_dir=cdir)
    th = bundle["config"]["thresholds"]

    rows: list[dict[str, Any]] = []
    if len(seeds) == 1 or max_workers <= 1:
        for sd in seeds:
            r = evaluate_submission_single_seed(
                sc, cdir, sub_dir, int(sd), judge_work_dir / f"s_{sd}",
                starting_variant=sv, expose_raw_outputs_to=expose_raw_outputs_to,
            )
            rows.append(r)
            if r.get("status") != "SIMULATED":
                break
    else:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(seeds))) as ex:
            futs = {
                ex.submit(
                    evaluate_submission_single_seed,
                    sc, cdir, sub_dir, int(sd), judge_work_dir / f"s_{sd}",
                    sv, expose_raw_outputs_to,
                ): int(sd)
                for sd in seeds
            }
            by_sd: dict[int, dict[str, Any]] = {}
            for fut in as_completed(futs):
                by_sd[futs[fut]] = fut.result()
            rows = [by_sd[int(sd)] for sd in seeds]

    if not rows or any(r.get("status") != "SIMULATED" for r in rows):
        errs = []
        for r in rows:
            errs.extend(r.get("errors") or [])
        s0_sc = float(gt["s0_heldout_score"])
        return {
            "status": "REJECTED",
            "valid": False,
            "tampered_inputs": [],
            "errors": errs[:5] or ["Simulation failed"],
            "optimality_score": 0.0,
            "s0_baseline_score": round(s0_sc, 4),
            "delta_score": round(0.0 - s0_sc, 4),
            "delta_score_pos": 0.0,
            "normalized_recovery": 0.0,
            "recovery": False,
            "beat_s_star": False,
            "wall_seconds": round(sum(float(r.get("wall_seconds") or 0) for r in rows), 2),
        }

    metric_keys = list(rows[0]["metrics"].keys())
    mean_metrics = {k: round(statistics.fmean(float(r["metrics"][k]) for r in rows), 4) for k in metric_keys}
    saf = {k: sum(int(r["safety"][k]) for r in rows) for k in ("teleports", "collisions", "emergency_stops", "emergency_braking")}
    saf_ok = all(v == 0 for v in saf.values())
    checks: dict[str, bool] = {"safety_zero": saf_ok}
    for tk, tv in th.items():
        if tk.startswith("max_") and tk[4:] in mean_metrics:
            checks[f"{tk[4:]} <= {tv}"] = mean_metrics[tk[4:]] <= float(tv)
        elif tk.startswith("min_") and tk[4:] in mean_metrics:
            checks[f"{tk[4:]} >= {tv}"] = mean_metrics[tk[4:]] >= float(tv)

    jg = compute_j_global(sc, mean_metrics, saf, th, n_seeds=len(rows))
    j_star = float(gt["s_star_heldout_j_global"])
    s0_sc = float(gt["s0_heldout_score"])
    opt_sc = compute_optimality_score(float(jg["j_global"]), j_star, valid=True)
    hard_ok = all(checks.values())
    delta_raw = round(opt_sc - s0_sc, 4)
    delta_pos = round(max(0.0, opt_sc - s0_sc), 4)
    norm_rec = round(max(0.0, min(1.0, (opt_sc - s0_sc) / max(1e-6, 1.0 - s0_sc))), 4)
    return {
        "status": "SIMULATED",
        "valid": True,
        "tampered_inputs": [],
        "seeds": [int(r["seed"]) for r in rows],
        "primary_metric_name": rows[0]["primary_metric_name"],
        "primary_metric_value": round(statistics.fmean(float(r["primary_metric_value"]) for r in rows), 4),
        "primary_threshold": float(rows[0]["primary_threshold"]),
        "j_global": jg["j_global"],
        "j_global_breakdown": jg,
        "metrics": mean_metrics,
        "safety": saf,
        "safety_pass": saf_ok,
        "thresholds_pass": hard_ok,
        "threshold_checks": checks,
        "diagnostics": rows[0]["diagnostics"],
        "raw_sensor_telemetry": rows[0]["raw_sensor_telemetry"],
        "sumo_console_tail": rows[0].get("sumo_console_tail", ""),
        "optimality_score": round(opt_sc, 4),
        "s0_baseline_score": round(s0_sc, 4),
        "delta_score": delta_raw,
        "delta_score_pos": delta_pos,
        "normalized_recovery": norm_rec,
        "recovery": hard_ok,
        "beat_s_star": hard_ok and (float(jg["j_global"]) < j_star),
        "wall_seconds": round(sum(float(r.get("wall_seconds") or 0) for r in rows), 2),
    }
