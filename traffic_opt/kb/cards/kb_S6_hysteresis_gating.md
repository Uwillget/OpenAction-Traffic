# Knowledge Card KB-S6 — Oversaturated Arterial Closed-Loop Occupancy Hysteresis Gating

- **Source Split**: `train_kb` (`Ingolstadt_DE`, case `intas_ingolstadt_gating_b023`)
- **Cross-City Adaptation Rule**: Never copy junction/detector IDs, green splits, or threshold numbers from the worked example below; inspect `inputs/starting.tll.xml`, `README_TASK.md` detector IDs, and `run_cal` occupancy traces to tune them for the current corridor.

---

## Layer A — Distilled Cross-City Engineering Procedure & Pitfalls

### 1. Physical Principle
On a two-junction arterial corridor where an exogenous downstream junction suffers a **stochastic transient capacity bottleneck** (whose onset and recovery timestamps shift unpredictably across unseen evaluation seeds!):
- **Any open-loop fixed-time schedule fails on unseen shifted seeds** (it gates when downstream is clear or fails to gate when downstream is blocked).
- **Closed-loop occupancy hysteresis gating** solves this robustly across ANY bottleneck timing:
  1. Read real-time intermediate-link lane-area detector occupancy `occ = max(getLastStepOccupancy(d) for d in dets)` (percent `[0, 100]`) — **using the pre-existing scenario E2 detectors directly (do NOT re-declare them in `extra.add.xml`!)**.
  2. Maintain a 2-state hysteresis latch (`want_gate`):
     - Enter gating (`want_gate = True`) when `occ >= theta_on` (downstream queue spilling back onto the intermediate link -> meter upstream arterial inflow and reallocate green to the cross-street!).
     - Release gating (`want_gate = False`) when `occ <= theta_off` (`theta_off < theta_on`, e.g., gap 10–15 percentage points to prevent chattering as queues clear).
  3. Switch upstream TLS between `p_norm` (arterial-heavy) and `p_gate` (cross-street-heavy) **ONLY at all-red phase boundaries**, and **ALWAYS call `setPhase(tls, (ph + 1) % 6)` immediately after `setProgram(tls, target)`** so the next phase in sequence runs cleanly without skipping EW or double-greening NS!

### 2. Step-by-Step SUMO Workflow
1. **Inspect `inputs/starting.tll.xml` & `README_TASK.md`**:
   - Note the controllable upstream TLS ID `<up_tls>`, its 6-phase structure (2 green phases at indices `0` and `3`, yellow `3 s`, all-red `2 s`, total green `80 s`), and the exact pre-existing E2 detector IDs (`e2_mid_L1`, ...).
   - Check which phase index (`0` vs `3`) serves the arterial (NS/SB-NB) vs. cross-street (EW).
2. **Write 2-program `submission/tll.xml`**:
   - `p_gate`: strong cross-street reallocation (e.g., arterial `18–24 s`, cross-street `56–62 s`) to stop spillback and clear cross-street surge during the bottleneck.
   - `p_norm`: balanced arterial recovery split (e.g., arterial `46–50 s`, cross-street `30–34 s`) to serve the opposing/post-bottleneck arterial flow cleanly.
   - **Place `p_norm` LAST in `tll.xml`** so the junction starts in normal mode at `t = 0` (critical when the bottleneck starts mid-horizon on unseen seeds!).
3. **Write lean, bug-free `submission/controller.py` (no fragile hardcoded lane indices!)**:
   - Query ONLY the pre-existing `detectors` listed in `README_TASK.md` via `traci.lanearea.getLastStepOccupancy(d)`.
   - Never hardcode arbitrary lane indices or timestamps (`t >= 1200`), and NEVER re-declare existing detector IDs in `extra.add.xml`.
   - Always switch at all-red with BOTH `setProgram` AND `setPhase(tls, (ph + 1) % 6)`.
4. **Tune `(g_norm, g_gate, theta_on, theta_off)` via `run_cal`** (checking BOTH calibration performance AND robustness — avoiding over-sensitive `theta_on < 15` that false-triggers during free flow, and avoiding slow EMA smoothing that lags behind bottleneck onset!).

### 3. Common Pitfalls
- **Omitting `setPhase(tls, (ph + 1) % 6)` after `setProgram`**: Resets SUMO to phase 0 at phase-2 all-red, double-greening the arterial and starving the cross-street!
- **Hardcoding `t < 1200` / `t >= 1300` timestamps**: Fails catastrophically on unseen shifted held-out seeds!
- **Heavy EMA smoothing on raw E2 occupancy**: Because upstream gating lowers mean occupancy while queue peaks stay high, heavy EMA causes false early release during an active bottleneck. Raw `max(occ)` hysteresis (`theta_on ≈ 20–30%`, `theta_off ≈ 8–12%`) tracks bottleneck state far more reliably.
- **Overwriting a working `controller.py` on the final step without `run_cal`**: Always validate any final edit with `run_cal` (or restore your best verified snapshot).

---

## Layer B — Worked `train_kb` Exemplar (`Ingolstadt_DE / intas_ingolstadt_gating_b023`)

- **Problem Diagnosis**: Upstream junction `cluster_25579770_2633530003_2633530004_2633530005` fed an intermediate link monitored by E2 detectors into an exogenous bottleneck junction. Baseline `S0_comp` (no gating): `Score = 0.1887` (`J_global = 5.0208`, FAIL); open-loop timer `t=1300s`: `Score = 0.286` (FAIL on shifted held-out seeds).
- **Solution Pattern**: Two programs (`p_gate = 20/60`, `p_norm = 46/34`, `p_norm` LAST in `tll.xml`) controlled by raw max-occupancy hysteresis (`theta_on = 25.0`, `theta_off = 10.0`) with all-red phase continuity:
  ```python
  class Controller:
      def __init__(self, traci):
          self.traci = traci
          self.tls = "<up_tls>"
          self.dets = ("<e2_1>", "<e2_2>", "<e2_3>")  # from README_TASK.md detectors
          self.want = False
          self.active = False

      def step(self, t):
          occ = max(self.traci.lanearea.getLastStepOccupancy(d) for d in self.dets)
          if not self.want and occ >= 25.0:
              self.want = True
          elif self.want and occ <= 10.0:
              self.want = False
          if self.want != self.active:
              st = self.traci.trafficlight.getRedYellowGreenState(self.tls)
              if st and all(c.lower() == "r" for c in st):
                  ph = self.traci.trafficlight.getPhase(self.tls)
                  self.traci.trafficlight.setProgram(self.tls, "p_gate" if self.want else "p_norm")
                  self.traci.trafficlight.setPhase(self.tls, (ph + 1) % 6)
                  self.active = self.want
  ```
- **Convergence**: `J_global` dropped from `5.0208 -> 0.9476` across all 8 unseen stochastic shifted held-out seeds (`PASS`, `safety = 0`).
