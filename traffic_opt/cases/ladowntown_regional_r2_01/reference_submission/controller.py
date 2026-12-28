# -*- coding: utf-8 -*-
class Controller:
    def __init__(self, traci):
        self.traci = traci
        self.tls = ['26666275', '71987057', '1736499182', '26666273', '1837240570', 'GS_13603275788']
        self.g1 = '161687300#0'
        self.g2 = '543624991#0'
        self.r1 = ['161687300#0', '405162744#0', '326489607', '-1002549048#2', '323126705#0', '1046059231#0', '405164498#0', '382229042', '607576339#0', '161890281#0', '399179069#0']
        self.r2 = ['543624991#0', '161688768#0', '1122667815#0', '323126705#0', '1046059231#0', '405164498#0', '382229042', '607576339#0', '161890281#0', '399179069#0']
        self.pA_base = 0.82
        self.pB_base = 0.82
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
            if self.cur_p1 != 0.65:
                self.traci.vms.setDiversion(self.g1, self.r1, 0.65)
                self.cur_p1 = 0.65
            return

        # Site A online detection (upstream mid-block E2 away from M2 red queue -> 22s confirmation avoids red-light false triggers!)
        if la.getLastStepVehicleNumber("e2_segA") > 0:
            vA = la.getLastStepMeanSpeed("e2_segA")
            self.slowA = self.slowA + 1 if vA < 4.5 else max(0, self.slowA - 2)
            self.fastA = self.fastA + 1 if vA > 6.5 else 0
            if self.slowA >= 22: self.actA = True
            if self.fastA >= 12: self.actA = False
        else:
            self.slowA = max(0, self.slowA - 1)
            if self.actA:
                self.fastA += 1
                if self.fastA >= 20: self.actA = False

        # Site B online detection (disabled in day1_only ablation!)
        if self.mode_flag != "day1_only":
            if la.getLastStepVehicleNumber("e2_segB") > 0:
                vB = la.getLastStepMeanSpeed("e2_segB")
                self.slowB = self.slowB + 1 if vB < 4.5 else max(0, self.slowB - 2)
                self.fastB = self.fastB + 1 if vB > 6.5 else 0
                if self.slowB >= 24: self.actB = True
                if self.fastB >= 12: self.actB = False
            else:
                self.slowB = max(0, self.slowB - 1)
                if self.actB:
                    self.fastB += 1
                    if self.fastB >= 20: self.actB = False

        # Queue-gated anti-Wardrop VMS diversion on BOTH gantries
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
