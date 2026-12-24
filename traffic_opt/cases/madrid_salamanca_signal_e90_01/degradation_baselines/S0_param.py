import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    deltas = {'28096828': 30, '28096832': 25}
    offs = {'28096828': 0, '28096832': 45}
    idx_map = {'28096828': (0, 3), '28096832': (0, 3)}
    for tl in root.findall("tlLogic"):
        tid = tl.get("id")
        if tid in deltas:
            tl.set("programID", "baseline_plan")
            tl.set("offset", str(offs[tid]))
            phs = tl.findall("phase")
            i0, i1 = idx_map[tid]
            phs[i0].set("duration", str(int(float(phs[i0].get("duration"))) + deltas[tid]))
            phs[i1].set("duration", str(int(float(phs[i1].get("duration"))) - deltas[tid]))
    ctx.write_text("tll.xml", ET.tostring(root, encoding="unicode"))
