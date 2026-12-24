def build(ctx):
    con = '<connections>\n    <delete from="-344355078#1" to="-1499979792#1"/>\n    <delete from="-344355078#1" to="-399312999#1"/>\n    <delete from="-344355078#1" to="-382426650#1"/>\n    <connection from="-344355078#1" to="-1499979792#1" fromLane="0" toLane="0"/>\n    <connection from="-344355078#1" to="-399312999#1" fromLane="1" toLane="0"/>\n    <connection from="-344355078#1" to="-382426650#1" fromLane="2" toLane="0"/>\n    <connection from="-344355078#1" to="-382426650#1" fromLane="3" toLane="1"/>\n    <delete from="399312999#0" to="-382426650#1"/>\n    <delete from="399312999#0" to="344355078#0"/>\n    <delete from="399312999#0" to="-1499979792#1"/>\n    <connection from="399312999#0" to="-382426650#1" fromLane="0" toLane="0"/>\n    <connection from="399312999#0" to="344355078#0" fromLane="1" toLane="0"/>\n    <connection from="399312999#0" to="-1499979792#1" fromLane="2" toLane="0"/>\n    <connection from="399312999#0" to="-1499979792#1" fromLane="3" toLane="1"/>\n    <delete from="190478684" to="-399312999#1"/>\n    <delete from="190478684" to="-382426650#1"/>\n    <delete from="190478684" to="344355078#0"/>\n    <connection from="190478684" to="-399312999#1" fromLane="0" toLane="0"/>\n    <connection from="190478684" to="-382426650#1" fromLane="1" toLane="0"/>\n    <connection from="190478684" to="-382426650#1" fromLane="2" toLane="1"/>\n    <connection from="190478684" to="344355078#0" fromLane="3" toLane="1"/>\n    <delete from="382426650#0" to="344355078#0"/>\n    <delete from="382426650#0" to="-1499979792#1"/>\n    <delete from="382426650#0" to="-399312999#1"/>\n    <connection from="382426650#0" to="344355078#0" fromLane="0" toLane="0"/>\n    <connection from="382426650#0" to="-1499979792#1" fromLane="1" toLane="0"/>\n    <connection from="382426650#0" to="-399312999#1" fromLane="2" toLane="1"/>\n</connections>\n'
    ctx.run_netconvert(con, "network.net.xml")
    links = ctx.tls_links("network.net.xml", '268642905')
    n = len(links)
    ew = set(['-344355078#1', '399312999#0'])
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
    lines = ["<additional>", '<tlLogic id="268642905" type="static" programID="s4_opt" offset="0">']
    for grp, dur in [("EW_L", 34), ("EW_SR", 23), ("NS_L", 17), ("NS_SR", 16)]:
        g = st(grp)
        y = "".join("y" if c == "G" else "r" for c in g)
        lines += [f'<phase duration="{dur}" state="{g}"/>', f'<phase duration="3" state="{y}"/>', f'<phase duration="2" state="{ar}"/>']
    lines += ["</tlLogic>", "</additional>"]
    ctx.write_text("tll.xml", chr(10).join(lines))
