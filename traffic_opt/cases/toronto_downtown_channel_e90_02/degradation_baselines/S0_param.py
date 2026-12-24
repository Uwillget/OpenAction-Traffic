def build(ctx):
    con = '<connections>\n    <delete from="223420013#0" to="5686883#0"/>\n    <delete from="223420013#0" to="5686885#0"/>\n    <delete from="223420013#0" to="-222151618#6"/>\n    <connection from="223420013#0" to="5686883#0" fromLane="0" toLane="0"/>\n    <connection from="223420013#0" to="5686885#0" fromLane="0" toLane="0"/>\n    <connection from="223420013#0" to="-222151618#6" fromLane="1" toLane="0"/>\n    <connection from="223420013#0" to="-222151618#6" fromLane="2" toLane="1"/>\n    <delete from="61760482#0" to="-222151618#6"/>\n    <delete from="61760482#0" to="5080129#0"/>\n    <delete from="61760482#0" to="5686883#0"/>\n    <connection from="61760482#0" to="-222151618#6" fromLane="0" toLane="0"/>\n    <connection from="61760482#0" to="5080129#0" fromLane="0" toLane="0"/>\n    <connection from="61760482#0" to="5686883#0" fromLane="1" toLane="0"/>\n    <connection from="61760482#0" to="5686883#0" fromLane="2" toLane="1"/>\n    <delete from="222151618#5" to="5080129#0"/>\n    <delete from="222151618#5" to="5686883#0"/>\n    <delete from="222151618#5" to="5686885#0"/>\n    <connection from="222151618#5" to="5080129#0" fromLane="0" toLane="0"/>\n    <connection from="222151618#5" to="5686883#0" fromLane="0" toLane="0"/>\n    <connection from="222151618#5" to="5686885#0" fromLane="1" toLane="2"/>\n    <delete from="-5686883#1" to="5686885#0"/>\n    <delete from="-5686883#1" to="-222151618#6"/>\n    <delete from="-5686883#1" to="5080129#0"/>\n    <connection from="-5686883#1" to="5686885#0" fromLane="0" toLane="0"/>\n    <connection from="-5686883#1" to="-222151618#6" fromLane="0" toLane="0"/>\n    <connection from="-5686883#1" to="5080129#0" fromLane="1" toLane="2"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", 'cluster_34600564_391169142_42606444')
    n = len(links)
    ew = set(['223420013#0', '61760482#0'])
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
    lines = ["<additional>", '<tlLogic id="cluster_34600564_391169142_42606444" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 21), ("EW_SR", 27), ("NS_L", 20), ("NS_SR", 22)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
