# -*- coding: utf-8 -*-
class Controller:
    def __init__(self, traci):
        self.traci = traci
        self.tls = ['30243053', 'cluster_301572243_301573106_71643531', 'GS_4719409243', 'GS_33098957', 'cluster_301572279_301572963_33098956_9939470211', 'GS_30247434']
        self.g1 = '478725551#6'
        self.g2 = '908375888'
        self.r1 = ['478725551#6', '-908375883#3', '-293858828#3', '908375880', '1408525897#0', '1112801401#0', '449991617#0', '1353407054']
        self.r2 = ['908375888', '1321516487#0', '1408525897#0', '1112801401#0', '449991617#0', '1353407054']
        self.pA_base = 0.80
        self.pB_base = 0.80
        self.mode_flag = 'full'
        self.slowA = self.fastA = 0
        self.slowB = self.fastB = 0
        self.actA = False
        self.actB = False
        self.cur_p1 = 0.0
        self.cur_p2 = 0.0
        self.last_sw = [-999.0] * 6

    def _is_all_red(self, tid):
        st = self.traci.trafficlight.getRedYellowGreenState(tid)
        return bool(st) and all(c.lower() == "r" for c in st)

    def step(self, t):
        la = self.traci.lanearea
        if self.mode_flag == "always_divert":
            if self.cur_p1 != 0.70:
                self.traci.vms.setDiversion(self.g1, self.r1, 0.70)
                self.cur_p1 = 0.70
            return

        if self.mode_flag == "openloop_d1":
            # Open-loop overfit to Day 1 ([200, 800], Seg_A) with NO online sensor adaptation!
            self.actA = (200 <= t < 800)
            self.actB = False
        else:
            if la.getLastStepVehicleNumber("e2_segA") > 0:
                vA = la.getLastStepMeanSpeed("e2_segA")
                # Bounded crash-speed hysteresis (< 2.3 m/s sustained >= 36s) with immediate reset upon clearance!
                self.slowA = min(45, self.slowA + 1) if vA < 2.3 else max(0, self.slowA - 4)
                self.fastA = self.fastA + 1 if vA > 3.5 else 0
                if self.slowA >= 36:
                    self.actA = True
                    self.fastA = 0
                if self.fastA >= 4:
                    self.actA = False
                    self.slowA = 0
            else:
                self.slowA = max(0, self.slowA - 3)
                if self.actA:
                    self.fastA += 1
                    if self.fastA >= 12:
                        self.actA = False
                        self.slowA = 0

            if la.getLastStepVehicleNumber("e2_segB") > 0:
                vB = la.getLastStepMeanSpeed("e2_segB")
                self.slowB = min(45, self.slowB + 1) if vB < 2.3 else max(0, self.slowB - 4)
                self.fastB = self.fastB + 1 if vB > 3.5 else 0
                if self.slowB >= 36:
                    self.actB = True
                    self.fastB = 0
                if self.fastB >= 4:
                    self.actB = False
                    self.slowB = 0
            else:
                self.slowB = max(0, self.slowB - 3)
                if self.actB:
                    self.fastB += 1
                    if self.fastB >= 12:
                        self.actB = False
                        self.slowB = 0

        o_d1 = la.getLastStepOccupancy("e2_det1")
        o_d2 = la.getLastStepOccupancy("e2_det2")
        p1 = self.pA_base if self.actA else 0.0
        if p1 > 0 and max(o_d1, o_d2) > 48.0:
            p1 = max(0.35, p1 - 0.22)
        p2 = self.pB_base if (self.actB and not self.actA) else 0.0
        if p2 > 0 and o_d2 > 48.0:
            p2 = max(0.35, p2 - 0.22)

        if abs(p1 - self.cur_p1) > 0.01:
            if p1 <= 0.0: self.traci.vms.clearDiversion(self.g1)
            else: self.traci.vms.setDiversion(self.g1, self.r1, p1)
            self.cur_p1 = p1
        if abs(p2 - self.cur_p2) > 0.01:
            if p2 <= 0.0: self.traci.vms.clearDiversion(self.g2)
            else: self.traci.vms.setDiversion(self.g2, self.r2, p2)
            self.cur_p2 = p2

        if self.mode_flag == "vms_only_no_tls":
            return

        want = "prog_incA" if self.actA else ("prog_incB" if self.actB else "prog_norm")
        for i, tid in enumerate(self.tls):
            cur = self.traci.trafficlight.getProgram(tid)
            if cur != want and (t - self.last_sw[i]) >= 35.0 and self._is_all_red(tid):
                ph = self.traci.trafficlight.getPhase(tid)
                self.traci.trafficlight.setProgram(tid, want)
                self.traci.trafficlight.setPhase(tid, ph)
                self.last_sw[i] = t
