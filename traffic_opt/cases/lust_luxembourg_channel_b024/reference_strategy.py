def build(ctx):
    con = '<connections>\n    <delete from="--32278#6" to="-32974#1"/>\n    <delete from="--32278#6" to="--32278#5"/>\n    <delete from="--32278#6" to="--32974#0"/>\n    <connection from="--32278#6" to="-32974#1" fromLane="0" toLane="0"/>\n    <connection from="--32278#6" to="--32278#5" fromLane="1" toLane="0"/>\n    <connection from="--32278#6" to="--32974#0" fromLane="2" toLane="0"/>\n    <connection from="--32278#6" to="--32974#0" fromLane="3" toLane="1"/>\n    <delete from="-32278#5" to="--32974#0"/>\n    <delete from="-32278#5" to="-32278#6"/>\n    <delete from="-32278#5" to="-32974#1"/>\n    <connection from="-32278#5" to="--32974#0" fromLane="0" toLane="0"/>\n    <connection from="-32278#5" to="-32278#6" fromLane="1" toLane="0"/>\n    <connection from="-32278#5" to="-32974#1" fromLane="2" toLane="0"/>\n    <connection from="-32278#5" to="-32974#1" fromLane="3" toLane="1"/>\n    <delete from="--32974#1" to="--32278#5"/>\n    <delete from="--32974#1" to="--32974#0"/>\n    <delete from="--32974#1" to="-32278#6"/>\n    <connection from="--32974#1" to="--32278#5" fromLane="0" toLane="0"/>\n    <connection from="--32974#1" to="--32974#0" fromLane="0" toLane="0"/>\n    <connection from="--32974#1" to="-32278#6" fromLane="1" toLane="3"/>\n    <delete from="-32974#0" to="-32278#6"/>\n    <delete from="-32974#0" to="-32974#1"/>\n    <delete from="-32974#0" to="--32278#5"/>\n    <connection from="-32974#0" to="-32278#6" fromLane="0" toLane="0"/>\n    <connection from="-32974#0" to="-32974#1" fromLane="0" toLane="0"/>\n    <connection from="-32974#0" to="--32278#5" fromLane="1" toLane="3"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", '-11552')
    n = len(links)
    ew = set(['--32278#6', '-32278#5'])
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
    lines = ["<additional>", '<tlLogic id="-11552" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 30), ("EW_SR", 25), ("NS_L", 17), ("NS_SR", 18)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
