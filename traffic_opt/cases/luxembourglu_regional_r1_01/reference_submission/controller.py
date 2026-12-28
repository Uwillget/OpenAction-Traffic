# -*- coding: utf-8 -*-
class Controller:
    def __init__(self, traci):
        self.traci = traci
        self.tls = ['-20994', '-20674', '-8782', '-11144', '-1086']
        self.vms_e = '-30892#6'
        self.vms_rt = ['-30892#6', '-30892#7', '-30892#8', '-30892#9', '-30892#10~0', 'BORROW_LANE', '-30892#10~4', '-30892#11', '-30892#12', '-30892#13']
        self.p_b = 0.50
        self.adaptive = True
        self.cdets = ['e2_crs_1', 'e2_crs_2', 'e2_crs_3', 'e2_crs_4']
        self.vms_set = False
        self.ew_c = 0.0
        self.ew_a = 0.0
        self.mode = "prog_art"
        self.last_sw = [-999.0] * 5

    def _is_all_red(self, tid):
        st = self.traci.trafficlight.getRedYellowGreenState(tid)
        return bool(st) and all(c.lower() == "r" for c in st)

    def step(self, t):
        if self.p_b > 0 and not self.vms_set:
            self.traci.vms.setDiversion(self.vms_e, self.vms_rt, self.p_b)
            self.vms_set = True
        if not self.adaptive:
            return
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
            cur = self.traci.trafficlight.getProgram(tid)
            if cur != self.mode and (t - self.last_sw[i]) >= 40.0 and self._is_all_red(tid):
                ph = self.traci.trafficlight.getPhase(tid)
                self.traci.trafficlight.setProgram(tid, self.mode)
                self.traci.trafficlight.setPhase(tid, ph)
                self.last_sw[i] = t
