def build(ctx):
    con = '<connections>\n    <delete from="E_MEC00096_MEC00097" to="E_MEC00097_MEC00109"/>\n    <delete from="E_MEC00096_MEC00097" to="E_MEC00097_MEC00098"/>\n    <delete from="E_MEC00096_MEC00097" to="X_MEC00097_F_MEC00097_01"/>\n    <connection from="E_MEC00096_MEC00097" to="E_MEC00097_MEC00109" fromLane="0" toLane="0"/>\n    <connection from="E_MEC00096_MEC00097" to="E_MEC00097_MEC00098" fromLane="1" toLane="0"/>\n    <connection from="E_MEC00096_MEC00097" to="E_MEC00097_MEC00098" fromLane="2" toLane="1"/>\n    <connection from="E_MEC00096_MEC00097" to="X_MEC00097_F_MEC00097_01" fromLane="3" toLane="1"/>\n    <connection from="E_MEC00096_MEC00097" to="X_MEC00097_F_MEC00097_01" fromLane="4" toLane="2"/>\n    <delete from="E_MEC00098_MEC00097" to="X_MEC00097_F_MEC00097_01"/>\n    <delete from="E_MEC00098_MEC00097" to="E_MEC00097_MEC00096"/>\n    <delete from="E_MEC00098_MEC00097" to="E_MEC00097_MEC00109"/>\n    <connection from="E_MEC00098_MEC00097" to="X_MEC00097_F_MEC00097_01" fromLane="0" toLane="0"/>\n    <connection from="E_MEC00098_MEC00097" to="E_MEC00097_MEC00096" fromLane="1" toLane="0"/>\n    <connection from="E_MEC00098_MEC00097" to="E_MEC00097_MEC00096" fromLane="2" toLane="1"/>\n    <connection from="E_MEC00098_MEC00097" to="E_MEC00097_MEC00109" fromLane="3" toLane="2"/>\n    <connection from="E_MEC00098_MEC00097" to="E_MEC00097_MEC00109" fromLane="4" toLane="3"/>\n    <delete from="X_F_MEC00097_02_MEC00097" to="E_MEC00097_MEC00096"/>\n    <delete from="X_F_MEC00097_02_MEC00097" to="E_MEC00097_MEC00109"/>\n    <delete from="X_F_MEC00097_02_MEC00097" to="E_MEC00097_MEC00098"/>\n    <connection from="X_F_MEC00097_02_MEC00097" to="E_MEC00097_MEC00096" fromLane="0" toLane="0"/>\n    <connection from="X_F_MEC00097_02_MEC00097" to="E_MEC00097_MEC00109" fromLane="1" toLane="0"/>\n    <connection from="X_F_MEC00097_02_MEC00097" to="E_MEC00097_MEC00109" fromLane="2" toLane="1"/>\n    <connection from="X_F_MEC00097_02_MEC00097" to="E_MEC00097_MEC00109" fromLane="3" toLane="2"/>\n    <connection from="X_F_MEC00097_02_MEC00097" to="E_MEC00097_MEC00098" fromLane="4" toLane="2"/>\n    <delete from="E_MEC00109_MEC00097.307" to="E_MEC00097_MEC00098"/>\n    <delete from="E_MEC00109_MEC00097.307" to="X_MEC00097_F_MEC00097_01"/>\n    <delete from="E_MEC00109_MEC00097.307" to="E_MEC00097_MEC00096"/>\n    <connection from="E_MEC00109_MEC00097.307" to="E_MEC00097_MEC00098" fromLane="0" toLane="0"/>\n    <connection from="E_MEC00109_MEC00097.307" to="X_MEC00097_F_MEC00097_01" fromLane="1" toLane="0"/>\n    <connection from="E_MEC00109_MEC00097.307" to="X_MEC00097_F_MEC00097_01" fromLane="2" toLane="1"/>\n    <connection from="E_MEC00109_MEC00097.307" to="X_MEC00097_F_MEC00097_01" fromLane="3" toLane="2"/>\n    <connection from="E_MEC00109_MEC00097.307" to="E_MEC00097_MEC00096" fromLane="4" toLane="3"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", 'MEC00097')
    n = len(links)
    ew = set(['E_MEC00096_MEC00097', 'E_MEC00098_MEC00097'])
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
    lines = ["<additional>", '<tlLogic id="MEC00097" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 24), ("EW_SR", 23), ("NS_L", 21), ("NS_SR", 22)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
