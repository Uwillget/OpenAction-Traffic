## Scenario Brief (E) — Case 51
```json
{
  "case_id": "Case_51",
  "location": "Shanghai_Lingang_CN",
  "horizon_seconds": 3000,
  "public_inputs": [
    "base_network.net.xml",
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "MEC00001"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection 'MEC00001' (9 non-internal edges). Approach geometry, exit lane counts, baseline connectivity/timing, and 3000 s demand are provided in the public inputs.",
  "intersection_topology": {
    "approaches": {
      "EB": {
        "in_edge": "X_F_MEC00001_02_MEC00001",
        "num_lanes": 5,
        "right_edge": "E_MEC00001_MEC00012",
        "straight_edge": "E_MEC00001_C_76_1_N",
        "left_edge": "E_MEC00001_MEC00011"
      },
      "WB": {
        "in_edge": "E_C_76_1_S_MEC00001",
        "num_lanes": 5,
        "right_edge": "E_MEC00001_MEC00011",
        "straight_edge": "X_MEC00001_F_MEC00001_01",
        "left_edge": "E_MEC00001_MEC00012"
      },
      "NB": {
        "in_edge": "E_MEC00011_MEC00001",
        "num_lanes": 4,
        "right_edge": "X_MEC00001_F_MEC00001_01",
        "straight_edge": "E_MEC00001_MEC00012",
        "left_edge": "E_MEC00001_C_76_1_N"
      },
      "SB": {
        "in_edge": "E_MEC00012_MEC00001",
        "num_lanes": 5,
        "right_edge": "E_MEC00001_C_76_1_N",
        "straight_edge": "E_MEC00001_MEC00011",
        "left_edge": "X_MEC00001_F_MEC00001_01"
      }
    },
    "exit_lane_counts": {
      "E_MEC00001_C_76_1_N": 4,
      "E_MEC00001_MEC00011": 4,
      "E_MEC00001_MEC00012": 4,
      "X_MEC00001_F_MEC00001_01": 4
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
    "formula": "J_global(S) = (0.75*(cohort_travel_time/115.6) + 0.25*(ns_travel_time/102.5)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 115.6
      },
      "ns_travel_time": {
        "weight": 0.25,
        "norm_threshold": 102.5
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
        "threshold": 102.5,
        "alpha": 3.0,
        "term": "3 * max(0, (ns_travel_time - 102.5) / 102.5)"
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
    "max_cohort_travel_time": 115.6,
    "min_arrival_ratio": 0.99,
    "max_ns_travel_time": 102.5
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
  "j_global": 3.7001,
  "j_global_breakdown": {
    "j_global": 3.7001,
    "j_eff": 3.3496,
    "p_guard": 0.3505,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 3.1467,
      "ns_travel_time": 0.203
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.3505
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 485.006,
    "threshold": 115.6
  },
  "metrics": {
    "cohort_travel_time": 485.006,
    "ew_travel_time": 636.1955,
    "ns_travel_time": 83.216,
    "arrival_ratio": 0.9206
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 115.6": false,
    "arrival_ratio >= 0.99": false,
    "ns_travel_time <= 102.5": true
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
        "count": 354,
        "mean_tt_s": 175.41,
        "p90_tt_s": 294.22
      },
      "900-1200s": {
        "count": 352,
        "mean_tt_s": 219.3,
        "p90_tt_s": 405.13
      },
      "1200-1500s": {
        "count": 362,
        "mean_tt_s": 271.32,
        "p90_tt_s": 543.73
      },
      "1500-1800s": {
        "count": 354,
        "mean_tt_s": 356.12,
        "p90_tt_s": 801.22
      },
      "1800-2100s": {
        "count": 360,
        "mean_tt_s": 554.49,
        "p90_tt_s": 1036.18
      },
      "2100-2400s": {
        "count": 354,
        "mean_tt_s": 1219.63,
        "p90_tt_s": 3000.0
      }
    },
    "by_movement_group": {
      "eb_l": {
        "count": 500,
        "mean_tt_s": 915.84,
        "p90_tt_s": 3000.0,
        "unarrived": 83
      },
      "eb_r": {
        "count": 68,
        "mean_tt_s": 90.92,
        "p90_tt_s": 129.6,
        "unarrived": 0
      },
      "eb_s": {
        "count": 208,
        "mean_tt_s": 81.05,
        "p90_tt_s": 118.92,
        "unarrived": 0
      },
      "nb_l": {
        "count": 120,
        "mean_tt_s": 74.74,
        "p90_tt_s": 111.5,
        "unarrived": 0
      },
      "nb_r": {
        "count": 56,
        "mean_tt_s": 88.16,
        "p90_tt_s": 127.0,
        "unarrived": 0
      },
      "nb_s": {
        "count": 116,
        "mean_tt_s": 83.37,
        "p90_tt_s": 122.65,
        "unarrived": 0
      },
      "sb_l": {
        "count": 120,
        "mean_tt_s": 96.58,
        "p90_tt_s": 133.5,
        "unarrived": 0
      },
      "sb_r": {
        "count": 56,
        "mean_tt_s": 68.3,
        "p90_tt_s": 107.0,
        "unarrived": 0
      },
      "sb_s": {
        "count": 116,
        "mean_tt_s": 83.36,
        "p90_tt_s": 124.23,
        "unarrived": 0
      },
      "wb_l": {
        "count": 500,
        "mean_tt_s": 859.99,
        "p90_tt_s": 3000.0,
        "unarrived": 74
      },
      "wb_r": {
        "count": 68,
        "mean_tt_s": 117.91,
        "p90_tt_s": 156.3,
        "unarrived": 0
      },
      "wb_s": {
        "count": 208,
        "mean_tt_s": 131.26,
        "p90_tt_s": 169.55,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 11.72,
    "mean_time_loss_s": 195.11
  },
  "wall_seconds": 7.3
}
```

### Starting `strategy.py`
```python
def build(ctx):
    con = '<connections>\n    <delete from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00012"/>\n    <delete from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_C_76_1_N"/>\n    <delete from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00011"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00012" fromLane="0" toLane="0"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_C_76_1_N" fromLane="1" toLane="0"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_C_76_1_N" fromLane="2" toLane="1"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00011" fromLane="3" toLane="2"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00011" fromLane="4" toLane="3"/>\n    <delete from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00011"/>\n    <delete from="E_C_76_1_S_MEC00001" to="X_MEC00001_F_MEC00001_01"/>\n    <delete from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00012"/>\n    <connection from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00011" fromLane="0" toLane="0"/>\n    <connection from="E_C_76_1_S_MEC00001" to="X_MEC00001_F_MEC00001_01" fromLane="1" toLane="0"/>\n    <connection from="E_C_76_1_S_MEC00001" to="X_MEC00001_F_MEC00001_01" fromLane="2" toLane="1"/>\n    <connection from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00012" fromLane="3" toLane="2"/>\n    <connection from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00012" fromLane="4" toLane="3"/>\n    <delete from="E_MEC00011_MEC00001" to="X_MEC00001_F_MEC00001_01"/>\n    <delete from="E_MEC00011_MEC00001" to="E_MEC00001_MEC00012"/>\n    <delete from="E_MEC00011_MEC00001" to="E_MEC00001_C_76_1_N"/>\n    <connection from="E_MEC00011_MEC00001" to="X_MEC00001_F_MEC00001_01" fromLane="0" toLane="0"/>\n    <connection from="E_MEC00011_MEC00001" to="E_MEC00001_MEC00012" fromLane="1" toLane="0"/>\n    <connection from="E_MEC00011_MEC00001" to="E_MEC00001_MEC00012" fromLane="2" toLane="1"/>\n    <connection from="E_MEC00011_MEC00001" to="E_MEC00001_C_76_1_N" fromLane="3" toLane="3"/>\n    <delete from="E_MEC00012_MEC00001" to="E_MEC00001_C_76_1_N"/>\n    <delete from="E_MEC00012_MEC00001" to="E_MEC00001_MEC00011"/>\n    <delete from="E_MEC00012_MEC00001" to="X_MEC00001_F_MEC00001_01"/>\n    <connection from="E_MEC00012_MEC00001" to="E_MEC00001_C_76_1_N" fromLane="0" toLane="0"/>\n    <connection from="E_MEC00012_MEC00001" to="E_MEC00001_MEC00011" fromLane="1" toLane="0"/>\n    <connection from="E_MEC00012_MEC00001" to="E_MEC00001_MEC00011" fromLane="2" toLane="1"/>\n    <connection from="E_MEC00012_MEC00001" to="E_MEC00001_MEC00011" fromLane="3" toLane="2"/>\n    <connection from="E_MEC00012_MEC00001" to="X_MEC00001_F_MEC00001_01" fromLane="4" toLane="3"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", 'MEC00001')
    n = len(links)
    ew = set(['E_C_76_1_S_MEC00001', 'X_F_MEC00001_02_MEC00001'])
    def st(grp):
        out = []
        for lk in links:
            d = lk["dir"].lower()
            is_ew = lk["from"] in ew
            if grp == "EW_L" and is_ew and d == "l": out.append("G")
            elif grp == "EW_SR" and is_ew and d in ("s", "r"): out.append("G")
            elif grp == "NS_L" and (not is_ew) and d == "l": out.append("G")
            elif grp == "NS_SR" and (not is_ew) and d in ("s", "r"): out.append("G")
            else: out.append("r")
        return "".join(out)
    ar = "r" * n
    lines = ["<additional>", '<tlLogic id="MEC00001" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 24), ("EW_SR", 23), ("NS_L", 21), ("NS_SR", 22)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
