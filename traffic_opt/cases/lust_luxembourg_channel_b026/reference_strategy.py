def build(ctx):
    con = '<connections>\n    <delete from="-31496#9" to="-32776#9"/>\n    <delete from="-31496#9" to="-31496#10"/>\n    <delete from="-31496#9" to="--32776#8"/>\n    <connection from="-31496#9" to="-32776#9" fromLane="0" toLane="0"/>\n    <connection from="-31496#9" to="-31496#10" fromLane="0" toLane="0"/>\n    <connection from="-31496#9" to="--32776#8" fromLane="1" toLane="0"/>\n    <connection from="-31496#9" to="--32776#8" fromLane="2" toLane="1"/>\n    <delete from="--31496#10" to="--32776#8"/>\n    <delete from="--31496#10" to="--31496#9"/>\n    <delete from="--31496#10" to="-32776#9"/>\n    <connection from="--31496#10" to="--32776#8" fromLane="0" toLane="0"/>\n    <connection from="--31496#10" to="--31496#9" fromLane="0" toLane="0"/>\n    <connection from="--31496#10" to="-32776#9" fromLane="1" toLane="0"/>\n    <connection from="--31496#10" to="-32776#9" fromLane="2" toLane="1"/>\n    <delete from="--32776#9" to="-31496#10"/>\n    <delete from="--32776#9" to="--32776#8"/>\n    <delete from="--32776#9" to="--31496#9"/>\n    <connection from="--32776#9" to="-31496#10" fromLane="0" toLane="0"/>\n    <connection from="--32776#9" to="--32776#8" fromLane="0" toLane="0"/>\n    <connection from="--32776#9" to="--31496#9" fromLane="1" toLane="2"/>\n    <delete from="-32776#8" to="--31496#9"/>\n    <delete from="-32776#8" to="-32776#9"/>\n    <delete from="-32776#8" to="-31496#10"/>\n    <connection from="-32776#8" to="--31496#9" fromLane="0" toLane="0"/>\n    <connection from="-32776#8" to="-32776#9" fromLane="0" toLane="0"/>\n    <connection from="-32776#8" to="-31496#10" fromLane="1" toLane="2"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", '-26640')
    n = len(links)
    ew = set(['--31496#10', '-31496#9'])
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
    lines = ["<additional>", '<tlLogic id="-26640" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 27), ("EW_SR", 30), ("NS_L", 16), ("NS_SR", 17)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
