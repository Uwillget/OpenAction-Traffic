# Knowledge Card KB-S4 — Intersection Approach Re-Channelization & Protected-Phase Signal Co-Design

- **Source Split**: `train_kb` (`Ingolstadt_DE`, case `intas_ingolstadt_channel_b008`)
- **Cross-City Adaptation Rule**: Never copy edge/junction IDs, lane counts, or phase splits from the worked example below; inspect `inputs/base_network.net.xml`, `inputs/starting.net.xml`, and `inputs/demand_qcrit.rou.xml` to derive exact approach geometry and turning volumes for the current intersection.

---

## Layer A — Distilled Cross-City Engineering Procedure & Pitfalls

### 1. Physical Principle
At a 4-leg signalized intersection experiencing heavy directional left-turn demand (often under-served by a single left-turn lane), optimizing signal splits alone hits a physical capacity ceiling. Co-designing **approach lane channelization** (`submission/network.net.xml`) + **4-phase protected left/through signal timing** (`submission/tll.xml`) unlocks massive capacity without adding any new roadway lanes:
- Reassign existing approach lanes via `<connections>` (e.g., allocating 2 left-turn lanes on heavy-left approaches — `1R/S + 1S + 2L` or `1S/R + 2L` depending on lane count `L`, keeping total approach lanes conserved!).
- Match the re-channelized network's exact new `linkIndex` order in `submission/tll.xml` with 4 protected phase groups (`EW_L`, `EW_SR`, `NS_L`, `NS_SR`), each followed by yellow (`3 s`) and all-red (`2 s`), preserving total cycle and `min_green`.

### 2. Step-by-Step SUMO Workflow
1. **Measure exact turning-movement demand per approach** from `inputs/demand_qcrit.rou.xml` + `inputs/base_network.net.xml`:
   - Group vehicles by `(incoming_edge, outgoing_edge)` to get `left`, `straight`, and `right` demand on every approach.
   - Check lane count `L_in` of each incoming approach and `L_out` of each receiving exit edge (a double left-turn requires the receiving exit edge to have `L_out >= 2` lanes!).
2. **Rebuild `submission/network.net.xml` cleanly from `inputs/base_network.net.xml` + custom `con.xml`**:
   - Write a `<connections>` patch file (`scratch/chan.con.xml`) that `<delete from="<in>" to="<out>"/>` old connections on modified approaches and defines explicit `<connection from="<in>" to="<out>" fromLane="..." toLane="..."/>` for the desired lane allocation (e.g., lane `0`: right/shared, middle lane(s): straight, innermost 2 lanes `L-2, L-1`: dedicated left turns into receiving lanes `0, 1` or `L_out-2, L_out-1`).
   - Compile with `netconvert`:
     ```powershell
     netconvert -s inputs/base_network.net.xml --connection-files scratch/chan.con.xml -o submission/network.net.xml --offset.disable-normalization true --no-turnarounds true --no-warnings true --xml-validation never
     ```
   - **CRITICAL**: Always inspect `submission/network.net.xml`'s `<connection tl="<tls_id>" linkIndex="..." from="..." dir="..."/>` AFTER `netconvert`, because re-channelization changes the number and order of `linkIndex` signals!
3. **Programmatically generate `submission/tll.xml` from `submission/network.net.xml`'s actual `linkIndex` table**:
   - Build the 4 protected phase state strings (`EW_L`, `EW_SR`, `NS_L`, `NS_SR`) directly from each link's `(from_edge, dir)` so there is NEVER a `state` length mismatch or conflicting green!
   - Sweep the 4 green durations `(g_ew_l, g_ew_sr, g_ns_l, g_ns_sr)` summing to `total_green` (each `>= min_green`) locally in Python + `sumo`, balancing BOTH primary cohort travel time AND the secondary axis (e.g., `ns_travel_time`) guardrail.
4. **Verify via `run_cal` early** (by step 20–25) to confirm channelization rules, signal constraints, and `safety == 0`.

### 3. Common Pitfalls
- **Using `inputs/starting.tll.xml` state length on a newly re-channelized `submission/network.net.xml`**: Causes instant SUMO crash or signal mismatch! Always derive `tll.xml` states directly from `submission/network.net.xml`'s `<connection tl=... linkIndex=...>`.
- **Over-allocating green to EW left turns and starving NS**: Triggers companion guardrail penalty (`ns_travel_time` excess).
- **Forgetting to save `submission/network.net.xml` alongside `submission/tll.xml`**: `tll.xml` alone on `starting.net.xml` fails link-length check or cannot clear the left-turn bottleneck.

---

## Layer B — Worked `train_kb` Exemplar (`Ingolstadt_DE / intas_ingolstadt_channel_b008`)

- **Problem Diagnosis**: 3-lane EW approaches (`31342064#1.83`, `257907860#1.168`) had heavy left-turn demand choked on 1 left lane. Baseline `S0_comp`: `Score = 0.1866` (`J_global = 4.9211`, FAIL).
- **Solution Pattern**: Re-channelize EW approaches via `netconvert` `<connections>` to `1 shared S/R (lane 0) + 2 dedicated L (lanes 1, 2)` while keeping NS approaches `1R/S + 1S + 1L`, then auto-build 4-phase protected `tll.xml` from the compiled network's `<connection tl=...>` links with splits `(EW_L=38, EW_SR=22, NS_L=15, NS_SR=15)`:
  ```python
  import xml.etree.ElementTree as ET
  # Parse compiled submission/network.net.xml to guarantee exact linkIndex alignment!
  net = ET.parse("submission/network.net.xml").getroot()
  links = sorted(
      [c for c in net.findall("connection") if c.get("tl") == "<tls_id>"],
      key=lambda c: int(c.get("linkIndex")),
  )
  ew_set = {"<eb_in>", "<wb_in>"}
  def state_for(grp):
      chars = []
      for c in links:
          is_ew, d = (c.get("from") in ew_set), c.get("dir", "").lower()
          on = ((grp == "EW_L" and is_ew and d == "l") or
                (grp == "EW_SR" and is_ew and d in ("s", "r")) or
                (grp == "NS_L" and not is_ew and d == "l") or
                (grp == "NS_SR" and not is_ew and d in ("s", "r")))
          chars.append("G" if on else "r")
      return "".join(chars)
  ```
- **Convergence**: `J_global` dropped from `4.9211 -> 0.9184` (`PASS`, `safety = 0`).
