## Scenario Brief (E) — Case 44
```json
{
  "case_id": "Case_44",
  "location": "Madrid_ES",
  "horizon_seconds": 900,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "28096828",
    "28096832"
  ],
  "detectors": [],
  "physical_conditions": "Real urban arterial subnetwork with 16 non-internal edges and 2 controllable signalized junctions (28096828, 28096832). 685 vehicles travel through the network over the 900 s horizon under demand_qcrit.rou.xml.",
  "fixed_engineering_conditions": {
    "cycle_seconds": 90,
    "min_green_seconds": 10,
    "adjustable_phase_indices_by_tls": {
      "28096828": [
        0,
        3
      ],
      "28096832": [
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
        "28096828",
        "28096832"
      ],
      "phase_pairs": {
        "28096828": [
          0,
          3
        ],
        "28096832": [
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
    "formula": "J_global(S) = (1.00*(cost_per_vehicle_seconds/41.2)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cost_per_vehicle_seconds": {
        "weight": 1.0,
        "norm_threshold": 41.2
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
    "max_cost_per_vehicle_seconds": 41.2,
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
  "j_global": 4.6082,
  "j_global_breakdown": {
    "j_global": 4.6082,
    "j_eff": 4.1579,
    "p_guard": 0.4503,
    "p_safe": 0.0,
    "eff_terms": {
      "cost_per_vehicle_seconds": 4.1579
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.4503
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cost_per_vehicle_seconds",
    "value": 171.306,
    "threshold": 41.2
  },
  "metrics": {
    "cost_per_vehicle_seconds": 171.306,
    "arrival_ratio": 0.8963
  },
  "threshold_checks": {
    "safety_zero": true,
    "cost_per_vehicle_seconds <= 41.2": false,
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
        "count": 155,
        "mean_tt_s": 98.93,
        "p90_tt_s": 163.4
      },
      "150-300s": {
        "count": 156,
        "mean_tt_s": 145.12,
        "p90_tt_s": 348.9
      },
      "300-450s": {
        "count": 155,
        "mean_tt_s": 217.08,
        "p90_tt_s": 533.34
      },
      "450-600s": {
        "count": 156,
        "mean_tt_s": 284.95,
        "p90_tt_s": 900.0
      },
      "600-750s": {
        "count": 63,
        "mean_tt_s": 291.71,
        "p90_tt_s": 900.0
      }
    },
    "by_movement_group": {
      "orig_-320844404#1": {
        "count": 286,
        "mean_tt_s": 76.7,
        "p90_tt_s": 93.54,
        "unarrived": 0
      },
      "orig_1253915892#0": {
        "count": 62,
        "mean_tt_s": 467.24,
        "p90_tt_s": 900.0,
        "unarrived": 21
      },
      "orig_208134359#1": {
        "count": 106,
        "mean_tt_s": 586.11,
        "p90_tt_s": 900.0,
        "unarrived": 49
      },
      "orig_4645470#0": {
        "count": 231,
        "mean_tt_s": 92.72,
        "p90_tt_s": 106.29,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 1.12,
    "mean_time_loss_s": 64.18
  },
  "wall_seconds": 2.23
}
```

### Starting `strategy.py`
```python
import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    deltas = {'28096828': 30, '28096832': 25}
    offs = {'28096828': 0, '28096832': 45}
    idx_map = {'28096828': (0, 3), '28096832': (0, 3)}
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
