## Scenario Brief (E) — Case 75
```json
{
  "case_id": "Case_75",
  "location": "Madrid_ES",
  "horizon_seconds": 3600,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "GS_cluster_1505106056_29802999"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection 'GS_cluster_1505106056_29802999' (16 non-internal edges). On NB/SB approaches, lane(s) 367214520#3_1, 934394519#0_1 have prebuilt dual connections (to both straight and left exits) and start restricted to vClass 'custom1'. Vehicles in demand_qcrit.rou.xml carry vClasses 'custom1', 'custom2', and 'passenger' with time-varying directional turning demand over the 3600 s horizon.",
  "intersection_topology": {
    "approaches": {
      "NB": {
        "in_edge": "367214520#3",
        "num_lanes": 3,
        "dual_connection_lane": "367214520#3_1"
      },
      "SB": {
        "in_edge": "934394519#0",
        "num_lanes": 3,
        "dual_connection_lane": "934394519#0_1"
      },
      "EB": {
        "in_edge": "-367214633#2",
        "num_lanes": 3
      },
      "WB": {
        "in_edge": "417988258#0",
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
      "367214520#3_1",
      "934394519#0_1"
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
    "formula": "J_global(S) = (0.75*(cohort_travel_time/170.2) + 0.25*(ew_travel_time/100.8)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 170.2
      },
      "ew_travel_time": {
        "weight": 0.25,
        "norm_threshold": 100.8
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
        "threshold": 100.8,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 100.8) / 100.8)"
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
    "max_cohort_travel_time": 170.2,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 100.8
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
  "j_global": 1.9093,
  "j_global_breakdown": {
    "j_global": 1.9093,
    "j_eff": 1.8497,
    "p_guard": 0.0596,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 1.6322,
      "ew_travel_time": 0.2175
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.0596
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 370.396,
    "threshold": 170.2
  },
  "metrics": {
    "cohort_travel_time": 370.396,
    "am_travel_time": 427.37,
    "pm_travel_time": 312.983,
    "ew_travel_time": 87.716,
    "arrival_ratio": 0.9782
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 170.2": false,
    "arrival_ratio >= 0.99": false,
    "ew_travel_time <= 100.8": true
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
        "count": 520,
        "mean_tt_s": 288.6,
        "p90_tt_s": 712.74
      },
      "1200-1800s": {
        "count": 528,
        "mean_tt_s": 567.35,
        "p90_tt_s": 1320.68
      },
      "1800-2400s": {
        "count": 518,
        "mean_tt_s": 215.35,
        "p90_tt_s": 1184.37
      },
      "2400-3000s": {
        "count": 522,
        "mean_tt_s": 420.22,
        "p90_tt_s": 1099.98
      }
    },
    "by_movement_group": {
      "am_eb_l": {
        "count": 38,
        "mean_tt_s": 83.26,
        "p90_tt_s": 124.0,
        "unarrived": 0
      },
      "am_eb_r": {
        "count": 18,
        "mean_tt_s": 86.0,
        "p90_tt_s": 125.0,
        "unarrived": 0
      },
      "am_eb_s": {
        "count": 53,
        "mean_tt_s": 90.23,
        "p90_tt_s": 128.25,
        "unarrived": 0
      },
      "am_nb_l": {
        "count": 243,
        "mean_tt_s": 854.7,
        "p90_tt_s": 1344.55,
        "unarrived": 0
      },
      "am_nb_r": {
        "count": 29,
        "mean_tt_s": 74.91,
        "p90_tt_s": 104.55,
        "unarrived": 0
      },
      "am_nb_s": {
        "count": 143,
        "mean_tt_s": 70.63,
        "p90_tt_s": 105.84,
        "unarrived": 0
      },
      "am_sb_l": {
        "count": 243,
        "mean_tt_s": 824.98,
        "p90_tt_s": 1310.03,
        "unarrived": 0
      },
      "am_sb_r": {
        "count": 29,
        "mean_tt_s": 70.18,
        "p90_tt_s": 107.09,
        "unarrived": 0
      },
      "am_sb_s": {
        "count": 143,
        "mean_tt_s": 61.09,
        "p90_tt_s": 95.47,
        "unarrived": 0
      },
      "am_wb_l": {
        "count": 38,
        "mean_tt_s": 81.05,
        "p90_tt_s": 124.0,
        "unarrived": 0
      },
      "am_wb_r": {
        "count": 18,
        "mean_tt_s": 83.56,
        "p90_tt_s": 122.67,
        "unarrived": 0
      },
      "am_wb_s": {
        "count": 53,
        "mean_tt_s": 82.06,
        "p90_tt_s": 119.25,
        "unarrived": 0
      },
      "pm_eb_l": {
        "count": 38,
        "mean_tt_s": 84.34,
        "p90_tt_s": 120.84,
        "unarrived": 0
      },
      "pm_eb_r": {
        "count": 18,
        "mean_tt_s": 83.94,
        "p90_tt_s": 117.33,
        "unarrived": 0
      },
      "pm_eb_s": {
        "count": 54,
        "mean_tt_s": 100.56,
        "p90_tt_s": 140.78,
        "unarrived": 0
      },
      "pm_nb_l": {
        "count": 59,
        "mean_tt_s": 2227.04,
        "p90_tt_s": 3600.0,
        "unarrived": 24
      },
      "pm_nb_r": {
        "count": 29,
        "mean_tt_s": 76.76,
        "p90_tt_s": 108.41,
        "unarrived": 0
      },
      "pm_nb_s": {
        "count": 322,
        "mean_tt_s": 76.11,
        "p90_tt_s": 106.11,
        "unarrived": 0
      },
      "pm_sb_l": {
        "count": 59,
        "mean_tt_s": 2167.79,
        "p90_tt_s": 3600.0,
        "unarrived": 23
      },
      "pm_sb_r": {
        "count": 29,
        "mean_tt_s": 79.34,
        "p90_tt_s": 109.31,
        "unarrived": 0
      },
      "pm_sb_s": {
        "count": 322,
        "mean_tt_s": 69.86,
        "p90_tt_s": 100.58,
        "unarrived": 0
      },
      "pm_wb_l": {
        "count": 38,
        "mean_tt_s": 76.95,
        "p90_tt_s": 117.68,
        "unarrived": 0
      },
      "pm_wb_r": {
        "count": 18,
        "mean_tt_s": 87.33,
        "p90_tt_s": 117.0,
        "unarrived": 0
      },
      "pm_wb_s": {
        "count": 54,
        "mean_tt_s": 100.85,
        "p90_tt_s": 139.11,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 137.53,
    "mean_time_loss_s": 126.0
  },
  "wall_seconds": 16.42
}
```

### Starting `strategy.py`
```python
def build(ctx):
    links = ctx.tls_links("starting.net.xml", 'GS_cluster_1505106056_29802999')
    n = len(links)
    ns = set(['367214520#3', '934394519#0'])
    vmap = {'367214520#3': 1, '934394519#0': 1}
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
        ls = ['<tlLogic id="GS_cluster_1505106056_29802999" type="static" programID="' + pid + '" offset="0">']
        for grp, dur in zip(("NS_L", "NS_SR", "EW_L", "EW_SR"), splits):
            g = st(grp)
            y = "".join("y" if c == "G" else "r" for c in g)
            ls += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
        ls.append("</tlLogic>")
        return ls
    lines = ["<additional>"]
    lines += build_prog("prog_pm", (24, 36, 15, 15), False, True)
    lines += build_prog("prog_clear", (28, 32, 15, 15), True, True)
    lines += build_prog("prog_am", (32, 28, 15, 15), True, False)
    lines.append("</additional>")
    ctx.write_text("tll.xml", chr(10).join(lines))

class Controller:
    def __init__(self, env):
        self.env = env
        self.sw_perm = False
        self.sw_clear = False
        self.sw_pm = False
        self.vlanes = ['367214520#3_1', '934394519#0_1']
    def step(self, t):
        t_sw = 460
        if t_sw is None:
            return
        st = self.env.get_signal_state('GS_cluster_1505106056_29802999')
        is_ar = bool(st) and all(c.lower() == "r" for c in st)
        if not self.sw_perm and t >= t_sw:
            for vl in self.vlanes:
                self.env.set_lane_permissions(vl, allowed=["custom2"])
            self.sw_perm = True
        if self.sw_perm and not self.sw_clear and is_ar:
            ph = self.env.get_signal_phase('GS_cluster_1505106056_29802999')
            self.env.set_signal_program('GS_cluster_1505106056_29802999', "prog_clear", start_phase=(ph + 1) % 12)
            self.sw_clear = True
        elif self.sw_perm and not self.sw_pm and is_ar:
            has_res = any("custom1" in self.env.get_lane_vehicle_classes(vl) for vl in self.vlanes)
            if not has_res:
                ph = self.env.get_signal_phase('GS_cluster_1505106056_29802999')
                self.env.set_signal_program('GS_cluster_1505106056_29802999', "prog_pm", start_phase=(ph + 1) % 12)
                self.sw_pm = True
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
