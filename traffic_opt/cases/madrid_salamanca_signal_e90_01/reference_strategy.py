import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    deltas = {'28096828': 20, '28096832': 5}
    offs = {'28096828': 0, '28096832': 0}
    for tl in root.findall("tlLogic"):
        tid = tl.get("id")
        if tid in deltas:
            tl.set("programID", "opt_s1")
            tl.set("offset", str(offs[tid]))
            phs = tl.findall("phase")
            phs[0].set("duration", str(int(float(phs[0].get("duration"))) + deltas[tid]))
            phs[3].set("duration", str(int(float(phs[3].get("duration"))) - deltas[tid]))
    ctx.write_text("tll.xml", ET.tostring(root, encoding="unicode"))
