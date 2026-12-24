## Scenario Brief (E) — Case 78
```json
{
  "case_id": "Case_78",
  "location": "Toronto_CA",
  "horizon_seconds": 2850,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "GS_cluster_29687984_29687985"
  ],
  "detectors": [
    "e2_mid_L1",
    "e2_mid_L2"
  ],
  "physical_conditions": "Two-junction urban arterial corridor (21 non-internal edges): upstream junction 'GS_cluster_29687984_29687985' is controllable, while downstream junction '26240563' is exogenous and not controllable. Intermediate link '1415443036#0' connects them and is instrumented with lane-area detectors (e2_mid_L1, e2_mid_L2) reporting occupancy in percent [0, 100]. During the 2850 s horizon, downstream junction '26240563' experiences a transient capacity bottleneck accompanied by a cross-street/arterial demand regime shift. IMPORTANT: demand_qcrit.rou.xml and calibration runs show only ONE realization of the event timing; on unseen evaluation seeds, the onset and recovery timestamps of the transient downstream bottleneck and demand surge shift stochastically across the horizon (they do NOT stay fixed at the calibration timestamps), so any controller must generalize across shifted event timings.",
  "fixed_engineering_conditions": {
    "exogenous_signal": "26240563",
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
    "formula": "J_global(S) = (0.60*(cohort_travel_time/289) + 0.20*(ew_travel_time/73) + 0.20*(nb_travel_time/120)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.6,
        "norm_threshold": 289.0
      },
      "ew_travel_time": {
        "weight": 0.2,
        "norm_threshold": 73.0
      },
      "nb_travel_time": {
        "weight": 0.2,
        "norm_threshold": 120.0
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
        "threshold": 73.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 73) / 73)"
      },
      "nb_travel_time": {
        "sense": "<=",
        "threshold": 120.0,
        "alpha": 3.0,
        "term": "3 * max(0, (nb_travel_time - 120) / 120)"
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
    "max_cohort_travel_time": 289.0,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 73.0,
    "max_nb_travel_time": 120.0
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
  "j_global": 1.3882,
  "j_global_breakdown": {
    "j_global": 1.3882,
    "j_eff": 0.9511,
    "p_guard": 0.4371,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 0.5655,
      "ew_travel_time": 0.2291,
      "nb_travel_time": 0.1564
    },
    "guard_terms": {
      "ew_travel_time_excess": 0.4371
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 272.406,
    "threshold": 289.0
  },
  "metrics": {
    "cohort_travel_time": 272.406,
    "sb_travel_time": 555.412,
    "nb_travel_time": 93.8385,
    "ew_travel_time": 83.6365,
    "arrival_ratio": 1.0
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 289.0": true,
    "arrival_ratio >= 0.99": true,
    "ew_travel_time <= 73.0": false,
    "nb_travel_time <= 120.0": true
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
        "count": 306,
        "mean_tt_s": 285.3,
        "p90_tt_s": 726.79
      },
      "600-900s": {
        "count": 307,
        "mean_tt_s": 303.94,
        "p90_tt_s": 737.46
      },
      "900-1200s": {
        "count": 306,
        "mean_tt_s": 309.86,
        "p90_tt_s": 717.68
      },
      "1200-1500s": {
        "count": 239,
        "mean_tt_s": 284.26,
        "p90_tt_s": 561.77
      },
      "1500-1800s": {
        "count": 240,
        "mean_tt_s": 242.37,
        "p90_tt_s": 441.71
      },
      "1800-2100s": {
        "count": 239,
        "mean_tt_s": 210.93,
        "p90_tt_s": 388.29
      },
      "2100-2400s": {
        "count": 119,
        "mean_tt_s": 180.9,
        "p90_tt_s": 345.37
      }
    },
    "by_movement_group": {
      "dc": {
        "count": 123,
        "mean_tt_s": 51.57,
        "p90_tt_s": 80.09,
        "unarrived": 0
      },
      "eb": {
        "count": 565,
        "mean_tt_s": 84.66,
        "p90_tt_s": 109.03,
        "unarrived": 0
      },
      "nb": {
        "count": 365,
        "mean_tt_s": 92.07,
        "p90_tt_s": 123.96,
        "unarrived": 0
      },
      "sb": {
        "count": 703,
        "mean_tt_s": 548.64,
        "p90_tt_s": 850.83,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 17.01,
    "mean_time_loss_s": 192.67,
    "detector_occupancy_by_window": {
      "0-600s": {
        "mean_max_occ_pct": 45.2,
        "peak_occ_pct": 65.1
      },
      "600-1200s": {
        "mean_max_occ_pct": 59.8,
        "peak_occ_pct": 66.9
      },
      "1200-1800s": {
        "mean_max_occ_pct": 38.3,
        "peak_occ_pct": 65.1
      },
      "1800-2400s": {
        "mean_max_occ_pct": 30.8,
        "peak_occ_pct": 62.4
      },
      "2400-2850s": {
        "mean_max_occ_pct": 12.1,
        "peak_occ_pct": 62.4
      }
    }
  },
  "wall_seconds": 17.39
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
    gphs[0].set("duration", "24")
    gphs[3].set("duration", "56")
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
        if not self.want and occ >= 25.0:
            self.want = True
        elif self.want and occ <= 10.0:
            self.want = False
        if self.want != self.active:
            st = self.env.get_signal_state("GS_cluster_29687984_29687985")
            if st and all(c.lower() == "r" for c in st):
                ph = self.env.get_signal_phase("GS_cluster_29687984_29687985")
                self.env.set_signal_program("GS_cluster_29687984_29687985", "p_gate" if self.want else "p_norm", start_phase=(ph + 1) % 6)
                self.active = self.want
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
