## Scenario Brief (E) — Case 62
```json
{
  "case_id": "Case_62",
  "location": "Shanghai_Lingang_CN",
  "horizon_seconds": 3600,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "MEC00097"
  ],
  "detectors": [],
  "physical_conditions": "Four-leg signalized urban intersection 'MEC00097' (8 non-internal edges). On NB/SB approaches, lane(s) E_MEC00096_MEC00097_3, E_MEC00098_MEC00097_3 have prebuilt dual connections (to both straight and left exits) and start restricted to vClass 'custom1'. Vehicles in demand_qcrit.rou.xml carry vClasses 'custom1', 'custom2', and 'passenger' with time-varying directional turning demand over the 3600 s horizon.",
  "intersection_topology": {
    "approaches": {
      "NB": {
        "in_edge": "E_MEC00096_MEC00097",
        "num_lanes": 5,
        "dual_connection_lane": "E_MEC00096_MEC00097_3"
      },
      "SB": {
        "in_edge": "E_MEC00098_MEC00097",
        "num_lanes": 5,
        "dual_connection_lane": "E_MEC00098_MEC00097_3"
      },
      "EB": {
        "in_edge": "X_F_MEC00097_02_MEC00097",
        "num_lanes": 5
      },
      "WB": {
        "in_edge": "E_MEC00109_MEC00097.307",
        "num_lanes": 5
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
      "E_MEC00096_MEC00097_3",
      "E_MEC00098_MEC00097_3"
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
    "formula": "J_global(S) = (0.75*(cohort_travel_time/222) + 0.25*(ew_travel_time/167)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.75,
        "norm_threshold": 222.0
      },
      "ew_travel_time": {
        "weight": 0.25,
        "norm_threshold": 167.0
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
        "threshold": 167.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 167) / 167)"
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
    "max_cohort_travel_time": 222.0,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 167.0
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
  "j_global": 3.5951,
  "j_global_breakdown": {
    "j_global": 3.5951,
    "j_eff": 3.0072,
    "p_guard": 0.5879,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 2.7786,
      "ew_travel_time": 0.2287
    },
    "guard_terms": {
      "arrival_ratio_shortfall": 0.5879
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 822.455,
    "threshold": 222.0
  },
  "metrics": {
    "cohort_travel_time": 822.4545,
    "am_travel_time": 824.5325,
    "pm_travel_time": 821.2175,
    "ew_travel_time": 152.7465,
    "arrival_ratio": 0.8736
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 222.0": false,
    "arrival_ratio >= 0.99": false,
    "ew_travel_time <= 167.0": true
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
        "count": 884,
        "mean_tt_s": 584.91,
        "p90_tt_s": 1518.69
      },
      "1200-1800s": {
        "count": 857,
        "mean_tt_s": 1077.47,
        "p90_tt_s": 3600.0
      },
      "1800-2400s": {
        "count": 1474,
        "mean_tt_s": 533.46,
        "p90_tt_s": 519.16
      },
      "2400-3000s": {
        "count": 1450,
        "mean_tt_s": 1097.62,
        "p90_tt_s": 3600.0
      }
    },
    "by_movement_group": {
      "am_eb_l": {
        "count": 66,
        "mean_tt_s": 112.49,
        "p90_tt_s": 150.81,
        "unarrived": 0
      },
      "am_eb_r": {
        "count": 46,
        "mean_tt_s": 121.32,
        "p90_tt_s": 162.73,
        "unarrived": 0
      },
      "am_eb_s": {
        "count": 120,
        "mean_tt_s": 115.14,
        "p90_tt_s": 153.43,
        "unarrived": 0
      },
      "am_nb_l": {
        "count": 336,
        "mean_tt_s": 1918.91,
        "p90_tt_s": 3600.0,
        "unarrived": 67
      },
      "am_nb_r": {
        "count": 50,
        "mean_tt_s": 123.68,
        "p90_tt_s": 162.83,
        "unarrived": 0
      },
      "am_nb_s": {
        "count": 233,
        "mean_tt_s": 118.32,
        "p90_tt_s": 156.99,
        "unarrived": 0
      },
      "am_sb_l": {
        "count": 332,
        "mean_tt_s": 2032.34,
        "p90_tt_s": 3600.0,
        "unarrived": 77
      },
      "am_sb_r": {
        "count": 53,
        "mean_tt_s": 90.48,
        "p90_tt_s": 121.33,
        "unarrived": 0
      },
      "am_sb_s": {
        "count": 221,
        "mean_tt_s": 117.84,
        "p90_tt_s": 153.44,
        "unarrived": 0
      },
      "am_wb_l": {
        "count": 117,
        "mean_tt_s": 118.26,
        "p90_tt_s": 156.98,
        "unarrived": 0
      },
      "am_wb_r": {
        "count": 47,
        "mean_tt_s": 95.89,
        "p90_tt_s": 134.61,
        "unarrived": 0
      },
      "am_wb_s": {
        "count": 120,
        "mean_tt_s": 93.45,
        "p90_tt_s": 133.64,
        "unarrived": 0
      },
      "pm_eb_l": {
        "count": 104,
        "mean_tt_s": 296.95,
        "p90_tt_s": 431.43,
        "unarrived": 0
      },
      "pm_eb_r": {
        "count": 52,
        "mean_tt_s": 122.05,
        "p90_tt_s": 158.08,
        "unarrived": 0
      },
      "pm_eb_s": {
        "count": 186,
        "mean_tt_s": 219.05,
        "p90_tt_s": 321.09,
        "unarrived": 0
      },
      "pm_nb_l": {
        "count": 135,
        "mean_tt_s": 3600.0,
        "p90_tt_s": 3600.0,
        "unarrived": 135
      },
      "pm_nb_r": {
        "count": 53,
        "mean_tt_s": 137.01,
        "p90_tt_s": 182.92,
        "unarrived": 0
      },
      "pm_nb_s": {
        "count": 921,
        "mean_tt_s": 801.77,
        "p90_tt_s": 3600.0,
        "unarrived": 113
      },
      "pm_sb_l": {
        "count": 138,
        "mean_tt_s": 3600.0,
        "p90_tt_s": 3600.0,
        "unarrived": 138
      },
      "pm_sb_r": {
        "count": 56,
        "mean_tt_s": 89.44,
        "p90_tt_s": 123.09,
        "unarrived": 0
      },
      "pm_sb_s": {
        "count": 893,
        "mean_tt_s": 570.47,
        "p90_tt_s": 619.15,
        "unarrived": 53
      },
      "pm_wb_l": {
        "count": 155,
        "mean_tt_s": 125.24,
        "p90_tt_s": 162.74,
        "unarrived": 0
      },
      "pm_wb_r": {
        "count": 50,
        "mean_tt_s": 95.08,
        "p90_tt_s": 136.34,
        "unarrived": 0
      },
      "pm_wb_s": {
        "count": 181,
        "mean_tt_s": 181.25,
        "p90_tt_s": 278.23,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 131.6,
    "mean_time_loss_s": 215.51
  },
  "wall_seconds": 8.8
}
```

### Starting `strategy.py`
```python
def build(ctx):
    ctx.write_text("tll.xml", '<additional><tlLogic id="MEC00097" type="static" programID="prog_clear" offset="0">\n        <phase duration="28" state="rrrrrrrrrrGGrrrrrrrrrGG" />\n        <phase duration="3" state="rrrrrrrrrryyrrrrrrrrryy" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="32" state="rrrrrrGGGGrrrrrrrGGGGrr" />\n        <phase duration="3" state="rrrrrryyyyrrrrrrryyyyrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="rrrGGGrrrrrrrrrrGrrrrrr" />\n        <phase duration="3" state="rrryyyrrrrrrrrrryrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="GGGrrrrrrrrrGGGGrrrrrrr" />\n        <phase duration="3" state="yyyrrrrrrrrryyyyrrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n    </tlLogic>\n    <tlLogic id="MEC00097" type="static" programID="prog_pm" offset="0">\n        <phase duration="26" state="rrrrrrrrrrrGrrrrrrrrrrG" />\n        <phase duration="3" state="rrrrrrrrrrryrrrrrrrrrry" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="34" state="rrrrrrGGGGrrrrrrrGGGGrr" />\n        <phase duration="3" state="rrrrrryyyyrrrrrrryyyyrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="rrrGGGrrrrrrrrrrGrrrrrr" />\n        <phase duration="3" state="rrryyyrrrrrrrrrryrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="GGGrrrrrrrrrGGGGrrrrrrr" />\n        <phase duration="3" state="yyyrrrrrrrrryyyyrrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n    </tlLogic>\n<tlLogic id="MEC00097" type="static" programID="prog_am" offset="0">\n        <phase duration="32" state="rrrrrrrrrrGGrrrrrrrrrGG" />\n        <phase duration="3" state="rrrrrrrrrryyrrrrrrrrryy" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="28" state="rrrrrrGGGrrrrrrrrGGGrrr" />\n        <phase duration="3" state="rrrrrryyyrrrrrrrryyyrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="rrrGGGrrrrrrrrrrGrrrrrr" />\n        <phase duration="3" state="rrryyyrrrrrrrrrryrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="GGGrrrrrrrrrGGGGrrrrrrr" />\n        <phase duration="3" state="yyyrrrrrrrrryyyyrrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n    </tlLogic>\n    </additional>')

class Controller:
    def __init__(self, env):
        self.env = env
        self.sw_perm = False
        self.sw_clear = False
        self.sw_pm = False
        self.vlanes = ["E_MEC00096_MEC00097_3", "E_MEC00098_MEC00097_3"]

    def step(self, t):
        t_sw = 0
        st = self.env.get_signal_state("MEC00097")
        is_ar = bool(st) and all(c.lower() == "r" for c in st)
        if not self.sw_perm and t >= t_sw:
            for vl in self.vlanes:
                self.env.set_lane_permissions(vl, allowed=["custom2"])
            self.sw_perm = True
        if self.sw_perm and not self.sw_clear and is_ar:
            ph = self.env.get_signal_phase("MEC00097")
            self.env.set_signal_program("MEC00097", "prog_clear", start_phase=(ph + 1) % 12)
            self.sw_clear = True
        elif self.sw_perm and not self.sw_pm and is_ar:
            has_res = any("custom1" in self.env.get_lane_vehicle_classes(vl) for vl in self.vlanes)
            if not has_res:
                ph = self.env.get_signal_phase("MEC00097")
                self.env.set_signal_program("MEC00097", "prog_pm", start_phase=(ph + 1) % 12)
                self.sw_pm = True
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
