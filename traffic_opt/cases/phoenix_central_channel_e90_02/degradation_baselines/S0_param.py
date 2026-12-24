def build(ctx):
    con = '<connections>\n    <delete from="-436947777#1" to="422264018#0"/>\n    <delete from="-436947777#1" to="436947770#0"/>\n    <delete from="-436947777#1" to="422094710#0"/>\n    <connection from="-436947777#1" to="422264018#0" fromLane="0" toLane="0"/>\n    <connection from="-436947777#1" to="436947770#0" fromLane="1" toLane="0"/>\n    <connection from="-436947777#1" to="422094710#0" fromLane="2" toLane="0"/>\n    <connection from="-436947777#1" to="422094710#0" fromLane="3" toLane="1"/>\n    <delete from="-436947770#1" to="422094710#0"/>\n    <delete from="-436947770#1" to="436947777#0"/>\n    <delete from="-436947770#1" to="422264018#0"/>\n    <connection from="-436947770#1" to="422094710#0" fromLane="0" toLane="0"/>\n    <connection from="-436947770#1" to="436947777#0" fromLane="1" toLane="0"/>\n    <connection from="-436947770#1" to="422264018#0" fromLane="2" toLane="0"/>\n    <connection from="-436947770#1" to="422264018#0" fromLane="3" toLane="1"/>\n    <delete from="436946290#0" to="436947770#0"/>\n    <delete from="436946290#0" to="422094710#0"/>\n    <delete from="436946290#0" to="436947777#0"/>\n    <connection from="436946290#0" to="436947770#0" fromLane="0" toLane="0"/>\n    <connection from="436946290#0" to="422094710#0" fromLane="1" toLane="0"/>\n    <connection from="436946290#0" to="436947777#0" fromLane="2" toLane="2"/>\n    <delete from="436946287#0" to="436947777#0"/>\n    <delete from="436946287#0" to="422264018#0"/>\n    <delete from="436946287#0" to="436947770#0"/>\n    <connection from="436946287#0" to="436947777#0" fromLane="0" toLane="0"/>\n    <connection from="436946287#0" to="422264018#0" fromLane="1" toLane="0"/>\n    <connection from="436946287#0" to="422264018#0" fromLane="2" toLane="1"/>\n    <connection from="436946287#0" to="436947770#0" fromLane="3" toLane="1"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", 'cluster_1526072530_1675450191_331945398')
    n = len(links)
    ew = set(['-436947770#1', '-436947777#1'])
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
    lines = ["<additional>", '<tlLogic id="cluster_1526072530_1675450191_331945398" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 24), ("EW_SR", 24), ("NS_L", 21), ("NS_SR", 21)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
