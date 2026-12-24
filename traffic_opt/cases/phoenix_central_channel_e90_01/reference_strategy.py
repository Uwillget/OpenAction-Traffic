def build(ctx):
    con = '<connections>\n    <delete from="537986767#0" to="436947769#0"/>\n    <delete from="537986767#0" to="537986766#0"/>\n    <delete from="537986767#0" to="-436947767#1"/>\n    <connection from="537986767#0" to="436947769#0" fromLane="0" toLane="0"/>\n    <connection from="537986767#0" to="537986766#0" fromLane="1" toLane="0"/>\n    <connection from="537986767#0" to="-436947767#1" fromLane="2" toLane="1"/>\n    <connection from="537986767#0" to="-436947767#1" fromLane="3" toLane="2"/>\n    <delete from="-537986766#1" to="-436947767#1"/>\n    <delete from="-537986766#1" to="-537986767#1"/>\n    <delete from="-537986766#1" to="436947769#0"/>\n    <connection from="-537986766#1" to="-436947767#1" fromLane="0" toLane="0"/>\n    <connection from="-537986766#1" to="-537986767#1" fromLane="1" toLane="0"/>\n    <connection from="-537986766#1" to="436947769#0" fromLane="2" toLane="0"/>\n    <connection from="-537986766#1" to="436947769#0" fromLane="3" toLane="1"/>\n    <delete from="-436947769#1" to="537986766#0"/>\n    <delete from="-436947769#1" to="-436947767#1"/>\n    <delete from="-436947769#1" to="-537986767#1"/>\n    <connection from="-436947769#1" to="537986766#0" fromLane="0" toLane="0"/>\n    <connection from="-436947769#1" to="-436947767#1" fromLane="1" toLane="0"/>\n    <connection from="-436947769#1" to="-436947767#1" fromLane="2" toLane="1"/>\n    <connection from="-436947769#1" to="-537986767#1" fromLane="3" toLane="1"/>\n    <delete from="436947767#0" to="-537986767#1"/>\n    <delete from="436947767#0" to="436947769#0"/>\n    <delete from="436947767#0" to="537986766#0"/>\n    <connection from="436947767#0" to="-537986767#1" fromLane="0" toLane="0"/>\n    <connection from="436947767#0" to="436947769#0" fromLane="1" toLane="0"/>\n    <connection from="436947767#0" to="537986766#0" fromLane="2" toLane="1"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", '41649612')
    n = len(links)
    ew = set(['-537986766#1', '537986767#0'])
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
    lines = ["<additional>", '<tlLogic id="41649612" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 30), ("EW_SR", 25), ("NS_L", 18), ("NS_SR", 17)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
