def build(ctx):
    con = '<connections>\n    <delete from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00012"/>\n    <delete from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_C_76_1_N"/>\n    <delete from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00011"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00012" fromLane="0" toLane="0"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_C_76_1_N" fromLane="1" toLane="0"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_C_76_1_N" fromLane="2" toLane="1"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00011" fromLane="3" toLane="2"/>\n    <connection from="X_F_MEC00001_02_MEC00001" to="E_MEC00001_MEC00011" fromLane="4" toLane="3"/>\n    <delete from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00011"/>\n    <delete from="E_C_76_1_S_MEC00001" to="X_MEC00001_F_MEC00001_01"/>\n    <delete from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00012"/>\n    <connection from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00011" fromLane="0" toLane="0"/>\n    <connection from="E_C_76_1_S_MEC00001" to="X_MEC00001_F_MEC00001_01" fromLane="1" toLane="0"/>\n    <connection from="E_C_76_1_S_MEC00001" to="X_MEC00001_F_MEC00001_01" fromLane="2" toLane="1"/>\n    <connection from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00012" fromLane="3" toLane="2"/>\n    <connection from="E_C_76_1_S_MEC00001" to="E_MEC00001_MEC00012" fromLane="4" toLane="3"/>\n    <delete from="E_MEC00011_MEC00001" to="X_MEC00001_F_MEC00001_01"/>\n    <delete from="E_MEC00011_MEC00001" to="E_MEC00001_MEC00012"/>\n    <delete from="E_MEC00011_MEC00001" to="E_MEC00001_C_76_1_N"/>\n    <connection from="E_MEC00011_MEC00001" to="X_MEC00001_F_MEC00001_01" fromLane="0" toLane="0"/>\n    <connection from="E_MEC00011_MEC00001" to="E_MEC00001_MEC00012" fromLane="1" toLane="0"/>\n    <connection from="E_MEC00011_MEC00001" to="E_MEC00001_MEC00012" fromLane="2" toLane="1"/>\n    <connection from="E_MEC00011_MEC00001" to="E_MEC00001_C_76_1_N" fromLane="3" toLane="3"/>\n    <delete from="E_MEC00012_MEC00001" to="E_MEC00001_C_76_1_N"/>\n    <delete from="E_MEC00012_MEC00001" to="E_MEC00001_MEC00011"/>\n    <delete from="E_MEC00012_MEC00001" to="X_MEC00001_F_MEC00001_01"/>\n    <connection from="E_MEC00012_MEC00001" to="E_MEC00001_C_76_1_N" fromLane="0" toLane="0"/>\n    <connection from="E_MEC00012_MEC00001" to="E_MEC00001_MEC00011" fromLane="1" toLane="0"/>\n    <connection from="E_MEC00012_MEC00001" to="E_MEC00001_MEC00011" fromLane="2" toLane="1"/>\n    <connection from="E_MEC00012_MEC00001" to="E_MEC00001_MEC00011" fromLane="3" toLane="2"/>\n    <connection from="E_MEC00012_MEC00001" to="X_MEC00001_F_MEC00001_01" fromLane="4" toLane="3"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", 'MEC00001')
    n = len(links)
    ew = set(['E_C_76_1_S_MEC00001', 'X_F_MEC00001_02_MEC00001'])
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
    lines = ["<additional>", '<tlLogic id="MEC00001" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 24), ("EW_SR", 23), ("NS_L", 21), ("NS_SR", 22)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
