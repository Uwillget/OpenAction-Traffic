## Scenario Brief (E) — Case 56
```json
{
  "case_id": "Case_56",
  "location": "Ingolstadt_DE",
  "horizon_seconds": 900,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "cluster_25579770_2633530003_2633530004_2633530005",
    "gneJ205"
  ],
  "detectors": [],
  "physical_conditions": "Real urban arterial subnetwork with 34 non-internal edges and 2 controllable signalized junctions (cluster_25579770_2633530003_2633530004_2633530005, gneJ205). 701 vehicles travel through the network over the 900 s horizon under demand_qcrit.rou.xml.",
  "fixed_engineering_conditions": {
    "cycle_seconds": 90,
    "min_green_seconds": 10,
    "adjustable_phase_indices_by_tls": {
      "cluster_25579770_2633530003_2633530004_2633530005": [
        0,
        3
      ],
      "gneJ205": [
        0,
        3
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
        "cluster_25579770_2633530003_2633530004_2633530005",
        "gneJ205"
      ],
      "phase_pairs": {
        "cluster_25579770_2633530003_2633530004_2633530005": [
          0,
          3
        ],
        "gneJ205": [
          0,
          3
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
  "metric_definitions": "Over ALL vehicles in demand_qcrit.rou.xml (horizon=900s): cost_per_vehicle_seconds = (sum_arrived(timeLoss) + 900 * num_unarrived) / total_vehicles; arrival_ratio = num_arrived / total_vehicles.",
  "global_objective": {
    "name": "J_global",
    "version": "j_global_dimensionless/1.0",
    "sense": "minimize",
    "units": "dimensionless",
    "formula": "J_global(S) = (1.00*(cost_per_vehicle_seconds/41.5)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cost_per_vehicle_seconds": {
        "weight": 1.0,
        "norm_threshold": 41.5
      }
    },
    "companion_guardrail_penalties": {
      "arrival_ratio": {
        "sense": ">=",
        "threshold": 0.985,
        "alpha": 5.0,
        "term": "5 * max(0, (0.985 - arrival_ratio) / 0.985)"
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
    "max_cost_per_vehicle_seconds": 41.5,
    "min_arrival_ratio": 0.985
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
  "j_global": 6.6881,
  "j_global_breakdown": {
    "j_global": 6.6881,
    "j_eff": 5.9531,
    "p_guard": 0.735,
    "p_safe": 0.0,
    "eff_terms": {
      "cost_per_vehicle_seconds": 5.9531
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.735
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cost_per_vehicle_seconds",
    "value": 247.054,
    "threshold": 41.5
  },
  "metrics": {
    "cost_per_vehicle_seconds": 247.054,
    "arrival_ratio": 0.8402
  },
  "threshold_checks": {
    "safety_zero": true,
    "cost_per_vehicle_seconds <= 41.5": false,
    "arrival_ratio >= 0.985": false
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
        "count": 159,
        "mean_tt_s": 117.29,
        "p90_tt_s": 287.73
      },
      "150-300s": {
        "count": 159,
        "mean_tt_s": 213.18,
        "p90_tt_s": 556.27
      },
      "300-450s": {
        "count": 161,
        "mean_tt_s": 276.23,
        "p90_tt_s": 900.0
      },
      "450-600s": {
        "count": 159,
        "mean_tt_s": 321.91,
        "p90_tt_s": 900.0
      },
      "600-750s": {
        "count": 63,
        "mean_tt_s": 329.39,
        "p90_tt_s": 900.0
      }
    },
    "by_movement_group": {
      "orig_-137463475#1": {
        "count": 124,
        "mean_tt_s": 60.26,
        "p90_tt_s": 81.4,
        "unarrived": 0
      },
      "orig_-137463478#1": {
        "count": 124,
        "mean_tt_s": 56.19,
        "p90_tt_s": 81.85,
        "unarrived": 0
      },
      "orig_257907859#0": {
        "count": 211,
        "mean_tt_s": 641.95,
        "p90_tt_s": 900.0,
        "unarrived": 115
      },
      "orig_32199969#5": {
        "count": 128,
        "mean_tt_s": 36.74,
        "p90_tt_s": 50.42,
        "unarrived": 0
      },
      "orig_64464384#1": {
        "count": 114,
        "mean_tt_s": 125.96,
        "p90_tt_s": 164.89,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 1.03,
    "mean_time_loss_s": 73.06
  },
  "wall_seconds": 4.52
}
```

### Starting `strategy.py`
```python
import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    deltas = {'cluster_25579770_2633530003_2633530004_2633530005': -10, 'gneJ205': -20}
    offs = {'cluster_25579770_2633530003_2633530004_2633530005': 0, 'gneJ205': 0}
    idx_map = {'cluster_25579770_2633530003_2633530004_2633530005': (0, 3), 'gneJ205': (0, 3)}
    for tl in root.findall("tlLogic"):
        tid = tl.get("id")
        if tid in deltas:
            tl.set("programID", "baseline_plan")
            tl.set("offset", str(offs[tid]))
            phs = tl.findall("phase")
            i0, i1 = idx_map[tid]
            phs[i0].set("duration", str(int(float(phs[i0].get("duration"))) + deltas[tid]))
            phs[i1].set("duration", str(int(float(phs[i1].get("duration"))) - deltas[tid]))
    ctx.write_text("tll.xml", ET.tostring(root, encoding="unicode"))
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
