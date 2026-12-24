## Scenario Brief (E) — Case 03
```json
{
  "case_id": "Case_03",
  "location": "Luxembourg_LU",
  "horizon_seconds": 3600,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "-26640"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection '-26640' (12 non-internal edges). On NB/SB approaches, lane(s) -31496#9_1, --31496#10_1 have prebuilt dual connections (to both straight and left exits) and start restricted to vClass 'custom1'. Vehicles in demand_qcrit.rou.xml carry vClasses 'custom1', 'custom2', and 'passenger' with time-varying directional turning demand over the 3600 s horizon.",
  "intersection_topology": {
    "approaches": {
      "NB": {
        "in_edge": "-31496#9",
        "num_lanes": 3,
        "dual_connection_lane": "-31496#9_1"
      },
      "SB": {
        "in_edge": "--31496#10",
        "num_lanes": 3,
        "dual_connection_lane": "--31496#10_1"
      },
      "EB": {
        "in_edge": "--32776#9",
        "num_lanes": 2
      },
      "WB": {
        "in_edge": "-32776#8",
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
      "-31496#9_1",
      "--31496#10_1"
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
    "formula": "J_global(S) = (0.75*(cohort_travel_time/88) + 0.25*(ew_travel_time/99)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 88.0
      },
      "ew_travel_time": {
        "weight": 0.25,
        "norm_threshold": 99.0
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
        "threshold": 99.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 99) / 99)"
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
    "max_cohort_travel_time": 88.0,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 99.0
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
  "j_global": 67.726,
  "j_global_breakdown": {
    "j_global": 67.726,
    "j_eff": 6.0923,
    "p_guard": 1.6337,
    "p_safe": 60.0,
    "eff_terms": {
      "cohort_travel_time": 5.7575,
      "ew_travel_time": 0.3348
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.6162,
      "ew_travel_time_excess": 1.0175
    },
    "safe_terms": {
      "teleports": 60.0
    },
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 675.552,
    "threshold": 88.0
  },
  "metrics": {
    "cohort_travel_time": 675.5515,
    "am_travel_time": 104.008,
    "pm_travel_time": 1128.3545,
    "ew_travel_time": 132.578,
    "arrival_ratio": 0.868
  },
  "threshold_checks": {
    "safety_zero": false,
    "cohort_travel_time <= 88.0": false,
    "arrival_ratio >= 0.99": false,
    "ew_travel_time <= 99.0": false
  },
  "thresholds_pass": false,
  "safety": {
    "teleports": 40,
    "collisions": 0,
    "emergency_stops": 0,
    "emergency_braking": 0
  },
  "safety_pass": false,
  "diagnostics": {
    "by_time_slice": {
      "600-1200s": {
        "count": 398,
        "mean_tt_s": 101.2,
        "p90_tt_s": 144.43
      },
      "1200-1800s": {
        "count": 399,
        "mean_tt_s": 106.07,
        "p90_tt_s": 169.91
      },
      "1800-2400s": {
        "count": 499,
        "mean_tt_s": 350.96,
        "p90_tt_s": 748.75
      },
      "2400-3000s": {
        "count": 507,
        "mean_tt_s": 1882.22,
        "p90_tt_s": 3600.0
      }
    },
    "by_movement_group": {
      "am_eb_l": {
        "count": 36,
        "mean_tt_s": 93.03,
        "p90_tt_s": 132.33,
        "unarrived": 0
      },
      "am_eb_r": {
        "count": 23,
        "mean_tt_s": 133.47,
        "p90_tt_s": 170.0,
        "unarrived": 0
      },
      "am_eb_s": {
        "count": 71,
        "mean_tt_s": 147.13,
        "p90_tt_s": 189.0,
        "unarrived": 0
      },
      "am_nb_l": {
        "count": 153,
        "mean_tt_s": 107.83,
        "p90_tt_s": 177.15,
        "unarrived": 0
      },
      "am_nb_r": {
        "count": 29,
        "mean_tt_s": 80.91,
        "p90_tt_s": 113.55,
        "unarrived": 0
      },
      "am_nb_s": {
        "count": 86,
        "mean_tt_s": 82.72,
        "p90_tt_s": 116.72,
        "unarrived": 0
      },
      "am_sb_l": {
        "count": 154,
        "mean_tt_s": 102.41,
        "p90_tt_s": 186.15,
        "unarrived": 0
      },
      "am_sb_r": {
        "count": 29,
        "mean_tt_s": 82.84,
        "p90_tt_s": 114.09,
        "unarrived": 0
      },
      "am_sb_s": {
        "count": 86,
        "mean_tt_s": 87.78,
        "p90_tt_s": 122.65,
        "unarrived": 0
      },
      "am_wb_l": {
        "count": 36,
        "mean_tt_s": 85.19,
        "p90_tt_s": 123.0,
        "unarrived": 0
      },
      "am_wb_r": {
        "count": 23,
        "mean_tt_s": 110.25,
        "p90_tt_s": 141.43,
        "unarrived": 0
      },
      "am_wb_s": {
        "count": 71,
        "mean_tt_s": 118.99,
        "p90_tt_s": 159.4,
        "unarrived": 0
      },
      "pm_eb_l": {
        "count": 36,
        "mean_tt_s": 87.78,
        "p90_tt_s": 125.67,
        "unarrived": 0
      },
      "pm_eb_r": {
        "count": 24,
        "mean_tt_s": 178.71,
        "p90_tt_s": 215.0,
        "unarrived": 0
      },
      "pm_eb_s": {
        "count": 71,
        "mean_tt_s": 190.34,
        "p90_tt_s": 228.41,
        "unarrived": 0
      },
      "pm_nb_l": {
        "count": 57,
        "mean_tt_s": 84.72,
        "p90_tt_s": 112.74,
        "unarrived": 0
      },
      "pm_nb_r": {
        "count": 29,
        "mean_tt_s": 1722.19,
        "p90_tt_s": 3600.0,
        "unarrived": 11
      },
      "pm_nb_s": {
        "count": 286,
        "mean_tt_s": 1704.66,
        "p90_tt_s": 3600.0,
        "unarrived": 106
      },
      "pm_sb_l": {
        "count": 57,
        "mean_tt_s": 83.95,
        "p90_tt_s": 111.74,
        "unarrived": 0
      },
      "pm_sb_r": {
        "count": 29,
        "mean_tt_s": 1722.95,
        "p90_tt_s": 3600.0,
        "unarrived": 11
      },
      "pm_sb_s": {
        "count": 286,
        "mean_tt_s": 1725.73,
        "p90_tt_s": 3600.0,
        "unarrived": 108
      },
      "pm_wb_l": {
        "count": 36,
        "mean_tt_s": 82.06,
        "p90_tt_s": 118.67,
        "unarrived": 0
      },
      "pm_wb_r": {
        "count": 24,
        "mean_tt_s": 159.75,
        "p90_tt_s": 195.0,
        "unarrived": 0
      },
      "pm_wb_s": {
        "count": 71,
        "mean_tt_s": 155.63,
        "p90_tt_s": 199.2,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 69.77,
    "mean_time_loss_s": 122.43
  },
  "wall_seconds": 7.35
}
```

### Starting `strategy.py`
```python
def build(ctx):
    links = ctx.tls_links("starting.net.xml", '-26640')
    n = len(links)
    ns = set(['--31496#10', '-31496#9'])
    vmap = {'-31496#9': 1, '--31496#10': 1}
    def build_prog(pid, splits, var_left, var_thru):
        def st(grp):
            out = []
            for lk in links:
                fe = lk["from"]
                is_ns = fe in ns
                d = lk["dir"].lower()
                fl = lk["fromLane"]
                if is_ns and fl == vmap.get(fe, -1):
                    if grp == "NS_L" and d == "l" and var_left: out.append("G")
                    elif grp == "NS_SR" and d in ("s", "r") and var_thru: out.append("G")
                    else: out.append("r")
                elif grp == "NS_L" and is_ns and d == "l": out.append("G")
                elif grp == "NS_SR" and is_ns and d in ("s", "r"): out.append("G")
                elif grp == "EW_L" and (not is_ns) and d == "l": out.append("G")
                elif grp == "EW_SR" and (not is_ns) and d in ("s", "r"): out.append("G")
                else: out.append("r")
            return "".join(out)
        ar = "r" * n
        ls = ['<tlLogic id="-26640" type="static" programID="' + pid + '" offset="0">']
        for grp, dur in zip(("NS_L", "NS_SR", "EW_L", "EW_SR"), splits):
            g = st(grp)
            y = "".join("y" if c == "G" else "r" for c in g)
            ls += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
        ls.append("</tlLogic>")
        return ls
    lines = ["<additional>"]
    lines += build_prog("prog_pm", (30, 26, 17, 17), False, False)
    lines += build_prog("prog_clear", (30, 26, 17, 17), False, False)
    lines += build_prog("prog_am", (30, 26, 17, 17), False, False)
    lines.append("</additional>")
    ctx.write_text("tll.xml", chr(10).join(lines))
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
