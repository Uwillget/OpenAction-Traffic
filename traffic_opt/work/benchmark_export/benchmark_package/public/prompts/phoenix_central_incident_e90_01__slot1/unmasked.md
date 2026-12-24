## Scenario Brief (E) — Case 72
```json
{
  "case_id": "Case_72",
  "location": "Phoenix_US",
  "horizon_seconds": 1800,
  "public_inputs": [
    "starting.net.xml",
    "demand_qcrit.rou.xml"
  ],
  "controllable_signals": [],
  "detectors": [],
  "physical_conditions": "Real urban street district (220 non-internal edges). An exogenous lane-blocking incident occurs on arterial section 5600967#6 (between approach 1055078823#0 and downstream exit 5600967#9) from t=120 s to t=600 s: lane 5600967#6_0 is closed to traffic and remaining lane 5600967#6_1 is speed-restricted to 1.8 m/s. At t=600 s, both lanes automatically reopen at normal speed. Full street topology and all vehicle trips (including surrounding background traffic) are given in starting.net.xml and demand_qcrit.rou.xml.",
  "fixed_engineering_conditions": {
    "incident_window_seconds": [
      120,
      600
    ],
    "exogenous_event_lanes": [
      "5600967#6_0",
      "5600967#6_1"
    ],
    "upstream_corridor_prefix_edge": "1055078823#0",
    "rule": "Exogenous incident lanes and timing cannot be altered. Road geometry/speed limits and vehicle set, departures, origins, and destination junctions are fixed. Vehicles originally traversing '1055078823#0' must preserve their exact upstream route prefix up to '1055078823#0'; any route change applies only from '1055078823#0' onward."
  }
}
```

### Engineering Strategy & Search-Space Context (Unmasked)
```json
{
  "strategy_family": "Target strategy family: Incident-window partial parallel-corridor diversion selecting a low-background-load route from the surrounding urban street grid while avoiding post-incident diversion.",
  "decision_variables": {
    "candidate_parallel_corridors": [
      {
        "corridor_label": "corridor_1",
        "edges": [
          "5602478#1",
          "-5637963#0",
          "519284988#4"
        ],
        "length_m": 313.9,
        "min_lanes": 1
      },
      {
        "corridor_label": "corridor_2",
        "edges": [
          "1055078824#0",
          "1055078825",
          "1055078826#0",
          "512612128#0",
          "-436945138#1",
          "-325641373#1",
          "-325641373#0",
          "-436945132#1",
          "451476501#0",
          "436946871",
          "531234414#0",
          "531234414#1",
          "531234413#0",
          "325641365#0",
          "436946870#0",
          "-404824954#1",
          "-386749145#2"
        ],
        "length_m": 1139.9,
        "min_lanes": 1
      }
    ],
    "mainline_replaced_segment": [
      "5600967#6"
    ],
    "corridor_selection_note": "Inspect background traffic flows along each candidate corridor in demand_qcrit.rou.xml and telemetry to avoid overloading an already congested parallel street.",
    "diversion_share": {
      "domain": [
        0.0,
        1.0
      ]
    },
    "response_window_seconds": {
      "incident_window": [
        120,
        600
      ],
      "note": "Limit diversion to the incident response window so mainline capacity is utilized after clearance."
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
    120,
    960
  ],
  "metric_definitions": "Fixed cohort = original mainline vehicles departing in cohort_window [120, 960]s. Per-vehicle travel_time = (duration + departDelay) if arrived else 1800s. cohort_travel_time = mean over full cohort; post_clear_travel_time = mean over cohort vehicles departing at or after incident clear; arrival_ratio = arrived_cohort / total_cohort.",
  "global_objective": {
    "name": "J_global",
    "version": "j_global_dimensionless/1.0",
    "sense": "minimize",
    "units": "dimensionless",
    "formula": "J_global(S) = (0.70*(cohort_travel_time/277.8) + 0.30*(post_clear_travel_time/150.5)) + P_guard(S) + P_safe(S)",
    "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)"
  },
  "engineering_thresholds": {
    "max_cohort_travel_time": 277.8,
    "max_post_clear_travel_time": 150.5,
    "min_arrival_ratio": 0.99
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
  "j_global": 1.8214,
  "j_global_breakdown": {
    "j_global": 1.8214,
    "j_eff": 0.9498,
    "p_guard": 0.8715,
    "p_safe": 0.0,
    "eff_terms": {
      "cohort_travel_time": 0.5627,
      "post_clear_travel_time": 0.3872
    },
    "guard_terms": {
      "post_clear_travel_time_excess": 0.8715
    },
    "safe_terms": {},
    "n_seeds": 2
  },
  "primary_metric": {
    "name": "cohort_travel_time",
    "value": 223.304,
    "threshold": 277.8
  },
  "metrics": {
    "cohort_travel_time": 223.304,
    "incident_travel_time": 246.314,
    "post_clear_travel_time": 194.2225,
    "arrival_ratio": 1.0
  },
  "threshold_checks": {
    "safety_zero": true,
    "cohort_travel_time <= 277.8": true,
    "post_clear_travel_time <= 150.5": false,
    "arrival_ratio >= 0.99": true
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
      "0-240s": {
        "count": 97,
        "mean_tt_s": 211.65,
        "p90_tt_s": 412.92
      },
      "240-480s": {
        "count": 194,
        "mean_tt_s": 269.35,
        "p90_tt_s": 565.51
      },
      "480-720s": {
        "count": 199,
        "mean_tt_s": 225.52,
        "p90_tt_s": 332.17
      },
      "720-960s": {
        "count": 205,
        "mean_tt_s": 191.34,
        "p90_tt_s": 295.5
      }
    },
    "by_movement_group": {
      "during_incident": {
        "count": 388,
        "mean_tt_s": 249.45,
        "p90_tt_s": 418.41,
        "unarrived": 0
      },
      "post_clear": {
        "count": 307,
        "mean_tt_s": 195.77,
        "p90_tt_s": 302.35,
        "unarrived": 0
      }
    },
    "mean_depart_delay_s": 45.54,
    "mean_time_loss_s": 101.72
  },
  "wall_seconds": 7.39
}
```

### Starting `strategy.py`
```python
"""Reference S* open-action strategy for multi-path S3 incident diversion.

Routes a deterministic 0.15 fraction of main-corridor vehicles departing in
[100.0s, 580.0s) onto the low-background parallel detour while leaving all
exogenous background streams untouched and restoring the main corridor upon clearance.
"""

import hashlib
import xml.etree.ElementTree as ET

MAIN_MID = ['5600967#6']
DETOUR_EDGES = ['1055078824#0', '1055078825', '1055078826#0', '512612128#0', '-436945138#1', '-325641373#1', '-325641373#0', '-436945132#1', '451476501#0', '436946871', '531234414#0', '531234414#1', '531234413#0', '325641365#0', '436946870#0', '-404824954#1', '-386749145#2']
DIVERSION_SHARE = 0.1500
WINDOW_BEGIN = 100.0
WINDOW_END = 580.0


def _hash_u01(vid: str) -> float:
    h = hashlib.sha256(f"divert:{vid}".encode("utf-8")).digest()[:8]
    return int.from_bytes(h, "big") / float(1 << 64)


def build(ctx):
    root = ET.fromstring(ctx.read_text("demand_qcrit.rou.xml"))
    first_mid = MAIN_MID[0]
    n_mid = len(MAIN_MID)
    for veh in root.findall("vehicle"):
        vid = veh.get("id", "")
        if not vid.startswith("main_"):
            continue
        dep = float(veh.get("depart", "0"))
        if not (WINDOW_BEGIN <= dep < WINDOW_END):
            continue
        if _hash_u01(vid) >= DIVERSION_SHARE:
            continue
        rt_el = veh.find("route")
        if rt_el is None:
            continue
        edges = (rt_el.get("edges") or "").split()
        try:
            idx = edges.index(first_mid)
        except ValueError:
            continue
        if edges[idx:idx + n_mid] == MAIN_MID:
            new_edges = edges[:idx] + DETOUR_EDGES + edges[idx + n_mid:]
            rt_el.set("edges", " ".join(new_edges))
    xml_out = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    ctx.write_text("routes.rou.xml", xml_out)
```

You have 8 optimization rounds. After round 8's feedback, you will select your best valid round for final held-out evaluation.
Submit Round 1/8 now as a single JSON object with keys `diagnosis`, `hypothesis`, and `strategy_code`.
