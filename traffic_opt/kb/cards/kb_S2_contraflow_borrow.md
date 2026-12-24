# Knowledge Card KB-S2 — Work-Zone Static Contraflow Lane Borrowing (`netconvert` + Route Split)

- **Source Split**: `train_kb` (`Ingolstadt_DE`, case `intas_ingolstadt_borrow_b121`)
- **Cross-City Adaptation Rule**: Never copy edge/node IDs, coordinates, or split ratios from the worked example below; inspect `inputs/starting.net.xml` and `inputs/demand_qcrit.rou.xml` to derive them for the current corridor.

---

## Layer A — Distilled Cross-City Engineering Procedure & Pitfalls

### 1. Physical Principle
When a work zone removes lanes on a multi-lane arterial carriageway (leaving a 1-lane bottleneck `<wz_edge>`) while the opposing carriageway `<opp_edge>` retains `W >= 2` lanes:
- **Statically borrow 1 innermost lane** from `<opp_edge>` (`W -> W - 1`) to build a dedicated 1-lane contraflow edge (`BORROW_LANE`) serving the work-zone direction.
- **Strict bidirectional cross-section capacity conservation**:
  - Total open bidirectional lanes along the work-zone cross-section remain unchanged (`1 + (W - 1) + 1 = 1 + W`).
  - **NEVER** re-add removed lanes on `<wz_edge>` and **NEVER** set `BORROW_LANE` speed higher than the corridor's original speed limit (keep `borrow_speed <= base_speed`, e.g., `10.0–11.11 m/s`).

### 2. Smooth `netconvert` Static Geometry Recipe (No Kinks, No Crossings, No Capacity Violations)
1. **Export plain XMLs preserving exact coordinates**:
   ```powershell
   netconvert -s inputs/starting.net.xml --plain-output-prefix scratch/plain --offset.disable-normalization true --no-warnings true
   ```
2. **Identify corridor segments from `inputs/starting.net.xml`**:
   - Find the 1-lane work-zone chain `<wz_chain>` between full-width upstream approach `<e_up>` (`L >= 2` lanes, ending at `<n_up>`) and downstream exit `<e_dn>` (`L >= 2` lanes, starting at `<n_dn>`).
   - Find the parallel opposing carriageway `<opp_edge>` (`W >= 2` lanes).
   - Extract exact lane shapes: `<e_up>` innermost lane `L-1` end `(P_start, T_start)`, `<e_dn>` innermost lane `L-1` start `(P_end, T_end)`, `<opp_edge>` innermost lane `W-1` (vacated lane whose reversed polyline forms `BORROW_LANE`'s body), and `<opp_edge>` outer lanes `0..W-2` centerline.
3. **Patch `scratch/plain.edg.xml` (keep non-interface lanes smooth!)**:
   - Shrink `<opp_edge>` to `numLanes = W - 1`, `spreadType="center"`, setting `shape` to the centerline of original lanes `0..W-2` and deleting child `<lane index="W-1"/>`.
   - Add `<edge id="BORROW_LANE" from="<n_up>" to="<n_dn>" numLanes="1" speed="<borrow_speed>" spreadType="center" shape="..."/>` whose `shape` stitches:
     - Upstream C1 cubic Hermite crossover (`scale=0.48`, 16 pts) from `(P_start, T_start)` into the trimmed reversed `<opp_edge>` lane `W-1`;
     - Exact reversed polyline of vacated `<opp_edge>` lane `W-1` (stays strictly inside original road footprint!);
     - Downstream C1 cubic Hermite return (`scale=0.48`, 16 pts) into `(P_end, T_end)`.
   - **Do NOT touch `<wz_edge>`'s lane count.**
4. **Patch `scratch/plain.con.xml` for disjoint, zero-crossing merges**:
   - Diverge: `<connection from="<e_up>" to="BORROW_LANE" fromLane="<L-1>" toLane="0"/>` (keep existing `<e_up> -> <wz_first>` connections).
   - Merge (ZERO crossing): connect `<wz_last>` lane `0` ONLY to outer lanes `0..L-2` of `<e_dn>` (delete any `<wz_last> -> <e_dn>` toLane `L-1`), and add `<connection from="BORROW_LANE" to="<e_dn>" fromLane="0" toLane="<L-1>"/>`.
   - Opposing clamp: clamp `fromLane`/`toLane` on `<opp_edge>` connections to `min(idx, W - 2)` and deduplicate.
5. **Recompile cleanly into `submission/network.net.xml`**:
   ```powershell
   netconvert --node-files scratch/plain.nod.xml --edge-files scratch/plain_mod.edg.xml --connection-files scratch/plain_mod.con.xml --output-file submission/network.net.xml --offset.disable-normalization true --no-turnarounds true --junctions.corner-detail 5 --ignore-errors.edge-type true --no-warnings true --xml-validation never
   ```
   (Append `--tllogic-files scratch/plain.tll.xml` / `--type-files scratch/plain.typ.xml` if present.)
6. **Route split (`submission/routes.rou.xml`) & Calibration Sweep**:
   - Preserve every vehicle's exact `id`, `depart`, `type`, `departLane`, `departSpeed`, and OD. For vehicles traversing `<wz_chain>` in `[t_start, t_end)`, deterministically assign fraction `p` (via `sha256` hash `< p`) to replace `<wz_chain>` with `BORROW_LANE`.
   - Call `run_cal` early (~step 15–20) to verify capacity conservation + `safety == 0`, then tune `(p, t_start, t_end)` so **both** work-zone and opposing directions stay fast.

### 3. Common Pitfalls
- **Forgetting `--ignore-errors.edge-type true`**: OSM `highway.service` types cause `netconvert` exit code 1.
- **Not placing `BORROW_LANE` inside the vacated opposing lane's exact geometry**: Shifting outside the footprint triggers the bidirectional lateral capacity red-line near adjacent side streets.
- **Crossing connections at downstream exit**: Connecting both `<wz_last>` and `BORROW_LANE` to the same target lane causes emergency braking / collisions.

---

## Layer B — Worked `train_kb` Exemplar (`Ingolstadt_DE / intas_ingolstadt_borrow_b121`)

- **Problem Diagnosis**: Work-zone on `-266887589#2~2` (1 surviving lane) caused severe southbound bottleneck while parallel opposing carriageway had spare capacity. Baseline `S0_comp` (no borrowing): `Score = 0.5295` (`J_global = 1.5214`, FAIL).
- **Solution Pattern**: After building `BORROW_LANE` via the smooth `netconvert` workflow above (vacating 1 innermost opposing lane), deterministically route `p = 0.50` of work-zone vehicles departing in `[120.0, 435.0)` through `BORROW_LANE`:
  ```python
  import hashlib, xml.etree.ElementTree as ET

  def _h(vid):
      d = hashlib.sha256(f"borrow:{vid}".encode("utf-8")).digest()
      return int.from_bytes(d[:8], "big") / float(1 << 64)

  root = ET.parse("inputs/demand_qcrit.rou.xml").getroot()
  e_chain = ["<wz_lead>", "<wz_mid>", "<wz_exit>"]  # e.g. Ingolstadt: ['-266887589#2~1','-266887589#2~2','-266887589#2~3']
  for v in root.findall("vehicle"):
      rt = v.find("route")
      es = rt.get("edges").split()
      if e_chain[1] not in es:
          continue
      dep = float(v.get("depart"))
      if 120.0 <= dep < 435.0 and _h(v.get("id")) < 0.50:
          idx = es.index(e_chain[0])
          rt.set("edges", " ".join(es[:idx] + ["BORROW_LANE"] + es[idx + len(e_chain):]))
  ET.ElementTree(root).write("submission/routes.rou.xml", encoding="utf-8", xml_declaration=True)
  ```
- **Convergence**: `J_global` dropped from `1.5214 -> 0.8056` (`PASS`, `safety = 0`, both directions balanced).
