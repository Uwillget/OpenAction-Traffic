## Scenario Brief (E) — Case 08
```json
{
  "case_id": "Case_08",
  "location": "Toronto_CA",
  "horizon_seconds": 3000,
  "public_inputs": [
    "base_network.net.xml",
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "cluster_1895180032_32547297_32547299"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection 'cluster_1895180032_32547297_32547299' (18 non-internal edges). Approach geometry, exit lane counts, baseline connectivity/timing, and 3000 s demand are provided in the public inputs.",
  "intersection_topology": {
    "approaches": {
      "EB": {
        "in_edge": "21674222#0",
        "num_lanes": 3,
        "right_edge": "62058057#0",
        "straight_edge": "35565361#0",
        "left_edge": "-64370254#4"
      },
      "WB": {
        "in_edge": "62058056",
        "num_lanes": 3,
        "right_edge": "-64370254#4",
        "straight_edge": "35565362#0",
        "left_edge": "62058057#0"
      },
      "NB": {
        "in_edge": "64370254#2",
        "num_lanes": 2,
        "right_edge": "35565362#0",
        "straight_edge": "62058057#0",
        "left_edge": "35565361#0"
      },
      "SB": {
        "in_edge": "-62058057#2",
        "num_lanes": 2,
        "right_edge": "35565361#0",
        "straight_edge": "-64370254#4",
        "left_edge": "35565362#0"
      }
    },
    "exit_lane_counts": {
      "-64370254#4": 2,
      "35565361#0": 2,
      "35565362#0": 3,
      "62058057#0": 2
    }
  },
  "fixed_engineering_conditions": {
    "signal_constraints": {
      "phase_groups": 4,
      "phase_order": [
        "EW_L",
        "EW_SR",
        "NS_L",
        "NS_SR"
      ],
      "structure": "4 protected green/yellow(3s)/all-red(2s) groups (12 phases total)",
      "cycle_seconds": 110,
      "total_green_seconds": 90,
      "min_green_seconds": 10
    },
    "approach_connectivity_rules": [
      "Approach physical lane counts are fixed (no road widening).",
      "Lateral turn order from outer lane 0 inward must remain monotonic Right -> Through -> Left.",
      "Left-turn approach lane count must not exceed the receiving exit edge's lane count.",
      "Multiple left-turn lanes on an approach must connect to distinct receiving lanes."
    ]
  }
}
```

### Engineering Strategy & Search-Space Context (Unmasked)
```json
{
  "strategy_family": "Target strategy family: Joint intersection approach lane re-channelization (via netconvert connection patching) coordinated with protected four-phase fixed-time signal retiming.",
  "decision_variables": {
    "approach_channelization_patch": {
      "mechanism": "Write a SUMO <connections> patch (<delete> + <connection>) and compile with ctx.run_netconvert(..., 'network.net.xml'), then query ctx.tls_links('network.net.xml') for updated linkIndex ordering.",
      "note": "Inspect directional turning volumes in demand_qcrit.rou.xml to match lane allocations to demand."
    },
    "protected_phase_green_splits_seconds": {
      "phase_order": [
        "EW_L",
        "EW_SR",
        "NS_L",
        "NS_SR"
      ],
      "sum_seconds": 90,
      "min_each_seconds": 10
    }
  }
}
```

### Objective contract (M)
```json
{
  "sense": "minimize",
  "objective_metric": "J_global",
  "primary_metric": "cohort_travel_time",
  "cohort_window_seconds": [
    600,
    2400
  ],
  "metric_definitions": "Fixed cohort = vehicles departing in cohort_window [600, 2400]s. Per-vehicle travel_time = (duration + departDelay) if arrived else 3000s. cohort_travel_time = mean over full cohort; ns_travel_time = mean over NB/SB cohort vehicles; arrival_ratio = arrived_cohort / total_cohort.",
  "global_objective": {
    "name": "J_global",
    "version": "j_global_dimensionless/1.0",
    "sense": "minimize",
    "units": "dimensionless",
    "formula": "J_global(S) = (0.75*(cohort_travel_time/184.6) + 0.25*(ns_travel_time/205)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 184.6
      },
      "ns_travel_time": {
        "weight": 0.25,
        "norm_threshold": 205.0
      }
    },
    "companion_guardrail_penalties": {
      "arrival_ratio": {
        "sense": ">=",
        "threshold": 0.99,
        "alpha": 5.0,
        "term": "5 * max(0, (0.99 - arrival_ratio) / 0.99)"
      },
      "ns_travel_time": {
        "sense": "<=",
        "threshold": 205.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ns_travel_time - 205) / 205)"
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
    "max_cohort_travel_time": 184.6,
    "min_arrival_ratio": 0.99,
    "max_ns_travel_time": 205.0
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
  "j_global": 9.363,
  "j_global_breakdown": {
    "j_global": 9.363,
    "j_eff": 3.4863,
    "p_guard": 5.8766,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 2.7804,
      "ns_travel_time": 0.7059
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.4056,
      "ns_travel_time_excess": 5.4711
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 684.349,
    "threshold": 184.6
  },
  "metrics": {
    "cohort_travel_time": 684.349,
    "ew_travel_time": 722.9755,
    "ns_travel_time": 578.8575,
    "arrival_ratio": 0.9097
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 184.6": false,
    "arrival_ratio >= 0.99": false,
    "ns_travel_time <= 205.0": false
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
      "600-900s": {
        "count": 300,
        "mean_tt_s": 289.39,
        "p90_tt_s": 479.88
      },
      "900-1200s": {
        "count": 290,
        "mean_tt_s": 372.0,
        "p90_tt_s": 554.7
      },
      "1200-1500s": {
        "count": 298,
        "mean_tt_s": 466.63,
        "p90_tt_s": 686.7
      },
      "1500-1800s": {
        "count": 296,
        "mean_tt_s": 545.97,
        "p90_tt_s": 859.2
      },
      "1800-2100s": {
        "count": 296,
        "mean_tt_s": 729.44,
        "p90_tt_s": 941.4
      },
      "2100-2400s": {
        "count": 296,
        "mean_tt_s": 1741.34,
        "p90_tt_s": 3000.0
      }
    },
    "by_movement_group": {
      "eb_l": {
        "count": 440,
        "mean_tt_s": 695.71,
        "p90_tt_s": 727.59,
        "unarrived": 37
      },
      "eb_r": {
        "count": 58,
        "mean_tt_s": 77.38,
        "p90_tt_s": 115.84,
        "unarrived": 0
      },
      "eb_s": {
        "count": 152,
        "mean_tt_s": 679.73,
        "p90_tt_s": 712.09,
        "unarrived": 12
      },
      "nb_l": {
        "count": 94,
        "mean_tt_s": 206.85,
        "p90_tt_s": 332.6,
        "unarrived": 0
      },
      "nb_r": {
        "count": 50,
        "mean_tt_s": 809.49,
        "p90_tt_s": 1128.22,
        "unarrived": 5
      },
      "nb_s": {
        "count": 94,
        "mean_tt_s": 1007.24,
        "p90_tt_s": 3000.0,
        "unarrived": 17
      },
      "sb_l": {
        "count": 94,
        "mean_tt_s": 164.55,
        "p90_tt_s": 266.2,
        "unarrived": 0
      },
      "sb_r": {
        "count": 50,
        "mean_tt_s": 574.89,
        "p90_tt_s": 686.15,
        "unarrived": 3
      },
      "sb_s": {
        "count": 94,
        "mean_tt_s": 820.37,
        "p90_tt_s": 3000.0,
        "unarrived": 11
      },
      "wb_l": {
        "count": 440,
        "mean_tt_s": 985.97,
        "p90_tt_s": 3000.0,
        "unarrived": 68
      },
      "wb_r": {
        "count": 58,
        "mean_tt_s": 159.0,
        "p90_tt_s": 223.81,
        "unarrived": 0
      },
      "wb_s": {
        "count": 152,
        "mean_tt_s": 617.21,
        "p90_tt_s": 941.83,
        "unarrived": 9
      }
    },
    "mean_depart_delay_s": 180.89,
    "mean_time_loss_s": 233.33
  },
  "wall_seconds": 18.78
}
```

### Starting `strategy.py`
```python
def build(ctx):
    pass
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
