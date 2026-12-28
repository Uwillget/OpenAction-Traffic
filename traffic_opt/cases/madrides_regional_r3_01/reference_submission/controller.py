# -*- coding: utf-8 -*-
from collections import deque

class Controller:
    def __init__(self, traci):
        self.traci = traci
        self.tls = ['GS_cluster_1505106043_29802998', 'GS_cluster_1505106056_29802999', 'GS_cluster_143500439_1505106067', 'GS_cluster_1505106104_2937808257_2937808258_29803001_#1more']
        self.vlanes = ['367214520#3_1', '934394519#0_1', '-367214633#2_1']
        self.vdets = ['e2_wb_v', 'e2_eb_v', 'e2_cv_v']
        self.up_tls = ['GS_cluster_1505106043_29802998', 'GS_cluster_143500439_1505106067', 'GS_cluster_1505106056_29802999']
        self.mode_flag = 'full'
        self.fixed_t = 960
        self.win_l = deque(maxlen=110)
        self.win_s = deque(maxlen=110)
        self.pm_trigger = False
        self.closed_vl = [False] * len(self.vlanes)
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
                    if ms >= 20.0 and ms > ml + 4.0:
                        self.hold_cnt += 1
                        if self.hold_cnt >= 10:
                            self.pm_trigger = True
                    else:
                        self.hold_cnt = max(0, self.hold_cnt - 1)

        if not self.pm_trigger:
            return

        if self.mode_flag == "passive_wait":
            if not self.lanes_flipped:
                nv = sum(la.getLastStepVehicleNumber(d) for d in self.vdets)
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
            if (not all(self.closed_vl)) and self.mode_flag != "no_varlane":
                for i in range(len(self.vlanes)):
                    if (not self.closed_vl[i]) and self._is_all_red(self.up_tls[i]):
                        self.traci.lane.setDisallowed(self.vlanes[i], ["all"])
                        self.closed_vl[i] = True
                        if all(self.closed_vl):
                            self.clear_t0 = t
                return

            if (not self.lanes_flipped) and self.mode_flag != "no_varlane":
                if (t - self.clear_t0) < 115.0:
                    return
                nv = sum(la.getLastStepVehicleNumber(d) for d in self.vdets)
                if nv == 0 and self._is_all_red(self.tls[1]):
                    for vl in self.vlanes:
                        self.traci.lane.setAllowed(vl, ["custom2"])
                    self.lanes_flipped = True
                    ph = self.traci.trafficlight.getPhase(self.tls[1])
                    self.traci.trafficlight.setProgram(self.tls[1], "prog_pm")
                    self.traci.trafficlight.setPhase(self.tls[1], ph)
                    self.switched[1] = True
                return

        targets = [1] if self.mode_flag == "j2_only" else [0, 1, 2, 3]
        for i in targets:
            if not self.switched[i] and self._is_all_red(self.tls[i]):
                ph = self.traci.trafficlight.getPhase(self.tls[i])
                self.traci.trafficlight.setProgram(self.tls[i], "prog_pm")
                self.traci.trafficlight.setPhase(self.tls[i], ph)
                self.switched[i] = True
