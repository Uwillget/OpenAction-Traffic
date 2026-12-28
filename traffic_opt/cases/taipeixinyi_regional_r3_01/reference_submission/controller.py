# -*- coding: utf-8 -*-
from collections import deque

class Controller:
    def __init__(self, traci):
        self.traci = traci
        self.tls = ['cluster_623479512_623479516', 'cluster_618955792_618955793_618956117_618956126', 'cluster_618955898_618955901', 'cluster_618956038_618956039']
        self.vlanes = ['304408986#0_2', '255431333#11_2', '1044172127#0_1']
        self.mode_flag = 'full'
        self.fixed_t = 960
        # Exact 1-cycle (110s) cycle-invariant rolling average filters out intra-cycle stop-bar red/green oscillation!
        self.win_l = deque(maxlen=110)
        self.win_s = deque(maxlen=110)
        self.pm_trigger = False
        self.closed_vl = [False, False, False]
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
            if self.mode_flag == "fixed_timer":
                if t >= self.fixed_t:
                    self.pm_trigger = True
            else:
                o_l = la.getLastStepOccupancy("e2_wb_l")
                o_s = 0.5 * (la.getLastStepOccupancy("e2_wb_s") + la.getLastStepOccupancy("e2_eb_s"))
                self.win_l.append(o_l)
                self.win_s.append(o_s)
                if len(self.win_l) >= 110 and t >= 260:
                    ml = sum(self.win_l) / len(self.win_l)
                    ms = sum(self.win_s) / len(self.win_s)
                    if ms >= 22.0 and ml <= 26.0 and ms > ml + 4.0:
                        self.hold_cnt += 1
                        if self.hold_cnt >= 10:
                            self.pm_trigger = True
                    else:
                        self.hold_cnt = max(0, self.hold_cnt - 1)

        if not self.pm_trigger:
            return

        # Passive-wait ablation (skips setDisallowed(["all"]) active gantry closure, waits passively for 0-car gap!)
        if self.mode_flag == "passive_wait":
            if not self.lanes_flipped:
                nv = (
                    la.getLastStepVehicleNumber("e2_wb_v")
                    + la.getLastStepVehicleNumber("e2_eb_v")
                    + la.getLastStepVehicleNumber("e2_nb_v")
                )
                if nv == 0 and self._is_all_red(self.tls[1]):
                    for vl in self.vlanes:
                        self.traci.lane.setAllowed(vl, ["custom2"])
                    self.lanes_flipped = True
                    ph = self.traci.trafficlight.getPhase(self.tls[1])
                    self.traci.trafficlight.setProgram(self.tls[1], "prog_pm")
                    self.traci.trafficlight.setPhase(self.tls[1], ph)
                    self.switched[1] = True
                return
        else:
            # Step A1: Close each variable lane strictly at its UPSTREAM signal's all-red boundary (J1 for WB, J3 for EB, J2 for NB)!
            if (not all(self.closed_vl)) and self.mode_flag != "no_varlane":
                up_tls = [self.tls[0], self.tls[2], self.tls[1]]
                for idx_v in (0, 1, 2):
                    if (not self.closed_vl[idx_v]) and self._is_all_red(up_tls[idx_v]):
                        self.traci.lane.setDisallowed(self.vlanes[idx_v], ["all"])
                        self.closed_vl[idx_v] = True
                        if all(self.closed_vl):
                            self.clear_t0 = t
                return

            # Step A2: Wait >= 1 full signal cycle (115s) + empty E2 sensor confirmation on all 3 lanes!
            if (not self.lanes_flipped) and self.mode_flag != "no_varlane":
                if (t - self.clear_t0) < 115.0:
                    return
                nv = (
                    la.getLastStepVehicleNumber("e2_wb_v")
                    + la.getLastStepVehicleNumber("e2_eb_v")
                    + la.getLastStepVehicleNumber("e2_nb_v")
                )
                if nv == 0 and self._is_all_red(self.tls[1]):
                    for vl in self.vlanes:
                        self.traci.lane.setAllowed(vl, ["custom2"])
                    self.lanes_flipped = True
                    ph = self.traci.trafficlight.getPhase(self.tls[1])
                    self.traci.trafficlight.setProgram(self.tls[1], "prog_pm")
                    self.traci.trafficlight.setPhase(self.tls[1], ph)
                    self.switched[1] = True
                return

        # Step B: Switch remaining corridor signals (J1, J3, J4 unless j2_only) at all-red boundaries!
        targets = [1] if self.mode_flag == "j2_only" else [0, 1, 2, 3]
        for i in targets:
            if not self.switched[i] and self._is_all_red(self.tls[i]):
                ph = self.traci.trafficlight.getPhase(self.tls[i])
                self.traci.trafficlight.setProgram(self.tls[i], "prog_pm")
                self.traci.trafficlight.setPhase(self.tls[i], ph)
                self.switched[i] = True
