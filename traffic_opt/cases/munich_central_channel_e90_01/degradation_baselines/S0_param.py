def build(ctx):
    con = '<connections>\n    <delete from="118282022#0" to="-40317919#2"/>\n    <delete from="118282022#0" to="8308075#0"/>\n    <delete from="118282022#0" to="-365762134#2"/>\n    <connection from="118282022#0" to="-40317919#2" fromLane="0" toLane="0"/>\n    <connection from="118282022#0" to="8308075#0" fromLane="0" toLane="0"/>\n    <connection from="118282022#0" to="-365762134#2" fromLane="1" toLane="0"/>\n    <connection from="118282022#0" to="-365762134#2" fromLane="2" toLane="1"/>\n    <delete from="50636515#0" to="-365762134#2"/>\n    <delete from="50636515#0" to="50636516#0"/>\n    <delete from="50636515#0" to="-40317919#2"/>\n    <connection from="50636515#0" to="-365762134#2" fromLane="0" toLane="0"/>\n    <connection from="50636515#0" to="50636516#0" fromLane="0" toLane="0"/>\n    <connection from="50636515#0" to="-40317919#2" fromLane="1" toLane="1"/>\n    <connection from="50636515#0" to="-40317919#2" fromLane="2" toLane="2"/>\n    <delete from="145786280" to="50636516#0"/>\n    <delete from="145786280" to="-40317919#2"/>\n    <delete from="145786280" to="8308075#0"/>\n    <connection from="145786280" to="50636516#0" fromLane="0" toLane="0"/>\n    <connection from="145786280" to="-40317919#2" fromLane="1" toLane="0"/>\n    <connection from="145786280" to="8308075#0" fromLane="2" toLane="1"/>\n    <delete from="40317919#0" to="8308075#0"/>\n    <delete from="40317919#0" to="-365762134#2"/>\n    <delete from="40317919#0" to="50636516#0"/>\n    <connection from="40317919#0" to="8308075#0" fromLane="0" toLane="0"/>\n    <connection from="40317919#0" to="-365762134#2" fromLane="1" toLane="0"/>\n    <connection from="40317919#0" to="-365762134#2" fromLane="2" toLane="1"/>\n    <connection from="40317919#0" to="50636516#0" fromLane="3" toLane="0"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", 'GS_cluster_1955487_20982424')
    n = len(links)
    ew = set(['118282022#0', '50636515#0'])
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
    lines = ["<additional>", '<tlLogic id="GS_cluster_1955487_20982424" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 21), ("EW_SR", 27), ("NS_L", 21), ("NS_SR", 21)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
