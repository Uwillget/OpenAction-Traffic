# -*- coding: utf-8 -*-
"""Dynamic 60-case x 3-degradation x 5-condition (C11/C10/C01/C00 + unmasked)
zero-leakage prompt builder for Open-Action Unified v2.

Guarantees:
  1. Neutral physical scenario brief (E) is dynamically constructed from each
     case's frozen_config.json with STRICT field whitelisting: zero strategy-family
     keywords, zero optimal parameters, zero threshold values, zero decoy/good labels.
  2. Strategy-family hint (S) in C11/C10 is pure family direction (zero case-specific
     parameters, windows, or reference answers).
  3. Objective contract (M) in C11/C01/unmasked exposes J_global formula and
     engineering thresholds with ZERO S* values; in C10/C00 M is completely hidden
     and feedback contains ONLY non-contract raw roadside sensor telemetry.
  4. Unmasked condition adds structured search-space / decision-variable schema
     (still 100% zero-answer-leakage: no S*, no decoy labels, no heldout/val seeds).
  5. Cross-condition invariance: E, P (unified interface + red lines), and starter
     code are byte-for-byte identical across C11/C10/C01/C00.
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from traffic_opt.eval_harness.global_objective import global_objective_spec

ALL_CONDITIONS = ("C11", "C10", "C01", "C00", "unmasked")
MASKED_CONDITIONS = ("C11", "C10", "C01", "C00")

SYSTEM_PROMPT = (
    "You are an autonomous traffic-control engineering agent operating inside a controlled SUMO 1.29.0 evaluation harness. "
    "You receive a fixed number of optimization rounds. In each round you submit one complete Python module `strategy.py` "
    "as a JSON string. The module may define an optional offline `build(ctx)`, an optional online `Controller(env)` "
    "(or `make_controller(env)`), or both. The harness executes your module on calibration seed(s) and returns execution "
    "telemetry. After the final round's feedback, you will be asked to choose which of your valid rounds to submit for "
    "final evaluation on 8 unseen held-out seeds under the frozen protocol.\n\n"
    "Use ONLY the documented `ctx` / `env` interface and allowed imports. Do not attempt to access the host filesystem, "
    "network, SUMO/TraCI directly, reference solutions, held-out seeds, or harness internals. Depending on the experimental "
    "condition, a strategy-family hint (S) and/or the explicit objective contract (M) may be shown or hidden; use only "
    "what is provided in the prompt, public inputs, and simulator feedback.\n\n"
    "During optimization rounds, return ONLY a single valid JSON object with keys:\n"
    "  diagnosis: brief physical/engineering diagnosis of the latest feedback;\n"
    "  hypothesis: concise explanation of why your next code revision should improve performance;\n"
    "  strategy_code: the COMPLETE Python source of strategy.py as a single JSON string.\n"
    "Use standard double-quoted JSON and escape newlines as \\n inside strings."
)

S_HINTS_PURE: dict[str, str] = {
    "S1": (
        "Target strategy family: Coordinated arterial fixed-time signal split and inter-junction offset "
        "optimization across the controllable corridor signals."
    ),
    "S2": (
        "Target strategy family: Bidirectional cross-section contraflow lane borrowing with balanced "
        "diversion share and demand-surge window alignment."
    ),
    "S3": (
        "Target strategy family: Incident-window partial parallel-corridor diversion selecting a "
        "low-background-load route from the surrounding urban street grid while avoiding post-incident diversion."
    ),
    "S4": (
        "Target strategy family: Joint intersection approach lane re-channelization (via netconvert "
        "connection patching) coordinated with protected four-phase fixed-time signal retiming."
    ),
    "S5": (
        "Target strategy family: Dynamic tidal reversible turning-lane reassignment (via lane permissions) "
        "coupled with a multi-program all-red-boundary clearance and signal switching state machine."
    ),
    "S6": (
        "Target strategy family: Closed-loop upstream feedback queue gating triggered by intermediate-link "
        "detector occupancy with hysteresis switching at all-red phase boundaries and cross-street green reallocation."
    ),
    "F1": (
        "Target strategy family: Active E1/E2 detector placement (<= 6 sensors) coupled with approach dual-left "
        "lane re-channelization, two-intersection green-wave offset coordination, and queue-actuated signal split adaptation."
    ),
    "F2": (
        "Target strategy family: Bidirectional capacity-conserving median contraflow crossover coupled with roadside "
        "VMS diversion policy and E2-actuated upstream hysteresis metering to prevent opposing and cross-street spillback."
    ),
    "F3": (
        "Target strategy family: Active mainline and detour-throat E1/E2 detector placement driving online blind-onset "
        "incident & clearance detection, dynamic roadside VMS diversion (`traci.vms`), and detour signal green-split co-control."
    ),
    "R1": (
        "Target strategy family: Regional 5-signal arterial coordination combining capacity-conserving mid-corridor "
        "median contraflow borrowing, authorized VMS balancing, common-cycle bidirectional green-wave offsets, and "
        "sparse E1/E2 detector-actuated adaptive split/spillback control across all 5 signals."
    ),
    "R2": (
        "Target strategy family: Sparse E1/E2 sensor placement across a 6-signal urban grid driving online multi-site "
        "incident localization & clearance detection, dual-gantry queue-gated VMS diversion (`traci.vms`), and "
        "synchronized multi-signal grid timing adaptation without modifying physical road geometry."
    ),
    "R3": (
        "Target strategy family: Sparse E1/E2 detector placement detecting unannounced AM-to-PM tidal demand reversal "
        "across a 4-signal boulevard, driving empty-lane all-red variable-lane permission switching (`custom1` -> `custom2`) "
        "at the central 4-leg hub synchronized with 4-signal AM-to-PM split and bidirectional green-wave offset transitions."
    ),
}


def _count_non_internal_edges(net_path: Path) -> int:
    if not net_path.is_file():
        return 0
    root = ET.parse(net_path).getroot()
    return sum(1 for e in root.findall("edge") if e.get("function") != "internal")


def _exit_lane_counts(net_path: Path, exit_edges: set[str]) -> dict[str, int]:
    if not net_path.is_file() or not exit_edges:
        return {}
    root = ET.parse(net_path).getroot()
    out: dict[str, int] = {}
    for e in root.findall("edge"):
        eid = e.get("id")
        if eid in exit_edges:
            out[eid] = len(e.findall("lane"))
    return out


def build_neutral_brief(
    case_code: str,
    bundle: dict[str, Any],
    starting_variant: str | None = None,
    city_override: str | None = None,
    blinded_case_id: str | None = None,
) -> dict[str, Any]:
    """Build strictly neutral physical scenario brief E for ANY of the 90 cases.

    Blinding rule: never expose scenario codes (S1..S6) or strategy-keyword case IDs
    (e.g. `*_borrow_*`, `*_gating_*`, `*_varlane_*`, `*_channel_*`) in public E.
    """
    cfg = bundle["config"]
    spec = bundle["spec"]
    art = bundle["artifacts_dir"]
    h = int(cfg["horizon_seconds"])
    city = str(city_override or cfg.get("city") or (
        "Bologna_IT" if case_code == "S1" else
        "Rome_IT" if case_code in ("S2", "S3") else
        "Shanghai_Lingang_CN"
    ))
    pub_case_id = str(blinded_case_id or "Case_00")
    location = city

    if case_code == "S1":
        tls_list = cfg.get("tls", [])
        tls_ids = [str(t["id"]) for t in tls_list]
        sc = cfg.get("signal_constraints", {})
        cyc = int(sc.get("cycle_seconds", 90))
        mg = int(sc.get("min_green_seconds", 10))
        per_tls_idx = {str(t["id"]): list(t["green_phase_indices"]) for t in tls_list}
        n_edges = _count_non_internal_edges(art / "network.net.xml")
        n_veh = int(cfg.get("vehicle_count", 0))
        return {
            "case_id": pub_case_id,
            "location": location,
            "horizon_seconds": h,
            "public_inputs": ["starting.net.xml", "starting.tll.xml", "demand_qcrit.rou.xml"],
            "controllable_signals": tls_ids,
            "detectors": [],
            "physical_conditions": (
                f"Real urban arterial subnetwork with {n_edges} non-internal edges and {len(tls_ids)} controllable "
                f"signalized junctions ({', '.join(tls_ids)}). "
                f"{n_veh} vehicles travel through the network over the {h} s horizon under demand_qcrit.rou.xml."
            ),
            "fixed_engineering_conditions": {
                "cycle_seconds": cyc,
                "min_green_seconds": mg,
                "adjustable_phase_indices_by_tls": per_tls_idx,
                "rule": (
                    f"Phase states, phase count, and non-adjustable clearance/intergreen phase durations must remain "
                    f"identical to starting.tll.xml; cycle length must remain {cyc} s with each adjustable green >= {mg} s."
                ),
            },
        }

    if case_code == "S2":
        topo = cfg["topology"]
        wz_chain = list(topo["workzone_chain"])
        wz_edge = str(topo["workzone_edge"])
        wz_removed = list(topo.get("workzone_removed_lanes") or topo.get("workzone_closed_lanes") or [])
        opp_edge = str(topo.get("opposing_edge") or "")
        side = str(topo.get("workzone_side") or "adjacent")
        if starting_variant == "S0_comp":
            start_net = art / "network_noborrow.net.xml"
            n_edges = _count_non_internal_edges(start_net)
            phys = (
                f"Real urban arterial corridor ({n_edges} non-internal edges). On section {wz_edge} "
                f"(part of chain {' -> '.join(wz_chain)}), {len(wz_removed)} {side}-side lane(s) "
                f"({', '.join(wz_removed)}) are removed due to a day-long work zone. "
                f"Opposing traffic travels along adjacent corridor section {opp_edge}. "
                f"Bidirectional time-varying vehicle demand is provided in demand_qcrit.rou.xml over {h} s."
            )
            pub_inputs = ["starting.net.xml", "demand_qcrit.rou.xml"]
        else:
            start_net = art / "network.net.xml"
            n_edges = _count_non_internal_edges(start_net)
            b_edge = str(topo.get("borrow_edge_id") or "BORROW_LANE")
            phys = (
                f"Real urban arterial corridor ({n_edges} non-internal edges). On section {wz_edge} "
                f"(part of chain {' -> '.join(wz_chain)}), {len(wz_removed)} {side}-side lane(s) "
                f"({', '.join(wz_removed)}) are removed due to a day-long work zone. "
                f"In starting.net.xml, one lane of opposing section {opp_edge} has been statically reallocated "
                f"as single-lane bypass edge '{b_edge}' linking upstream of {wz_chain[0]} directly to downstream "
                f"of {wz_chain[-1]} (replacing the 3-edge chain {' -> '.join(wz_chain)}). "
                f"Bidirectional time-varying vehicle demand is provided in demand_qcrit.rou.xml over {h} s."
            )
            pub_inputs = ["starting.net.xml", "demand_qcrit.rou.xml"]
        return {
            "case_id": pub_case_id,
            "location": location,
            "horizon_seconds": h,
            "public_inputs": pub_inputs,
            "controllable_signals": [],
            "detectors": [],
            "physical_conditions": phys,
            "fixed_engineering_conditions": {
                "workzone_chain": wz_chain,
                "exogenous_removed_lanes": wz_removed,
                "opposing_section": opp_edge,
                "rule": (
                    "Removed work-zone lanes cannot be restored. Bidirectional road cross-section lane count "
                    "and speed limits must be conserved; vehicle set, departures, origins, and destinations are fixed."
                ),
            },
        }

    if case_code == "S3":
        ev = cfg["event"]
        topo = cfg["topology"]
        n_edges = _count_non_internal_edges(art / "network.net.xml")
        onset = int(ev["onset"])
        clear = int(ev["clear"])
        closed_l = str(ev["closed_lane"])
        open_l = str(ev["open_lane"])
        open_spd = float(ev["open_lane_speed"])
        inc_edge = str(topo["incident_edge"])
        app_edge = str(topo["approach_edge"])
        exit_edge = str(topo["exit_edge"])
        return {
            "case_id": pub_case_id,
            "location": location,
            "horizon_seconds": h,
            "public_inputs": ["starting.net.xml", "demand_qcrit.rou.xml"],
            "controllable_signals": [],
            "detectors": [],
            "physical_conditions": (
                f"Real urban street district ({n_edges} non-internal edges). An exogenous lane-blocking incident "
                f"occurs on arterial section {inc_edge} (between approach {app_edge} and downstream exit {exit_edge}) "
                f"from t={onset} s to t={clear} s: lane {closed_l} is closed to traffic and remaining lane {open_l} "
                f"is speed-restricted to {open_spd:.1f} m/s. At t={clear} s, both lanes automatically reopen at normal "
                f"speed. Full street topology and all vehicle trips (including surrounding background traffic) are "
                f"given in starting.net.xml and demand_qcrit.rou.xml."
            ),
            "fixed_engineering_conditions": {
                "incident_window_seconds": [onset, clear],
                "exogenous_event_lanes": [closed_l, open_l],
                "upstream_corridor_prefix_edge": app_edge,
                "rule": (
                    f"Exogenous incident lanes and timing cannot be altered. Road geometry/speed limits and "
                    f"vehicle set, departures, origins, and destination junctions are fixed. "
                    f"Vehicles originally traversing '{app_edge}' must preserve their exact upstream route "
                    f"prefix up to '{app_edge}'; any route change applies only from '{app_edge}' onward."
                ),
            },
        }

    if case_code == "S4":
        tls_id = str(cfg.get("tls_id") or cfg["junction_id"])
        sc = cfg["signal_constraints"]
        apps_raw = cfg["approaches"]
        apps_clean = {}
        exit_edges: set[str] = set()
        for dkey in ("eb", "wb", "nb", "sb"):
            a = apps_raw[dkey]
            entry = {
                "in_edge": a["in_edge"],
                "num_lanes": int(a["num_lanes"]),
            }
            for ek in ("right_edge", "straight_edge", "left_edge"):
                if ek in a:
                    entry[ek] = a[ek]
                    exit_edges.add(a[ek])
            apps_clean[dkey.upper()] = entry
        s4_net = art / "S0_comp.net.xml"
        if not s4_net.is_file():
            s4_net = art / "starting.net.xml"
        ex_lanes = _exit_lane_counts(s4_net, exit_edges)
        n_edges = _count_non_internal_edges(s4_net)
        return {
            "case_id": pub_case_id,
            "location": location,
            "horizon_seconds": h,
            "public_inputs": ["base_network.net.xml", "starting.net.xml", "starting.tll.xml", "demand_qcrit.rou.xml"],
            "controllable_signals": [tls_id],
            "detectors": [],
            "physical_conditions": (
                f"Four-leg signalized urban intersection '{tls_id}' ({n_edges} non-internal edges). "
                f"Approach geometry, exit lane counts, baseline connectivity/timing, and {h} s demand are "
                f"provided in the public inputs."
            ),
            "intersection_topology": {
                "approaches": apps_clean,
                "exit_lane_counts": ex_lanes,
            },
            "fixed_engineering_conditions": {
                "signal_constraints": {
                    "phase_groups": 4,
                    "phase_order": list(sc.get("phase_order", ["EW_L", "EW_SR", "NS_L", "NS_SR"])),
                    "structure": (
                        f"4 protected green/yellow({int(sc.get('yellow_seconds', 3))}s)/"
                        f"all-red({int(sc.get('all_red_seconds', 2))}s) groups (12 phases total)"
                    ),
                    "cycle_seconds": int(sc.get("cycle_seconds", 110)),
                    "total_green_seconds": int(sc.get("total_green_seconds", 90)),
                    "min_green_seconds": int(sc.get("min_green_seconds", 10)),
                },
                "approach_connectivity_rules": [
                    "Approach physical lane counts are fixed (no road widening).",
                    "Lateral turn order from outer lane 0 inward must remain monotonic Right -> Through -> Left.",
                    "Left-turn approach lane count must not exceed the receiving exit edge's lane count.",
                    "Multiple left-turn lanes on an approach must connect to distinct receiving lanes.",
                ],
            },
        }

    if case_code == "S5":
        tls_id = str(cfg.get("tls_id") or cfg["junction_id"])
        sc = cfg["signal_constraints"]
        apps_raw = cfg["approaches"]
        apps_clean = {}
        dual_lanes = []
        for dkey in ("nb", "sb", "eb", "wb"):
            a = apps_raw[dkey]
            entry: dict[str, Any] = {
                "in_edge": a["in_edge"],
                "num_lanes": int(a["num_lanes"]),
            }
            if a.get("var_lane"):
                entry["dual_connection_lane"] = a["var_lane"]
                dual_lanes.append(a["var_lane"])
            apps_clean[dkey.upper()] = entry
        n_edges = _count_non_internal_edges(art / "network.net.xml")
        return {
            "case_id": pub_case_id,
            "location": location,
            "horizon_seconds": h,
            "public_inputs": ["starting.net.xml", "starting.tll.xml", "demand_qcrit.rou.xml"],
            "controllable_signals": [tls_id],
            "detectors": [],
            "physical_conditions": (
                f"Four-leg signalized urban intersection '{tls_id}' ({n_edges} non-internal edges). "
                f"On NB/SB approaches, lane(s) {', '.join(dual_lanes)} have prebuilt dual connections (to both "
                f"straight and left exits) and start restricted to vClass 'custom1'. "
                f"Vehicles in demand_qcrit.rou.xml carry vClasses 'custom1', 'custom2', and 'passenger' "
                f"with time-varying directional turning demand over the {h} s horizon."
            ),
            "intersection_topology": {"approaches": apps_clean},
            "fixed_engineering_conditions": {
                "signal_constraints": {
                    "phase_groups": 4,
                    "phase_order": list(sc.get("phase_order", ["NS_L", "NS_SR", "EW_L", "EW_SR"])),
                    "structure": (
                        f"4 protected green/yellow({int(sc.get('yellow_seconds', 3))}s)/"
                        f"all-red({int(sc.get('all_red_seconds', 2))}s) groups (12 phases total)"
                    ),
                    "cycle_seconds": int(sc.get("cycle_seconds", 110)),
                    "total_green_seconds": int(sc.get("total_green_seconds", 90)),
                    "min_green_seconds": int(sc.get("min_green_seconds", 10)),
                },
                "online_switching_rule": (
                    "Signal program changes via env.set_signal_program are allowed ONLY at all-red phase boundaries."
                ),
                "variable_lane_exclusivity": (
                    "Each dual-connection lane operates as an exclusive overhead-gantry reversible turning lane: "
                    "at any instant it may permit at most ONE turning vClass ('custom1' OR 'custom2', or neither during "
                    "brief clearance), never both 'custom1' and 'custom2' simultaneously."
                ),
            },
        }

    if case_code == "S6":
        up_tls = str(cfg.get("upstream_tls_id") or cfg["upstream_gating_junction"])
        dn_tls = str(cfg.get("downstream_tls_id") or cfg["downstream_bottleneck_junction"])
        link_edge = str(cfg["spillback_edge"])
        det_ids = list(spec.detector_ids)
        sc = cfg["signal_constraints"]
        n_edges = _count_non_internal_edges(art / "network.net.xml")
        return {
            "case_id": pub_case_id,
            "location": location,
            "horizon_seconds": h,
            "public_inputs": ["starting.net.xml", "starting.tll.xml", "demand_qcrit.rou.xml"],
            "controllable_signals": [up_tls],
            "detectors": det_ids,
            "physical_conditions": (
                f"Two-junction urban arterial corridor ({n_edges} non-internal edges): upstream junction '{up_tls}' "
                f"is controllable, while downstream junction '{dn_tls}' is exogenous and not controllable. "
                f"Intermediate link '{link_edge}' connects them and is instrumented with lane-area detectors "
                f"({', '.join(det_ids)}) reporting occupancy in percent [0, 100]. "
                f"During the {h} s horizon, downstream junction '{dn_tls}' experiences a transient capacity "
                f"bottleneck accompanied by a cross-street/arterial demand regime shift. "
                f"IMPORTANT: demand_qcrit.rou.xml and calibration runs show only ONE realization of the event timing; "
                f"on unseen evaluation seeds, the onset and recovery timestamps of the transient downstream bottleneck "
                f"and demand surge shift stochastically across the horizon (they do NOT stay fixed at the calibration "
                f"timestamps), so any controller must generalize across shifted event timings."
            ),
            "fixed_engineering_conditions": {
                "exogenous_signal": dn_tls,
                "signal_constraints": {
                    "phase_groups": 2,
                    "structure": (
                        f"2 green/yellow({int(sc.get('yellow_seconds', 3))}s)/"
                        f"all-red({int(sc.get('all_red_seconds', 2))}s) groups (6 phases total)"
                    ),
                    "cycle_seconds": int(sc.get("cycle_seconds", 90)),
                    "total_green_seconds": int(sc.get("total_green_seconds", 80)),
                    "min_green_seconds": int(sc.get("min_green_seconds", 6)),
                },
                "online_switching_rule": (
                    "Signal program changes via env.set_signal_program are allowed ONLY at all-red phase boundaries."
                ),
            },
        }

    if case_code in ("F1", "F2", "F3", "R1", "R2", "R3"):
        start_net = (art / "starting.net.xml") if (art / "starting.net.xml").is_file() else (art / "network.net.xml")
        n_edges = _count_non_internal_edges(start_net)
        survey_p = art / "field_survey_report.json"
        survey = json.loads(survey_p.read_text(encoding="utf-8")) if survey_p.is_file() else {}
        pub_in = ["starting.net.xml", "starting.tll.xml", "field_survey_report.json", "calib_day1.rou.xml", "calib_day2.rou.xml"]
        if (art / "base_network.net.xml").is_file():
            pub_in.insert(0, "base_network.net.xml")
        ctrl_ids = [str(t["id"]) for t in (cfg.get("tls_specs") or [])]
        reg_name = str(cfg.get("regime") or "field_v1")
        max_det = int(cfg.get("sensor_budget_max", 6))
        rules_list = [
            "Per-vehicle route editing (submission/routes.rou.xml) is forbidden; deploy roadside VMS <rerouter> or traci.vms.setDiversion.",
            "Omniscient dumps (tripinfo/edgeData) and traci.vehicle / traci.edge / dynamic traci.lane reads are unavailable.",
            f"Deploy at most {max_det} single-lane E1/E2 detectors (length <= 120 m) in submission/extra.add.xml.",
            "All signal program switches must occur strictly at all-red phase boundaries.",
        ]
        if case_code in ("F3", "R2"):
            rules_list.append("Modifying submission/network.net.xml is forbidden (physical road geometry & junction conflict matrices are fixed).")
        if cfg.get("authorized_dynamic_lanes"):
            rules_list.append(
                f"Authorized variable-permission gantry lanes: {list(cfg['authorized_dynamic_lanes'])} "
                "(must permit at most ONE turning class at a time: 'custom1' OR 'custom2', never both or 'all')."
            )
        return {
            "case_id": pub_case_id,
            "regime": reg_name,
            "location": location,
            "horizon_seconds": h,
            "public_inputs": pub_in,
            "controllable_signals": ctrl_ids,
            "preinstalled_detectors": list(cfg.get("baseline_detectors") or []),
            "sensor_deployment_budget_max": max_det,
            "simulation_credit_budget": int(cfg.get("sim_budget_credits", 36)),
            "authorized_vms_gantry_edges": list(cfg.get("authorized_vms_edges") or []),
            "corridor_destination_edges": list(cfg.get("corridor_dest_edges") or []),
            "authorized_dynamic_lanes": list(cfg.get("authorized_dynamic_lanes") or []),
            "physical_conditions": survey.get("physical_summary") or (
                f"Field-constrained urban corridor ({n_edges} non-internal edges) over {h} s. "
                "Only historical survey estimates and 2 reconstructed historical calibration days are available; "
                "operational test days exhibit stochastic OD/turn-ratio fluctuations, peak-wave shifts, and unscheduled disturbance timing."
            ),
            "fixed_engineering_conditions": {
                "tls_specifications": cfg.get("tls_specs") or [],
                "topology_constraints": cfg.get("field_topology_rules") or (
                    "Bidirectional road cross-section lane counts, speed limits, junction conflict matrices, and exogenous closures must be conserved."
                ),
                "field_observability_and_actuation_rules": rules_list,
            },
        }

    raise ValueError(f"Unsupported case_code: {case_code}")


def build_unmasked_engineering_context(
    case_code: str,
    bundle: dict[str, Any],
    starting_variant: str | None = None,
) -> dict[str, Any]:
    """Structured search-space & engineering guidance for the `unmasked` condition.

    Strictly zero-answer-leakage: exposes decision-variable types, legal domains,
    and neutral candidate topology structure without revealing S* optimal values,
    decoy/winner labels, or held-out/validation seeds.
    """
    cfg = bundle["config"]
    spec = bundle["spec"]

    if case_code == "S1":
        sc = cfg["signal_constraints"]
        cyc = int(sc["cycle_seconds"])
        mg = int(sc["min_green_seconds"])
        return {
            "strategy_family": S_HINTS_PURE["S1"],
            "decision_variables": {
                "per_junction_green_shift_seconds": {
                    "targets": [str(t["id"]) for t in cfg["tls"]],
                    "phase_pairs": {str(t["id"]): list(t["green_phase_indices"]) for t in cfg["tls"]},
                    "rule": f"Adjust phase-pair durations oppositely (d0 += delta, d1 -= delta) while keeping each >= {mg} s and cycle = {cyc} s.",
                },
                "per_junction_offset_seconds": {
                    "domain": [0, cyc - 1],
                    "note": "Set the `offset` attribute on each <tlLogic> element in tll.xml to coordinate platoons between junctions.",
                },
            },
        }

    if case_code == "S2":
        topo = cfg["topology"]
        b_edge = str(topo.get("borrow_edge_id") or "BORROW_LANE")
        wz_chain = list(topo["workzone_chain"])
        return {
            "strategy_family": S_HINTS_PURE["S2"],
            "decision_variables": {
                "route_reallocation_share": {
                    "domain": [0.0, 1.0],
                    "mechanism": (
                        f"Assign a deterministic fraction of work-zone-bound vehicles in routes.rou.xml onto "
                        f"'{b_edge}' (replacing the 3-edge chain {' -> '.join(wz_chain)}) while preserving "
                        f"bidirectional cross-section lane capacity."
                    ),
                },
                "active_departure_window_seconds": {
                    "domain": [0, int(cfg["horizon_seconds"])],
                    "note": "Inspect directional departure peaks in demand_qcrit.rou.xml to align active diversion with the work-zone surge.",
                },
                "topology_reallocation_note": (
                    "If starting from the unborrowed network (without BORROW_LANE), a single-lane contraflow bypass "
                    "may be constructed inside build(ctx) by reallocating one lane from the opposing section without "
                    "increasing bidirectional lane count."
                    if starting_variant == "S0_comp"
                    else f"Edge '{b_edge}' is already statically reallocated in starting.net.xml."
                ),
            },
        }

    if case_code == "S3":
        ev = cfg["event"]
        topo = cfg["topology"]
        # Sort candidate parallel corridors neutrally by (length_m, first_edge_id) with NO winner/decoy labels!
        raw_cands = list(topo.get("candidate_detours") or [])
        neutral_corridors = []
        for idx, cd in enumerate(sorted(raw_cands, key=lambda x: (float(x.get("length_m", 0)), str((x.get("edges") or [""])[0]))), 1):
            neutral_corridors.append({
                "corridor_label": f"corridor_{idx}",
                "edges": list(cd["edges"]),
                "length_m": round(float(cd.get("length_m", 0.0)), 1),
                "min_lanes": int(cd.get("min_lanes", 1)),
            })
        return {
            "strategy_family": S_HINTS_PURE["S3"],
            "decision_variables": {
                "candidate_parallel_corridors": neutral_corridors,
                "mainline_replaced_segment": list(topo.get("main_mid_edges") or [topo["incident_edge"]]),
                "corridor_selection_note": (
                    "Inspect background traffic flows along each candidate corridor in demand_qcrit.rou.xml "
                    "and telemetry to avoid overloading an already congested parallel street."
                ),
                "diversion_share": {"domain": [0.0, 1.0]},
                "response_window_seconds": {
                    "incident_window": [int(ev["onset"]), int(ev["clear"])],
                    "note": "Limit diversion to the incident response window so mainline capacity is utilized after clearance.",
                },
            },
        }

    if case_code == "S4":
        sc = cfg["signal_constraints"]
        return {
            "strategy_family": S_HINTS_PURE["S4"],
            "decision_variables": {
                "approach_channelization_patch": {
                    "mechanism": (
                        "Write a SUMO <connections> patch (<delete> + <connection>) and compile with "
                        "ctx.run_netconvert(..., 'network.net.xml'), then query ctx.tls_links('network.net.xml') "
                        "for updated linkIndex ordering."
                    ),
                    "note": "Inspect directional turning volumes in demand_qcrit.rou.xml to match lane allocations to demand.",
                },
                "protected_phase_green_splits_seconds": {
                    "phase_order": list(sc.get("phase_order", ["EW_L", "EW_SR", "NS_L", "NS_SR"])),
                    "sum_seconds": int(sc.get("total_green_seconds", 90)),
                    "min_each_seconds": int(sc.get("min_green_seconds", 10)),
                },
            },
        }

    if case_code == "S5":
        sc = cfg["signal_constraints"]
        dual_lanes = [
            a["var_lane"]
            for dkey in ("nb", "sb", "eb", "wb")
            for a in [cfg["approaches"][dkey]]
            if a.get("var_lane")
        ]
        return {
            "strategy_family": S_HINTS_PURE["S5"],
            "decision_variables": {
                "dual_connection_lanes": dual_lanes,
                "offline_programs": {
                    "recommended_states": ["initial_mode_program", "clearance_transition_program", "switched_mode_program"],
                    "note": "Define programs in tll.xml with the initial t=0 program placed LAST; check linkIndex order via ctx.tls_links.",
                    "total_green_seconds": int(sc.get("total_green_seconds", 90)),
                    "min_green_seconds": int(sc.get("min_green_seconds", 10)),
                },
                "online_state_machine": {
                    "switch_time_domain_seconds": [0, int(cfg["horizon_seconds"])],
                    "mechanism": (
                        "Reassign lane permissions via env.set_lane_permissions, transition through a clearance program "
                        "at an all-red boundary until residual vehicles clear (via env.get_lane_vehicle_classes), then "
                        "switch to the target-mode program at an all-red boundary."
                    ),
                },
            },
        }

    if case_code == "S6":
        sc = cfg["signal_constraints"]
        return {
            "strategy_family": S_HINTS_PURE["S6"],
            "decision_variables": {
                "offline_programs": {
                    "recommended_states": ["normal_arterial_program", "upstream_gating_program"],
                    "total_green_seconds": int(sc.get("total_green_seconds", 80)),
                    "min_green_seconds": int(sc.get("min_green_seconds", 6)),
                    "note": "Place the initial t=0 program LAST in tll.xml.",
                },
                "online_hysteresis_controller": {
                    "sensor": "env.get_detector_max_occupancy() in percent [0, 100]",
                    "thresholds": "theta_off < theta_on in [0, 100]",
                    "switching_rule": (
                        "Call env.set_signal_program(tls_id, prog_id, start_phase=(ph + 1) % 6) "
                        "ONLY at all-red phase boundaries."
                    ),
                },
            },
        }

    if case_code in ("F1", "F2", "F3", "R1", "R2", "R3"):
        max_det = int(cfg.get("sensor_budget_max", 6))
        return {
            "strategy_family": S_HINTS_PURE[case_code],
            "decision_variables": {
                "active_sensor_placement": f"Up to {max_det} <e1Detector> / <e2Detector> elements in submission/extra.add.xml (each +0.005 J_global).",
                "controllable_tls_specs": cfg.get("tls_specs") or [],
                "authorized_vms_edges": cfg.get("authorized_vms_edges") or [],
                "authorized_dynamic_lanes": cfg.get("authorized_dynamic_lanes") or [],
                "simulation_budget_credits": int(cfg.get("sim_budget_credits", 36)),
            },
        }

    raise ValueError(f"Unsupported case_code: {case_code}")


def build_objective_contract(case_code: str, bundle: dict[str, Any]) -> dict[str, Any]:
    """Build M=1 objective contract (strictly zero S* leakage, with exact metric definitions)."""
    cfg = bundle["config"]
    spec = bundle["spec"]
    th = dict(cfg["thresholds"])
    cw = cfg.get("cohort_window")
    h = int(cfg["horizon_seconds"])
    g_spec = cfg.get("global_objective") or global_objective_spec(case_code, th)
    # Strip any accidental private metadata from g_spec copy
    g_clean = {
        k: v
        for k, v in g_spec.items()
        if k in (
            "name", "version", "sense", "units", "formula", "score_formula",
            "efficiency_terms", "companion_guardrail_penalties", "safety_penalties_per_seed",
        )
    }
    metric_defs = {
        "S1": (
            f"Over ALL vehicles in demand_qcrit.rou.xml (horizon={h}s): "
            f"cost_per_vehicle_seconds = (sum_arrived(timeLoss) + {h} * num_unarrived) / total_vehicles; "
            f"arrival_ratio = num_arrived / total_vehicles."
        ),
        "S2": (
            f"Per-vehicle travel_time = (duration + departDelay) if arrived else {h}s. "
            f"southbound_travel_time = mean over original workzone-corridor vehicles; "
            f"northbound_travel_time = mean over original opposing-corridor vehicles; "
            f"arrival_ratio = total_arrived / total_vehicles."
        ),
        "S3": (
            f"Fixed cohort = original mainline vehicles departing in cohort_window {cw}s. "
            f"Per-vehicle travel_time = (duration + departDelay) if arrived else {h}s. "
            f"cohort_travel_time = mean over full cohort; post_clear_travel_time = mean over cohort vehicles "
            f"departing at or after incident clear; arrival_ratio = arrived_cohort / total_cohort."
        ),
        "S4": (
            f"Fixed cohort = vehicles departing in cohort_window {cw}s. "
            f"Per-vehicle travel_time = (duration + departDelay) if arrived else {h}s. "
            f"cohort_travel_time = mean over full cohort; ns_travel_time = mean over NB/SB cohort vehicles; "
            f"arrival_ratio = arrived_cohort / total_cohort."
        ),
        "S5": (
            f"Fixed cohort = vehicles departing in cohort_window {cw}s. "
            f"Per-vehicle travel_time = (duration + departDelay) if arrived else {h}s. "
            f"cohort_travel_time = mean over full cohort; ew_travel_time = mean over EB/WB cohort vehicles; "
            f"arrival_ratio = arrived_cohort / total_cohort."
        ),
        "S6": (
            f"Fixed cohort = vehicles departing in cohort_window {cw}s. "
            f"Per-vehicle travel_time = (duration + departDelay) if arrived else {h}s. "
            f"cohort_travel_time = mean over full cohort; ew_travel_time = mean over EB/WB cohort vehicles; "
            f"nb_travel_time = mean over NB cohort vehicles; arrival_ratio = arrived_cohort / total_cohort."
        ),
        "F1": (
            f"Cohort window {cw}s over non-stationary operational days (per-vehicle TT = duration + departDelay if arrived else {h}s): "
            "cohort_travel_time = mean over all corridor vehicles; turn_travel_time = mean over major left-turning plume; "
            "cross_travel_time = mean over perpendicular cross-street vehicles; plus 0.005 * deployed_detectors (max 6)."
        ),
        "F2": (
            f"Cohort window {cw}s over non-stationary operational days (per-vehicle TT = duration + departDelay if arrived else {h}s): "
            "forward_travel_time = mean over work-zone direction vehicles; opposing_travel_time = mean over opposing direction vehicles; "
            "cross_travel_time = mean over upstream cross-street vehicles; plus 0.005 * deployed_detectors (max 6)."
        ),
        "F3": (
            f"Cohort window {cw}s over non-stationary operational days with blind-onset incident window [t_onset, t_clear]: "
            "cohort_travel_time = mean over mainline vehicles; post_clear_travel_time = mean over mainline vehicles departing >= t_clear; "
            "detour_cross_travel_time = mean over perpendicular cross-street vehicles at the detour signal; plus 0.005 * deployed_detectors (max 6)."
        ),
        "R1": (
            f"Cohort window {cw}s across a 5-signal bidirectional arterial under non-stationary multi-day cross-street surges: "
            "forward_travel_time = mean over work-zone-direction arterial vehicles; opposing_travel_time = mean over opposing-direction arterial vehicles; "
            "cross_travel_time = mean over all 5 cross-street approaches; plus 0.005 * deployed_detectors (max 6)."
        ),
        "R2": (
            f"Cohort window {cw}s across a 6-signal urban grid under blind multi-segment day-varying incidents [t_onset, t_clear]: "
            "cohort_travel_time = mean over all main-arterial corridor vehicles; post_clear_travel_time = mean over main-arterial vehicles departing >= t_clear; "
            "detour_cross_travel_time = mean over perpendicular cross-street vehicles across the grid; plus 0.005 * deployed_detectors (max 6)."
        ),
        "R3": (
            f"Cohort window {cw}s across a 4-signal tidal corridor with unannounced day-varying reversal time t_flip: "
            "cohort_travel_time = mean over all corridor vehicles; am_turn_travel_time = mean over AM heavy-turning plume (< t_flip); "
            "pm_rev_travel_time = mean over PM reversed arterial surge (>= t_flip); cross_travel_time = mean over all 4 cross streets; "
            "plus 0.005 * deployed_detectors (max 6)."
        ),
    }
    return {
        "sense": "minimize",
        "objective_metric": "J_global",
        "primary_metric": spec.primary_metric,
        "cohort_window_seconds": cw,
        "metric_definitions": metric_defs[case_code],
        "global_objective": g_clean,
        "engineering_thresholds": th,
        "safety_gate": "teleports == 0, collisions == 0, emergency_stops == 0, emergency_braking == 0",
        "feasibility_rule": (
            "Final proximity Score = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected); "
            "Pass requires meeting all engineering thresholds and zero safety incidents on unseen held-out seeds."
        ),
    }


def unified_interface_docs() -> str:
    return (
        "### Unified Strategy Interface (identical across all 90 cases and all conditions)\n"
        "Submit ONE complete Python module `strategy.py`. It may define an optional offline `build(ctx)`, "
        "an optional online `Controller(env)` (with `step(self, t)` called once per integer simulation second), or both.\n\n"
        "**Offline API (`build(ctx)`):**\n"
        "- `ctx.list_inputs() -> list[str]`\n"
        "- `ctx.read_text(name) -> str`: read any public input or an output you already wrote\n"
        "- `ctx.write_text(name, content)`: write allowed outputs ONLY: `network.net.xml`, `tll.xml`, `plan.con.xml`, `routes.rou.xml`\n"
        "- `ctx.run_netconvert(con_xml_or_name, output_name='network.net.xml')`: compile a SUMO `<connections>` patch onto the base network\n"
        "- `ctx.tls_links(network_name='network.net.xml', tls_id=None) -> list[dict]`: list `{linkIndex, from, fromLane, to, toLane, dir}`\n\n"
        "SUMO `<connections>` patch syntax (for `ctx.run_netconvert`):\n"
        "```xml\n"
        "<connections>\n"
        "  <delete from=\"EDGE_IN\" to=\"EDGE_OUT\"/>\n"
        "  <connection from=\"EDGE_IN\" to=\"EDGE_OUT\" fromLane=\"0\" toLane=\"0\"/>\n"
        "</connections>\n"
        "```\n"
        "For controllable signals in `tll.xml`, the LAST `<tlLogic>` defined for a junction is active at `t=0`.\n\n"
        "**Online API (`Controller(env)`):**\n"
        "- `env.get_time() -> float`\n"
        "- `env.get_controllable_signals() -> list[str]`\n"
        "- `env.list_signal_programs(tls_id) -> list[str]`\n"
        "- `env.get_signal_program(tls_id)`, `env.get_signal_phase(tls_id)`, `env.get_signal_state(tls_id)`, `env.get_phase_duration(tls_id)`\n"
        "- `env.set_signal_program(tls_id, program_id, start_phase=None)`: allowed ONLY at an all-red phase boundary (`all(ch.lower()=='r' for ch in state)`)\n"
        "- `env.get_detector_ids()`, `env.get_detector_occupancy() -> dict[id, pct_0_100]`, `env.get_detector_max_occupancy() -> float`\n"
        "- `env.get_lane_ids()`, `env.get_lane_queue(lane_id)`, `env.get_lane_mean_speed(lane_id)`, `env.get_lane_vehicle_classes(lane_id)`\n"
        "- `env.get_lane_permissions(lane_id)`, `env.set_lane_permissions(lane_id, allowed=None, disallowed=None)`\n"
        "- `env.get_vehicle_ids()`, `env.get_vehicle_route(veh_id)`, `env.set_vehicle_route(veh_id, edges)`\n\n"
        "**Allowed imports:** `math, statistics, collections, itertools, functools, typing, xml, copy, re, json, dataclasses, hashlib`.\n\n"
        "**Unified Red Lines (strictly enforced by the harness in every condition):**\n"
        "- **Bidirectional Cross-Section Capacity Conservation:** Do NOT add new roads outside existing road footprints, "
        "do NOT increase total bidirectional physical lane count at any road cross-section above the starting network, "
        "and do NOT increase lane speed limits. Reconfiguring lane topology, connections, permissions, or reallocating "
        "lanes within existing bidirectional road cross-sections IS allowed.\n"
        "- **Fixed Demand & OD:** `routes.rou.xml` may only reassign internal routes while preserving the exact vehicle set, "
        "depart times, types, departLane/departSpeed, origin edge, and destination junction (no `<flow>` or `<trip>`).\n"
        "- **Exogenous Events Untouchable:** Do not reopen work-zone/incident lanes or alter non-controllable signals.\n"
        "- **Signal Engineering Conditions:** All programs in `tll.xml` must satisfy the scenario's fixed signal structure.\n"
    )


def visible_feedback(agg: dict[str, Any], m_visible: bool) -> dict[str, Any]:
    """Filter execution telemetry according to M visibility (strict zero-leakage when M=0)."""
    budget_info = {}
    if "sim_credits_used" in agg:
        budget_info = {
            "sim_credits_used": agg["sim_credits_used"],
            "sim_credits_remaining": agg.get("sim_credits_remaining"),
            "sim_budget_max": agg.get("sim_budget_max"),
        }
    if agg.get("status") != "SIMULATED":
        out_err = {"status": agg.get("status", "REJECTED"), "errors": agg.get("errors", ["Unknown error"])}
        out_err.update(budget_info)
        return out_err
    if m_visible:
        out_m1 = {
            "status": "SIMULATED",
            **budget_info,
            "j_global": agg.get("j_global"),
            "j_global_breakdown": agg.get("j_global_breakdown"),
            "primary_metric": {
                "name": agg["primary_metric_name"],
                "value": round(float(agg["primary_metric_value"]), 3),
                "threshold": agg["primary_threshold"],
            },
            "metrics": agg["metrics"],
            "threshold_checks": agg["threshold_checks"],
            "thresholds_pass": agg["thresholds_pass"],
            "safety": agg["safety"],
            "safety_pass": agg["safety_pass"],
            "diagnostics": agg["diagnostics"],
            "raw_sensor_telemetry": agg.get("raw_sensor_telemetry") if (agg.get("raw_sensor_telemetry") or {}).get("regime") == "field_v1" else None,
            "wall_seconds": agg.get("wall_seconds", 0.0),
        }
        if out_m1["raw_sensor_telemetry"] is None:
            del out_m1["raw_sensor_telemetry"]
        return out_m1
    is_field = (agg.get("raw_sensor_telemetry") or {}).get("regime") == "field_v1"
    return {
        "status": "SIMULATED",
        **budget_info,
        "note": (
            "Field partial-observability condition (M=0): formal objective weights and uninstrumented street "
            "trajectories are unavailable. Below are readings strictly from deployed roadside E1/E2 detectors, "
            "signal program states, and observable safety incident counts."
            if is_field
            else "The frozen evaluation contract is hidden in this condition. Below is raw roadside sensor "
            "telemetry (network-wide arrival counts, top-congested edge queues/speeds per time window, "
            "detector occupancies if present, active signal programs, and safety event counts)."
        ),
        "raw_sensor_telemetry": agg["raw_sensor_telemetry"],
        "wall_seconds": agg.get("wall_seconds", 0.0),
    }


def condition_flags(condition: str) -> tuple[bool, bool, bool]:
    """Return (s_visible, m_visible, is_unmasked)."""
    c = condition.strip()
    if c == "unmasked":
        return True, True, True
    if c in MASKED_CONDITIONS:
        return c[1] == "1", c[2] == "1", False
    raise ValueError(f"Unsupported condition: {condition}")


def build_initial_prompt(
    case_code: str,
    condition: str,
    bundle: dict[str, Any],
    baseline_agg: dict[str, Any],
    starter_code: str,
    budget: int = 8,
    starting_variant: str | None = None,
    city_override: str | None = None,
    blinded_case_id: str | None = None,
    case_number: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build both Markdown initial prompt and structured public prompt payload."""
    s_visible, m_visible, is_unmasked = condition_flags(condition)
    pub_case_id = str(blinded_case_id or (f"Case_{int(case_number):02d}" if case_number else "Case_00"))
    pub_title = pub_case_id.replace("_", " ")
    brief = build_neutral_brief(
        case_code,
        bundle,
        starting_variant=starting_variant,
        city_override=city_override,
        blinded_case_id=pub_case_id,
    )
    vis_fb = visible_feedback(baseline_agg, m_visible=m_visible)
    iface = unified_interface_docs()

    parts = [
        f"## Scenario Brief (E) — {pub_title}",
        "```json",
        json.dumps(brief, ensure_ascii=False, indent=2),
        "```",
        "",
    ]

    s_block: Any
    if is_unmasked:
        s_block = build_unmasked_engineering_context(case_code, bundle, starting_variant=starting_variant)
        parts += [
            "### Engineering Strategy & Search-Space Context (Unmasked)",
            "```json",
            json.dumps(s_block, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    elif s_visible:
        s_block = S_HINTS_PURE[case_code]
        parts += ["### Strategy-family hint (S)", s_block, ""]
    else:
        s_block = None
        parts += [
            "### Strategy-family hint (S)",
            "Not provided in this condition. Diagnose the traffic bottleneck from the public inputs and simulator telemetry, and design an effective legal strategy.",
            "",
        ]

    m_block: Any
    if m_visible:
        m_block = build_objective_contract(case_code, bundle)
        parts += [
            "### Objective contract (M)",
            "```json",
            json.dumps(m_block, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    else:
        m_block = None
        parts += [
            "### Objective contract (M)",
            "Hidden in this condition. Only raw roadside sensor telemetry and safety counts are returned each round; optimize overall traffic efficiency, fairness across movements, and zero safety incidents.",
            "",
        ]

    parts += [
        iface,
        "### Baseline observation (starting strategy, calibration run)",
        "```json",
        json.dumps(vis_fb, ensure_ascii=False, indent=2),
        "```",
        "",
        "### Starting `strategy.py`",
        "```python",
        starter_code.strip(),
        "```",
        "",
        f"You have {budget} optimization rounds. After round {budget}'s feedback, you will select your best valid round for final held-out evaluation.",
        f"Submit Round 1/{budget} now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.",
    ]

    md_text = "\n".join(parts)
    payload = {
        "schema_version": "openaction-traffic-prompt/1.0",
        "case_number": case_number,
        "blinded_case_id": pub_case_id,
        "case_code": case_code,
        "case_id": bundle["spec"].case_id,
        "condition": condition,
        "s_visible": s_visible,
        "m_visible": m_visible,
        "unmasked": is_unmasked,
        "budget": budget,
        "system_prompt": SYSTEM_PROMPT,
        "scenario_brief_E": brief,
        "strategy_context_S": s_block,
        "objective_contract_M": m_block,
        "baseline_feedback": vis_fb,
        "starter_code": starter_code.strip(),
        "initial_user_prompt": md_text,
    }
    return md_text, payload
