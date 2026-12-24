import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    deltas = {'cluster_25579770_2633530003_2633530004_2633530005': -10, 'gneJ205': -20}
    offs = {'cluster_25579770_2633530003_2633530004_2633530005': 0, 'gneJ205': 0}
    idx_map = {'cluster_25579770_2633530003_2633530004_2633530005': (0, 3), 'gneJ205': (0, 3)}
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
