def build(ctx):
    con = '<connections>\n    <delete from="81" to="40[0]"/>\n    <delete from="81" to="38[0]"/>\n    <delete from="81" to="2[0]"/>\n    <connection from="81" to="40[0]" fromLane="0" toLane="0"/>\n    <connection from="81" to="38[0]" fromLane="0" toLane="0"/>\n    <connection from="81" to="2[0]" fromLane="1" toLane="1"/>\n    <connection from="81" to="2[0]" fromLane="2" toLane="2"/>\n    <delete from="45" to="2[0]"/>\n    <delete from="45" to="44"/>\n    <delete from="45" to="40[0]"/>\n    <connection from="45" to="2[0]" fromLane="0" toLane="0"/>\n    <connection from="45" to="44" fromLane="0" toLane="0"/>\n    <connection from="45" to="40[0]" fromLane="1" toLane="0"/>\n    <connection from="45" to="40[0]" fromLane="2" toLane="1"/>\n    <delete from="42" to="38[0]"/>\n    <delete from="42" to="2[0]"/>\n    <delete from="42" to="44"/>\n    <connection from="42" to="38[0]" fromLane="0" toLane="0"/>\n    <connection from="42" to="2[0]" fromLane="1" toLane="0"/>\n    <connection from="42" to="44" fromLane="2" toLane="1"/>\n    <delete from="1[1]" to="44"/>\n    <delete from="1[1]" to="40[0]"/>\n    <delete from="1[1]" to="38[0]"/>\n    <connection from="1[1]" to="44" fromLane="0" toLane="0"/>\n    <connection from="1[1]" to="40[0]" fromLane="1" toLane="0"/>\n    <connection from="1[1]" to="38[0]" fromLane="2" toLane="0"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", '219')
    n = len(links)
    ew = set(['45', '81'])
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
    lines = ["<additional>", '<tlLogic id="219" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 25), ("EW_SR", 26), ("NS_L", 19), ("NS_SR", 20)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
