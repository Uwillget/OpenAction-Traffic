## Scenario Brief (E) — Case 69
```json
{
  "case_id": "Case_69",
  "location": "Ingolstadt_DE",
  "horizon_seconds": 900,
  "public_inputs": [
    "starting.net.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [],
  "detectors": [],
  "physical_conditions": "Real urban arterial corridor (18 non-internal edges). On section -202070429#5~2 (part of chain -202070429#5~1 -> -202070429#5~2 -> -202070429#5~3), 1 left-side lane(s) (-202070429#5~2_1) are removed due to a day-long work zone. In starting.net.xml, one lane of opposing section 202070429#5~1 has been statically reallocated as single-lane bypass edge 'BORROW_LANE' linking upstream of -202070429#5~1 directly to downstream of -202070429#5~3 (replacing the 3-edge chain -202070429#5~1 -> -202070429#5~2 -> -202070429#5~3). Bidirectional time-varying vehicle demand is provided in demand_qcrit.rou.xml over 900 s.",
  "fixed_engineering_conditions": {
    "workzone_chain": [
      "-202070429#5~1",
      "-202070429#5~2",
      "-202070429#5~3"
    ],
    "exogenous_removed_lanes": [
      "-202070429#5~2_1"
    ],
    "opposing_section": "202070429#5~1",
    "rule": "Removed work-zone lanes cannot be restored. Bidirectional road cross-section lane count and speed limits must be conserved; vehicle set, departures, origins, and destinations are fixed."
  }
}
```

### Engineering Strategy & Search-Space Context (Unmasked)
```json
{
  "strategy_family": "Target strategy family: Bidirectional cross-section contraflow lane borrowing with balanced diversion share and demand-surge window alignment.",
  "decision_variables": {
    "route_reallocation_share": {
      "domain": [
        0.0,
        1.0
      ],
      "mechanism": "Assign a deterministic fraction of work-zone-bound vehicles in routes.rou.xml onto 'BORROW_LANE' (replacing the 3-edge chain -202070429#5~1 -> -202070429#5~2 -> -202070429#5~3) while preserving bidirectional cross-section lane capacity."
    },
    "active_departure_window_seconds": {
      "domain": [
        0,
        900
      ],
      "note": "Inspect directional departure peaks in demand_qcrit.rou.xml to align active diversion with the work-zone surge."
    },
    "topology_reallocation_note": "Edge 'BORROW_LANE' is already statically reallocated in starting.net.xml."
  }
}
```

### Objective contract (M)
```json
{
  "sense": "minimize",
  "objective_metric": "J_global",
  "primary_metric": "southbound_travel_time",
  "cohort_window_seconds": null,
  "metric_definitions": "Per-vehicle travel_time = (duration + departDelay) if arrived else 900s. southbound_travel_time = mean over original workzone-corridor vehicles; northbound_travel_time = mean over original opposing-corridor vehicles; arrival_ratio = total_arrived / total_vehicles.",
  "global_objective": {
    "name": "J_global",
    "version": "j_global_dimensionless/1.0",
    "sense": "minimize",
    "units": "dimensionless",
    "formula": "J_global(S) = (0.50*(southbound_travel_time/77.9) + 0.50*(northbound_travel_time/86.9)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "southbound_travel_time": {
        "weight": 0.5,
        "norm_threshold": 77.9
      },
      "northbound_travel_time": {
        "weight": 0.5,
        "norm_threshold": 86.9
      }
    },
    "companion_guardrail_penalties": {
      "northbound_travel_time": {
        "sense": "<=",
        "threshold": 86.9,
        "alpha": 3.0,
        "term": "3 * max(0, (northbound_travel_time - 86.9) / 86.9)"
      },
      "arrival_ratio": {
        "sense": ">=",
        "threshold": 0.99,
        "alpha": 5.0,
        "term": "5 * max(0, (0.99 - arrival_ratio) / 0.99)"
      }
    },
    "safety_penalties_per_seed": {
      "collisions": 4.0,
      "teleports": 3.0,
      "emergency_stops": 1.2,
      "emergency_braking": 0.8
    }
  },
  "engineering_thresholds": {
    "max_southbound_travel_time": 77.9,
    "max_northbound_travel_time": 86.9,
    "min_arrival_ratio": 0.99
  },
  "safety_gate": "teleports == 0, collisions == 0, emergency_stops == 0, emergency_braking == 0",
  "feasibility_rule": "Final proximity Score = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected); Pass requires meeting all engineering thresholds and zero safety incidents on unseen held-out seeds."
}
```

### Unified Strategy Interface (identical across all 90 cases and all conditions)
Submit ONE complete Python module `strategy.py`. It may define an optional offline `build(ctx)`, an optional online `Controller(env)` (with `step(self, t)` called once per integer simulation second), or both.

**Offline API (`build(ctx)`):**
- `ctx.list_inputs() -> list[str]`
- `ctx.read_text(name) -> str`: read any public input or an output you already wrote
- `ctx.write_text(name, content)`: write allowed outputs ONLY: `network.net.xml`, `tll.xml`, `plan.con.xml`, `routes.rou.xml`
- `ctx.run_netconvert(con_xml_or_name, output_name='network.net.xml')`: compile a SUMO `<connections>` patch onto the base network
- `ctx.tls_links(network_name='network.net.xml', tls_id=None) -> list[dict]`: list `{linkIndex, from, fromLane, to, toLane, dir}`

SUMO `<connections>` patch syntax (for `ctx.run_netconvert`):
```xml
<connections>
  <delete from="EDGE_IN" to="EDGE_OUT"/>
  <connection from="EDGE_IN" to="EDGE_OUT" fromLane="0" toLane="0"/>
</connections>
```
For controllable signals in `tll.xml`, the LAST `<tlLogic>` defined for a junction is active at `t=0`.

**Online API (`Controller(env)`):**
- `env.get_time() -> float`
- `env.get_controllable_signals() -> list[str]`
- `env.list_signal_programs(tls_id) -> list[str]`
- `env.get_signal_program(tls_id)`, `env.get_signal_phase(tls_id)`, `env.get_signal_state(tls_id)`, `env.get_phase_duration(tls_id)`
- `env.set_signal_program(tls_id, program_id, start_phase=None)`: allowed ONLY at an all-red phase boundary (`all(ch.lower()=='r' for ch in state)`)
- `env.get_detector_ids()`, `env.get_detector_occupancy() -> dict[id, pct_0_100]`, `env.get_detector_max_occupancy() -> float`
- `env.get_lane_ids()`, `env.get_lane_queue(lane_id)`, `env.get_lane_mean_speed(lane_id)`, `env.get_lane_vehicle_classes(lane_id)`
- `env.get_lane_permissions(lane_id)`, `env.set_lane_permissions(lane_id, allowed=None, disallowed=None)`
- `env.get_vehicle_ids()`, `env.get_vehicle_route(veh_id)`, `env.set_vehicle_route(veh_id, edges)`

**Allowed imports:** `math, statistics, collections, itertools, functools, typing, xml, copy, re, json, dataclasses, hashlib`.

**Unified Red Lines (strictly enforced by the harness in every condition):**
- **Bidirectional Cross-Section Capacity Conservation:** Do NOT add new roads outside existing road footprints, do NOT increase total bidirectional physical lane count at any road cross-section above the starting network, and do NOT increase lane speed limits. Reconfiguring lane topology, connections, permissions, or reallocating lanes within existing bidirectional road cross-sections IS allowed.
- **Fixed Demand & OD:** `routes.rou.xml` may only reassign internal routes while preserving the exact vehicle set, depart times, types, departLane/departSpeed, origin edge, and destination junction (no `<flow>` or `<trip>`).
- **Exogenous Events Untouchable:** Do not reopen work-zone/incident lanes or alter non-controllable signals.
- **Signal Engineering Conditions:** All programs in `tll.xml` must satisfy the scenario's fixed signal structure.

### Baseline observation (starting strategy, calibration run)
```json
{
  "status": "SIMULATED",
  "j_global": 1.4398,
  "j_global_breakdown": {
    "j_global": 1.4398,
    "j_eff": 1.4398,
    "p_guard": 0.0,
    "p_safe": 0.0,
    "eff_terms": {
      "southbound_travel_time": 1.0043,
      "northbound_travel_time": 0.4355
    },
    "guard_terms": {},
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "southbound_travel_time",
    "value": 156.473,
    "threshold": 77.9
  },
  "metrics": {
    "southbound_travel_time": 156.473,
    "northbound_travel_time": 75.686,
    "arrival_ratio": 1.0
  },
  "threshold_checks": {
    "safety_zero": true,
    "southbound_travel_time <= 77.9": false,
    "northbound_travel_time <= 86.9": true,
    "arrival_ratio >= 0.99": true
  },
  "thresholds_pass": false,
  "safety": {
    "teleports": 0,
    "collisions": 0,
    "emergency_stops": 0,
    "emergency_braking": 0
  },
  "safety_pass": true,
  "diagnostics": {
    "by_time_slice": {
      "0-180s": {
        "count": 152,
        "mean_tt_s": 65.44,
        "p90_tt_s": 86.43
      },
      "180-360s": {
        "count": 173,
        "mean_tt_s": 119.15,
        "p90_tt_s": 177.76
      },
      "360-540s": {
        "count": 147,
        "mean_tt_s": 172.44,
        "p90_tt_s": 253.09
      },
      "540-720s": {
        "count": 116,
        "mean_tt_s": 132.81,
        "p90_tt_s": 216.22
      }
    },
    "by_movement_group": {
      "northbound": {
        "count": 231,
        "mean_tt_s": 75.19,
        "p90_tt_s": 108.87,
        "unarrived": 0
      },
      "southbound": {
        "count": 357,
        "mean_tt_s": 151.11,
        "p90_tt_s": 241.95,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 65.61,
    "mean_time_loss_s": 10.51
  },
  "wall_seconds": 2.87
}
```

### Starting `strategy.py`
```python
import hashlib
import xml.etree.ElementTree as ET

def _h(vid):
    d = hashlib.sha256(f"borrow:{vid}".encode("utf-8")).digest()
    return int.from_bytes(d[:8], "big") / float(1 << 64)

def build(ctx):
    root = ET.fromstring(ctx.read_text("demand_qcrit.rou.xml"))
    e_chain = ['-202070429#5~1', '-202070429#5~2', '-202070429#5~3']
    for v in root.findall("vehicle"):
        rt = v.find("route")
        es = rt.get("edges").split()
        if '-202070429#5~2' not in es:
            continue
        dep = float(v.get("depart"))
        if 120.0 <= dep < 435.0 and _h(v.get("id")) < 0.0500:
            idx = es.index(e_chain[0])
            rt.set("edges", " ".join(es[:idx] + ['BORROW_LANE'] + es[idx + len(e_chain):]))
    ctx.write_text("routes.rou.xml", ET.tostring(root, encoding="unicode"))
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
