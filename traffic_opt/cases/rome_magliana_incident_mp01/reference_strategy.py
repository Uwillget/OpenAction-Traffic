"""Reference S* open-action strategy for multi-path S3 incident diversion.

Routes a deterministic 0.70 fraction of main-corridor vehicles departing in
[100.0s, 580.0s) onto the low-background parallel detour while leaving all
exogenous background streams untouched and restoring the main corridor upon clearance.
"""

import hashlib
import xml.etree.ElementTree as ET

MAIN_MID = ['-44179532#11']
DETOUR_EDGES = ['34612433#0', '34612433#1', '34612433#2', '107562640#0', '183665635#0', '183665635#1', '183665635#4', '183665635#5', '183665635#7', '183665635#10', '27785381#1', '-34612435#7', '-34612435#4', '-34612435#2', '-34612435#1', '183665633#0', '183665633#1', '38221901']
DIVERSION_SHARE = 0.7000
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
