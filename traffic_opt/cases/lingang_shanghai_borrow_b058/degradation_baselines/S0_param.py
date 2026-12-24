import hashlib
import xml.etree.ElementTree as ET

def _h(vid):
    d = hashlib.sha256(f"borrow:{vid}".encode("utf-8")).digest()
    return int.from_bytes(d[:8], "big") / float(1 << 64)

def build(ctx):
    root = ET.fromstring(ctx.read_text("demand_qcrit.rou.xml"))
    e_chain = ['E_MEC00001_MEC00011~1', 'E_MEC00001_MEC00011~2', 'E_MEC00001_MEC00011~3']
    for v in root.findall("vehicle"):
        rt = v.find("route")
        es = rt.get("edges").split()
        if 'E_MEC00001_MEC00011~2' not in es:
            continue
        dep = float(v.get("depart"))
        if 0.0 <= dep < 1200.0 and _h(v.get("id")) < 1.0000:
            idx = es.index(e_chain[0])
            rt.set("edges", " ".join(es[:idx] + ['BORROW_LANE'] + es[idx + len(e_chain):]))
    ctx.write_text("routes.rou.xml", ET.tostring(root, encoding="unicode"))
