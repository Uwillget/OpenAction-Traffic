# Knowledge Card KB-S3 — Incident Multi-Path Parallel Corridor Diversion & Post-Clearance Restoration

- **Source Split**: `train_kb` (`Ingolstadt_DE`, case `intas_ingolstadt_incident_mp01`)
- **Cross-City Adaptation Rule**: Never copy edge IDs, detour paths, diversion shares, or time windows from the worked example below; inspect `inputs/starting.net.xml`, `inputs/demand_qcrit.rou.xml`, and `run_cal` baseline telemetry to discover all candidate parallel paths and background loads for the current corridor.

---

## Layer A — Distilled Cross-City Engineering Procedure & Pitfalls

### 1. Physical Principle
During a temporary lane-blocking incident on a mainline arterial, multiple alternative parallel paths typically connect the upstream diversion decision point (`approach_edge`, where VMS/route guidance acts) to the downstream rejoin edge (`rejoin_edge`):
- Some candidate detours already carry **heavy background traffic** (diverting mainline flow onto them triggers secondary gridlock or emergency braking).
- At least one parallel detour has **spare residual capacity** (low background load).
- Diverting an optimal fraction `p` of mainline vehicles **only during the active incident window `[t_on, t_off)`** onto the low-background parallel path(s) — and **restoring 100% mainline routing after clearance** — minimizes both total cohort travel time and post-clearance recovery delay.

### 2. Step-by-Step SUMO Workflow
1. **Enumerate ALL candidate parallel detours from `approach_edge` to `rejoin_edge`**:
   - Parse `inputs/starting.net.xml` as a directed edge graph (using `<connection>` edges!) and run k-shortest simple paths from `approach_edge` to `rejoin_edge` avoiding the incident edge.
   - Check every candidate detour's **background traffic volume** directly from `inputs/demand_qcrit.rou.xml` (count non-mainline vehicles using each detour edge) AND physical attributes (length, lane count, speed limit).
   - Rank candidate detours by residual capacity: avoid congested high-background paths!
2. **Strictly obey the upstream diversion-point rule**:
   - In `submission/routes.rou.xml` (or online `controller.py`), **preserve every mainline vehicle's exact upstream prefix up to and including `approach_edge`**, replacing ONLY the incident middle segment between `approach_edge` and `rejoin_edge` with the chosen legal detour path.
   - Never alter background/non-mainline vehicles, vehicle IDs, departs, or OD pairs.
3. **Tune `(detour_path, diversion_share p, t_on, t_off)` via `run_cal`**:
   - Note that the exogenous incident closure is injected at runtime by `run_cal` (not static in `starting.net.xml`), so always evaluate candidate splits via `run_cal` (or mirror the incident window in local `scratch/` sweeps, then confirm with `run_cal`).
   - Check **post-clearance restoration**: stopping diversion right around incident clearance (or slightly before) prevents unnecessary extra travel distance for post-clearance vehicles.
   - Verify `safety == 0` (especially zero emergency braking at the diverge/merge junctions — if `p` is too high, lower `p` or split across two uncongested detours).

### 3. Common Pitfalls
- **Bypassing `approach_edge` via an origin shortcut**: Violates the physical VMS diversion-point rule and is rejected by the judge.
- **Diverting onto the shortest geometric detour without checking background demand**: Often lands on a saturated decoy arterial! Always check background vehicle counts per detour edge in `demand_qcrit.rou.xml`.
- **Keeping diversion active past incident clearance**: Hurts `post_clear_travel_time` and triggers companion guardrail penalties.

---

## Layer B — Worked `train_kb` Exemplar (`Ingolstadt_DE / intas_ingolstadt_incident_mp01`)

- **Problem Diagnosis**: Temporary lane closure on mainline segment `202070429#5`. Graph search revealed multiple parallel paths; inspecting `demand_qcrit.rou.xml` separated a heavily loaded background arterial from the low-background parallel path `['153692837#0', '-25640093#3', '-25640093#2', '25597372']`. Baseline `S0_comp`: `Score = 0.4843` (`J_global = 1.7823`, FAIL).
- **Solution Pattern**: Deterministically divert `p = 0.70` of mainline vehicles departing in `[100.0, 580.0)` starting **after** `approach_edge`, restoring 100% mainline routing at `580.0 s`:
  ```python
  import hashlib, xml.etree.ElementTree as ET

  def _h(vid):
      return int.from_bytes(hashlib.sha256(f"divert:{vid}".encode()).digest()[:8], "big") / float(1 << 64)

  root = ET.parse("inputs/demand_qcrit.rou.xml").getroot()
  main_mid = ["<incident_mid_edge>"]          # e.g. Ingolstadt: ['202070429#5']
  detour   = ["<d1>", "<d2>", "<d3>", "<d4>"] # lowest-background legal path from approach_edge -> rejoin_edge
  for veh in root.findall("vehicle"):
      vid = veh.get("id", "")
      dep = float(veh.get("depart", "0"))
      rt = veh.find("route")
      es = rt.get("edges", "").split()
      if main_mid[0] not in es:
          continue
      if 100.0 <= dep < 580.0 and _h(vid) < 0.70:
          idx = es.index(main_mid[0])
          # Preserves exact upstream prefix up to approach_edge (es[:idx])!
          rt.set("edges", " ".join(es[:idx] + detour + es[idx + len(main_mid):]))
  ET.ElementTree(root).write("submission/routes.rou.xml", encoding="utf-8", xml_declaration=True)
  ```
- **Convergence**: `J_global` dropped from `1.7823 -> 0.8632` (`PASS`, `safety = 0`).
