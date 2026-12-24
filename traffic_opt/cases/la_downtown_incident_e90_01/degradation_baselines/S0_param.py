"""Reference S* open-action strategy for multi-path S3 incident diversion.

Routes a deterministic 0.10 fraction of main-corridor vehicles departing in
[100.0s, 580.0s) onto the low-background parallel detour while leaving all
exogenous background streams untouched and restoring the main corridor upon clearance.
"""

import hashlib
import xml.etree.ElementTree as ET

MAIN_MID = ['1123281736#0', '294585476#0']
DETOUR_EDGES = ['-381204957#3', '-399243269#1', '382242607#0', '603531508', '886540950#0', '161688462#0', '603531506#0', '-234667498#2', '-399270707', '-381246821#2', '-381265874#1', '-405162889']
DIVERSION_SHARE = 0.1000
WINDOW_BEGIN = 100.0
WINDOW_END = 580.0


def _hash_u01(vid: str) -> float:
    h = hashlib.sha256(f"divert:{vid}".encode("utf-8")).digest()[:8]
    return int.from_bytes(h, "big") / float(1 << 64)


def build(ctx):
    root = ET.fromstring(ctx.read_text("demand_qcrit.rou.xml"))
    first_mid = MAIN_MID[0]
    n_mid = len(MAIN_MID)
    for veh in root.findall("vehicle"):
        vid = veh.get("id", "")
        if not vid.startswith("main_"):
            continue
        dep = float(veh.get("depart", "0"))
        if not (WINDOW_BEGIN <= dep < WINDOW_END):
            continue
        if _hash_u01(vid) >= DIVERSION_SHARE:
            continue
        rt_el = veh.find("route")
        if rt_el is None:
            continue
        edges = (rt_el.get("edges") or "").split()
        try:
            idx = edges.index(first_mid)
        except ValueError:
            continue
        if edges[idx:idx + n_mid] == MAIN_MID:
            new_edges = edges[:idx] + DETOUR_EDGES + edges[idx + n_mid:]
            rt_el.set("edges", " ".join(new_edges))
    xml_out = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    ctx.write_text("routes.rou.xml", xml_out)
