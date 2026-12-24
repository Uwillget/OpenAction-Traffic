## Scenario Brief (E) — Case 60
```json
{
  "case_id": "Case_60",
  "location": "Luxembourg_LU",
  "horizon_seconds": 3600,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "-6574"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection '-6574' (10 non-internal edges). On NB/SB approaches, lane(s) --31952#9_1, -31952#8_1 have prebuilt dual connections (to both straight and left exits) and start restricted to vClass 'custom1'. Vehicles in demand_qcrit.rou.xml carry vClasses 'custom1', 'custom2', and 'passenger' with time-varying directional turning demand over the 3600 s horizon.",
  "intersection_topology": {
    "approaches": {
      "NB": {
        "in_edge": "--31952#9",
        "num_lanes": 3,
        "dual_connection_lane": "--31952#9_1"
      },
      "SB": {
        "in_edge": "-31952#8",
        "num_lanes": 3,
        "dual_connection_lane": "-31952#8_1"
      },
      "EB": {
        "in_edge": "-30860#9",
        "num_lanes": 2
      },
      "WB": {
        "in_edge": "--30860#10",
        "num_lanes": 2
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
      "--31952#9_1",
      "-31952#8_1"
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
    "formula": "J_global(S) = (0.75*(cohort_travel_time/121) + 0.25*(ew_travel_time/111)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 121.0
      },
      "ew_travel_time": {
        "weight": 0.25,
        "norm_threshold": 111.0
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
        "threshold": 111.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 111) / 111)"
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
    "max_cohort_travel_time": 121.0,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 111.0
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
  "j_global": 21.6472,
  "j_global_breakdown": {
    "j_global": 21.6472,
    "j_eff": 8.0016,
    "p_guard": 13.6456,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 6.7049,
      "ew_travel_time": 1.2967
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 1.0854,
      "ew_travel_time_excess": 12.5602
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 1081.731,
    "threshold": 121.0
  },
  "metrics": {
    "cohort_travel_time": 1081.731,
    "am_travel_time": 169.0525,
    "pm_travel_time": 1631.6195,
    "ew_travel_time": 575.7285,
    "arrival_ratio": 0.7751
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 121.0": false,
    "arrival_ratio >= 0.99": false,
    "ew_travel_time <= 111.0": false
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
        "count": 363,
        "mean_tt_s": 151.62,
        "p90_tt_s": 339.12
      },
      "1200-1800s": {
        "count": 360,
        "mean_tt_s": 186.03,
        "p90_tt_s": 493.38
      },
      "1800-2400s": {
        "count": 598,
        "mean_tt_s": 535.55,
        "p90_tt_s": 970.93
      },
      "2400-3000s": {
        "count": 602,
        "mean_tt_s": 2682.09,
        "p90_tt_s": 3600.0
      }
    },
    "by_movement_group": {
      "am_eb_l": {
        "count": 34,
        "mean_tt_s": 151.97,
        "p90_tt_s": 211.29,
        "unarrived": 0
      },
      "am_eb_r": {
        "count": 22,
        "mean_tt_s": 388.23,
        "p90_tt_s": 493.82,
        "unarrived": 0
      },
      "am_eb_s": {
        "count": 64,
        "mean_tt_s": 470.86,
        "p90_tt_s": 646.38,
        "unarrived": 0
      },
      "am_nb_l": {
        "count": 137,
        "mean_tt_s": 111.21,
        "p90_tt_s": 146.43,
        "unarrived": 0
      },
      "am_nb_r": {
        "count": 28,
        "mean_tt_s": 99.57,
        "p90_tt_s": 133.29,
        "unarrived": 0
      },
      "am_nb_s": {
        "count": 77,
        "mean_tt_s": 105.93,
        "p90_tt_s": 140.35,
        "unarrived": 0
      },
      "am_sb_l": {
        "count": 136,
        "mean_tt_s": 73.16,
        "p90_tt_s": 111.94,
        "unarrived": 0
      },
      "am_sb_r": {
        "count": 28,
        "mean_tt_s": 92.54,
        "p90_tt_s": 127.71,
        "unarrived": 0
      },
      "am_sb_s": {
        "count": 77,
        "mean_tt_s": 77.19,
        "p90_tt_s": 113.0,
        "unarrived": 0
      },
      "am_wb_l": {
        "count": 34,
        "mean_tt_s": 130.91,
        "p90_tt_s": 199.24,
        "unarrived": 0
      },
      "am_wb_r": {
        "count": 22,
        "mean_tt_s": 278.05,
        "p90_tt_s": 365.0,
        "unarrived": 0
      },
      "am_wb_s": {
        "count": 64,
        "mean_tt_s": 358.34,
        "p90_tt_s": 493.38,
        "unarrived": 0
      },
      "pm_eb_l": {
        "count": 34,
        "mean_tt_s": 211.68,
        "p90_tt_s": 308.24,
        "unarrived": 0
      },
      "pm_eb_r": {
        "count": 22,
        "mean_tt_s": 505.32,
        "p90_tt_s": 671.64,
        "unarrived": 0
      },
      "pm_eb_s": {
        "count": 64,
        "mean_tt_s": 1554.2,
        "p90_tt_s": 3600.0,
        "unarrived": 18
      },
      "pm_nb_l": {
        "count": 53,
        "mean_tt_s": 106.75,
        "p90_tt_s": 142.57,
        "unarrived": 0
      },
      "pm_nb_r": {
        "count": 28,
        "mean_tt_s": 2014.2,
        "p90_tt_s": 3600.0,
        "unarrived": 13
      },
      "pm_nb_s": {
        "count": 399,
        "mean_tt_s": 2049.76,
        "p90_tt_s": 3600.0,
        "unarrived": 190
      },
      "pm_sb_l": {
        "count": 53,
        "mean_tt_s": 72.79,
        "p90_tt_s": 112.13,
        "unarrived": 0
      },
      "pm_sb_r": {
        "count": 28,
        "mean_tt_s": 2012.45,
        "p90_tt_s": 3600.0,
        "unarrived": 13
      },
      "pm_sb_s": {
        "count": 399,
        "mean_tt_s": 1991.89,
        "p90_tt_s": 3600.0,
        "unarrived": 183
      },
      "pm_wb_l": {
        "count": 34,
        "mean_tt_s": 171.26,
        "p90_tt_s": 263.0,
        "unarrived": 0
      },
      "pm_wb_r": {
        "count": 22,
        "mean_tt_s": 676.81,
        "p90_tt_s": 706.18,
        "unarrived": 1
      },
      "pm_wb_s": {
        "count": 64,
        "mean_tt_s": 961.0,
        "p90_tt_s": 3600.0,
        "unarrived": 8
      }
    },
    "mean_depart_delay_s": 87.29,
    "mean_time_loss_s": 208.02
  },
  "wall_seconds": 7.84
}
```

### Starting `strategy.py`
```python
def build(ctx):
    pass
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
