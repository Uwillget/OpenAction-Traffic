# Knowledge Card KB-S1 — Multi-Intersection Arterial Signal Split & Offset Coordination

- **Source Split**: `train_kb` (`Ingolstadt_DE`, case `intas_ingolstadt_signal_b020`)
- **Cross-City Adaptation Rule**: Never copy edge/TLS IDs or split/offset numbers from the worked example below; inspect `inputs/starting.net.xml`, `inputs/starting.tll.xml`, and `inputs/demand_qcrit.rou.xml` to derive them for the current corridor.

---

## Layer A — Distilled Cross-City Engineering Procedure & Pitfalls

### 1. Physical Principle
On a multi-intersection urban corridor with asymmetric arterial vs. side-street demand, uncoordinated splits and offsets cause queue spillback between closely spaced junctions and waste green on lightly loaded phases. Jointly optimizing:
1. **Per-intersection green splits** (reallocating green from under-saturated side phases to saturated mainline phases while preserving exact cycle length, yellow/all-red durations, phase order, and `min_green`), and
2. **Inter-junction offsets** (`offset` in `[0, cycle - 1]`) tuned to the inter-junction link travel time `d / v_free` (green wave)
dramatically reduces travel time and raises arrival completion with zero safety incidents.

### 2. Step-by-Step SUMO Workflow
1. **Parse `inputs/starting.tll.xml` & `inputs/starting.net.xml`**:
   - List every controllable `<tlLogic id="...">`, its cycle `C`, green phase indices, yellow/all-red indices, and which link indices serve the main arterial vs. cross streets (via `<connection tl="..." linkIndex="...">` in `starting.net.xml`).
   - Compute directional demand volumes from `inputs/demand_qcrit.rou.xml` per intersection movement to identify overloaded vs. slack green phases.
2. **Preserve engineering structure in `submission/tll.xml`**:
   - Keep exact `<phase state="...">` strings, yellow/all-red durations, total cycle `C`, and `duration >= min_green` for every green phase.
   - Put ONLY the single optimized `<tlLogic>` per controllable junction (or put the active `t=0` program **LAST** in `tll.xml`).
3. **Fast local coordinate/grid search in `scratch/` before `run_cal`**:
   - Write a Python sweep script running native `sumo` on `inputs/starting.net.xml` + `inputs/demand_qcrit.rou.xml` with candidate `(split_deltas, offsets)` (first coarse step 5s, then fine step 1–2s around the best basin).
   - Always check **both** arrival completion (`arrived / total`) AND per-vehicle travel time + 0 safety incidents (`teleports == collisions == emergencyStops == emergencyBraking == 0`).
4. **Verify via `run_cal`**:
   - Copy the best `tll.xml` into `submission/tll.xml` and run `run_cal` early (by step 20–25) to confirm contract compliance and zero safety incidents across calibration seeds.

### 3. Common Pitfalls
- **Changing yellow/all-red durations or phase state strings**: Rejected by signal engineering validator. Only adjust green phase durations (summing to the same total green) and `offset`.
- **Optimizing splits alone without offsets**: Leaves 10–25% corridor delay on the table when junctions are < 400 m apart.
- **Over-starving cross streets**: Can drop arrival ratio or trigger teleports/emergency braking on minor approaches.

---

## Layer B — Worked `train_kb` Exemplar (`Ingolstadt_DE / intas_ingolstadt_signal_b020`)

- **Problem Diagnosis**: Two-junction corridor (`cluster_25579770_2633530003_2633530004_2633530005` and `gneJ205`) had misbalanced phase splits and `offset=0` misalignment. Baseline degraded score: `0.7371` (`J_global = 1.2147`, FAIL).
- **Solution Pattern**: Keep junction 1 at `delta=0, offset=0`; shift `+10 s` from phase 3 to phase 0 at junction 2 (`gneJ205`) with `offset=15 s` matching corridor link progression:
  ```python
  import xml.etree.ElementTree as ET

  root = ET.parse("inputs/starting.tll.xml").getroot()
  # Example from Ingolstadt_DE (derive exact IDs, phase indices, deltas & offsets for target city!)
  deltas = {"<tls_1>": 0, "<tls_2>": +10}
  offs   = {"<tls_1>": 0, "<tls_2>": 15}
  for tl in root.findall("tlLogic"):
      tid = tl.get("id")
      if tid in deltas:
          tl.set("programID", "opt_s1")
          tl.set("offset", str(offs[tid]))
          phs = tl.findall("phase")
          phs[0].set("duration", str(int(float(phs[0].get("duration"))) + deltas[tid]))
          phs[3].set("duration", str(int(float(phs[3].get("duration"))) - deltas[tid]))
  ET.ElementTree(root).write("submission/tll.xml", encoding="utf-8", xml_declaration=True)
  ```
- **Convergence**: `J_global` dropped from `1.2147 -> 0.8954` (PASS, `safety = 0`).
