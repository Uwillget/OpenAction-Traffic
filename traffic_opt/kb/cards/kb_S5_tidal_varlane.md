# Knowledge Card KB-S5 — Single Continuous Tidal Variable-Lane Transition & Clearance State Machine

- **Source Split**: `train_kb` (`Ingolstadt_DE`, case `intas_ingolstadt_varlane_b003`)
- **Cross-City Adaptation Rule**: Never copy edge/lane/TLS IDs, switch timestamps, or green splits from the worked example below; inspect `inputs/starting.net.xml`, `inputs/starting.tll.xml`, and `inputs/demand_qcrit.rou.xml` to identify the exact variable lanes, vehicle classes (`custom1`/`custom2`), demand transition timing, and splits for the current intersection.

---

## Layer A — Distilled Cross-City Engineering Procedure & Pitfalls

### 1. Physical Principle
At an intersection with tidal (AM vs. PM) turning-movement reversal on arterial approaches equipped with a **variable导向/reversible lane** (encoded in SUMO via `custom1` = AM left-turn class vs. `custom2` = PM through class):
- Initially (`t = 0`), the variable lane allows `custom1` (e.g., serving heavy AM left-turn demand) under an AM signal program (`prog_am`).
- When demand shifts to heavy PM through flow at transition time `t_sw`, switching the lane permission and signal program directly in one step risks trapping `custom1` vehicles on the lane or causing conflicts!
- **Safe 3-State Clearance Transition**:
  1. **AM state (`prog_am`)**: variable lane serves left (`var_left=True, var_thru=False`); lane allows `custom1`.
  2. **Trigger at `t >= t_sw`**: immediately switch variable lane permissions to `allowed=["custom2"]` (new AM left-turners stop entering the variable lane) and, at the **next all-red boundary**, switch TLS to **`prog_clear`** (`var_left=True, var_thru=True` — flushing any residual `custom1` vehicles already on the lane safely!).
  3. **PM state (`prog_pm`)**: at a subsequent **all-red boundary** once **zero `custom1` vehicles remain on the variable lanes**, switch TLS to **`prog_pm`** (`var_left=False, var_thru=True`, PM-tuned green splits) and stay in `prog_pm` for the remainder of the horizon.

### 2. Step-by-Step SUMO Workflow
> **IMPORTANT**: Do **NOT** modify `starting.net.xml` or run `netconvert` in S5 — the variable lanes ALREADY contain both left and through `<connection>` entries in `inputs/starting.net.xml`. Only create `submission/tll.xml` and `submission/controller.py`!
1. **Inspect `inputs/starting.net.xml` & `inputs/demand_qcrit.rou.xml`**:
   - Identify the controllable TLS ID, its `linkIndex` connections, which lanes have both `l` and `s` connections (the variable lanes `<var_lanes>`), and which vehicle `vClass` values (`custom1` vs. `custom2`) appear in `demand_qcrit.rou.xml` and when their arrival rates flip (`t_sw`).
2. **Generate 3-program `submission/tll.xml`** directly from `inputs/starting.net.xml` `<connection tl=...>`:
   - Define `prog_pm`, `prog_clear`, and `prog_am` — **CRITICAL: place `prog_am` LAST in `tll.xml` so SUMO activates `prog_am` at `t = 0`!**
   - Keep exact 4-group 12-phase structure (`G / 3s y / 2s all-red × 4`), fixed cycle, and `min_green`.
3. **Write `submission/controller.py` using `SafeTraCIProxy`**:
   - At `t >= t_sw`: call `traci.lane.setAllowed(vl, ["custom2"])` on every variable lane `vl`.
   - At all-red (`all(c.lower() == "r" for c in st)`):
     - First transition to `prog_clear`, calling **both** `setProgram(tls, "prog_clear")` AND `setPhase(tls, (ph + 1) % 12)`!
     - Once no vehicle on any variable lane has `traci.vehicle.getVehicleClass(vid) == "custom1"`, transition at all-red to `prog_pm` (again calling `setProgram` + `setPhase(tls, (ph + 1) % 12)`).
4. **Closed-Loop 4-Group Split Sizing via `run_cal` Bisection (CRITICAL — Never Hardcode EW Splits!)**:
   - First inspect `inputs/starting.tll.xml` (baseline splits & cycle) and `inputs/demand_qcrit.rou.xml` (exact AM vs. PM counts per movement `NS_L`, `NS_SR`, `EW_L`, `EW_SR`, and exact `custom1→custom2` demand flip time `t_sw`).
   - Allocate the fixed green budget (`NS_L + NS_SR + EW_L + EW_SR = cycle - 20 s`) using `run_cal` diagnostics (`diagnostics.by_movement_group`, `am_travel_time`, `pm_travel_time`, `ew_travel_time`):
     - If `ew_travel_time > max_ew_travel_time`: **shift `+4..+8 s` from NS into the congested EW phase** (`EW_SR` or `EW_L`).
     - If `ew_travel_time` passes with comfortable margin (`> 10–15 s`) while `cohort_travel_time` / `am_travel_time` / `pm_travel_time` or `arrival_ratio` fails: **shift `+4..+8 s` from EW into the congested NS phase** (`prog_am` `NS_L` if AM lags; `prog_pm` `NS_SR` if PM lags).
     - In `prog_am`, prioritize `NS_L`; in `prog_pm`, prioritize `NS_SR`; in `prog_clear`, use intermediate NS splits bridging AM and PM.
   - Sweep `(t_sw, splits_am, splits_pm)` via `run_cal` until `cohort_travel_time`, `ew_travel_time`, `arrival_ratio >= 0.99`, and `safety == 0` ALL pass!

### 3. Common Pitfalls
- **Skipping variable-lane discovery or `setAllowed`**: Never assume lane indices or skip `traci.lane.setAllowed`. Programmatically discover the exact variable lanes in `inputs/starting.net.xml` as every `(from, fromLane)` under the controllable TLS that has **both** `dir="l"` and `dir="s"` `<connection>` entries!
- **Leaving the variable lane's left-turn `linkIndex` green (`G`) in `prog_pm`**: In `prog_pm`, you MUST turn OFF the variable lane's left-turn `linkIndex` (`G -> r`) while turning ON its straight `linkIndex` (`r -> G`). Assert programmatically in Python that `prog_am` has `(var_left=True, var_thru=False)`, `prog_clear` has `(True, True)`, and `prog_pm` has `(False, True)`!
- **Imbalanced EW vs. NS green splits**: Either starving EW (`ew_travel_time` guardrail breach) or over-allocating EW (starving `NS_L`/`NS_SR` so `cohort_travel_time` or `arrival_ratio` fails) breaks passing. Always tune EW/NS splits directly from `run_cal` feedback!
- **Forgetting to update the yellow phase (`y`) whenever a green phase (`G`) changes**: If you turn a variable lane's straight `linkIndex` from `r` to `G` in `prog_clear` or `prog_pm`, you MUST also set that **exact same `linkIndex` to `y`** in the immediately following 3 s yellow phase (`y_state = "".join("y" if c in "Gg" else "r" for c in g_state)`). Dropping directly from `G -> r` without yellow triggers `emergency_stops` and `emergency_braking` every cycle!
- **Setting `allowed=["custom1", "custom2"]` on the variable lane**: Allowing BOTH left-turn (`custom1`) and through (`custom2`) classes simultaneously on the variable lane causes head-of-line blocking and `yield` teleports (`safety > 0`!). Always set strictly `allowed=["custom2"]` at `t >= t_sw` so new `custom1` vehicles stop entering while `prog_clear` flushes existing ones!
- **Only switching signal programs without calling `traci.lane.setAllowed(vl, ["custom2"])`**: The variable lane stays locked to `custom1`, so PM through vehicles NEVER use it!
- **Calling `setProgram` without `setPhase(tls, (ph + 1) % 12)`**: Resets SUMO to phase 0, skipping movements and causing phase starvation or emergency stops.
- **Putting `prog_pm` last in `tll.xml`**: Makes SUMO start in PM mode at `t = 0`! Always place `prog_am` LAST.

---

## Layer B — Worked `train_kb` Exemplar (`Ingolstadt_DE / intas_ingolstadt_varlane_b003`)

- **Problem Diagnosis**: Two NS approaches (`31342064#1.83_1`, `257907860#1.168_1`) had variable lanes locked to AM left-turn mode across the full horizon while PM through demand surged after ~1800 s. Baseline `S0_comp`: `Score = 0.0323` (`J_global = 28.8894`, FAIL).
- **Solution Pattern**: Define `prog_pm (16,42,12,20)`, `prog_clear (26,32,12,20)`, and `prog_am (36,22,12,20)` (with `prog_am` LAST in `tll.xml`), and execute the 3-state clearance controller at `t_sw = 1830`:
  ```python
  class Controller:
      def __init__(self, traci):
          self.traci = traci
          self.tls = "<tls_id>"
          self.vlanes = ["<var_lane_nb>", "<var_lane_sb>"]
          self.t_sw = 1830.0
          self.sw_perm = self.sw_clear = self.sw_pm = False

      def _has_custom1(self):
          for vl in self.vlanes:
              for vid in self.traci.lane.getLastStepVehicleIDs(vl):
                  if self.traci.vehicle.getVehicleClass(vid) == "custom1":
                      return True
          return False

      def step(self, t):
          st = self.traci.trafficlight.getRedYellowGreenState(self.tls)
          is_ar = bool(st) and all(c.lower() == "r" for c in st)
          if not self.sw_perm and t >= self.t_sw:
              for vl in self.vlanes:
                  self.traci.lane.setAllowed(vl, ["custom2"])
              self.sw_perm = True
          if self.sw_perm and not self.sw_clear and is_ar:
              ph = self.traci.trafficlight.getPhase(self.tls)
              self.traci.trafficlight.setProgram(self.tls, "prog_clear")
              self.traci.trafficlight.setPhase(self.tls, (ph + 1) % 12)
              self.sw_clear = True
          elif self.sw_clear and not self.sw_pm and is_ar and not self._has_custom1():
              ph = self.traci.trafficlight.getPhase(self.tls)
              self.traci.trafficlight.setProgram(self.tls, "prog_pm")
              self.traci.trafficlight.setPhase(self.tls, (ph + 1) % 12)
              self.sw_pm = True
  ```
- **Convergence**: `J_global` dropped from `28.8894 -> 0.9325` (`PASS`, `safety = 0`).
