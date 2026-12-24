## Scenario Brief (E) — Case 50
```json
{
  "case_id": "Case_50",
  "location": "Phoenix_US",
  "horizon_seconds": 2850,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "cluster_1307391566_41610835"
  ],
  "detectors": [
    "e2_mid_L1",
    "e2_mid_L2"
  ],
  "physical_conditions": "Two-junction urban arterial corridor (22 non-internal edges): upstream junction 'cluster_1307391566_41610835' is controllable, while downstream junction 'cluster_1307391606_41610831' is exogenous and not controllable. Intermediate link '5600967#6' connects them and is instrumented with lane-area detectors (e2_mid_L1, e2_mid_L2) reporting occupancy in percent [0, 100]. During the 2850 s horizon, downstream junction 'cluster_1307391606_41610831' experiences a transient capacity bottleneck accompanied by a cross-street/arterial demand regime shift. IMPORTANT: demand_qcrit.rou.xml and calibration runs show only ONE realization of the event timing; on unseen evaluation seeds, the onset and recovery timestamps of the transient downstream bottleneck and demand surge shift stochastically across the horizon (they do NOT stay fixed at the calibration timestamps), so any controller must generalize across shifted event timings.",
  "fixed_engineering_conditions": {
    "exogenous_signal": "cluster_1307391606_41610831",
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
    "formula": "J_global(S) = (0.60*(cohort_travel_time/167) + 0.20*(ew_travel_time/60) + 0.20*(nb_travel_time/146)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.6,
        "norm_threshold": 167.0
      },
      "ew_travel_time": {
        "weight": 0.2,
        "norm_threshold": 60.0
      },
      "nb_travel_time": {
        "weight": 0.2,
        "norm_threshold": 146.0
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
        "threshold": 60.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 60) / 60)"
      },
      "nb_travel_time": {
        "sense": "<=",
        "threshold": 146.0,
        "alpha": 3.0,
        "term": "3 * max(0, (nb_travel_time - 146) / 146)"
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
    "max_cohort_travel_time": 167.0,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 60.0,
    "max_nb_travel_time": 146.0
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
  "j_global": 5.6233,
  "j_global_breakdown": {
    "j_global": 5.6233,
    "j_eff": 1.3212,
    "p_guard": 4.302,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 0.6772,
      "ew_travel_time": 0.4868,
      "nb_travel_time": 0.1573
    },
    "guard_terms": {
      "ew_travel_time_excess": 4.302
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 188.485,
    "threshold": 167.0
  },
  "metrics": {
    "cohort_travel_time": 188.4845,
    "sb_travel_time": 331.3415,
    "nb_travel_time": 114.797,
    "ew_travel_time": 146.0405,
    "arrival_ratio": 1.0
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 167.0": false,
    "arrival_ratio >= 0.99": true,
    "ew_travel_time <= 60.0": false,
    "nb_travel_time <= 146.0": true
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
        "count": 330,
        "mean_tt_s": 200.25,
        "p90_tt_s": 414.53
      },
      "600-900s": {
        "count": 332,
        "mean_tt_s": 262.89,
        "p90_tt_s": 521.08
      },
      "900-1200s": {
        "count": 331,
        "mean_tt_s": 265.62,
        "p90_tt_s": 457.3
      },
      "1200-1500s": {
        "count": 260,
        "mean_tt_s": 175.64,
        "p90_tt_s": 369.08
      },
      "1500-1800s": {
        "count": 259,
        "mean_tt_s": 139.81,
        "p90_tt_s": 252.09
      },
      "1800-2100s": {
        "count": 260,
        "mean_tt_s": 106.87,
        "p90_tt_s": 141.8
      },
      "2100-2400s": {
        "count": 130,
        "mean_tt_s": 107.32,
        "p90_tt_s": 138.64
      }
    },
    "by_movement_group": {
      "dc": {
        "count": 154,
        "mean_tt_s": 57.46,
        "p90_tt_s": 84.79,
        "unarrived": 0
      },
      "eb": {
        "count": 706,
        "mean_tt_s": 148.65,
        "p90_tt_s": 218.3,
        "unarrived": 0
      },
      "nb": {
        "count": 456,
        "mean_tt_s": 114.26,
        "p90_tt_s": 143.0,
        "unarrived": 0
      },
      "sb": {
        "count": 586,
        "mean_tt_s": 339.59,
        "p90_tt_s": 505.92,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 17.79,
    "mean_time_loss_s": 114.03,
    "detector_occupancy_by_window": {
      "0-600s": {
        "mean_max_occ_pct": 38.2,
        "peak_occ_pct": 65.0
      },
      "600-1200s": {
        "mean_max_occ_pct": 56.7,
        "peak_occ_pct": 65.0
      },
      "1200-1800s": {
        "mean_max_occ_pct": 29.3,
        "peak_occ_pct": 65.0
      },
      "1800-2400s": {
        "mean_max_occ_pct": 10.4,
        "peak_occ_pct": 61.4
      },
      "2400-2850s": {
        "mean_max_occ_pct": 0.0,
        "peak_occ_pct": 0.0
      }
    }
  },
  "wall_seconds": 14.59
}
```

### Starting `strategy.py`
```python
import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    base = root.findall("tlLogic")[0]
    norm = ET.fromstring(ET.tostring(base))
    norm.set("programID", "p_norm")
    nphs = norm.findall("phase")
    nphs[0].set("duration", "48")
    nphs[3].set("duration", "32")
    gate = ET.fromstring(ET.tostring(base))
    gate.set("programID", "p_gate")
    gphs = gate.findall("phase")
    gphs[0].set("duration", "22")
    gphs[3].set("duration", "58")
    out = ET.Element("additional")
    out.append(gate)
    out.append(norm)
    ctx.write_text("tll.xml", ET.tostring(out, encoding="unicode"))

class Controller:
    def __init__(self, env):
        self.env = env
        self.want = False
        self.active = False

    def step(self, t):
        if t < 1500:
            return
        occ = self.env.get_detector_max_occupancy()
        if not self.want and occ >= 30.0:
            self.want = True
        elif self.want and occ <= 12.0:
            self.want = False
        if self.want != self.active:
            st = self.env.get_signal_state("cluster_1307391566_41610835")
            if st and all(c.lower() == "r" for c in st):
                ph = self.env.get_signal_phase("cluster_1307391566_41610835")
                self.env.set_signal_program("cluster_1307391566_41610835", "p_gate" if self.want else "p_norm", start_phase=(ph + 1) % 6)
                self.active = self.want
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
