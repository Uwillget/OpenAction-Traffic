# Knowledge Card KB-R1 — Regional 5-Signal Work-Zone Contraflow & Adaptive Corridor Coordination

- **Source Split**: `train_kb` (`Luxembourg_LU`, case `luxembourglu_regional_r1_01`)
- **Cross-City Rule**: Derive all 5 signal IDs, work-zone/opposing split edge IDs, authorized VMS gantry edge, corridor destination edge, and inter-junction distances from `inputs/field_survey_report.json` and `inputs/starting.net.xml`. Do NOT write `import traci` in `submission/controller.py`.

## 1. Coupled Architecture (`network.net.xml` + `extra.add.xml` + `tll.xml` + `controller.py`)
1. **Mid-Block Capacity-Conserving `BORROW_LANE` (`netconvert`, 0 credits)**: Export plain XML (`netconvert -s inputs/starting.net.xml --plain-output-prefix scratch/plain`). Keep all 5 signalized junctions unchanged; reduce `<opp_edge>~1` by 1 lane; add 1-lane `<edge id="BORROW_LANE" from="<end_of_wz~0>" to="<start_of_wz~4>" numLanes="1" speed="13.89" shape="<reversed_shape_of_opp~1>"/>` with 1-to-1 connections `<wz_edge>~0` (inner lane) -> `BORROW_LANE` -> `<wz_edge>~4` (inner lane) while preserving `<wz_edge>~0 -> <wz_edge>~1`; compile `submission/network.net.xml` with `--ignore-errors.edge-type --offset.disable-normalization true --no-turnarounds true`.
2. **6 E2 Sensors + 2-Program 5-Signal `tll.xml`**: Place 2 arterial E2 sensors (`e2_art_f`, `e2_art_o`) and up to 4 cross-street E2 sensors (`e2_crs_1..4`) in `submission/extra.add.xml`. Define `prog_cross` (high cross green) and `prog_art` (high arterial green, placed last) for all 5 signals with distance-based offsets (`cum_dist / 12.5 % cycle`).
3. **VMS Split + Multi-Signal All-Red Hysteresis Controller**:
   ```python
   class Controller:
       def __init__(self, traci):
           self.traci = traci
           self.tls = ["<J1>", "<J2>", "<J3>", "<J4>", "<J5>"]
           self.vms_e = "<authorized_vms_edge>"
           self.vms_rt = ["<authorized_vms_edge>", "...", "BORROW_LANE", "...", "<fwd_dest_edge>"]
           self.cdets = ["e2_crs_1", "e2_crs_2", "e2_crs_3", "e2_crs_4"]
           self.vms_set, self.ew_c, self.ew_a = False, 0.0, 0.0
           self.mode, self.last_sw = "prog_art", [-999.0] * 5

       def _is_all_red(self, tid):
           st = self.traci.trafficlight.getRedYellowGreenState(tid)
           return bool(st) and all(c.lower() == "r" for c in st)

       def step(self, t):
           if not self.vms_set:
               self.traci.vms.setDiversion(self.vms_e, self.vms_rt, 0.50)
               self.vms_set = True
           la = self.traci.lanearea
           oc = sum(la.getLastStepOccupancy(d) for d in self.cdets) / max(1, len(self.cdets))
           oa = 0.5 * (la.getLastStepOccupancy("e2_art_f") + la.getLastStepOccupancy("e2_art_o"))
           self.ew_c = 0.94 * self.ew_c + 0.06 * oc
           self.ew_a = 0.94 * self.ew_a + 0.06 * oa
           if self.mode == "prog_art" and self.ew_c >= 22.0:
               self.mode = "prog_cross"
           elif self.mode == "prog_cross" and self.ew_c <= 11.0 and self.ew_a >= 14.0:
               self.mode = "prog_art"
           for i, tid in enumerate(self.tls):
               if self.traci.trafficlight.getProgram(tid) != self.mode and (t - self.last_sw[i]) >= 40.0 and self._is_all_red(tid):
                   ph = self.traci.trafficlight.getPhase(tid)
                   self.traci.trafficlight.setProgram(tid, self.mode)
                   self.traci.trafficlight.setPhase(tid, ph)
                   self.last_sw[i] = t
   ```
