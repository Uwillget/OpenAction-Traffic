# Knowledge Card KB-R3 — Regional 4-Signal 3-Approach Tidal Hub Variable-Lane & Clearance Control

- **Source Split**: `train_kb` (`Luxembourg_LU`, case `luxembourglu_regional_r3_01`)
- **Cross-City Rule**: Derive the central 4-phase hub ID, 3 feeder signal IDs, 3 authorized dynamic lanes, and straight/left sensor lanes from `inputs/field_survey_report.json` and `inputs/starting.net.xml`.

## 1. Coupled Architecture (`extra.add.xml` + `tll.xml` + `controller.py`)
1. **6 Paired E2 Detectors**: Place 1 straight-lane E2 (`e2_s1..3`) and 1 dedicated left-lane E2 (`e2_l1..3`) across the 3 tidal approaches in `submission/extra.add.xml`.
2. **2-Regime 4-Signal `tll.xml`**: Author `prog_pm` (left-dominant splits at hub + feeders) and `prog_am` (straight-dominant splits, placed last) across the central hub and all 3 feeders.
3. **Active Upstream Clearance FSM + Exclusive Dynamic-Lane & 4-Signal Controller**:
   ```python
   class Controller:
       def __init__(self, traci):
           self.traci = traci
           self.hub = "<J_hub>"
           self.feeders = ["<J_f1>", "<J_f2>", "<J_f3>"]
           self.vlanes = ["<var_lane_1>", "<var_lane_2>", "<var_lane_3>"]
           self.s_dets = ["e2_s1", "e2_s2", "e2_s3"]
           self.l_dets = ["e2_l1", "e2_l2", "e2_l3"]
           self.state = "AM"          # AM -> CLOSING_PM -> PM
           self.closed = [False, False, False]
           self.ew_l = self.ew_s = 0.0
           self.clear_ok = 0
           self.sw_done = set()

       def _is_all_red(self, tid):
           st = self.traci.trafficlight.getRedYellowGreenState(tid)
           return bool(st) and all(c.lower() == "r" for c in st)

       def step(self, t):
           la = self.traci.lanearea
           ol = sum(la.getLastStepOccupancy(d) for d in self.l_dets) / len(self.l_dets)
           os_ = sum(la.getLastStepOccupancy(d) for d in self.s_dets) / len(self.s_dets)
           self.ew_l = 0.92 * self.ew_l + 0.08 * ol
           self.ew_s = 0.92 * self.ew_s + 0.08 * os_
           if self.state == "AM" and t >= 200 and self.ew_l >= 20.0 and (self.ew_l - self.ew_s) >= 6.0:
               self.state = "CLOSING_PM"
           elif self.state == "CLOSING_PM":
               for i, (fid, vl) in enumerate(zip(self.feeders, self.vlanes)):
                   if not self.closed[i] and self._is_all_red(fid):
                       self.traci.lane.setAllowed(vl, ["authority"])
                       self.closed[i] = True
               if all(self.closed):
                   if all(self.traci.lane.getLastStepVehicleNumber(vl) == 0 for vl in self.vlanes):
                       self.clear_ok += 1
                   else:
                       self.clear_ok = 0
                   if self.clear_ok >= 3:
                       for vl in self.vlanes:
                           self.traci.lane.setAllowed(vl, ["custom2"])
                       self.state = "PM"
           if self.state == "PM":
               for tid in [self.hub] + self.feeders:
                   if tid not in self.sw_done and self._is_all_red(tid):
                       ph = self.traci.trafficlight.getPhase(tid)
                       self.traci.trafficlight.setProgram(tid, "prog_pm")
                       self.traci.trafficlight.setPhase(tid, ph)
                       self.sw_done.add(tid)
   ```
