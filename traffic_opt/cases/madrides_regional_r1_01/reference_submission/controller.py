# -*- coding: utf-8 -*-
class Controller:
    def __init__(self, traci):
        self.traci = traci
        self.tls = ['GS_cluster_1505184330_25552416', 'GS_cluster_1505184338_28096486', 'GS_cluster_1505184351_28096489', 'GS_cluster_1505184360_28096492', 'GS_cluster_1505184366_28096709']
        self.c_dets = ["e2_c1", "e2_c2", "e2_c3", "e2_c4", "e2_c5"]
        self.vms_edge = '137519645#0'
        self.alt_route = ['137519645#0', '912795013#0~0', 'BORROW_LANE', '912795013#0~4', '137519644#0', '1339262634#0', '137519642#0', '137519643#0']
        self.vms_prob = 0.50
        self.use_adaptive = True
        self.vms_done = False
        self.art_ewma = 0.0
        self.crs_ewma = 0.0
        self.want = "prog_art"
        self.last_sw = [-999.0] * 5

    def _is_all_red(self, tid):
        st = self.traci.trafficlight.getRedYellowGreenState(tid)
        return bool(st) and all(c.lower() == "r" for c in st)

    def step(self, t):
        if (not self.vms_done) and self.vms_prob > 0:
            self.traci.vms.setDiversion(self.vms_edge, self.alt_route, self.vms_prob)
            self.vms_done = True
        if not self.use_adaptive:
            return
        la = self.traci.lanearea
        a_occ = la.getLastStepOccupancy("e2_art_j2")
        # Corridor-wide synchronized regime detection (preserves 5-signal green-wave offset lock!)
        c_occs = sorted([la.getLastStepOccupancy(d) for d in self.c_dets], reverse=True)
        c_rep = 0.5 * (c_occs[0] + c_occs[1])
        self.art_ewma = 0.80 * self.art_ewma + 0.20 * a_occ
        self.crs_ewma = 0.80 * self.crs_ewma + 0.20 * c_rep

        if self.crs_ewma >= 26.0 and self.crs_ewma > self.art_ewma + 4.0:
            self.want = "prog_cross"
        elif self.crs_ewma < 16.0 or (self.art_ewma > self.crs_ewma + 4.0):
            self.want = "prog_art"

        for i, tid in enumerate(self.tls):
            cur = self.traci.trafficlight.getProgram(tid)
            if cur != self.want and (t - self.last_sw[i]) >= 30.0 and self._is_all_red(tid):
                ph = self.traci.trafficlight.getPhase(tid)
                self.traci.trafficlight.setProgram(tid, self.want)
                self.traci.trafficlight.setPhase(tid, ph)
                self.last_sw[i] = t
