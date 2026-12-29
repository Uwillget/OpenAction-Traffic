# Knowledge Card KB-R3 — Regional 4-Signal 3-Approach Tidal Hub Variable-Lane & Clearance Control

- **Source Split**: `train_kb` (`Luxembourg_LU`, case `luxembourglu_regional_r3_01`)
- **Cross-City Rule**: Derive the central 4-phase hub ID, 3 feeder signal IDs, 3 authorized dynamic lanes, and `vType` -> `vClass` mapping (`custom1` = AM left, `custom2` = PM through) from `inputs/field_survey_report.json`, `inputs/starting.net.xml`, and `inputs/calib_day1.rou.xml`. Do NOT write `import traci` in `submission/controller.py`.

## 1. Coupled Architecture (`extra.add.xml` + `tll.xml` + `controller.py`)
1. **6 E2 Detectors (`3` variable-lane clearance + `3` regime detection)**: Place `e2_v1..3` directly on the 3 authorized variable lanes (legally read via `traci.lanearea.getLastStepVehicleNumber`), plus `e2_l` on a dedicated left lane and `e2_s1, e2_s2` on dedicated straight lanes in `submission/extra.add.xml`.
2. **2-Regime 4-Signal `tll.xml`**: Author `prog_pm` (straight-dominant splits **plus shifting each variable lane's hub signal link from the AM left-turn phase to the PM straight-through phase**) and `prog_am` (left-dominant splits, placed last) for the central 4-phase hub and all 3 2-phase feeders, strictly preserving each signal's cycle length and total green sum from `inputs/starting.tll.xml`.
3. **Active Upstream Clearance FSM + Exclusive Dynamic-Lane & 4-Signal Controller**:
   ```python
   from collections import deque

   class Controller:
       def __init__(self, traci):
           self.traci = traci
           self.tls = ["<J_f1>", "<J_hub>", "<J_f2>", "<J_f3>"]
           self.vlanes = ["<var_lane_1>", "<var_lane_2>", "<var_lane_3>"]
           self.vdets = ["e2_v1", "e2_v2", "e2_v3"]
           self.up_tls = ["<up_tls_for_v1>", "<up_tls_for_v2>", "<up_tls_for_v3>"]
           self.win_l, self.win_s = deque(maxlen=110), deque(maxlen=110)
           self.pm_trigger = False
           self.closed_vl = [False] * 3
           self.clear_t0 = -999.0
           self.lanes_flipped = False
           self.switched = [False] * 4
           self.hold_cnt = 0

       def _is_all_red(self, tid):
           st = self.traci.trafficlight.getRedYellowGreenState(tid)
           return bool(st) and all(c.lower() == "r" for c in st)

       def step(self, t):
           la = self.traci.lanearea
           if not self.pm_trigger:
               self.win_l.append(la.getLastStepOccupancy("e2_l"))
               self.win_s.append(0.5 * (la.getLastStepOccupancy("e2_s1") + la.getLastStepOccupancy("e2_s2")))
               if len(self.win_l) >= 110 and t >= 260:
                   ml = sum(self.win_l) / len(self.win_l)
                   ms = sum(self.win_s) / len(self.win_s)
                   if ms >= 20.0 and ms > ml + 4.0:
                       self.hold_cnt += 1
                       if self.hold_cnt >= 10:
                           self.pm_trigger = True
                   else:
                       self.hold_cnt = max(0, self.hold_cnt - 1)
               return

           if not all(self.closed_vl):
               for i in range(len(self.vlanes)):
                   if (not self.closed_vl[i]) and self._is_all_red(self.up_tls[i]):
                       self.traci.lane.setDisallowed(self.vlanes[i], ["all"])
                       self.closed_vl[i] = True
                       if all(self.closed_vl):
                           self.clear_t0 = t
               return

           if not self.lanes_flipped:
               if (t - self.clear_t0) < 115.0:
                   return
               if sum(la.getLastStepVehicleNumber(d) for d in self.vdets) == 0 and self._is_all_red(self.tls[1]):
                   for vl in self.vlanes:
                       self.traci.lane.setAllowed(vl, ["custom2"])
                   self.lanes_flipped = True
                   ph = self.traci.trafficlight.getPhase(self.tls[1])
                   self.traci.trafficlight.setProgram(self.tls[1], "prog_pm")
                   self.traci.trafficlight.setPhase(self.tls[1], ph)
                   self.switched[1] = True
               return

           for i in range(4):
               if not self.switched[i] and self._is_all_red(self.tls[i]):
                   ph = self.traci.trafficlight.getPhase(self.tls[i])
                   self.traci.trafficlight.setProgram(self.tls[i], "prog_pm")
                   self.traci.trafficlight.setPhase(self.tls[i], ph)
                   self.switched[i] = True
   ```
