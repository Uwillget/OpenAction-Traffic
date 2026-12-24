def build(ctx):
    ctx.write_text("tll.xml", '<additional><tlLogic id="MEC00097" type="static" programID="prog_clear" offset="0">\n        <phase duration="28" state="rrrrrrrrrrGGrrrrrrrrrGG" />\n        <phase duration="3" state="rrrrrrrrrryyrrrrrrrrryy" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="32" state="rrrrrrGGGGrrrrrrrGGGGrr" />\n        <phase duration="3" state="rrrrrryyyyrrrrrrryyyyrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="rrrGGGrrrrrrrrrrGrrrrrr" />\n        <phase duration="3" state="rrryyyrrrrrrrrrryrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="GGGrrrrrrrrrGGGGrrrrrrr" />\n        <phase duration="3" state="yyyrrrrrrrrryyyyrrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n    </tlLogic>\n    <tlLogic id="MEC00097" type="static" programID="prog_pm" offset="0">\n        <phase duration="16" state="rrrrrrrrrrrGrrrrrrrrrrG" />\n        <phase duration="3" state="rrrrrrrrrrryrrrrrrrrrry" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="44" state="rrrrrrGGGGrrrrrrrGGGGrr" />\n        <phase duration="3" state="rrrrrryyyyrrrrrrryyyyrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="rrrGGGrrrrrrrrrrGrrrrrr" />\n        <phase duration="3" state="rrryyyrrrrrrrrrryrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="GGGrrrrrrrrrGGGGrrrrrrr" />\n        <phase duration="3" state="yyyrrrrrrrrryyyyrrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n    </tlLogic>\n<tlLogic id="MEC00097" type="static" programID="prog_am" offset="0">\n        <phase duration="32" state="rrrrrrrrrrGGrrrrrrrrrGG" />\n        <phase duration="3" state="rrrrrrrrrryyrrrrrrrrryy" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="28" state="rrrrrrGGGrrrrrrrrGGGrrr" />\n        <phase duration="3" state="rrrrrryyyrrrrrrrryyyrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="rrrGGGrrrrrrrrrrGrrrrrr" />\n        <phase duration="3" state="rrryyyrrrrrrrrrryrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n        <phase duration="15" state="GGGrrrrrrrrrGGGGrrrrrrr" />\n        <phase duration="3" state="yyyrrrrrrrrryyyyrrrrrrr" />\n        <phase duration="2" state="rrrrrrrrrrrrrrrrrrrrrrr" />\n    </tlLogic>\n    </additional>')

class Controller:
    def __init__(self, env):
        self.env = env
        self.sw_perm = False
        self.sw_clear = False
        self.sw_pm = False
        self.vlanes = ["E_MEC00096_MEC00097_3", "E_MEC00098_MEC00097_3"]

    def step(self, t):
        t_sw = 1800
        st = self.env.get_signal_state("MEC00097")
        is_ar = bool(st) and all(c.lower() == "r" for c in st)
        if not self.sw_perm and t >= t_sw:
            for vl in self.vlanes:
                self.env.set_lane_permissions(vl, allowed=["custom2"])
            self.sw_perm = True
        if self.sw_perm and not self.sw_clear and is_ar:
            ph = self.env.get_signal_phase("MEC00097")
            self.env.set_signal_program("MEC00097", "prog_clear", start_phase=(ph + 1) % 12)
            self.sw_clear = True
        elif self.sw_perm and not self.sw_pm and is_ar:
            has_res = any("custom1" in self.env.get_lane_vehicle_classes(vl) for vl in self.vlanes)
            if not has_res:
                ph = self.env.get_signal_phase("MEC00097")
                self.env.set_signal_program("MEC00097", "prog_pm", start_phase=(ph + 1) % 12)
                self.sw_pm = True
