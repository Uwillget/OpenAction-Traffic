## Scenario Brief (E) — Case 07
```json
{
  "case_id": "Case_07",
  "location": "LosAngeles_US",
  "horizon_seconds": 3600,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "268642905"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection '268642905' (26 non-internal edges). On NB/SB approaches, lane(s) -344355078#1_2, 399312999#0_2 have prebuilt dual connections (to both straight and left exits) and start restricted to vClass 'custom1'. Vehicles in demand_qcrit.rou.xml carry vClasses 'custom1', 'custom2', and 'passenger' with time-varying directional turning demand over the 3600 s horizon.",
  "intersection_topology": {
    "approaches": {
      "NB": {
        "in_edge": "-344355078#1",
        "num_lanes": 4,
        "dual_connection_lane": "-344355078#1_2"
      },
      "SB": {
        "in_edge": "399312999#0",
        "num_lanes": 4,
        "dual_connection_lane": "399312999#0_2"
      },
      "EB": {
        "in_edge": "190478684",
        "num_lanes": 4
      },
      "WB": {
        "in_edge": "382426650#0",
        "num_lanes": 3
      }
    }
  },
  "fixed_engineering_conditions": {
    "signal_constraints": {
      "phase_groups": 4,
      "phase_order": [
        "NS_L",
        "NS_SR",
        "EW_L",
        "EW_SR"
      ],
      "structure": "4 protected green/yellow(3s)/all-red(2s) groups (12 phases total)",
      "cycle_seconds": 110,
      "total_green_seconds": 90,
      "min_green_seconds": 10
    },
    "online_switching_rule": "Signal program changes via env.set_signal_program are allowed ONLY at all-red phase boundaries.",
    "variable_lane_exclusivity": "Each dual-connection lane operates as an exclusive overhead-gantry reversible turning lane: at any instant it may permit at most ONE turning vClass ('custom1' OR 'custom2', or neither during brief clearance), never both 'custom1' and 'custom2' simultaneously."
  }
}
```

### Engineering Strategy & Search-Space Context (Unmasked)
```json
{
  "strategy_family": "Target strategy family: Dynamic tidal reversible turning-lane reassignment (via lane permissions) coupled with a multi-program all-red-boundary clearance and signal switching state machine.",
  "decision_variables": {
    "dual_connection_lanes": [
      "-344355078#1_2",
      "399312999#0_2"
    ],
    "offline_programs": {
      "recommended_states": [
        "initial_mode_program",
        "clearance_transition_program",
        "switched_mode_program"
      ],
      "note": "Define programs in tll.xml with the initial t=0 program placed LAST; check linkIndex order via ctx.tls_links.",
      "total_green_seconds": 90,
      "min_green_seconds": 10
    },
    "online_state_machine": {
      "switch_time_domain_seconds": [
        0,
        3600
      ],
      "mechanism": "Reassign lane permissions via env.set_lane_permissions, transition through a clearance program at an all-red boundary until residual vehicles clear (via env.get_lane_vehicle_classes), then switch to the target-mode program at an all-red boundary."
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
    3000
  ],
  "metric_definitions": "Fixed cohort = vehicles departing in cohort_window [600, 3000]s. Per-vehicle travel_time = (duration + departDelay) if arrived else 3600s. cohort_travel_time = mean over full cohort; ew_travel_time = mean over EB/WB cohort vehicles; arrival_ratio = arrived_cohort / total_cohort.",
  "global_objective": {
    "name": "J_global",
    "version": "j_global_dimensionless/1.0",
    "sense": "minimize",
    "units": "dimensionless",
    "formula": "J_global(S) = (0.75*(cohort_travel_time/117.4) + 0.25*(ew_travel_time/96.3)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 117.4
      },
      "ew_travel_time": {
        "weight": 0.25,
        "norm_threshold": 96.3
      }
    },
    "companion_guardrail_penalties": {
      "arrival_ratio": {
        "sense": ">=",
        "threshold": 0.99,
        "alpha": 5.0,
        "term": "5 * max(0, (0.99 - arrival_ratio) / 0.99)"
      },
      "ew_travel_time": {
        "sense": "<=",
        "threshold": 96.3,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 96.3) / 96.3)"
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
    "max_cohort_travel_time": 117.4,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 96.3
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
  "j_global": 5.0213,
  "j_global_breakdown": {
    "j_global": 5.0213,
    "j_eff": 4.4163,
    "p_guard": 0.6051,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 4.1937,
      "ew_travel_time": 0.2226
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.6051
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 656.451,
    "threshold": 117.4
  },
  "metrics": {
    "cohort_travel_time": 656.4505,
    "am_travel_time": 104.649,
    "pm_travel_time": 1212.752,
    "ew_travel_time": 85.738,
    "arrival_ratio": 0.8702
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 117.4": false,
    "arrival_ratio >= 0.99": false,
    "ew_travel_time <= 96.3": true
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
      "600-1200s": {
        "count": 618,
        "mean_tt_s": 95.5,
        "p90_tt_s": 137.25
      },
      "1200-1800s": {
        "count": 618,
        "mean_tt_s": 112.18,
        "p90_tt_s": 166.25
      },
      "1800-2400s": {
        "count": 610,
        "mean_tt_s": 391.2,
        "p90_tt_s": 832.25
      },
      "2400-3000s": {
        "count": 616,
        "mean_tt_s": 2008.02,
        "p90_tt_s": 3600.0
      }
    },
    "by_movement_group": {
      "am_eb_l": {
        "count": 54,
        "mean_tt_s": 85.76,
        "p90_tt_s": 125.0,
        "unarrived": 0
      },
      "am_eb_r": {
        "count": 25,
        "mean_tt_s": 81.63,
        "p90_tt_s": 123.79,
        "unarrived": 0
      },
      "am_eb_s": {
        "count": 75,
        "mean_tt_s": 86.15,
        "p90_tt_s": 124.87,
        "unarrived": 0
      },
      "am_nb_l": {
        "count": 271,
        "mean_tt_s": 73.31,
        "p90_tt_s": 105.95,
        "unarrived": 0
      },
      "am_nb_r": {
        "count": 33,
        "mean_tt_s": 131.94,
        "p90_tt_s": 150.2,
        "unarrived": 0
      },
      "am_nb_s": {
        "count": 160,
        "mean_tt_s": 126.12,
        "p90_tt_s": 167.75,
        "unarrived": 0
      },
      "am_sb_l": {
        "count": 271,
        "mean_tt_s": 111.67,
        "p90_tt_s": 144.33,
        "unarrived": 0
      },
      "am_sb_r": {
        "count": 33,
        "mean_tt_s": 142.09,
        "p90_tt_s": 181.1,
        "unarrived": 0
      },
      "am_sb_s": {
        "count": 160,
        "mean_tt_s": 142.75,
        "p90_tt_s": 183.75,
        "unarrived": 0
      },
      "am_wb_l": {
        "count": 54,
        "mean_tt_s": 80.89,
        "p90_tt_s": 114.56,
        "unarrived": 0
      },
      "am_wb_r": {
        "count": 25,
        "mean_tt_s": 78.31,
        "p90_tt_s": 121.79,
        "unarrived": 0
      },
      "am_wb_s": {
        "count": 75,
        "mean_tt_s": 89.29,
        "p90_tt_s": 124.35,
        "unarrived": 0
      },
      "pm_eb_l": {
        "count": 54,
        "mean_tt_s": 79.89,
        "p90_tt_s": 116.89,
        "unarrived": 0
      },
      "pm_eb_r": {
        "count": 25,
        "mean_tt_s": 85.48,
        "p90_tt_s": 122.0,
        "unarrived": 0
      },
      "pm_eb_s": {
        "count": 76,
        "mean_tt_s": 92.0,
        "p90_tt_s": 135.26,
        "unarrived": 0
      },
      "pm_nb_l": {
        "count": 66,
        "mean_tt_s": 63.71,
        "p90_tt_s": 101.73,
        "unarrived": 0
      },
      "pm_nb_r": {
        "count": 33,
        "mean_tt_s": 1796.46,
        "p90_tt_s": 3600.0,
        "unarrived": 13
      },
      "pm_nb_s": {
        "count": 359,
        "mean_tt_s": 1793.83,
        "p90_tt_s": 3600.0,
        "unarrived": 141
      },
      "pm_sb_l": {
        "count": 66,
        "mean_tt_s": 102.08,
        "p90_tt_s": 147.45,
        "unarrived": 0
      },
      "pm_sb_r": {
        "count": 33,
        "mean_tt_s": 1774.09,
        "p90_tt_s": 3600.0,
        "unarrived": 13
      },
      "pm_sb_s": {
        "count": 359,
        "mean_tt_s": 1884.8,
        "p90_tt_s": 3600.0,
        "unarrived": 149
      },
      "pm_wb_l": {
        "count": 54,
        "mean_tt_s": 80.17,
        "p90_tt_s": 118.0,
        "unarrived": 0
      },
      "pm_wb_r": {
        "count": 25,
        "mean_tt_s": 73.64,
        "p90_tt_s": 113.0,
        "unarrived": 0
      },
      "pm_wb_s": {
        "count": 76,
        "mean_tt_s": 86.28,
        "p90_tt_s": 124.63,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 88.85,
    "mean_time_loss_s": 95.15
  },
  "wall_seconds": 18.7
}
```

### Starting `strategy.py`
```python
def build(ctx):
    pass
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
