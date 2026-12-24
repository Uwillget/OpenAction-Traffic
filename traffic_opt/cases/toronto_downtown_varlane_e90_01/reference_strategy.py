def build(ctx):
    links = ctx.tls_links("starting.net.xml", 'cluster_1895180032_32547297_32547299')
    n = len(links)
    ns = set(['21674222#0', '62058056'])
    vmap = {'21674222#0': 1, '62058056': 1}
    def build_prog(pid, splits, var_left, var_thru):
        def st(grp):
            out = []
            for lk in links:
                fe = lk["from"]
                is_ns = fe in ns
                d = lk["dir"].lower()
                fl = lk["fromLane"]
                if is_ns and fl == vmap.get(fe, -1):
                    if grp == "NS_L" and d == "l" and var_left: out.append("G")
                    elif grp == "NS_SR" and d in ("s", "r") and var_thru: out.append("G")
                    else: out.append("r")
                elif grp == "NS_L" and is_ns and d == "l": out.append("G")
                elif grp == "NS_SR" and is_ns and d in ("s", "r"): out.append("G")
                elif grp == "EW_L" and (not is_ns) and d == "l": out.append("G")
                elif grp == "EW_SR" and (not is_ns) and d in ("s", "r"): out.append("G")
                else: out.append("r")
            return "".join(out)
        ar = "r" * n
        ls = ['<tlLogic id="cluster_1895180032_32547297_32547299" type="static" programID="' + pid + '" offset="0">']
        for grp, dur in zip(("NS_L", "NS_SR", "EW_L", "EW_SR"), splits):
            g = st(grp)
            y = "".join("y" if c == "G" else "r" for c in g)
            ls += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
        ls.append("</tlLogic>")
        return ls
    lines = ["<additional>"]
    lines += build_prog("prog_pm", (26, 34, 14, 16), False, True)
    lines += build_prog("prog_clear", (28, 32, 14, 16), True, True)
    lines += build_prog("prog_am", (32, 28, 14, 16), True, False)
    lines.append("</additional>")
    ctx.write_text("tll.xml", chr(10).join(lines))

class Controller:
    def __init__(self, env):
        self.env = env
        self.sw_perm = False
        self.sw_clear = False
        self.sw_pm = False
        self.vlanes = ['21674222#0_1', '62058056_1']
    def step(self, t):
        t_sw = 1830
        if t_sw is None:
            return
        st = self.env.get_signal_state('cluster_1895180032_32547297_32547299')
        is_ar = bool(st) and all(c.lower() == "r" for c in st)
        if not self.sw_perm and t >= t_sw:
            for vl in self.vlanes:
                self.env.set_lane_permissions(vl, allowed=["custom2"])
            self.sw_perm = True
        if self.sw_perm and not self.sw_clear and is_ar:
            ph = self.env.get_signal_phase('cluster_1895180032_32547297_32547299')
            self.env.set_signal_program('cluster_1895180032_32547297_32547299', "prog_clear", start_phase=(ph + 1) % 12)
            self.sw_clear = True
        elif self.sw_perm and not self.sw_pm and is_ar:
            has_res = any("custom1" in self.env.get_lane_vehicle_classes(vl) for vl in self.vlanes)
            if not has_res:
                ph = self.env.get_signal_phase('cluster_1895180032_32547297_32547299')
                self.env.set_signal_program('cluster_1895180032_32547297_32547299', "prog_pm", start_phase=(ph + 1) % 12)
                self.sw_pm = True
