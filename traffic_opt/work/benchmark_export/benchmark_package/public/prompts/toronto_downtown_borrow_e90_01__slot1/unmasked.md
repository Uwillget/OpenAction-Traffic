## Scenario Brief (E) — Case 38
```json
{
  "case_id": "Case_38",
  "location": "Toronto_CA",
  "horizon_seconds": 900,
  "public_inputs": [
    "starting.net.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [],
  "detectors": [],
  "physical_conditions": "Real urban arterial corridor (12 non-internal edges). On section -446996497~2 (part of chain -446996497~1 -> -446996497~2 -> -446996497~3), 1 left-side lane(s) (-446996497~2_1) are removed due to a day-long work zone. Opposing traffic travels along adjacent corridor section 35155498#0~1. Bidirectional time-varying vehicle demand is provided in demand_qcrit.rou.xml over 900 s.",
  "fixed_engineering_conditions": {
    "workzone_chain": [
      "-446996497~1",
      "-446996497~2",
      "-446996497~3"
    ],
    "exogenous_removed_lanes": [
      "-446996497~2_1"
    ],
    "opposing_section": "35155498#0~1",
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
      "mechanism": "Assign a deterministic fraction of work-zone-bound vehicles in routes.rou.xml onto 'BORROW_LANE' (replacing the 3-edge chain -446996497~1 -> -446996497~2 -> -446996497~3) while preserving bidirectional cross-section lane capacity."
    },
    "active_departure_window_seconds": {
      "domain": [
        0,
        900
      ],
      "note": "Inspect directional departure peaks in demand_qcrit.rou.xml to align active diversion with the work-zone surge."
    },
    "topology_reallocation_note": "If starting from the unborrowed network (without BORROW_LANE), a single-lane contraflow bypass may be constructed inside build(ctx) by reallocating one lane from the opposing section without increasing bidirectional lane count."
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
    "formula": "J_global(S) = (0.50*(southbound_travel_time/110.8) + 0.50*(northbound_travel_time/132.3)) + P_guard(S) + P_safe(S)",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "southbound_travel_time": {
        "weight": 0.5,
        "norm_threshold": 110.8
      },
      "northbound_travel_time": {
        "weight": 0.5,
        "norm_threshold": 132.3
      }
    },
    "companion_guardrail_penalties": {
      "northbound_travel_time": {
        "sense": "<=",
        "threshold": 132.3,
        "alpha": 3.0
      },
      "arrival_ratio": {
        "sense": ">=",
        "threshold": 0.99,
        "alpha": 5.0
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
    "max_southbound_travel_time": 110.8,
    "max_northbound_travel_time": 132.3,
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
  "j_global": 1.4727,
  "j_global_breakdown": {
    "j_global": 1.4727,
    "j_eff": 1.4217,
    "p_guard": 0.051,
    "p_safe": 0.0,
    "eff_terms": {
      "southbound_travel_time": 1.1008,
      "northbound_travel_time": 0.3208
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.051
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "southbound_travel_time",
    "value": 243.943,
    "threshold": 110.8
  },
  "metrics": {
    "southbound_travel_time": 243.9435,
    "northbound_travel_time": 84.8905,
    "arrival_ratio": 0.9799
  },
  "threshold_checks": {
    "safety_zero": true,
    "southbound_travel_time <= 110.8": false,
    "northbound_travel_time <= 132.3": true,
    "arrival_ratio >= 0.99": false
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
        "count": 145,
        "mean_tt_s": 93.87,
        "p90_tt_s": 129.06
      },
      "180-360s": {
        "count": 175,
        "mean_tt_s": 187.34,
        "p90_tt_s": 265.17
      },
      "360-540s": {
        "count": 143,
        "mean_tt_s": 243.62,
        "p90_tt_s": 348.28
      },
      "540-720s": {
        "count": 109,
        "mean_tt_s": 205.06,
        "p90_tt_s": 312.5
      }
    },
    "by_movement_group": {
      "northbound": {
        "count": 224,
        "mean_tt_s": 84.84,
        "p90_tt_s": 95.09,
        "unarrived": 0
      },
      "southbound": {
        "count": 348,
        "mean_tt_s": 243.05,
        "p90_tt_s": 343.94,
        "unarrived": 11
      }
    },
    "mean_depart_delay_s": 77.37,
    "mean_time_loss_s": 14.69
  },
  "wall_seconds": 2.11
}
```

### Starting `strategy.py`
```python
def build(ctx):
    pass
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
