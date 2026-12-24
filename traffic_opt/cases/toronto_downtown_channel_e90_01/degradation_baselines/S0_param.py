def build(ctx):
    con = '<connections>\n    <delete from="21674222#0" to="62058057#0"/>\n    <delete from="21674222#0" to="35565361#0"/>\n    <delete from="21674222#0" to="-64370254#4"/>\n    <connection from="21674222#0" to="62058057#0" fromLane="0" toLane="0"/>\n    <connection from="21674222#0" to="35565361#0" fromLane="0" toLane="0"/>\n    <connection from="21674222#0" to="-64370254#4" fromLane="1" toLane="0"/>\n    <connection from="21674222#0" to="-64370254#4" fromLane="2" toLane="1"/>\n    <delete from="62058056" to="-64370254#4"/>\n    <delete from="62058056" to="35565362#0"/>\n    <delete from="62058056" to="62058057#0"/>\n    <connection from="62058056" to="-64370254#4" fromLane="0" toLane="0"/>\n    <connection from="62058056" to="35565362#0" fromLane="0" toLane="0"/>\n    <connection from="62058056" to="62058057#0" fromLane="1" toLane="0"/>\n    <connection from="62058056" to="62058057#0" fromLane="2" toLane="1"/>\n    <delete from="64370254#2" to="35565362#0"/>\n    <delete from="64370254#2" to="62058057#0"/>\n    <delete from="64370254#2" to="35565361#0"/>\n    <connection from="64370254#2" to="35565362#0" fromLane="0" toLane="0"/>\n    <connection from="64370254#2" to="62058057#0" fromLane="0" toLane="0"/>\n    <connection from="64370254#2" to="35565361#0" fromLane="1" toLane="1"/>\n    <delete from="-62058057#2" to="35565361#0"/>\n    <delete from="-62058057#2" to="-64370254#4"/>\n    <delete from="-62058057#2" to="35565362#0"/>\n    <connection from="-62058057#2" to="35565361#0" fromLane="0" toLane="0"/>\n    <connection from="-62058057#2" to="-64370254#4" fromLane="0" toLane="0"/>\n    <connection from="-62058057#2" to="35565362#0" fromLane="1" toLane="2"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", 'cluster_1895180032_32547297_32547299')
    n = len(links)
    ew = set(['21674222#0', '62058056'])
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
    lines = ["<additional>", '<tlLogic id="cluster_1895180032_32547297_32547299" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 19), ("EW_SR", 26), ("NS_L", 22), ("NS_SR", 23)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
