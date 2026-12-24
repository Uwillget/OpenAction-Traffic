def build(ctx):
    links = ctx.tls_links("starting.net.xml", 'cluster_25579770_2633530003_2633530004_2633530005')
    n = len(links)
    ns = set(['257907860#1.168', '31342064#1.83'])
    vmap = {'31342064#1.83': 1, '257907860#1.168': 1}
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
        ls = ['<tlLogic id="cluster_25579770_2633530003_2633530004_2633530005" type="static" programID="' + pid + '" offset="0">']
        for grp, dur in zip(("NS_L", "NS_SR", "EW_L", "EW_SR"), splits):
            g = st(grp)
            y = "".join("y" if c == "G" else "r" for c in g)
            ls += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
        ls.append("</tlLogic>")
        return ls
    lines = ["<additional>"]
    lines += build_prog("prog_pm", (24, 32, 17, 17), False, True)
    lines += build_prog("prog_clear", (26, 30, 17, 17), True, True)
    lines += build_prog("prog_am", (30, 26, 17, 17), True, False)
    lines.append("</additional>")
    ctx.write_text("tll.xml", chr(10).join(lines))

