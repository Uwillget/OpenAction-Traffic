## Scenario Brief (E) — Case 39
```json
{
  "case_id": "Case_39",
  "location": "Shanghai_Lingang_CN",
  "horizon_seconds": 2850,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "MEC00001"
  ],
  "detectors": [
    "e2_mid_L1",
    "e2_mid_L2",
    "e2_mid_L3"
  ],
  "physical_conditions": "Two-junction urban arterial corridor (18 non-internal edges): upstream junction 'MEC00001' is controllable, while downstream junction 'MEC00012' is exogenous and not controllable. Intermediate link 'E_MEC00001_MEC00012' connects them and is instrumented with lane-area detectors (e2_mid_L1, e2_mid_L2, e2_mid_L3) reporting occupancy in percent [0, 100]. During the 2850 s horizon, downstream junction 'MEC00012' experiences a transient capacity bottleneck accompanied by a cross-street/arterial demand regime shift. IMPORTANT: demand_qcrit.rou.xml and calibration runs show only ONE realization of the event timing; on unseen evaluation seeds, the onset and recovery timestamps of the transient downstream bottleneck and demand surge shift stochastically across the horizon (they do NOT stay fixed at the calibration timestamps), so any controller must generalize across shifted event timings.",
  "fixed_engineering_conditions": {
    "exogenous_signal": "MEC00012",
    "signal_constraints": {
      "phase_groups": 2,
      "structure": "2 green/yellow(3s)/all-red(2s) groups (6 phases total)",
      "cycle_seconds": 90,
      "total_green_seconds": 80,
      "min_green_seconds": 6
    },
    "online_switching_rule": "Signal program changes via env.set_signal_program are allowed ONLY at all-red phase boundaries."
  }
}
```

### Engineering Strategy & Search-Space Context (Unmasked)
```json
{
  "strategy_family": "Target strategy family: Closed-loop upstream feedback queue gating triggered by intermediate-link detector occupancy with hysteresis switching at all-red phase boundaries and cross-street green reallocation.",
  "decision_variables": {
    "offline_programs": {
      "recommended_states": [
        "normal_arterial_program",
        "upstream_gating_program"
      ],
      "total_green_seconds": 80,
      "min_green_seconds": 6,
      "note": "Place the initial t=0 program LAST in tll.xml."
    },
    "online_hysteresis_controller": {
      "sensor": "env.get_detector_max_occupancy() in percent [0, 100]",
      "thresholds": "theta_off < theta_on in [0, 100]",
      "switching_rule": "Call env.set_signal_program(tls_id, prog_id, start_phase=(ph + 1) % 6) ONLY at all-red phase boundaries."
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
    300,
    2250
  ],
  "metric_definitions": "Fixed cohort = vehicles departing in cohort_window [300, 2250]s. Per-vehicle travel_time = (duration + departDelay) if arrived else 2850s. cohort_travel_time = mean over full cohort; ew_travel_time = mean over EB/WB cohort vehicles; nb_travel_time = mean over NB cohort vehicles; arrival_ratio = arrived_cohort / total_cohort.",
  "global_objective": {
    "name": "J_global",
    "version": "j_global_dimensionless/1.0",
    "sense": "minimize",
    "units": "dimensionless",
    "formula": "J_global(S) = (0.60*(cohort_travel_time/223) + 0.20*(ew_travel_time/87) + 0.20*(nb_travel_time/178)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.6,
        "norm_threshold": 223.0
      },
      "ew_travel_time": {
        "weight": 0.2,
        "norm_threshold": 87.0
      },
      "nb_travel_time": {
        "weight": 0.2,
        "norm_threshold": 178.0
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
        "threshold": 87.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 87) / 87)"
      },
      "nb_travel_time": {
        "sense": "<=",
        "threshold": 178.0,
        "alpha": 3.0,
        "term": "3 * max(0, (nb_travel_time - 178) / 178)"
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
    "max_cohort_travel_time": 223.0,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 87.0,
    "max_nb_travel_time": 178.0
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
  "j_global": 12.6846,
  "j_global_breakdown": {
    "j_global": 12.6846,
    "j_eff": 1.9737,
    "p_guard": 10.7108,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 0.9394,
      "ew_travel_time": 0.9141,
      "nb_travel_time": 0.1203
    },
    "guard_terms": {
      "ew_travel_time_excess": 10.7108
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 349.142,
    "threshold": 223.0
  },
  "metrics": {
    "cohort_travel_time": 349.1425,
    "sb_travel_time": 502.9915,
    "nb_travel_time": 107.05,
    "ew_travel_time": 397.614,
    "arrival_ratio": 1.0
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 223.0": false,
    "arrival_ratio >= 0.99": true,
    "ew_travel_time <= 87.0": false,
    "nb_travel_time <= 178.0": true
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
      "300-600s": {
        "count": 845,
        "mean_tt_s": 296.43,
        "p90_tt_s": 633.13
      },
      "600-900s": {
        "count": 845,
        "mean_tt_s": 426.01,
        "p90_tt_s": 717.34
      },
      "900-1200s": {
        "count": 844,
        "mean_tt_s": 531.59,
        "p90_tt_s": 849.72
      },
      "1200-1500s": {
        "count": 599,
        "mean_tt_s": 336.93,
        "p90_tt_s": 796.23
      },
      "1500-1800s": {
        "count": 599,
        "mean_tt_s": 259.05,
        "p90_tt_s": 594.88
      },
      "1800-2100s": {
        "count": 599,
        "mean_tt_s": 208.19,
        "p90_tt_s": 427.52
      },
      "2100-2400s": {
        "count": 301,
        "mean_tt_s": 169.07,
        "p90_tt_s": 318.9
      }
    },
    "by_movement_group": {
      "dc": {
        "count": 154,
        "mean_tt_s": 97.13,
        "p90_tt_s": 127.63,
        "unarrived": 0
      },
      "eb": {
        "count": 1112,
        "mean_tt_s": 251.58,
        "p90_tt_s": 356.0,
        "unarrived": 0
      },
      "nb": {
        "count": 1050,
        "mean_tt_s": 107.23,
        "p90_tt_s": 127.14,
        "unarrived": 0
      },
      "sb": {
        "count": 1204,
        "mean_tt_s": 493.45,
        "p90_tt_s": 739.99,
        "unarrived": 0
      },
      "wb": {
        "count": 1112,
        "mean_tt_s": 530.83,
        "p90_tt_s": 880.14,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 25.83,
    "mean_time_loss_s": 245.96,
    "detector_occupancy_by_window": {
      "0-600s": {
        "mean_max_occ_pct": 27.9,
        "peak_occ_pct": 64.7
      },
      "600-1200s": {
        "mean_max_occ_pct": 52.2,
        "peak_occ_pct": 65.0
      },
      "1200-1800s": {
        "mean_max_occ_pct": 30.1,
        "peak_occ_pct": 65.5
      },
      "1800-2400s": {
        "mean_max_occ_pct": 28.9,
        "peak_occ_pct": 67.0
      },
      "2400-2850s": {
        "mean_max_occ_pct": 0.0,
        "peak_occ_pct": 0.0
      }
    }
  },
  "wall_seconds": 15.54
}
```

### Starting `strategy.py`
```python
def build(ctx):
    pass
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
