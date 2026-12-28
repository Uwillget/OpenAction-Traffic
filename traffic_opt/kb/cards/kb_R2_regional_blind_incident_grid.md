# Knowledge Card KB-R2 — Regional 2x3 (6-Signal) Grid Blind Multi-Site Incident Co-Control

- **Source Split**: `train_kb` (`Luxembourg_LU`, case `luxembourglu_regional_r2_01`)
- **Cross-City Rule**: Do NOT create `submission/network.net.xml` (geometry is locked). Derive the 6 signal IDs (`M1..M3, D1..D3`), two authorized VMS gantries, detour routes, and upstream-half block detector lanes from `inputs/field_survey_report.json` and `inputs/starting.net.xml`.

## 1. Coupled Architecture (`extra.add.xml` + `tll.xml` + `controller.py`)
1. **6 E2 Detectors**: Place `e2_segA` and `e2_segB` on the upstream half of Block 1 and Block 2 straight lanes (away from stop-bar queues), `e2_det1` and `e2_det2` on parallel detour segments `D1->D2` and `D2->D3`, and up to 2 cross-street sensors.
2. **3-Regime 6-Signal `tll.xml`**: Author `prog_incA` (boost M1->D1, D1–D3, D3->M3), `prog_incB` (boost M2->D2, D2–D3, D3->M3), and `prog_norm` (placed last) across all 6 signals with distance-based offsets.
3. **Bounded-Hysteresis Dual-Gantry VMS + 6-Signal Co-Controller**:
   ```python
   class Controller:
       def __init__(self, traci):
           self.traci = traci
           self.tls = ["<M1>", "<M2>", "<M3>", "<D1>", "<D2>", "<D3>"]
           self.g1, self.g2 = "<gantry_M1_edge>", "<gantry_M2_edge>"
           self.r1, self.r2 = ["<det1_edges...>"], ["<det2_edges...>"]
           self.slowA = self.fastA = self.slowB = self.fastB = 0
           self.actA = self.actB = False
           self.cur_p1 = self.cur_p2 = 0.0
           self.last_sw = [-999.0] * 6

       def _is_all_red(self, tid):
           st = self.traci.trafficlight.getRedYellowGreenState(tid)
           return bool(st) and all(c.lower() == "r" for c in st)

       def _update_site(self, la, det_id, slow, fast, active):
           if la.getLastStepVehicleNumber(det_id) > 0:
               v = la.getLastStepMeanSpeed(det_id)
               slow = min(45, slow + 1) if v < 2.3 else max(0, slow - 4)
               fast = fast + 1 if v > 3.5 else 0
               if slow >= 36: active, fast = True, 0
               if fast >= 4: active, slow = False, 0
           else:
               slow = max(0, slow - 3)
               if active:
                   fast += 1
                   if fast >= 12: active, slow = False, 0
           return slow, fast, active

       def step(self, t):
           la = self.traci.lanearea
           self.slowA, self.fastA, self.actA = self._update_site(la, "e2_segA", self.slowA, self.fastA, self.actA)
           self.slowB, self.fastB, self.actB = self._update_site(la, "e2_segB", self.slowB, self.fastB, self.actB)
           od1, od2 = la.getLastStepOccupancy("e2_det1"), la.getLastStepOccupancy("e2_det2")
           p1 = (0.50 if max(od1, od2) > 48.0 else 0.72) if self.actA else 0.0
           p2 = (0.50 if od2 > 48.0 else 0.72) if (self.actB and not self.actA) else 0.0
           for g, r, p, cur_attr in ((self.g1, self.r1, p1, "cur_p1"), (self.g2, self.r2, p2, "cur_p2")):
               if abs(p - getattr(self, cur_attr)) > 0.01:
                   if p <= 0.0: self.traci.vms.clearDiversion(g)
                   else: self.traci.vms.setDiversion(g, r, p)
                   setattr(self, cur_attr, p)
           want = "prog_incA" if self.actA else ("prog_incB" if self.actB else "prog_norm")
           for i, tid in enumerate(self.tls):
               if self.traci.trafficlight.getProgram(tid) != want and (t - self.last_sw[i]) >= 35.0 and self._is_all_red(tid):
                   ph = self.traci.trafficlight.getPhase(tid)
                   self.traci.trafficlight.setProgram(tid, want)
                   self.traci.trafficlight.setPhase(tid, ph)
                   self.last_sw[i] = t
   ```
