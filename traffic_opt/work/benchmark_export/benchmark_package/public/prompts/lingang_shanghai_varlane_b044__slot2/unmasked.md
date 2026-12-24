## Scenario Brief (E) — Case 67
```json
{
  "case_id": "Case_67",
  "location": "Shanghai_Lingang_CN",
  "horizon_seconds": 3600,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "MEC00009"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection 'MEC00009' (10 non-internal edges). On NB/SB approaches, lane(s) X_F_MEC00009_04_MEC00009_3, X_F_MEC00009_03_MEC00009_3 have prebuilt dual connections (to both straight and left exits) and start restricted to vClass 'custom1'. Vehicles in demand_qcrit.rou.xml carry vClasses 'custom1', 'custom2', and 'passenger' with time-varying directional turning demand over the 3600 s horizon.",
  "intersection_topology": {
    "approaches": {
      "NB": {
        "in_edge": "X_F_MEC00009_04_MEC00009",
        "num_lanes": 5,
        "dual_connection_lane": "X_F_MEC00009_04_MEC00009_3"
      },
      "SB": {
        "in_edge": "X_F_MEC00009_03_MEC00009",
        "num_lanes": 5,
        "dual_connection_lane": "X_F_MEC00009_03_MEC00009_3"
      },
      "EB": {
        "in_edge": "E_MEC00113_MEC00009",
        "num_lanes": 3
      },
      "WB": {
        "in_edge": "E3",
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
      "X_F_MEC00009_04_MEC00009_3",
      "X_F_MEC00009_03_MEC00009_3"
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
    "formula": "J_global(S) = (0.75*(cohort_travel_time/175) + 0.25*(ew_travel_time/103)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 175.0
      },
      "ew_travel_time": {
        "weight": 0.25,
        "norm_threshold": 103.0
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
        "threshold": 103.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 103) / 103)"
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
    "max_cohort_travel_time": 175.0,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 103.0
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
  "j_global": 7.5108,
  "j_global_breakdown": {
    "j_global": 7.5108,
    "j_eff": 4.8129,
    "p_guard": 2.6979,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 4.4054,
      "ew_travel_time": 0.4076
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.8071,
      "ew_travel_time_excess": 1.8908
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 1027.918,
    "threshold": 175.0
  },
  "metrics": {
    "cohort_travel_time": 1027.918,
    "am_travel_time": 1148.8685,
    "pm_travel_time": 963.0355,
    "ew_travel_time": 167.9185,
    "arrival_ratio": 0.8302
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 175.0": false,
    "arrival_ratio >= 0.99": false,
    "ew_travel_time <= 103.0": false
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
        "count": 637,
        "mean_tt_s": 743.9,
        "p90_tt_s": 1592.05
      },
      "1200-1800s": {
        "count": 629,
        "mean_tt_s": 1549.14,
        "p90_tt_s": 3600.0
      },
      "1800-2400s": {
        "count": 1176,
        "mean_tt_s": 483.15,
        "p90_tt_s": 544.81
      },
      "2400-3000s": {
        "count": 1184,
        "mean_tt_s": 1437.54,
        "p90_tt_s": 3600.0
      }
    },
    "by_movement_group": {
      "am_eb_l": {
        "count": 48,
        "mean_tt_s": 104.12,
        "p90_tt_s": 143.5,
        "unarrived": 0
      },
      "am_eb_r": {
        "count": 25,
        "mean_tt_s": 92.87,
        "p90_tt_s": 129.57,
        "unarrived": 0
      },
      "am_eb_s": {
        "count": 75,
        "mean_tt_s": 90.0,
        "p90_tt_s": 127.61,
        "unarrived": 0
      },
      "am_nb_l": {
        "count": 329,
        "mean_tt_s": 2116.4,
        "p90_tt_s": 3600.0,
        "unarrived": 92
      },
      "am_nb_r": {
        "count": 53,
        "mean_tt_s": 80.42,
        "p90_tt_s": 114.37,
        "unarrived": 0
      },
      "am_nb_s": {
        "count": 103,
        "mean_tt_s": 95.68,
        "p90_tt_s": 132.35,
        "unarrived": 0
      },
      "am_sb_l": {
        "count": 329,
        "mean_tt_s": 2069.84,
        "p90_tt_s": 3600.0,
        "unarrived": 88
      },
      "am_sb_r": {
        "count": 53,
        "mean_tt_s": 88.42,
        "p90_tt_s": 123.38,
        "unarrived": 0
      },
      "am_sb_s": {
        "count": 103,
        "mean_tt_s": 97.24,
        "p90_tt_s": 135.04,
        "unarrived": 0
      },
      "am_wb_l": {
        "count": 48,
        "mean_tt_s": 111.17,
        "p90_tt_s": 168.5,
        "unarrived": 0
      },
      "am_wb_r": {
        "count": 25,
        "mean_tt_s": 226.51,
        "p90_tt_s": 273.81,
        "unarrived": 0
      },
      "am_wb_s": {
        "count": 75,
        "mean_tt_s": 228.15,
        "p90_tt_s": 311.54,
        "unarrived": 0
      },
      "pm_eb_l": {
        "count": 48,
        "mean_tt_s": 104.9,
        "p90_tt_s": 143.5,
        "unarrived": 0
      },
      "pm_eb_r": {
        "count": 25,
        "mean_tt_s": 90.56,
        "p90_tt_s": 127.0,
        "unarrived": 0
      },
      "pm_eb_s": {
        "count": 75,
        "mean_tt_s": 90.45,
        "p90_tt_s": 128.0,
        "unarrived": 0
      },
      "pm_nb_l": {
        "count": 77,
        "mean_tt_s": 3600.0,
        "p90_tt_s": 3600.0,
        "unarrived": 77
      },
      "pm_nb_r": {
        "count": 53,
        "mean_tt_s": 82.3,
        "p90_tt_s": 113.87,
        "unarrived": 0
      },
      "pm_nb_s": {
        "count": 902,
        "mean_tt_s": 876.51,
        "p90_tt_s": 3600.0,
        "unarrived": 131
      },
      "pm_sb_l": {
        "count": 77,
        "mean_tt_s": 3600.0,
        "p90_tt_s": 3600.0,
        "unarrived": 77
      },
      "pm_sb_r": {
        "count": 53,
        "mean_tt_s": 105.23,
        "p90_tt_s": 141.72,
        "unarrived": 0
      },
      "pm_sb_s": {
        "count": 902,
        "mean_tt_s": 946.58,
        "p90_tt_s": 3600.0,
        "unarrived": 148
      },
      "pm_wb_l": {
        "count": 48,
        "mean_tt_s": 151.85,
        "p90_tt_s": 214.5,
        "unarrived": 0
      },
      "pm_wb_r": {
        "count": 25,
        "mean_tt_s": 356.72,
        "p90_tt_s": 501.0,
        "unarrived": 0
      },
      "pm_wb_s": {
        "count": 75,
        "mean_tt_s": 415.83,
        "p90_tt_s": 517.0,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 202.99,
    "mean_time_loss_s": 241.2
  },
  "wall_seconds": 12.72
}
```

### Starting `strategy.py`
```python
def build(ctx):
    links = ctx.tls_links("starting.net.xml", 'MEC00009')
    n = len(links)
    ns = set(['X_F_MEC00009_03_MEC00009', 'X_F_MEC00009_04_MEC00009'])
    vmap = {'X_F_MEC00009_04_MEC00009': 3, 'X_F_MEC00009_03_MEC00009': 3}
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
        ls = ['<tlLogic id="MEC00009" type="static" programID="' + pid + '" offset="0">']
        for grp, dur in zip(("NS_L", "NS_SR", "EW_L", "EW_SR"), splits):
            g = st(grp)
            y = "".join("y" if c == "G" else "r" for c in g)
            ls += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
        ls.append("</tlLogic>")
        return ls
    lines = ["<additional>"]
    lines += build_prog("prog_pm", (24, 32, 17, 17), False, True)
    lines += build_prog("prog_clear", (26, 30, 17, 17), True, True)
    lines += build_prog("prog_am", (30, 26, 17, 17), True, False)
    lines.append("</additional>")
    ctx.write_text("tll.xml", chr(10).join(lines))

class Controller:
    def __init__(self, env):
        self.env = env
        self.sw_perm = False
        self.sw_clear = False
        self.sw_pm = False
        self.vlanes = ['X_F_MEC00009_04_MEC00009_3', 'X_F_MEC00009_03_MEC00009_3']
    def step(self, t):
        t_sw = 0
        if t_sw is None:
            return
        st = self.env.get_signal_state('MEC00009')
        is_ar = bool(st) and all(c.lower() == "r" for c in st)
        if not self.sw_perm and t >= t_sw:
            for vl in self.vlanes:
                self.env.set_lane_permissions(vl, allowed=["custom2"])
            self.sw_perm = True
        if self.sw_perm and not self.sw_clear and is_ar:
            ph = self.env.get_signal_phase('MEC00009')
            self.env.set_signal_program('MEC00009', "prog_clear", start_phase=(ph + 1) % 12)
            self.sw_clear = True
        elif self.sw_perm and not self.sw_pm and is_ar:
            has_res = any("custom1" in self.env.get_lane_vehicle_classes(vl) for vl in self.vlanes)
            if not has_res:
                ph = self.env.get_signal_phase('MEC00009')
                self.env.set_signal_program('MEC00009', "prog_pm", start_phase=(ph + 1) % 12)
                self.sw_pm = True
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
