import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    deltas = {'cluster_2407130764_2407130765': 15, 'cluster_631989931_631989932': 10}
    offs = {'cluster_2407130764_2407130765': 0, 'cluster_631989931_631989932': 15}
    for tl in root.findall("tlLogic"):
        tid = tl.get("id")
        if tid in deltas:
            tl.set("programID", "opt_s1")
            tl.set("offset", str(offs[tid]))
            phs = tl.findall("phase")
            phs[0].set("duration", str(int(float(phs[0].get("duration"))) + deltas[tid]))
            phs[3].set("duration", str(int(float(phs[3].get("duration"))) - deltas[tid]))
    ctx.write_text("tll.xml", ET.tostring(root, encoding="unicode"))
