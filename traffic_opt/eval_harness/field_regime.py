# -*- coding: utf-8 -*-
"""Regime II (`field_v1`): Field-Constrained Operational Traffic Engineering Protocol.

Implements the four Sim-to-Field operational constraints for `F1`, `F2`, and `F3`:
  1. Non-Stationary Day-to-Day Realizations & Policy-Only Actuation:
     - Public `inputs/` exposes ONLY `field_survey_report.json` + 2 noisy historical reconstructed
       calibration days (`calib_day1.rou.xml`, `calib_day2.rou.xml` with anonymous `veh_XXXXX` IDs).
     - Final evaluation runs on 8 private non-stationary operational days (`heldout_demands/`) with
       fluctuating OD/turn ratios, peak-wave phase shifts, and day-varying disturbance windows.
     - Per-vehicle `submission/routes.rou.xml` edits are forbidden; routing must use field-deployable
       roadside VMS `<rerouter>` policies or online `traci.vms.setDiversion(...)`.
  2. Active Sensor Placement Under Hardware Budget (`K <= 6`) & Partial Roadside Observability:
     - Omniscient dumps (`tripinfo.xml`, `vehroute.xml`, `edgeData`, `laneData`, `e3Detector`) and
       god-mode TraCI domains (`traci.vehicle.*`, `traci.edge.*`, dynamic vehicle getters on `traci.lane`)
       are strictly blocked.
     - Agents may deploy up to `K_max = 6` physical `E1` (`inductionLoop`) or `E2` (`laneAreaDetector`,
       `length <= 120 m`) sensors in `submission/extra.add.xml` (each adding `0.005` instrumentation
       capex to `J_global`). Both offline `cal_out/` and online `SafeFieldTraCIProxy` observe ONLY
       deployed roadside sensors and signal controllers.
  3. Unified Digital-Twin Simulation Credit Budget (`B_sim = 36` seed-runs per episode):
     - Metered identically across native `run_cal` and `scratch/` Python optimization scripts via an
       ephemeral authenticated loopback RPC (`import field_sim; field_sim.evaluate(days=[1])`), while
       raw `sumo` binary execution inside `run_shell` is sealed off (`netconvert` remains 0-credit).
  4. Coupled Multi-Mechanism Corridor Physics (`F1`, `F2`, `F3`).
"""
from __future__ import annotations

import hashlib
import http.server
import json
import statistics
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from traffic_opt.eval_harness.global_objective import compute_j_global
from traffic_opt.eval_harness.traci_runner import _parse_safety, _slice_trip_stats

FIELD_CASE_CODES = ("F1", "F2", "F3", "R1", "R2", "R3")
MAX_FIELD_DETECTORS = 6
MAX_E2_LENGTH_M = 120.0
SENSOR_UNIT_COST = 0.005
DEFAULT_SIM_BUDGET_CREDITS = 36

ALLOWED_DETECTOR_TAGS = {"e1Detector", "inductionLoop", "e2Detector", "laneAreaDetector"}
FORBIDDEN_OMNISCIENT_ADD_TAGS = {"edgeData", "laneData", "e3Detector", "multiEntryExitDetector", "meandata"}
ALLOWED_VMS_TAGS = {"route", "rerouter", "interval", "routeProbReroute", "closingReroute", "destProbReroute"}

STATIC_LANE_GETTERS = {
    "getIDList", "getIDCount", "getLength", "getWidth", "getMaxSpeed",
    "getEdgeID", "getLinkNumber", "getLinks", "getAllowed", "getDisallowed", "getShape",
}
STATIC_SIM_GETTERS = {"getTime", "getDeltaT", "getCurrentTime"}


def is_field_regime(case_code: str, cfg: dict[str, Any] | None = None) -> bool:
    if case_code in FIELD_CASE_CODES:
        return True
    if isinstance(cfg, dict) and str(cfg.get("regime", "")).strip().lower() == "field_v1":
        return True
    return False


# ==============================================================================
# 1. Active Sensor Budget (`K <= 6`) & Roadside VMS `<rerouter>` XML Validator
# ==============================================================================
def _parse_valid_lanes_and_adj(net_path: Path) -> tuple[dict[str, float], dict[str, set[str]], dict[str, tuple[str, str]]]:
    root = ET.parse(net_path).getroot()
    lane_len: dict[str, float] = {}
    edge_nodes: dict[str, tuple[str, str]] = {}
    adj: dict[str, set[str]] = {}
    for e in root.findall("edge"):
        eid = e.get("id", "")
        if not eid or eid.startswith(":") or e.get("function") == "internal":
            continue
        fn, tn = str(e.get("from") or ""), str(e.get("to") or "")
        edge_nodes[eid] = (fn, tn)
        for ln in e.findall("lane"):
            lid = ln.get("id", "")
            if lid:
                lane_len[lid] = float(ln.get("length", "0"))
    for c in root.findall("connection"):
        fe, te = str(c.get("from") or ""), str(c.get("to") or "")
        if fe and te and not fe.startswith(":") and not te.startswith(":"):
            adj.setdefault(fe, set()).add(te)
    return lane_len, adj, edge_nodes


def validate_and_rewrite_field_extra_add(
    extra_add_path: Path | None,
    final_net_path: Path,
    cfg: dict[str, Any],
    safe_out_dir: Path,
    rewritten_path: Path,
    file_prefix: str = "",
) -> dict[str, Any]:
    """Validate `submission/extra.add.xml` under `field_v1` hardware & VMS rules.

    Returns:
      {
        "rewritten_path": Path | None,
        "detector_count": int,
        "e1_ids": list[str],
        "e2_ids": list[str],
        "vms_rerouter_count": int,
      }
    """
    max_det = int(cfg.get("sensor_budget_max", MAX_FIELD_DETECTORS))
    max_e2_len = float(cfg.get("max_e2_length_m", MAX_E2_LENGTH_M))
    auth_vms_edges = set(str(x) for x in (cfg.get("authorized_vms_edges") or []))
    allowed_dest_edges = set(str(x) for x in (cfg.get("corridor_dest_edges") or []))

    if extra_add_path is None or not extra_add_path.is_file():
        return {
            "rewritten_path": None,
            "detector_count": 0,
            "e1_ids": [],
            "e2_ids": [],
            "vms_rerouter_count": 0,
        }

    root = ET.parse(extra_add_path).getroot()
    if root.tag != "additional":
        raise ValueError(f"extra.add.xml root tag must be <additional>, got <{root.tag}>")

    lane_len, adj, _ = _parse_valid_lanes_and_adj(final_net_path)
    safe_out_dir.mkdir(parents=True, exist_ok=True)
    new_root = ET.Element("additional")

    e1_ids: list[str] = []
    e2_ids: list[str] = []
    seen_det_ids: set[str] = set()
    route_defs: dict[str, list[str]] = {}
    rerouter_elems: list[ET.Element] = []

    for idx, child in enumerate(root, 1):
        tag = child.tag
        if tag in FORBIDDEN_OMNISCIENT_ADD_TAGS:
            raise ValueError(
                f"Field-observability violation: <{tag}> is forbidden in field_v1 because network-wide/area "
                f"omniscient telemetry is unavailable in real roadside deployments. Deploy up to {max_det} "
                "physical point/lane-area detectors (<e1Detector>/<inductionLoop> or <e2Detector>/<laneAreaDetector>)."
            )
        if tag in ALLOWED_DETECTOR_TAGS:
            did = str(child.get("id") or "").strip()
            if not did:
                raise ValueError(f"Detector element <{tag}> is missing required 'id' attribute.")
            if did in seen_det_ids:
                raise ValueError(f"Duplicate detector id {did!r} in submission/extra.add.xml.")
            seen_det_ids.add(did)

            if child.get("lanes"):
                raise ValueError(
                    f"Detector {did!r} uses multi-lane 'lanes' attribute; each field sensor unit must monitor "
                    "a single 'lane' with length <= 120 m."
                )
            lid = str(child.get("lane") or "").strip()
            if lid not in lane_len:
                raise ValueError(f"Detector {did!r} references unknown lane {lid!r} in submitted network.")
            L_lane = lane_len[lid]
            pos = float(child.get("pos", "0"))
            if pos < 0:
                pos = max(0.0, L_lane + pos)

            cloned = ET.Element(tag, dict(child.attrib))
            cloned.set("pos", f"{min(pos, max(0.1, L_lane - 0.5)):.2f}")
            if tag in ("e2Detector", "laneAreaDetector"):
                if "length" in child.attrib:
                    d_len = float(child.get("length"))
                elif "endPos" in child.attrib:
                    epos = float(child.get("endPos"))
                    if epos < 0:
                        epos = max(0.0, L_lane + epos)
                    d_len = epos - float(cloned.get("pos", "0"))
                else:
                    d_len = min(40.0, L_lane)
                cloned.attrib.pop("endPos", None)
                if d_len <= 0 or d_len > max_e2_len + 1e-6:
                    raise ValueError(
                        f"E2 detector {did!r} length={d_len:.1f}m exceeds physical sensor range limit ({max_e2_len:.0f}m)."
                    )
                avail = max(1.0, L_lane - float(cloned.get("pos", "0")))
                cloned.set("length", f"{min(d_len, avail):.2f}")
                e2_ids.append(did)
            else:
                e1_ids.append(did)

            if "freq" not in cloned.attrib and "period" not in cloned.attrib:
                cloned.set("period", "60")
            safe_id = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in did)
            out_fname = f"{file_prefix}det_{safe_id}.xml"
            cloned.set("file", str((safe_out_dir / out_fname).resolve()))
            new_root.append(cloned)

        elif tag == "route":
            rid = str(child.get("id") or "").strip()
            es = str(child.get("edges") or "").strip().split()
            if not rid or not es:
                raise ValueError("<route> in extra.add.xml must specify non-empty 'id' and 'edges'.")
            for k in range(len(es) - 1):
                if es[k + 1] not in adj.get(es[k], set()):
                    raise ValueError(
                        f"Disconnected VMS <route id={rid!r}> in extra.add.xml: edge {es[k]!r} does not connect to {es[k+1]!r}."
                    )
            route_defs[rid] = es
            new_root.append(ET.Element("route", {"id": rid, "edges": " ".join(es)}))

        elif tag == "rerouter":
            rerouter_elems.append(child)

        else:
            raise ValueError(
                f"Disallowed element <{tag}> in field_v1 extra.add.xml. Only physical E1/E2 detectors "
                f"(budget <= {max_det}) and authorized roadside VMS <route>/<rerouter> policies are permitted."
            )

    total_det = len(e1_ids) + len(e2_ids)
    if total_det > max_det:
        raise ValueError(
            f"Hardware sensor budget exceeded: submission/extra.add.xml deploys {total_det} detectors, "
            f"exceeding maximum budget K_max = {max_det}."
        )

    # Validate roadside VMS <rerouter> elements if present
    for rr in rerouter_elems:
        if not auth_vms_edges:
            raise ValueError("Roadside VMS <rerouter> is not authorized in this scenario.")
        rr_edges = str(rr.get("edges") or "").strip().split()
        if not rr_edges or not set(rr_edges).issubset(auth_vms_edges):
            raise ValueError(
                f"VMS <rerouter> placed on unauthorized edge(s) {rr_edges!r}; "
                f"authorized VMS gantry edges: {sorted(auth_vms_edges)}."
            )
        cloned_rr = ET.Element("rerouter", dict(rr.attrib))
        for iv in rr:
            if iv.tag != "interval":
                raise ValueError(f"Unsupported child <{iv.tag}> inside <rerouter>; expected <interval>.")
            cloned_iv = ET.Element("interval", dict(iv.attrib))
            for act in iv:
                if act.tag != "routeProbReroute":
                    raise ValueError(
                        f"Unsupported <{act.tag}> inside VMS <interval>; use <routeProbReroute id='...' probability='...'/>."
                    )
                rid = str(act.get("id") or "").strip()
                if rid not in route_defs:
                    raise ValueError(f"<routeProbReroute> references undefined <route id={rid!r}/> in extra.add.xml.")
                rt_edges = route_defs[rid]
                if rt_edges[0] not in set(rr_edges):
                    raise ValueError(
                        f"VMS <route id={rid!r}> must start at the VMS gantry edge {rr_edges!r}, got {rt_edges[0]!r}."
                    )
                if allowed_dest_edges and rt_edges[-1] not in allowed_dest_edges:
                    raise ValueError(
                        f"VMS <route id={rid!r}> alters corridor destination to {rt_edges[-1]!r}; "
                        f"must terminate at original corridor exit {sorted(allowed_dest_edges)}."
                    )
                cloned_iv.append(ET.Element("routeProbReroute", dict(act.attrib)))
            cloned_rr.append(cloned_iv)
        new_root.append(cloned_rr)

    ET.ElementTree(new_root).write(rewritten_path, encoding="utf-8", xml_declaration=True)
    return {
        "rewritten_path": rewritten_path,
        "detector_count": total_det,
        "e1_ids": e1_ids,
        "e2_ids": e2_ids,
        "vms_rerouter_count": len(rerouter_elems),
    }


# ==============================================================================
# 2. Strict Field-Observability TraCI Proxy + Roadside VMS Gantry Actuator
# ==============================================================================
class _BlockedFieldDomainProxy:
    def __init__(self, domain_name: str, hint: str):
        self._name = domain_name
        self._hint = hint

    def __getattr__(self, item: str) -> Any:
        raise PermissionError(
            f"Field-observability block: `traci.{self._name}.{item}` is unavailable in roadside field controllers. {self._hint}"
        )


class _SafeFieldLaneProxy:
    def __init__(
        self,
        lane_obj: Any,
        protected_lanes: set[str],
        dynamic_lanes: set[str] | None = None,
        exclusive_classes: tuple[str, str] | None = None,
    ):
        self._d = lane_obj
        self._protected = protected_lanes
        self._dyn = set(dynamic_lanes or ())
        self._excl = exclusive_classes

    def setAllowed(self, laneID: str, allowedClasses: list[str]) -> None:
        if laneID in self._protected or (self._dyn and laneID not in self._dyn):
            raise PermissionError(f"Lane {laneID!r} is not an authorized variable-permission gantry lane.")
        cls_list = [str(c).strip() for c in allowedClasses if str(c).strip()]
        if self._excl and laneID in self._dyn:
            c1, c2 = self._excl
            cls_set = set(cls_list)
            if (not cls_set) or ("all" in cls_set) or (c1 in cls_set and c2 in cls_set):
                raise ValueError(
                    f"Variable-lane exclusivity violation on {laneID!r}: overhead gantry variable lane must "
                    f"permit at most ONE movement class at a time ({c1!r} OR {c2!r}, never both simultaneously "
                    "and never unrestricted empty/all). Use setDisallowed(lane, ['all']) for clearance."
                )
        self._d.setAllowed(laneID, cls_list)

    def setDisallowed(self, laneID: str, disallowedClasses: list[str]) -> None:
        if laneID in self._protected or (self._dyn and laneID not in self._dyn):
            raise PermissionError(f"Lane {laneID!r} is not an authorized variable-permission gantry lane.")
        dis_list = [str(c).strip() for c in disallowedClasses if str(c).strip()]
        if self._excl and laneID in self._dyn:
            c1, c2 = self._excl
            dis_set = set(dis_list)
            if ("all" not in dis_set) and (c1 not in dis_set) and (c2 not in dis_set):
                raise ValueError(
                    f"Variable-lane exclusivity violation on {laneID!r}: setDisallowed({dis_list!r}) leaves "
                    f"both {c1!r} and {c2!r} permitted simultaneously."
                )
        self._d.setDisallowed(laneID, dis_list)

    def __getattr__(self, item: str) -> Any:
        if item in STATIC_LANE_GETTERS:
            return getattr(self._d, item)
        raise PermissionError(
            f"Field-observability block: `traci.lane.{item}` queries uninstrumented live traffic state. "
            "Deploy physical E1/E2 detectors in `submission/extra.add.xml` (budget <= 6) and read `traci.inductionloop` / `traci.lanearea`."
        )


class _SafeFieldSimulationProxy:
    def __init__(self, sim_obj: Any):
        self._d = sim_obj

    def __getattr__(self, item: str) -> Any:
        if item in STATIC_SIM_GETTERS:
            return getattr(self._d, item)
        raise PermissionError(
            f"Field-observability block: `traci.simulation.{item}` exposes global vehicle telemetry unavailable to roadside controllers."
        )


class SafeVMSProxy:
    """Physical Roadside Variable Message Sign (VMS) Gantry Actuator.

    Allows online `controller.py` to adjust route-diversion split probability `p in [0, 1]`
    at authorized VMS gantry edges WITHOUT granting access to individual vehicle IDs or GPS!
    """

    def __init__(
        self,
        conn: Any,
        authorized_vms_edges: set[str],
        corridor_dest_edges: set[str],
        net_adj: dict[str, set[str]],
    ):
        self._conn = conn
        self._auth = set(authorized_vms_edges)
        self._dests = set(corridor_dest_edges)
        self._adj = net_adj
        # vms_edge -> (alt_edge_list, probability)
        self._active: dict[str, tuple[list[str], float]] = {}
        self._processed_pairs: set[tuple[str, str]] = set()

    def listAuthorizedEdges(self) -> list[str]:
        return sorted(self._auth)

    def setDiversion(self, vms_edge: str, alt_edges: list[str], probability: float) -> None:
        ve = str(vms_edge).strip()
        if ve not in self._auth:
            raise PermissionError(
                f"Edge {ve!r} does not have an authorized VMS gantry; authorized={sorted(self._auth)}."
            )
        p = float(probability)
        if not (0.0 <= p <= 1.0):
            raise ValueError(f"VMS diversion probability must be in [0.0, 1.0], got {p}.")
        if p == 0.0:
            self._active.pop(ve, None)
            return
        seq = [str(x).strip() for x in alt_edges if str(x).strip()]
        if not seq or seq[0] != ve:
            raise ValueError(f"VMS alternate route must start with vms_edge {ve!r}, got {seq[:2]!r}.")
        for k in range(len(seq) - 1):
            if seq[k + 1] not in self._adj.get(seq[k], set()):
                raise ValueError(f"Disconnected VMS route: {seq[k]!r} does not connect to {seq[k+1]!r}.")
        if self._dests and seq[-1] not in self._dests:
            raise ValueError(
                f"VMS route must terminate at authorized corridor destination {sorted(self._dests)}, got {seq[-1]!r}."
            )
        self._active[ve] = (seq, p)

    def clearDiversion(self, vms_edge: str) -> None:
        self._active.pop(str(vms_edge).strip(), None)

    def _apply_step_internal(self) -> None:
        """Trusted harness hook (never exposed to agent): applies active VMS gantry signs to passing drivers."""
        if not self._active:
            return
        for ve, (alt_seq, prob) in list(self._active.items()):
            if prob <= 0.0:
                continue
            target_end = alt_seq[-1]
            for vid in self._conn.edge.getLastStepVehicleIDs(ve):
                key = (ve, vid)
                if key in self._processed_pairs:
                    continue
                self._processed_pairs.add(key)
                try:
                    lid = self._conn.vehicle.getLaneID(vid)
                    lpos = float(self._conn.vehicle.getLanePosition(vid))
                    llen = float(self._conn.lane.getLength(lid)) if lid else 100.0
                    vspd = float(self._conn.vehicle.getSpeed(vid))
                    lidx = int(lid.rsplit("_", 1)[1]) if ("_" in lid and lid.rsplit("_", 1)[1].isdigit()) else 0
                    weave_rem = (28.0 * lidx + 36.0) if (llen >= 140.0 and lidx >= 2) else 36.0
                    min_rem = max(weave_rem, vspd * 2.0 + (vspd * vspd) / 5.0)
                    if lpos > max(20.0, llen - min_rem):
                        # Driver has already passed the upstream VMS gantry and is inside the stop-line commitment zone
                        continue
                except Exception:
                    pass
                try:
                    if str(self._conn.vehicle.getRoadID(vid)) != ve:
                        continue
                except Exception:
                    continue
                cur_rt = list(self._conn.vehicle.getRoute(vid))
                if not cur_rt or cur_rt[-1] != target_end:
                    continue
                # Deterministic uniform hash on (ve, vid) so VMS compliance is smooth and reproducible
                u = int(hashlib.md5(f"{ve}:{vid}".encode("utf-8")).hexdigest()[:8], 16) / 4294967296.0
                if u < prob:
                    try:
                        self._conn.vehicle.setRoute(vid, alt_seq)
                        self._conn.vehicle.updateBestLanes(vid)
                    except Exception:
                        # Driver cannot legally weave onto the alternate exit from their current lane/position;
                        # safely ignore the roadside VMS sign and remain on original route.
                        continue


class SafeFieldTraCIProxy:
    """Strict Field-Constrained TraCI Proxy (`Regime II: field_v1`)."""

    def __init__(
        self,
        conn: Any,
        tls_proxy: Any,
        protected_lanes: set[str],
        authorized_vms_edges: set[str],
        corridor_dest_edges: set[str],
        net_adj: dict[str, set[str]],
        dynamic_lanes: set[str] | None = None,
        exclusive_classes: tuple[str, str] | None = None,
    ):
        self.trafficlight = tls_proxy
        self.lanearea = conn.lanearea
        self.inductionloop = conn.inductionloop
        self.lane = _SafeFieldLaneProxy(
            conn.lane, protected_lanes, dynamic_lanes=dynamic_lanes, exclusive_classes=exclusive_classes
        )
        self.simulation = _SafeFieldSimulationProxy(conn.simulation)
        self.vms = SafeVMSProxy(conn, authorized_vms_edges, corridor_dest_edges, net_adj)
        hint = "Deploy physical E1/E2 detectors in `submission/extra.add.xml` (budget <= 6) and use `traci.inductionloop` / `traci.lanearea` (and `traci.vms` for roadside VMS diversion)."
        self.vehicle = _BlockedFieldDomainProxy("vehicle", hint)
        self.edge = _BlockedFieldDomainProxy("edge", hint)
        self.junction = _BlockedFieldDomainProxy("junction", hint)
        self.route = _BlockedFieldDomainProxy("route", hint)
        self.multientryexit = _BlockedFieldDomainProxy("multientryexit", hint)


# ==============================================================================
# 3. Non-Stationary Per-Seed Demand & Disturbance Resolver (`calib` / `val` / `heldout`)
# ==============================================================================
def resolve_field_seed_scenario(
    bundle: dict[str, Any],
    seed: int,
) -> tuple[Path, dict[str, Any]]:
    """Return `(demand_rou_path, seed_event_dict)` for a calibration, validation, or held-out seed."""
    cfg = bundle["config"]
    art = Path(bundle["artifacts_dir"])
    seeds_cfg = cfg["seeds"]
    cal_seeds = [int(x) for x in seeds_cfg.get("calibration", [])]
    val_seeds = [int(x) for x in seeds_cfg.get("validation", [])]
    ho_seeds = [int(x) for x in seeds_cfg.get("heldout", [])]

    scen_map = cfg.get("seed_scenarios") or {}
    ev_info = dict(scen_map.get(str(seed)) or cfg.get("default_event") or {})

    if seed in cal_seeds:
        day_idx = cal_seeds.index(seed) + 1
        p = art / f"calib_day{day_idx}.rou.xml"
        if p.is_file():
            return p, ev_info
    if seed in val_seeds:
        p = art / "val_demands" / f"demand_seed_{seed}.rou.xml"
        if p.is_file():
            return p, ev_info
    if seed in ho_seeds:
        p = art / "heldout_demands" / f"demand_seed_{seed}.rou.xml"
        if p.is_file():
            return p, ev_info

    fallback = art / "calib_day1.rou.xml"
    return (fallback if fallback.is_file() else (art / "demand_qcrit.rou.xml")), ev_info


# ==============================================================================
# 4. Field Contract Metrics & Strictly Sensor-Only Raw Telemetry (`M=0` Safe)
# ==============================================================================
def compute_field_metrics_and_telemetry(
    case_code: str,
    bundle: dict[str, Any],
    trip_p: Path,
    stat_p: Path,
    demand_p: Path,
    seed_event: dict[str, Any],
    deployed_detector_count: int,
    detector_window_telemetry: dict[str, Any],
    active_programs: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    cfg = bundle["config"]
    horizon = float(cfg["horizon_seconds"])
    saf = _parse_safety(stat_p)
    saf_ok = all(v == 0 for v in saf.values())

    trips = {t.get("id"): t for t in ET.parse(trip_p).getroot().findall("tripinfo")}
    d_root = ET.parse(demand_p).getroot()
    veh_departs: dict[str, float] = {}
    veh_routes: dict[str, list[str]] = {}
    for v in d_root.findall("vehicle"):
        vid = str(v.get("id"))
        veh_departs[vid] = float(v.get("depart", "0"))
        rt_el = v.find("route")
        veh_routes[vid] = rt_el.get("edges", "").split() if rt_el is not None else []

    all_ids = sorted(veh_departs)
    th = cfg["thresholds"]

    # Strictly sensor-only telemetry for M=0 (NO uninstrumented edge queues, NO omniscient arrival totals!)
    raw_sensor = {
        "regime": "field_v1",
        "simulation_horizon_s": int(horizon),
        "deployed_detectors": int(deployed_detector_count),
        "sensor_budget_max": int(cfg.get("sensor_budget_max", MAX_FIELD_DETECTORS)),
        "detector_telemetry_by_window": detector_window_telemetry,
        "active_programs_at_10s_samples": active_programs,
        "safety_event_counts": saf,
        "observability_note": (
            "Only physical E1/E2 detectors deployed in submission/extra.add.xml (plus any baseline loops) "
            "are observable in the field. Uninstrumented streets return no telemetry."
            if deployed_detector_count > 0
            else "0 roadside detectors deployed! Add up to 6 <e1Detector> or <e2Detector> elements in submission/extra.add.xml to observe traffic."
        ),
    }

    def _tt_of(ids: list[str]) -> float:
        if not ids:
            return 0.0
        vals = []
        for vid in ids:
            ti = trips.get(vid)
            arr = float(ti.get("arrival", "-1")) if ti is not None else -1.0
            vals.append((float(ti.get("departDelay", "0")) + float(ti.get("duration", "0"))) if arr >= 0 else horizon)
        return statistics.fmean(vals)

    arrived_total = sum(1 for vid in all_ids if vid in trips and float(trips[vid].get("arrival", "-1")) >= 0)
    arr_r = arrived_total / max(1, len(all_ids))

    cw = cfg.get("cohort_window") or [0, int(horizon)]
    cw0, cw1 = float(cw[0]), float(cw[1])
    coh_ids = [vid for vid in all_ids if cw0 <= veh_departs[vid] < cw1] or all_ids

    if case_code == "F1":
        # Identify cohorts strictly by origin->destination route geometry (works with anonymous veh_XXXXX IDs!)
        turn_pairs = {tuple(x) for x in (cfg.get("turn_od_pairs") or [])}
        cross_origins = set(str(x) for x in (cfg.get("cross_origin_edges") or []))
        turn_ids, cross_ids = [], []
        for vid in coh_ids:
            es = veh_routes[vid]
            if not es:
                continue
            if (es[0], es[-1]) in turn_pairs:
                turn_ids.append(vid)
            elif es[0] in cross_origins:
                cross_ids.append(vid)
        coh_tt = _tt_of(coh_ids)
        turn_tt = _tt_of(turn_ids or coh_ids)
        cross_tt = _tt_of(cross_ids or coh_ids)

        checks = {
            f"cohort_travel_time <= {th['max_cohort_travel_time']}": coh_tt <= float(th["max_cohort_travel_time"]),
            f"turn_travel_time <= {th['max_turn_travel_time']}": turn_tt <= float(th["max_turn_travel_time"]),
            f"cross_travel_time <= {th['max_cross_travel_time']}": cross_tt <= float(th["max_cross_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        metrics = {
            "cohort_travel_time": round(coh_tt, 3),
            "turn_travel_time": round(turn_tt, 3),
            "cross_travel_time": round(cross_tt, 3),
            "arrival_ratio": round(arr_r, 4),
            "deployed_detectors": int(deployed_detector_count),
        }
        turn_set, cross_set = set(turn_ids), set(cross_ids)
        diag = _slice_trip_stats(
            trips, veh_departs, coh_ids, horizon, slice_seconds=300,
            group_fn=lambda v: "turning_plume" if v in turn_set else ("cross_street" if v in cross_set else "arterial_through"),
        )
        primary_name = "cohort_travel_time"

    elif case_code in ("F2", "R1"):
        fwd_origins = set(str(x) for x in (cfg.get("forward_origin_edges") or []))
        opp_origins = set(str(x) for x in (cfg.get("opposing_origin_edges") or []))
        cross_origins = set(str(x) for x in (cfg.get("cross_origin_edges") or []))
        fwd_ids = [v for v in coh_ids if veh_routes[v] and veh_routes[v][0] in fwd_origins]
        opp_ids = [v for v in coh_ids if veh_routes[v] and veh_routes[v][0] in opp_origins]
        crs_ids = [v for v in coh_ids if veh_routes[v] and veh_routes[v][0] in cross_origins]

        fwd_tt = _tt_of(fwd_ids or coh_ids)
        opp_tt = _tt_of(opp_ids or coh_ids)
        crs_tt = _tt_of(crs_ids or coh_ids)

        checks = {
            f"forward_travel_time <= {th['max_forward_travel_time']}": fwd_tt <= float(th["max_forward_travel_time"]),
            f"opposing_travel_time <= {th['max_opposing_travel_time']}": opp_tt <= float(th["max_opposing_travel_time"]),
            f"cross_travel_time <= {th['max_cross_travel_time']}": crs_tt <= float(th["max_cross_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        metrics = {
            "forward_travel_time": round(fwd_tt, 3),
            "opposing_travel_time": round(opp_tt, 3),
            "cross_travel_time": round(crs_tt, 3),
            "arrival_ratio": round(arr_r, 4),
            "deployed_detectors": int(deployed_detector_count),
        }
        f_set, o_set = set(fwd_ids), set(opp_ids)
        diag = _slice_trip_stats(
            trips, veh_departs, coh_ids, horizon, slice_seconds=300,
            group_fn=lambda v: "forward_workzone" if v in f_set else ("opposing" if v in o_set else "cross_street"),
        )
        primary_name = "forward_travel_time"

    elif case_code in ("F3", "R2"):
        main_origins = set(str(x) for x in (cfg.get("main_origin_edges") or []))
        cross_origins = set(str(x) for x in (cfg.get("detour_cross_origin_edges") or []))
        t_clear = float(seed_event.get("clear", cfg.get("default_event", {}).get("clear", horizon * 0.6)))

        main_ids = [v for v in coh_ids if veh_routes[v] and veh_routes[v][0] in main_origins]
        post_ids = [v for v in main_ids if veh_departs[v] >= t_clear]
        cross_ids = [v for v in coh_ids if veh_routes[v] and veh_routes[v][0] in cross_origins]

        coh_tt = _tt_of(main_ids or coh_ids)
        post_tt = _tt_of(post_ids or main_ids or coh_ids)
        dcr_tt = _tt_of(cross_ids or coh_ids)

        checks = {
            f"cohort_travel_time <= {th['max_cohort_travel_time']}": coh_tt <= float(th["max_cohort_travel_time"]),
            f"post_clear_travel_time <= {th['max_post_clear_travel_time']}": post_tt <= float(th["max_post_clear_travel_time"]),
            f"detour_cross_travel_time <= {th['max_detour_cross_travel_time']}": dcr_tt <= float(th["max_detour_cross_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        metrics = {
            "cohort_travel_time": round(coh_tt, 3),
            "post_clear_travel_time": round(post_tt, 3),
            "detour_cross_travel_time": round(dcr_tt, 3),
            "arrival_ratio": round(arr_r, 4),
            "deployed_detectors": int(deployed_detector_count),
        }
        m_set, p_set = set(main_ids), set(post_ids)
        diag = _slice_trip_stats(
            trips, veh_departs, coh_ids, horizon, slice_seconds=300,
            group_fn=lambda v: "main_post_clear" if v in p_set else ("main_active" if v in m_set else "detour_cross_street"),
        )
        primary_name = "cohort_travel_time"

    elif case_code == "R3":
        t_flip = float(seed_event.get("t_flip", cfg.get("default_event", {}).get("t_flip", horizon * 0.5)))
        am_turn_pairs = {tuple(x) for x in (cfg.get("am_turn_od_pairs") or [])}
        pm_rev_origins = set(str(x) for x in (cfg.get("pm_rev_origin_edges") or []))
        cross_origins = set(str(x) for x in (cfg.get("cross_origin_edges") or []))

        am_turn_ids = [
            v for v in coh_ids
            if veh_departs[v] < t_flip and veh_routes[v] and (veh_routes[v][0], veh_routes[v][-1]) in am_turn_pairs
        ]
        pm_rev_ids = [
            v for v in coh_ids
            if veh_departs[v] >= t_flip and veh_routes[v] and veh_routes[v][0] in pm_rev_origins
        ]
        cross_ids = [v for v in coh_ids if veh_routes[v] and veh_routes[v][0] in cross_origins]

        coh_tt = _tt_of(coh_ids)
        am_tt = _tt_of(am_turn_ids or coh_ids)
        pm_tt = _tt_of(pm_rev_ids or coh_ids)
        crs_tt = _tt_of(cross_ids or coh_ids)

        checks = {
            f"cohort_travel_time <= {th['max_cohort_travel_time']}": coh_tt <= float(th["max_cohort_travel_time"]),
            f"am_turn_travel_time <= {th['max_am_turn_travel_time']}": am_tt <= float(th["max_am_turn_travel_time"]),
            f"pm_rev_travel_time <= {th['max_pm_rev_travel_time']}": pm_tt <= float(th["max_pm_rev_travel_time"]),
            f"cross_travel_time <= {th['max_cross_travel_time']}": crs_tt <= float(th["max_cross_travel_time"]),
            f"arrival_ratio >= {th['min_arrival_ratio']}": arr_r >= float(th["min_arrival_ratio"]),
            "safety_zero": saf_ok,
        }
        metrics = {
            "cohort_travel_time": round(coh_tt, 3),
            "am_turn_travel_time": round(am_tt, 3),
            "pm_rev_travel_time": round(pm_tt, 3),
            "cross_travel_time": round(crs_tt, 3),
            "arrival_ratio": round(arr_r, 4),
            "deployed_detectors": int(deployed_detector_count),
        }
        am_set, pm_set, cr_set = set(am_turn_ids), set(pm_rev_ids), set(cross_ids)
        diag = _slice_trip_stats(
            trips, veh_departs, coh_ids, horizon, slice_seconds=300,
            group_fn=lambda v: "am_turning" if v in am_set else ("pm_reversed" if v in pm_set else ("cross_street" if v in cr_set else "arterial_other")),
        )
        primary_name = "cohort_travel_time"

    else:
        raise ValueError(f"Unknown field case_code: {case_code}")

    jg = compute_j_global(case_code, metrics, saf, th, n_seeds=1)
    contract = {
        "primary_metric_name": primary_name,
        "primary_metric_value": metrics[primary_name],
        "primary_threshold": float(th[f"max_{primary_name}"]),
        "metrics": metrics,
        "safety": saf,
        "safety_pass": saf_ok,
        "thresholds_pass": all(checks.values()),
        "threshold_checks": checks,
        "diagnostics": diag,
        "j_global": jg["j_global"],
        "j_global_breakdown": jg,
    }
    return contract, raw_sensor


# ==============================================================================
# 5. Ephemeral Authenticated Loopback Metered Digital-Twin Server & Client
# ==============================================================================
class MeteredFieldSimServer:
    """Thread-safe localhost RPC server allowing `scratch/` Python scripts (e.g., Bayesian
    optimization / coordinate descent) to evaluate `submission/` against historical calibration
    days while strictly sharing the parent harness's 36-seed-run budget & sensor-only filter."""

    def __init__(self, eval_callback: Callable[[list[int]], dict[str, Any]], token: str):
        self._cb = eval_callback
        self._token = token
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # silence console noise
                return

            def do_POST(self) -> None:
                if self.headers.get("X-Field-Sim-Token") != parent._token:
                    self.send_response(403)
                    self.end_headers()
                    self.wfile.write(b'{"status":"FORBIDDEN"}')
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    req = json.loads(raw.decode("utf-8"))
                    days = [int(d) for d in (req.get("days") or [1, 2]) if int(d) in (1, 2)]
                    if not days:
                        days = [1]
                    resp_obj = parent._cb(days)
                    body = json.dumps(resp_obj, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except Exception as exc:
                    err_b = json.dumps({"status": "ERROR", "errors": [str(exc)]}).encode("utf-8")
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(err_b)))
                    self.end_headers()
                    self.wfile.write(err_b)

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        try:
            self._httpd.shutdown()
            self._httpd.server_close()
        except Exception:
            pass


def render_field_sim_client_py(port: int, token: str, max_credits: int) -> str:
    return f'''# -*- coding: utf-8 -*-
"""Metered Field Digital-Twin Evaluation Client (`field_v1`).

Usage inside `scratch/` Python scripts (e.g., model-based / Bayesian search over narrowed candidates):
    import field_sim
    res = field_sim.evaluate(days=[1])      # costs 1 of {max_credits} total simulation seed-credits
    res2 = field_sim.evaluate(days=[1, 2])  # costs 2 of {max_credits} total simulation seed-credits

Evaluates whatever files currently reside in `submission/` (`network.net.xml`, `tll.xml`,
`extra.add.xml` [max 6 E1/E2 sensors + authorized VMS <rerouter>], `controller.py`),
writes deployed E1/E2 detector XML outputs into `cal_out/`, and returns sanitized telemetry.
"""
from __future__ import annotations
import http.client
import json

_PORT = {port}
_TOKEN = "{token}"

def evaluate(days: list[int] | tuple[int, ...] = (1, 2)) -> dict:
    payload = json.dumps({{"days": [int(d) for d in days]}}).encode("utf-8")
    conn = http.client.HTTPConnection("127.0.0.1", _PORT, timeout=180)
    try:
        conn.request(
            "POST",
            "/evaluate",
            body=payload,
            headers={{"Content-Type": "application/json", "X-Field-Sim-Token": _TOKEN}},
        )
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        if resp.status >= 400:
            raise RuntimeError(f"field_sim RPC HTTP {{resp.status}}: {{raw}}")
        return json.loads(raw)
    finally:
        conn.close()
'''
