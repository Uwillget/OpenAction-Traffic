## Scenario Brief (E) — Case 34
```json
{
  "case_id": "Case_34",
  "location": "Bologna_IT",
  "horizon_seconds": 3000,
  "public_inputs": [
    "base_network.net.xml",
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "219"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection '219' (13 non-internal edges). Approach geometry, exit lane counts, baseline connectivity/timing, and 3000 s demand are provided in the public inputs.",
  "intersection_topology": {
    "approaches": {
      "EB": {
        "in_edge": "81",
        "num_lanes": 3,
        "right_edge": "40[0]",
        "straight_edge": "38[0]",
        "left_edge": "2[0]"
      },
      "WB": {
        "in_edge": "45",
        "num_lanes": 3,
        "right_edge": "2[0]",
        "straight_edge": "44",
        "left_edge": "40[0]"
      },
      "NB": {
        "in_edge": "42",
        "num_lanes": 3,
        "right_edge": "38[0]",
        "straight_edge": "2[0]",
        "left_edge": "44"
      },
      "SB": {
        "in_edge": "1[1]",
        "num_lanes": 3,
        "right_edge": "44",
        "straight_edge": "40[0]",
        "left_edge": "38[0]"
      }
    },
    "exit_lane_counts": {
      "2[0]": 3,
      "38[0]": 1,
      "40[0]": 2,
      "44": 2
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
    "formula": "J_global(S) = (0.75*(cohort_travel_time/128.3) + 0.25*(ns_travel_time/103.6)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 128.3
      },
      "ns_travel_time": {
        "weight": 0.25,
        "norm_threshold": 103.6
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
        "threshold": 103.6,
        "alpha": 3.0,
        "term": "3 * max(0, (ns_travel_time - 103.6) / 103.6)"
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
    "max_cohort_travel_time": 128.3,
    "min_arrival_ratio": 0.99,
    "max_ns_travel_time": 103.6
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
  "j_global": 7.2985,
  "j_global_breakdown": {
    "j_global": 7.2985,
    "j_eff": 6.2636,
    "p_guard": 1.0348,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 6.0513,
      "ns_travel_time": 0.2123
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 1.0348
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 1035.172,
    "threshold": 128.3
  },
  "metrics": {
    "cohort_travel_time": 1035.173,
    "ew_travel_time": 1382.624,
    "ns_travel_time": 87.99,
    "arrival_ratio": 0.7851
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 128.3": false,
    "arrival_ratio >= 0.99": false,
    "ns_travel_time <= 103.6": true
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
        "count": 288,
        "mean_tt_s": 367.43,
        "p90_tt_s": 574.7
      },
      "900-1200s": {
        "count": 282,
        "mean_tt_s": 461.79,
        "p90_tt_s": 725.47
      },
      "1200-1500s": {
        "count": 288,
        "mean_tt_s": 588.79,
        "p90_tt_s": 910.68
      },
      "1500-1800s": {
        "count": 282,
        "mean_tt_s": 715.67,
        "p90_tt_s": 1035.61
      },
      "1800-2100s": {
        "count": 288,
        "mean_tt_s": 1708.28,
        "p90_tt_s": 3000.0
      },
      "2100-2400s": {
        "count": 286,
        "mean_tt_s": 2135.6,
        "p90_tt_s": 3000.0
      }
    },
    "by_movement_group": {
      "eb_l": {
        "count": 413,
        "mean_tt_s": 1322.47,
        "p90_tt_s": 3000.0,
        "unarrived": 110
      },
      "eb_r": {
        "count": 53,
        "mean_tt_s": 124.84,
        "p90_tt_s": 160.43,
        "unarrived": 0
      },
      "eb_s": {
        "count": 161,
        "mean_tt_s": 1368.16,
        "p90_tt_s": 3000.0,
        "unarrived": 47
      },
      "nb_l": {
        "count": 95,
        "mean_tt_s": 76.4,
        "p90_tt_s": 114.0,
        "unarrived": 0
      },
      "nb_r": {
        "count": 44,
        "mean_tt_s": 74.91,
        "p90_tt_s": 117.45,
        "unarrived": 0
      },
      "nb_s": {
        "count": 91,
        "mean_tt_s": 80.78,
        "p90_tt_s": 118.0,
        "unarrived": 0
      },
      "sb_l": {
        "count": 95,
        "mean_tt_s": 97.81,
        "p90_tt_s": 136.95,
        "unarrived": 0
      },
      "sb_r": {
        "count": 44,
        "mean_tt_s": 91.19,
        "p90_tt_s": 131.62,
        "unarrived": 0
      },
      "sb_s": {
        "count": 91,
        "mean_tt_s": 100.81,
        "p90_tt_s": 138.92,
        "unarrived": 0
      },
      "wb_l": {
        "count": 413,
        "mean_tt_s": 1448.03,
        "p90_tt_s": 3000.0,
        "unarrived": 123
      },
      "wb_r": {
        "count": 53,
        "mean_tt_s": 1377.76,
        "p90_tt_s": 3000.0,
        "unarrived": 15
      },
      "wb_s": {
        "count": 161,
        "mean_tt_s": 1401.8,
        "p90_tt_s": 3000.0,
        "unarrived": 46
      }
    },
    "mean_depart_delay_s": 331.22,
    "mean_time_loss_s": 129.97
  },
  "wall_seconds": 7.28
}
```

### Starting `strategy.py`
```python
def build(ctx):
    pass
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
