## Scenario Brief (E) — Case 49
```json
{
  "case_id": "Case_49",
  "location": "Shanghai_Lingang_CN",
  "horizon_seconds": 2850,
  "public_inputs": [
    "starting.net.xml",
    "starting.tll.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [
    "MEC00001"
  ],
  "detectors": [
    "e2_mid_L1",
    "e2_mid_L2",
    "e2_mid_L3"
  ],
  "physical_conditions": "Two-junction urban arterial corridor (17 non-internal edges): upstream junction 'MEC00001' is controllable, while downstream junction 'MEC00011' is exogenous and not controllable. Intermediate link 'E_MEC00001_MEC00011' connects them and is instrumented with lane-area detectors (e2_mid_L1, e2_mid_L2, e2_mid_L3) reporting occupancy in percent [0, 100]. During the 2850 s horizon, downstream junction 'MEC00011' experiences a transient capacity bottleneck accompanied by a cross-street/arterial demand regime shift. IMPORTANT: demand_qcrit.rou.xml and calibration runs show only ONE realization of the event timing; on unseen evaluation seeds, the onset and recovery timestamps of the transient downstream bottleneck and demand surge shift stochastically across the horizon (they do NOT stay fixed at the calibration timestamps), so any controller must generalize across shifted event timings.",
  "fixed_engineering_conditions": {
    "exogenous_signal": "MEC00011",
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
    "formula": "J_global(S) = (0.60*(cohort_travel_time/181) + 0.20*(ew_travel_time/128) + 0.20*(nb_travel_time/161)) + P_guard(S) + P_safe(S), where P_guard adds 3 * relative_excess on companion travel-time guardrails and 5 * relative_shortfall below min_arrival_ratio, and P_safe adds per-seed safety penalties (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds.",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
    "efficiency_terms": {
      "cohort_travel_time": {
        "weight": 0.6,
        "norm_threshold": 181.0
      },
      "ew_travel_time": {
        "weight": 0.2,
        "norm_threshold": 128.0
      },
      "nb_travel_time": {
        "weight": 0.2,
        "norm_threshold": 161.0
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
        "threshold": 128.0,
        "alpha": 3.0,
        "term": "3 * max(0, (ew_travel_time - 128) / 128)"
      },
      "nb_travel_time": {
        "sense": "<=",
        "threshold": 161.0,
        "alpha": 3.0,
        "term": "3 * max(0, (nb_travel_time - 161) / 161)"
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
    "max_cohort_travel_time": 181.0,
    "min_arrival_ratio": 0.99,
    "max_ew_travel_time": 128.0,
    "max_nb_travel_time": 161.0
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
  "j_global": 6.2853,
  "j_global_breakdown": {
    "j_global": 6.2853,
    "j_eff": 1.5723,
    "p_guard": 4.713,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 0.902,
      "ew_travel_time": 0.5142,
      "nb_travel_time": 0.1561
    },
    "guard_terms": {
      "ew_travel_time_excess": 4.713
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 272.089,
    "threshold": 181.0
  },
  "metrics": {
    "cohort_travel_time": 272.0895,
    "sb_travel_time": 300.486,
    "nb_travel_time": 125.6845,
    "ew_travel_time": 329.0875,
    "arrival_ratio": 1.0
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 181.0": false,
    "arrival_ratio >= 0.99": true,
    "ew_travel_time <= 128.0": false,
    "nb_travel_time <= 161.0": true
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
        "count": 665,
        "mean_tt_s": 253.8,
        "p90_tt_s": 351.01
      },
      "600-900s": {
        "count": 666,
        "mean_tt_s": 358.53,
        "p90_tt_s": 467.57
      },
      "900-1200s": {
        "count": 678,
        "mean_tt_s": 414.2,
        "p90_tt_s": 557.58
      },
      "1200-1500s": {
        "count": 440,
        "mean_tt_s": 241.95,
        "p90_tt_s": 460.28
      },
      "1500-1800s": {
        "count": 439,
        "mean_tt_s": 174.03,
        "p90_tt_s": 269.18
      },
      "1800-2100s": {
        "count": 438,
        "mean_tt_s": 142.43,
        "p90_tt_s": 205.42
      },
      "2100-2400s": {
        "count": 225,
        "mean_tt_s": 139.5,
        "p90_tt_s": 202.09
      }
    },
    "by_movement_group": {
      "dc": {
        "count": 187,
        "mean_tt_s": 42.83,
        "p90_tt_s": 70.28,
        "unarrived": 0
      },
      "eb": {
        "count": 911,
        "mean_tt_s": 311.38,
        "p90_tt_s": 456.24,
        "unarrived": 0
      },
      "nb": {
        "count": 598,
        "mean_tt_s": 125.66,
        "p90_tt_s": 142.1,
        "unarrived": 0
      },
      "sb": {
        "count": 954,
        "mean_tt_s": 295.74,
        "p90_tt_s": 434.82,
        "unarrived": 0
      },
      "wb": {
        "count": 901,
        "mean_tt_s": 350.78,
        "p90_tt_s": 542.85,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 22.66,
    "mean_time_loss_s": 162.96,
    "detector_occupancy_by_window": {
      "0-600s": {
        "mean_max_occ_pct": 17.2,
        "peak_occ_pct": 64.3
      },
      "600-1200s": {
        "mean_max_occ_pct": 35.7,
        "peak_occ_pct": 64.1
      },
      "1200-1800s": {
        "mean_max_occ_pct": 14.4,
        "peak_occ_pct": 63.2
      },
      "1800-2400s": {
        "mean_max_occ_pct": 7.3,
        "peak_occ_pct": 19.2
      },
      "2400-2850s": {
        "mean_max_occ_pct": 0.0,
        "peak_occ_pct": 0.0
      }
    }
  },
  "wall_seconds": 12.89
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
    gphs[0].set("duration", "20")
    gphs[3].set("duration", "60")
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
        if not self.want and occ >= 22.0:
            self.want = True
        elif self.want and occ <= 9.0:
            self.want = False
        if self.want != self.active:
            st = self.env.get_signal_state("MEC00001")
            if st and all(c.lower() == "r" for c in st):
                ph = self.env.get_signal_phase("MEC00001")
                self.env.set_signal_program("MEC00001", "p_gate" if self.want else "p_norm", start_phase=(ph + 1) % 6)
                self.active = self.want
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
