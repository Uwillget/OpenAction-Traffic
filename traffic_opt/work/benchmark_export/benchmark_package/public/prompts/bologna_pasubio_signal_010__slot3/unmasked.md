## Scenario Brief (E) — Case 30
```json
{
  "case_id": "Case_30",
  "location": "Bologna_IT",
  "horizon_seconds": 600,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "232",
    "233"
  ],
  "detectors": [],
  "physical_conditions": "Real urban arterial subnetwork with 23 non-internal edges and 2 controllable signalized junctions (232, 233). 552 vehicles travel through the network over the 600 s horizon under demand_qcrit.rou.xml.",
  "fixed_engineering_conditions": {
    "cycle_seconds": 90,
    "min_green_seconds": 10,
    "adjustable_phase_indices_by_tls": {
      "232": [
        0,
        4
      ],
      "233": [
        0,
        4
      ]
    },
    "rule": "Phase states, phase count, and non-adjustable clearance/intergreen phase durations must remain identical to starting.tll.xml; cycle length must remain 90 s with each adjustable green >= 10 s."
  }
}
```

### Engineering Strategy & Search-Space Context (Unmasked)
```json
{
  "strategy_family": "Target strategy family: Coordinated arterial fixed-time signal split and inter-junction offset optimization across the controllable corridor signals.",
  "decision_variables": {
    "per_junction_green_shift_seconds": {
      "targets": [
        "232",
        "233"
      ],
      "phase_pairs": {
        "232": [
          0,
          4
        ],
        "233": [
          0,
          4
        ]
      },
      "rule": "Adjust phase-pair durations oppositely (d0 += delta, d1 -= delta) while keeping each >= 10 s and cycle = 90 s."
    },
    "per_junction_offset_seconds": {
      "domain": [
        0,
        89
      ],
      "note": "Set the `offset` attribute on each <tlLogic> element in tll.xml to coordinate platoons between junctions."
    }
  }
}
```

### Objective contract (M)
```json
{
  "sense": "minimize",
  "objective_metric": "J_global",
  "primary_metric": "cost_per_vehicle_seconds",
  "cohort_window_seconds": null,
  "metric_definitions": "Over ALL vehicles in demand_qcrit.rou.xml (horizon=600s): cost_per_vehicle_seconds = (sum_arrived(timeLoss) + 600 * num_unarrived) / total_vehicles; arrival_ratio = num_arrived / total_vehicles.",
  "global_objective": {
    "name": "J_global",
    "version": "j_global_dimensionless/1.0",
    "sense": "minimize",
    "units": "dimensionless",
    "formula": "J_global(S) = (1.00*(cost_per_vehicle_seconds/145)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cost_per_vehicle_seconds": {
        "weight": 1.0,
        "norm_threshold": 145.0
      }
    },
    "companion_guardrail_penalties": {
      "arrival_ratio": {
        "sense": ">=",
        "threshold": 0.82,
        "alpha": 5.0,
        "term": "5 * max(0, (0.82 - arrival_ratio) / 0.82)"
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
    "max_cost_per_vehicle_seconds": 145.0,
    "min_arrival_ratio": 0.82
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
  "j_global": 1.4364,
  "j_global_breakdown": {
    "j_global": 1.4364,
    "j_eff": 1.2248,
    "p_guard": 0.2116,
    "p_safe": 0.0,
    "eff_terms": {
      "cost_per_vehicle_seconds": 1.2248
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.2116
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cost_per_vehicle_seconds",
    "value": 177.593,
    "threshold": 145.0
  },
  "metrics": {
    "cost_per_vehicle_seconds": 177.593,
    "arrival_ratio": 0.7853
  },
  "threshold_checks": {
    "safety_zero": true,
    "cost_per_vehicle_seconds <= 145.0": false,
    "arrival_ratio >= 0.82": false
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
      "0-150s": {
        "count": 130,
        "mean_tt_s": 82.54,
        "p90_tt_s": 138.5
      },
      "150-300s": {
        "count": 142,
        "mean_tt_s": 112.16,
        "p90_tt_s": 187.5
      },
      "300-450s": {
        "count": 137,
        "mean_tt_s": 187.39,
        "p90_tt_s": 600.0
      },
      "450-600s": {
        "count": 143,
        "mean_tt_s": 413.59,
        "p90_tt_s": 600.0
      }
    },
    "by_movement_group": {
      "orig_101": {
        "count": 21,
        "mean_tt_s": 56.69,
        "p90_tt_s": 67.0,
        "unarrived": 1
      },
      "orig_12": {
        "count": 131,
        "mean_tt_s": 223.35,
        "p90_tt_s": 600.0,
        "unarrived": 29
      },
      "orig_34[0]": {
        "count": 4,
        "mean_tt_s": 18.38,
        "p90_tt_s": 17.0,
        "unarrived": 0
      },
      "orig_38[1][1]": {
        "count": 80,
        "mean_tt_s": 150.96,
        "p90_tt_s": 600.0,
        "unarrived": 13
      },
      "orig_38[1][1]a": {
        "count": 10,
        "mean_tt_s": 64.45,
        "p90_tt_s": 92.5,
        "unarrived": 0
      },
      "orig_39[0]": {
        "count": 6,
        "mean_tt_s": 220.42,
        "p90_tt_s": 600.0,
        "unarrived": 2
      },
      "orig_39[1][0]": {
        "count": 4,
        "mean_tt_s": 17.62,
        "p90_tt_s": 26.5,
        "unarrived": 0
      },
      "orig_50[0]": {
        "count": 13,
        "mean_tt_s": 133.54,
        "p90_tt_s": 107.0,
        "unarrived": 2
      },
      "orig_51": {
        "count": 20,
        "mean_tt_s": 227.47,
        "p90_tt_s": 600.0,
        "unarrived": 5
      },
      "orig_52": {
        "count": 102,
        "mean_tt_s": 245.79,
        "p90_tt_s": 600.0,
        "unarrived": 25
      },
      "orig_53": {
        "count": 5,
        "mean_tt_s": 252.6,
        "p90_tt_s": 600.0,
        "unarrived": 2
      },
      "orig_53a": {
        "count": 8,
        "mean_tt_s": 21.06,
        "p90_tt_s": 26.0,
        "unarrived": 0
      },
      "orig_55": {
        "count": 94,
        "mean_tt_s": 302.95,
        "p90_tt_s": 600.0,
        "unarrived": 34
      },
      "orig_56[0]": {
        "count": 16,
        "mean_tt_s": 122.25,
        "p90_tt_s": 118.5,
        "unarrived": 1
      },
      "orig_56[1][0]": {
        "count": 7,
        "mean_tt_s": 106.64,
        "p90_tt_s": 37.5,
        "unarrived": 1
      },
      "orig_56[1][1]": {
        "count": 4,
        "mean_tt_s": 9.88,
        "p90_tt_s": 10.0,
        "unarrived": 0
      },
      "orig_97": {
        "count": 22,
        "mean_tt_s": 98.18,
        "p90_tt_s": 111.0,
        "unarrived": 1
      },
      "orig_98": {
        "count": 5,
        "mean_tt_s": 133.5,
        "p90_tt_s": 19.0,
        "unarrived": 1
      }
    },
    "mean_depart_delay_s": 1.36,
    "mean_time_loss_s": 47.03
  },
  "wall_seconds": 4.47
}
```

### Starting `strategy.py`
```python
def build(ctx):
    pass
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
