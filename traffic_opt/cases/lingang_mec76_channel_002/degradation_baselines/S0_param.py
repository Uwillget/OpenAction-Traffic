def build(ctx):
    con = '<connections>\n    <delete from="E_MEC00075_MEC00076" to="E_MEC00076_MEC00104"/>\n    <delete from="E_MEC00075_MEC00076" to="E_MEC00076_C_76_1_S"/>\n    <delete from="E_MEC00075_MEC00076" to="E_MEC00076_MEC00119"/>\n    <connection from="E_MEC00075_MEC00076" to="E_MEC00076_MEC00104" fromLane="0" toLane="0"/>\n    <connection from="E_MEC00075_MEC00076" to="E_MEC00076_C_76_1_S" fromLane="1" toLane="1"/>\n    <connection from="E_MEC00075_MEC00076" to="E_MEC00076_MEC00119" fromLane="2" toLane="1"/>\n    <connection from="E_MEC00075_MEC00076" to="E_MEC00076_MEC00119" fromLane="3" toLane="2"/>\n    <delete from="E_C_76_1_N_MEC00076" to="E_MEC00076_MEC00119"/>\n    <delete from="E_C_76_1_N_MEC00076" to="E_MEC00076_MEC00075"/>\n    <delete from="E_C_76_1_N_MEC00076" to="E_MEC00076_MEC00104"/>\n    <connection from="E_C_76_1_N_MEC00076" to="E_MEC00076_MEC00119" fromLane="0" toLane="0"/>\n    <connection from="E_C_76_1_N_MEC00076" to="E_MEC00076_MEC00075" fromLane="1" toLane="1"/>\n    <connection from="E_C_76_1_N_MEC00076" to="E_MEC00076_MEC00104" fromLane="2" toLane="1"/>\n    <connection from="E_C_76_1_N_MEC00076" to="E_MEC00076_MEC00104" fromLane="3" toLane="2"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", "MEC00076")
    n = len(links)
    ew = {"E_MEC00075_MEC00076", "E_C_76_1_N_MEC00076"}
    def st(grp):
        out = []
        for lk in links:
            d = lk["dir"].lower()
            is_ew = lk["from"] in ew
            if grp == "EW_L" and is_ew and d == "l": out.append("G")
            elif grp == "EW_SR" and is_ew and d in ("s", "r"): out.append("G")
            elif grp == "NS_L" and (not is_ew) and d == "l": out.append("G")
            elif grp == "NS_SR" and (not is_ew) and d in ("s", "r"): out.append("G")
            else: out.append("r")
        return "".join(out)
    ar = "r" * n
    lines = ["<additional>", '<tlLogic id="MEC00076" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 32), ("EW_SR", 17), ("NS_L", 20), ("NS_SR", 21)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", "\n".join(lines))
