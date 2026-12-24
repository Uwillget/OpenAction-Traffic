"""General clean static-borrow S2 network builder.

Builds a matched pair of static work-zone networks from an intact base network:
1. `out_borrow_net` (`network.net.xml`):
   - Work-zone carriageway reduced to 1 surviving lane on the specified side
     (`side="left"` closes inner lanes and keeps outer lane 0;
      `side="right"` closes outer lanes and keeps inner lane `lanes - 1`).
   - Opposing carriageway reduced by 1 innermost lane (`w_lanes -> w_lanes - 1`),
     keeping all surviving outer lanes strictly on their original `base_net` geometry.
   - `BORROW_LANE` (1 lane) smoothly departs the main innermost lane with a parallel
     straight lead-in, transitions via a strictly monotonic C1 cubic Hermite curve
     (scale=0.48) onto the vacated opposing innermost lane (exact original geometry,
     reversed), and transitions smoothly back into the downstream main innermost lane.
   - Disjoint 1-to-1 exit connections (zero lane crossing, zero dead-end stubs).
   - Native `netconvert` compilation with `spreadType="center"` on modified segments
     so every junction polygon and internal via lane is smooth and tangent-aligned.
2. `out_noborrow_net` (`network_noborrow.net.xml`):
   - Identical work-zone carriageway reduction on the same `side`.
   - NO `BORROW_LANE`.
   - Opposing carriageway kept 100% intact at full `w_lanes`.
   - Used for `S0_comp` (component ablation: complete removal of lane borrowing).
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))
from traffic_opt.eval_harness.sumo_env import resolve_sumo_home, sumo_binary

SUMO_HOME = resolve_sumo_home(None)
NETCONVERT = sumo_binary("netconvert", SUMO_HOME)
SUMO_TOOLS = SUMO_HOME / "tools"
if str(SUMO_TOOLS) not in sys.path:
    sys.path.insert(0, str(SUMO_TOOLS))
import sumolib  # noqa: E402


def rel_ws(p: Path) -> str:
    return os.path.relpath(p.resolve(), WORKSPACE.resolve())


def cumulative(shape) -> tuple[list[tuple[float, float]], list[float]]:
    pts = [(float(p[0]), float(p[1])) for p in shape]
    dist = [0.0]
    for a, b in zip(pts, pts[1:]):
        dist.append(dist[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return pts, dist


def point_at(pts: list[tuple[float, float]], dist: list[float], st: float) -> tuple[float, float]:
    st = max(0.0, min(st, dist[-1]))
    for i in range(1, len(dist)):
        if dist[i] >= st:
            span = dist[i] - dist[i - 1]
            t = 0.0 if span <= 1e-9 else (st - dist[i - 1]) / span
            return (
                pts[i - 1][0] + t * (pts[i][0] - pts[i - 1][0]),
                pts[i - 1][1] + t * (pts[i][1] - pts[i - 1][1]),
            )
    return pts[-1]


def tangent_at(pts: list[tuple[float, float]], dist: list[float], st: float, eps: float = 1.5) -> tuple[float, float]:
    p0 = point_at(pts, dist, max(0.0, st - eps))
    p1 = point_at(pts, dist, min(dist[-1], st + eps))
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    n = math.hypot(dx, dy)
    if n <= 1e-9:
        return (1.0, 0.0)
    return (dx / n, dy / n)


def project_station(pts: list[tuple[float, float]], dist: list[float], target: tuple[float, float]) -> float:
    best_d2, best_st = float("inf"), 0.0
    for i in range(1, len(pts)):
        ax, ay = pts[i - 1]
        bx, by = pts[i]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 <= 1e-12 else max(0.0, min(1.0, ((target[0] - ax) * dx + (target[1] - ay) * dy) / seg2))
        px, py = ax + t * dx, ay + t * dy
        d2 = (target[0] - px) ** 2 + (target[1] - py) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_st = dist[i - 1] + t * math.sqrt(seg2)
    return best_st


def dedup_pts(pts: list[tuple[float, float]], tol: float = 0.05) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > tol:
            out.append(p)
    return out


def slice_shape(pts: list[tuple[float, float]], dist: list[float], d0: float, d1: float) -> list[tuple[float, float]]:
    d0 = max(0.0, min(d0, dist[-1]))
    d1 = max(0.0, min(d1, dist[-1]))
    rev = d1 < d0
    if rev:
        d0, d1 = d1, d0
    res = [point_at(pts, dist, d0)]
    for d, p in zip(dist, pts):
        if d0 + 1e-3 < d < d1 - 1e-3:
            res.append(p)
    res.append(point_at(pts, dist, d1))
    if rev:
        res.reverse()
    return dedup_pts(res)


def midpoint_polyline(
    pts_a: list[tuple[float, float]],
    dist_a: list[float],
    pts_b: list[tuple[float, float]],
    dist_b: list[float],
) -> list[tuple[float, float]]:
    """Compute exact geometric centerline midpoint between two parallel lane polylines."""
    la, lb = dist_a[-1], dist_b[-1]
    if la <= 1e-6 or lb <= 1e-6:
        return pts_a
    # Sample at all normalized vertex stations of both polylines
    fracs = sorted(set([d / la for d in dist_a] + [d / lb for d in dist_b]))
    out: list[tuple[float, float]] = []
    for f in fracs:
        pa = point_at(pts_a, dist_a, f * la)
        pb = point_at(pts_b, dist_b, f * lb)
        out.append((0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1])))
    return dedup_pts(out)


def hermite_curve(
    p0: tuple[float, float],
    t0: tuple[float, float],
    p1: tuple[float, float],
    t1: tuple[float, float],
    n_pts: int = 20,
    scale: float = 0.48,
) -> list[tuple[float, float]]:
    """Strictly monotonic C1 cubic Hermite curve (scale <= 0.5 avoids overshoot)."""
    L = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
    m = L * scale
    m0x, m0y = t0[0] * m, t0[1] * m
    m1x, m1y = t1[0] * m, t1[1] * m
    pts: list[tuple[float, float]] = []
    for i in range(n_pts):
        u = i / (n_pts - 1)
        u2 = u * u
        u3 = u2 * u
        h00 = 2 * u3 - 3 * u2 + 1
        h10 = u3 - 2 * u2 + u
        h01 = -2 * u3 + 3 * u2
        h11 = u3 - u2
        pts.append((
            h00 * p0[0] + h10 * m0x + h01 * p1[0] + h11 * m1x,
            h00 * p0[1] + h10 * m0y + h01 * p1[1] + h11 * m1y,
        ))
    return pts


def fmt(pts: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)


def _run_netconvert(args: list[str], log_path: Path | None = None) -> None:
    cmd = [str(NETCONVERT)] + args
    r = subprocess.run(cmd, cwd=WORKSPACE, capture_output=True, text=True)
    if log_path is not None:
        log_path.write_text((r.stdout or "") + "\n" + (r.stderr or ""), encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(f"netconvert failed (rc={r.returncode}): {r.stderr[:1200]}")


def _build_5piece_single(
    base_net: Path,
    plain_prefix: Path,
    out_net: Path,
    e_pieces: list[str],
    w_pieces: list[str],
    side: str,
    with_borrow: bool,
    borrow_id: str,
    borrow_speed: float,
    work_dir: Path,
) -> dict[str, Any]:
    net = sumolib.net.readNet(str(base_net))
    lanes = net.getEdge(e_pieces[0]).getLaneNumber()
    w_lanes = net.getEdge(w_pieces[0]).getLaneNumber()
    assert lanes >= 2 and w_lanes >= 2, f"Need >=2 lanes on both sides, got ({lanes}, {w_lanes})"

    # Extract exact original lane centerlines from base_net
    e_lanes = [
        [cumulative(net.getEdge(eid).getLane(li).getShape()) for li in range(lanes)]
        for eid in e_pieces
    ]
    w_lanes_geom = [
        [cumulative(net.getEdge(wid).getLane(li).getShape()) for li in range(w_lanes)]
        for wid in w_pieces
    ]

    # Lengths of transition pieces for safe adaptive radii & lead-ins
    len_e0 = e_lanes[0][0][1][-1]
    len_e1 = e_lanes[1][0][1][-1]
    len_e3 = e_lanes[3][0][1][-1]
    len_e4 = e_lanes[4][0][1][-1]
    len_w0 = w_lanes_geom[0][0][1][-1]
    len_w1 = w_lanes_geom[1][0][1][-1]
    len_w2 = w_lanes_geom[2][0][1][-1]

    r_e1 = min(3.0, max(1.5, 0.20 * min(len_e0, len_e1)))
    r_e4 = min(3.0, max(1.5, 0.20 * min(len_e3, len_e4)))
    lead_in = min(3.8, max(r_e1 + 0.5, 0.12 * len_e1))
    lead_out = min(3.8, max(r_e4 + 0.5, 0.12 * len_e3))
    r_wa = min(7.0, max(2.2, 0.35 * len_w0))
    r_wb = min(7.0, max(2.2, 0.35 * len_w2))

    # Main road surviving 1-lane geometry for ~1, ~2, ~3
    # Left-side work zone: close inner lanes 1..lanes-1, keep outer lane 0 straight through!
    # Right-side work zone: close outer lanes 0..lanes-2, keep innermost lane (lanes-1) in ~2,
    #   and taper smoothly over ~1 (from lane lanes-2 -> lanes-1) and ~3 (from lanes-1 -> lanes-2)
    #   so shift is always exactly 1 lane width (3.2m) and adjacent to BORROW_LANE (zero overlap)!
    if side == "right":
        surv_idx = lanes - 1
        adj_idx = lanes - 2
        removed_indices = list(range(0, lanes - 1))

        # ~2 sits 100% on original surviving innermost lane (surv_idx)
        e2_shape = e_lanes[2][surv_idx][0]

        # ~1: straight lead-in on adj_idx, smooth monotonic S-curve to surv_idx
        p1_start = e_lanes[0][adj_idx][0][-1]
        p1_t0 = tangent_at(*e_lanes[0][adj_idx], e_lanes[0][adj_idx][1][-1])
        p1_lead = (p1_start[0] + p1_t0[0] * lead_in, p1_start[1] + p1_t0[1] * lead_in)
        p1_end = e_lanes[2][surv_idx][0][0]
        p1_t1 = tangent_at(*e_lanes[2][surv_idx], 0.0)
        end_pad1 = min(1.5, 0.08 * len_e1)
        p1_end_lead = (p1_end[0] - p1_t1[0] * end_pad1, p1_end[1] - p1_t1[1] * end_pad1)
        e1_shape = dedup_pts([p1_start] + hermite_curve(p1_lead, p1_t0, p1_end_lead, p1_t1, n_pts=18, scale=0.48) + [p1_end])

        # ~3: smooth monotonic S-curve from surv_idx back to adj_idx with straight lead-out
        p3_start = e_lanes[2][surv_idx][0][-1]
        p3_t0 = tangent_at(*e_lanes[2][surv_idx], e_lanes[2][surv_idx][1][-1])
        beg_pad3 = min(1.5, 0.08 * len_e3)
        p3_beg_lead = (p3_start[0] + p3_t0[0] * beg_pad3, p3_start[1] + p3_t0[1] * beg_pad3)
        p3_end = e_lanes[4][adj_idx][0][0]
        p3_t1 = tangent_at(*e_lanes[4][adj_idx], 0.0)
        p3_lead = (p3_end[0] - p3_t1[0] * lead_out, p3_end[1] - p3_t1[1] * lead_out)
        e3_shape = dedup_pts([p3_start] + hermite_curve(p3_beg_lead, p3_t0, p3_lead, p3_t1, n_pts=18, scale=0.48) + [p3_end])
        e_exit_target_lane = adj_idx
    else:
        surv_idx = 0
        removed_indices = list(range(1, lanes))
        e1_shape = e_lanes[1][0][0]
        e2_shape = e_lanes[2][0][0]
        e3_shape = e_lanes[3][0][0]
        e_exit_target_lane = 0

    # Opposing road middle w~1 surviving outer lanes centerline (0 .. w_lanes - 2)
    w_mid_lanes = (w_lanes - 1) if with_borrow else w_lanes
    w1_inner_pts, w1_inner_dist = w_lanes_geom[1][w_lanes - 1]
    if with_borrow:
        w1_shape = midpoint_polyline(
            w_lanes_geom[1][0][0], w_lanes_geom[1][0][1],
            w_lanes_geom[1][w_mid_lanes - 1][0], w_lanes_geom[1][w_mid_lanes - 1][1],
        )
    else:
        w1_shape = None  # keep original untouched!

    # BORROW_LANE geometry (only if with_borrow)
    borrow_shape = None
    if with_borrow:
        inner_e = lanes - 1
        b_start = e_lanes[0][inner_e][0][-1]
        b_t0 = tangent_at(*e_lanes[0][inner_e], e_lanes[0][inner_e][1][-1])
        b_start_lead = (b_start[0] + b_t0[0] * lead_in, b_start[1] + b_t0[1] * lead_in)

        b_end = e_lanes[4][inner_e][0][0]
        b_t1 = tangent_at(*e_lanes[4][inner_e], 0.0)
        b_end_lead = (b_end[0] - b_t1[0] * lead_out, b_end[1] - b_t1[1] * lead_out)

        # Project work-zone start (~2 start) and end (~2 end) onto opposing innermost lane w~1_{w_lanes-1}.
        # Cap transition ramp length at ~42m on very long corridors (e.g., b131) so BORROW_LANE
        # stays strictly coincident with opposing inner lane across the whole non-interface middle!
        st_w_e1 = project_station(w1_inner_pts, w1_inner_dist, b_start)
        st_w_e2 = project_station(w1_inner_pts, w1_inner_dist, e_lanes[2][inner_e][0][0])
        st_w_e3 = project_station(w1_inner_pts, w1_inner_dist, e_lanes[2][inner_e][0][-1])
        st_w_e4 = project_station(w1_inner_pts, w1_inner_dist, b_end)

        # Ensure monotonic order along opposing direction (main runs opposite to opposing -> st_w_e1 > st_w_e4)
        if st_w_e1 >= st_w_e4:
            # Cap entry ramp span <= 42m, exit ramp span <= 42m, and add small 2.5m blend pad
            max_ramp = 42.0
            st_enter = max(st_w_e2 - 2.5, st_w_e1 - max_ramp)
            st_exit = min(st_w_e3 + 2.5, st_w_e4 + max_ramp)
            st_enter = min(w1_inner_dist[-1] - 6.0, st_enter)
            st_exit = max(6.0, st_exit)
            if st_enter <= st_exit + 15.0:
                mid = 0.5 * (st_w_e1 + st_w_e4)
                st_enter, st_exit = min(w1_inner_dist[-1] - 4.0, mid + 10.0), max(4.0, mid - 10.0)
        else:
            # Unusual orientation where both edges share increasing station
            max_ramp = 42.0
            st_enter = min(st_w_e2 + 2.5, st_w_e1 + max_ramp)
            st_exit = max(st_w_e3 - 2.5, st_w_e4 - max_ramp)
            st_enter = max(6.0, st_enter)
            st_exit = min(w1_inner_dist[-1] - 6.0, st_exit)
            if st_exit <= st_enter + 15.0:
                mid = 0.5 * (st_w_e1 + st_w_e4)
                st_enter, st_exit = max(4.0, mid - 10.0), min(w1_inner_dist[-1] - 4.0, mid + 10.0)

        borrow_mid = slice_shape(w1_inner_pts, w1_inner_dist, st_enter, st_exit)
        bm_pts, bm_dist = cumulative(borrow_mid)
        bm_t0 = tangent_at(bm_pts, bm_dist, 0.0)
        bm_t1 = tangent_at(bm_pts, bm_dist, bm_dist[-1])

        borrow_entry = [b_start] + hermite_curve(b_start_lead, b_t0, bm_pts[0], bm_t0, n_pts=20, scale=0.48)
        borrow_exit = hermite_curve(bm_pts[-1], bm_t1, b_end_lead, b_t1, n_pts=20, scale=0.48) + [b_end]
        borrow_shape = dedup_pts(borrow_entry + borrow_mid[1:-1] + borrow_exit)

    # Patch plain XML files
    tag = f"{side}_{'borrow' if with_borrow else 'noborrow'}"
    nod_path = Path(str(plain_prefix) + ".nod.xml")
    edg_path = Path(str(plain_prefix) + ".edg.xml")
    con_path = Path(str(plain_prefix) + ".con.xml")
    tll_path = Path(str(plain_prefix) + ".tll.xml")

    # 1. Nodes
    nt = ET.parse(nod_path)
    nr = nt.getroot()
    node_map = {n.get("id"): n for n in nr.findall("node")}
    e_nodes = [net.getEdge(e_pieces[i]).getToNode().getID() for i in range(4)]
    w_nodes = [net.getEdge(w_pieces[i]).getToNode().getID() for i in range(2)]

    # Place wz_e2 & wz_e3 directly on the surviving lane centerline so ~1->~2->~3 is completely seamless
    node_map[e_nodes[1]].set("x", f"{e2_shape[0][0]:.2f}")
    node_map[e_nodes[1]].set("y", f"{e2_shape[0][1]:.2f}")
    node_map[e_nodes[1]].set("radius", "0.5")
    node_map[e_nodes[2]].set("x", f"{e2_shape[-1][0]:.2f}")
    node_map[e_nodes[2]].set("y", f"{e2_shape[-1][1]:.2f}")
    node_map[e_nodes[2]].set("radius", "0.5")

    node_map[e_nodes[0]].set("radius", f"{r_e1:.2f}")
    node_map[e_nodes[3]].set("radius", f"{r_e4:.2f}")

    if with_borrow:
        w0_mid = (
            0.5 * (w_lanes_geom[0][0][0][-1][0] + w_lanes_geom[0][w_lanes - 1][0][-1][0]),
            0.5 * (w_lanes_geom[0][0][0][-1][1] + w_lanes_geom[0][w_lanes - 1][0][-1][1]),
        )
        w2_mid = (
            0.5 * (w_lanes_geom[2][0][0][0][0] + w_lanes_geom[2][w_lanes - 1][0][0][0]),
            0.5 * (w_lanes_geom[2][0][0][0][1] + w_lanes_geom[2][w_lanes - 1][0][0][1]),
        )
        node_map[w_nodes[0]].set("x", f"{w0_mid[0]:.2f}")
        node_map[w_nodes[0]].set("y", f"{w0_mid[1]:.2f}")
        node_map[w_nodes[0]].set("radius", f"{r_wa:.2f}")
        node_map[w_nodes[1]].set("x", f"{w2_mid[0]:.2f}")
        node_map[w_nodes[1]].set("y", f"{w2_mid[1]:.2f}")
        node_map[w_nodes[1]].set("radius", f"{r_wb:.2f}")

    nod_out = work_dir / f"clean_{tag}.nod.xml"
    nt.write(nod_out, encoding="utf-8", xml_declaration=True)

    # 2. Edges
    et = ET.parse(edg_path)
    er = et.getroot()
    edge_map = {e.get("id"): e for e in er.findall("edge")}

    for eid, sh in [(e_pieces[1], e1_shape), (e_pieces[2], e2_shape), (e_pieces[3], e3_shape)]:
        el = edge_map[eid]
        el.set("numLanes", "1")
        el.set("spreadType", "center")
        el.set("shape", fmt(sh))
        for ch in list(el.findall("lane")):
            el.remove(ch)

    if with_borrow:
        w1_el = edge_map[w_pieces[1]]
        w1_el.set("numLanes", str(w_mid_lanes))
        w1_el.set("spreadType", "center")
        w1_el.set("shape", fmt(w1_shape))
        for ch in list(w1_el.findall("lane")):
            w1_el.remove(ch)

        ET.SubElement(er, "edge", {
            "id": borrow_id,
            "from": e_nodes[0],
            "to": e_nodes[3],
            "priority": "1",
            "numLanes": "1",
            "speed": f"{borrow_speed:.2f}",
            "spreadType": "center",
            "shape": fmt(borrow_shape),
        })

    edg_out = work_dir / f"clean_{tag}.edg.xml"
    et.write(edg_out, encoding="utf-8", xml_declaration=True)

    # 3. Connections
    ct = ET.parse(con_path)
    cr = ct.getroot()
    e_from_set = set(e_pieces[:4]) | {borrow_id}
    e_to_set = set(e_pieces[1:]) | {borrow_id}
    w_from_set = set(w_pieces[:2])
    w_to_set = set(w_pieces[1:])
    for c in list(cr.findall("connection")):
        fr, to = c.get("from"), c.get("to")
        if (fr in e_from_set and to in e_to_set) or (with_borrow and fr in w_from_set and to in w_to_set):
            cr.remove(c)

    def add_c(frm: str, to: str, fl: int, tl: int) -> None:
        ET.SubElement(cr, "connection", {"from": frm, "to": to, "fromLane": str(fl), "toLane": str(tl)})

    # Main road entry: all upstream lanes can merge into surviving ~1_0; innermost lane also branches to BORROW_LANE
    for li in range(lanes):
        add_c(e_pieces[0], e_pieces[1], li, 0)
    if with_borrow:
        add_c(e_pieces[0], borrow_id, lanes - 1, 0)

    # Work-zone 1-to-1 continuous ribbon
    add_c(e_pieces[1], e_pieces[2], 0, 0)
    add_c(e_pieces[2], e_pieces[3], 0, 0)

    # Main road exit: disjoint when with_borrow; fan out smoothly to all lanes when noborrow!
    if with_borrow:
        # Surviving lane connects to non-innermost lanes (primarily e_exit_target_lane);
        # BORROW_LANE exclusively enters innermost lane (lanes - 1) -> ZERO crossing!
        if side == "right":
            # ~3_0 aligns with adj_idx (= lanes - 2); also allow fanning to outer lanes 0..adj_idx
            for tl in range(0, lanes - 1):
                add_c(e_pieces[3], e_pieces[4], 0, tl)
        else:
            # ~3_0 aligns with lane 0; allow fanning to 0..lanes-2 (leaving lanes-1 for BORROW_LANE)
            for tl in range(0, lanes - 1):
                add_c(e_pieces[3], e_pieces[4], 0, tl)
        add_c(borrow_id, e_pieces[4], 0, lanes - 1)
    else:
        for tl in range(lanes):
            add_c(e_pieces[3], e_pieces[4], 0, tl)

    # Opposing road transitions (only modified when with_borrow)
    if with_borrow:
        for li in range(w_lanes):
            add_c(w_pieces[0], w_pieces[1], li, min(li, w_mid_lanes - 1))
        for tl in range(w_lanes):
            add_c(w_pieces[1], w_pieces[2], min(tl, w_mid_lanes - 1), tl)

    con_out = work_dir / f"clean_{tag}.con.xml"
    ct.write(con_out, encoding="utf-8", xml_declaration=True)

    args = [
        "--node-files", rel_ws(nod_out),
        "--edge-files", rel_ws(edg_out),
        "--connection-files", rel_ws(con_out),
        "--output-file", rel_ws(out_net),
        "--offset.disable-normalization", "true",
        "--no-turnarounds", "true",
        "--junctions.corner-detail", "5",
        "--no-warnings", "true",
        "--xml-validation", "never",
    ]
    if tll_path.exists():
        args += ["--tllogic-files", rel_ws(tll_path)]
    _run_netconvert(args, log_path=work_dir / f"netconvert_{tag}.log")

    return {
        "side": side,
        "lanes": lanes,
        "w_lanes": w_lanes,
        "surviving_lane_index": surv_idx,
        "removed_lane_indices": removed_indices,
        "workzone_removed_lanes": [f"{e_pieces[2]}_{i}" for i in removed_indices],
        "opposing_removed_lane_index": (w_lanes - 1) if with_borrow else None,
        "e_nodes": e_nodes,
        "w_nodes": w_nodes,
    }


def build_clean_s2_corridor_pair(
    base_net: Path,
    out_borrow_net: Path,
    out_noborrow_net: Path,
    workzone_edge: str,
    opposing_edge: str,
    side: str,
    work_dir: Path,
    borrow_id: str = "BORROW_LANE",
    borrow_speed: float = 11.11,
) -> dict[str, Any]:
    """Build both `network.net.xml` (borrowed) and `network_noborrow.net.xml` (unborrowed workzone)
    for a standard 5-piece/3-piece S2 corridor."""
    work_dir.mkdir(parents=True, exist_ok=True)
    e_pref = workzone_edge.rsplit("~", 1)[0]
    w_pref = opposing_edge.rsplit("~", 1)[0]
    e_pieces = [f"{e_pref}~{i}" for i in range(5)]
    w_pieces = [f"{w_pref}~{i}" for i in range(3)]

    plain_prefix = work_dir / "base_plain"
    _run_netconvert([
        "-s", rel_ws(base_net),
        "--plain-output-prefix", rel_ws(plain_prefix),
        "--offset.disable-normalization", "true",
        "--no-warnings", "true",
    ], log_path=work_dir / "export_plain.log")

    meta_b = _build_5piece_single(
        base_net, plain_prefix, out_borrow_net, e_pieces, w_pieces,
        side=side, with_borrow=True, borrow_id=borrow_id, borrow_speed=borrow_speed, work_dir=work_dir,
    )
    _build_5piece_single(
        base_net, plain_prefix, out_noborrow_net, e_pieces, w_pieces,
        side=side, with_borrow=False, borrow_id=borrow_id, borrow_speed=borrow_speed, work_dir=work_dir,
    )
    return meta_b


def _build_anchor_single(
    base_net: Path,
    plain_prefix: Path,
    out_net: Path,
    side: str,
    with_borrow: bool,
    borrow_id: str,
    borrow_speed: float,
    work_dir: Path,
) -> dict[str, Any]:
    """Build clean static network for Roma Marconi S2 anchor (`roma_marconi_borrow_004`).

    Topology in base_net:
      - Main SB upstream: `997114670#2` (3 lanes) -> signal `cluster_9144818578_9144818580`
      - Main SB work-zone chain: `997114670#4~0` (60m), `997114670#4~1` (100m), `997114670#4~2` (65m)
        -> signal `cluster_391279328_391279332_5551284576_5551284577` -> `997114670#6` (3 lanes)
      - Opposing NB: `23784996#0` (3 lanes) -> signal `cluster_391279328...`
        -> `23784996#2` (220.8m, 3 lanes) -> signal `cluster_9144818577_9144818579` -> `23784996#4` (3 lanes)
    Static transformation:
      - `997114670#4~0, ~1, ~2`: reduced to 1 lane (`side="left"` keeps original outer `lane 0` straight;
        `side="right"` keeps original inner `lane 2` in `~1`, with gentle 1-lane taper on `~0` and `~2`).
      - If `with_borrow`:
        * `23784996#2` reduced from 3 lanes -> 2 lanes (`spreadType="center"`, shape = midpoint of original
          `lane 0` and `lane 1`, so `lane 0` and `lane 1` stay 100% on original geometry while `lane 2` is freed!).
        * `BORROW_LANE` runs from `cluster_9144818578_9144818580` to `cluster_391279328_391279332_5551284576_5551284577`,
          smoothly departing `997114670#2_2`, riding 100% on original `23784996#2_2` (reversed) across the middle,
          and smoothly joining `997114670#6_2`!
      - If not `with_borrow`:
        * `23784996#2` stays 100% intact with all 3 original lanes; NO `BORROW_LANE`.
    """
    net = sumolib.net.readNet(str(base_net))
    e_up = "997114670#2"
    e_chain = ["997114670#4~0", "997114670#4~1", "997114670#4~2"]
    e_dn = "997114670#6"
    w_up = "23784996#0"
    w_mid = "23784996#2"
    w_dn = "23784996#4"
    j_up = "cluster_9144818578_9144818580"
    j_dn = "cluster_391279328_391279332_5551284576_5551284577"

    lanes = net.getEdge(e_up).getLaneNumber()  # 3
    w_lanes = net.getEdge(w_mid).getLaneNumber()  # 3

    ec_geom = [
        [cumulative(net.getEdge(eid).getLane(li).getShape()) for li in range(lanes)]
        for eid in e_chain
    ]
    eup_geom = [cumulative(net.getEdge(e_up).getLane(li).getShape()) for li in range(lanes)]
    edn_geom = [cumulative(net.getEdge(e_dn).getLane(li).getShape()) for li in range(lanes)]
    wmid_geom = [cumulative(net.getEdge(w_mid).getLane(li).getShape()) for li in range(w_lanes)]

    if side == "left":
        surv_idx = 0
        removed_indices = [1, 2]
        c0_shape = ec_geom[0][0][0]
        c1_shape = ec_geom[1][0][0]
        c2_shape = ec_geom[2][0][0]
    else:
        surv_idx = lanes - 1
        adj_idx = lanes - 2
        removed_indices = [0, 1]
        c1_shape = ec_geom[1][surv_idx][0]
        # ~0: gentle taper from adj_idx -> surv_idx
        p0_s = ec_geom[0][adj_idx][0][0]
        p0_t0 = tangent_at(*ec_geom[0][adj_idx], 0.0)
        p0_lead = (p0_s[0] + p0_t0[0] * 6.0, p0_s[1] + p0_t0[1] * 6.0)
        p0_e = ec_geom[1][surv_idx][0][0]
        p0_t1 = tangent_at(*ec_geom[1][surv_idx], 0.0)
        c0_shape = dedup_pts([p0_s] + hermite_curve(p0_lead, p0_t0, p0_e, p0_t1, n_pts=18, scale=0.48))
        # ~2: gentle taper from surv_idx -> adj_idx
        p2_s = ec_geom[1][surv_idx][0][-1]
        p2_t0 = tangent_at(*ec_geom[1][surv_idx], ec_geom[1][surv_idx][1][-1])
        p2_e = ec_geom[2][adj_idx][0][-1]
        p2_t1 = tangent_at(*ec_geom[2][adj_idx], ec_geom[2][adj_idx][1][-1])
        p2_lead = (p2_e[0] - p2_t1[0] * 6.0, p2_e[1] - p2_t1[1] * 6.0)
        c2_shape = dedup_pts(hermite_curve(p2_s, p2_t0, p2_lead, p2_t1, n_pts=18, scale=0.48) + [p2_e])

    # Opposing 23784996#2 (3 -> 2 lanes when with_borrow)
    w_mid_lanes = (w_lanes - 1) if with_borrow else w_lanes
    w_shape = None
    borrow_shape = None
    if with_borrow:
        w_shape = midpoint_polyline(
            wmid_geom[0][0], wmid_geom[0][1],
            wmid_geom[w_mid_lanes - 1][0], wmid_geom[w_mid_lanes - 1][1],
        )
        # BORROW_LANE: start at end of 997114670#2_2 (or start of ~0_2), transition smoothly onto
        # original 23784996#2_2 (reversed) along the middle ~125m, then smoothly join 997114670#6_2!
        w_in_pts, w_in_dist = wmid_geom[w_lanes - 1]
        b_start = ec_geom[0][lanes - 1][0][0]
        b_t0 = tangent_at(*eup_geom[lanes - 1], eup_geom[lanes - 1][1][-1])
        b_start_lead = (b_start[0] + b_t0[0] * 4.5, b_start[1] + b_t0[1] * 4.5)

        b_end = ec_geom[2][lanes - 1][0][-1]
        b_t1 = tangent_at(*edn_geom[lanes - 1], 0.0)
        b_end_lead = (b_end[0] - b_t1[0] * 4.5, b_end[1] - b_t1[1] * 4.5)

        # Project ~1 start and ~1 end onto w_in (23784996#2_2)
        st_enter = project_station(w_in_pts, w_in_dist, ec_geom[1][lanes - 1][0][0])
        st_exit = project_station(w_in_pts, w_in_dist, ec_geom[1][lanes - 1][0][-1])
        # Keep middle strictly inside [35, len-35] so entry/exit ramps are gentle ~35-45m S-curves
        st_enter = min(w_in_dist[-1] - 32.0, max(st_enter, w_in_dist[-1] - 58.0))
        st_exit = max(32.0, min(st_exit, 58.0))
        borrow_mid = slice_shape(w_in_pts, w_in_dist, st_enter, st_exit)
        bm_pts, bm_dist = cumulative(borrow_mid)
        bm_t0 = tangent_at(bm_pts, bm_dist, 0.0)
        bm_t1 = tangent_at(bm_pts, bm_dist, bm_dist[-1])

        borrow_entry = [b_start] + hermite_curve(b_start_lead, b_t0, bm_pts[0], bm_t0, n_pts=20, scale=0.48)
        borrow_exit = hermite_curve(bm_pts[-1], bm_t1, b_end_lead, b_t1, n_pts=20, scale=0.48) + [b_end]
        borrow_shape = dedup_pts(borrow_entry + borrow_mid[1:-1] + borrow_exit)

    tag = f"anchor_{side}_{'borrow' if with_borrow else 'noborrow'}"
    nod_path = Path(str(plain_prefix) + ".nod.xml")
    edg_path = Path(str(plain_prefix) + ".edg.xml")
    con_path = Path(str(plain_prefix) + ".con.xml")

    # 1. Nodes: place wz_s1 & wz_s2 directly on surviving lane centerline!
    nt = ET.parse(nod_path)
    nr = nt.getroot()
    node_map = {n.get("id"): n for n in nr.findall("node")}
    node_map["wz_s1"].set("x", f"{c1_shape[0][0]:.2f}")
    node_map["wz_s1"].set("y", f"{c1_shape[0][1]:.2f}")
    node_map["wz_s1"].set("radius", "0.5")
    node_map["wz_s2"].set("x", f"{c1_shape[-1][0]:.2f}")
    node_map["wz_s2"].set("y", f"{c1_shape[-1][1]:.2f}")
    node_map["wz_s2"].set("radius", "0.5")
    nod_out = work_dir / f"{tag}.nod.xml"
    nt.write(nod_out, encoding="utf-8", xml_declaration=True)

    # 2. Edges
    et = ET.parse(edg_path)
    er = et.getroot()
    edge_map = {e.get("id"): e for e in er.findall("edge")}
    for eid, sh in zip(e_chain, [c0_shape, c1_shape, c2_shape]):
        el = edge_map[eid]
        el.set("numLanes", "1")
        el.set("spreadType", "center")
        el.set("shape", fmt(sh))
        # Keep same disallow (non-passenger) if present on base, never disallow="all"
        for ch in list(el.findall("lane")):
            el.remove(ch)

    if with_borrow:
        wel = edge_map[w_mid]
        wel.set("numLanes", str(w_mid_lanes))
        wel.set("spreadType", "center")
        wel.set("shape", fmt(w_shape))
        for ch in list(wel.findall("lane")):
            wel.remove(ch)

        ET.SubElement(er, "edge", {
            "id": borrow_id,
            "from": j_up,
            "to": j_dn,
            "priority": "13",
            "numLanes": "1",
            "speed": f"{borrow_speed:.2f}",
            "spreadType": "center",
            "shape": fmt(borrow_shape),
        })

    edg_out = work_dir / f"{tag}.edg.xml"
    et.write(edg_out, encoding="utf-8", xml_declaration=True)

    # 3. Connections: preserve non-corridor connections, rewrite corridor transitions cleanly!
    ct = ET.parse(con_path)
    cr = ct.getroot()
    drop_pairs = {
        (e_up, e_chain[0]), (e_up, borrow_id),
        (e_chain[0], e_chain[1]), (e_chain[1], e_chain[2]),
        (e_chain[2], e_dn), (borrow_id, e_dn),
    }
    if with_borrow:
        drop_pairs |= {(w_up, w_mid), (w_mid, w_dn)}
    for c in list(cr.findall("connection")):
        if (c.get("from"), c.get("to")) in drop_pairs:
            cr.remove(c)

    def add_c(frm: str, to: str, fl: int, tl: int) -> None:
        ET.SubElement(cr, "connection", {"from": frm, "to": to, "fromLane": str(fl), "toLane": str(tl)})

    # Upstream signalized entry: clean 1-to-1 (zero inside-intersection merge conflict!)
    # Vehicles on 126m upstream 997114670#2 lane-change smoothly into lane 0 (surviving) or lane 2 (BORROW_LANE).
    add_c(e_up, e_chain[0], 0 if side == "left" else (lanes - 2), 0)
    if with_borrow:
        add_c(e_up, borrow_id, lanes - 1, 0)

    add_c(e_chain[0], e_chain[1], 0, 0)
    add_c(e_chain[1], e_chain[2], 0, 0)

    # Downstream signalized exit: disjoint 1-to-1 when with_borrow!
    if with_borrow:
        add_c(e_chain[2], e_dn, 0, 0)
        add_c(e_chain[2], e_dn, 0, 1)
        add_c(borrow_id, e_dn, 0, lanes - 1)
    else:
        for tl in range(lanes):
            add_c(e_chain[2], e_dn, 0, tl)

    if with_borrow:
        # Clean 1-to-1 on 23784996#0 -> 23784996#2 (vehicles lane-change smoothly on 79m upstream edge!)
        for li in range(w_mid_lanes):
            add_c(w_up, w_mid, li, li)
        for tl in range(w_lanes):
            add_c(w_mid, w_dn, min(tl, w_mid_lanes - 1), tl)

    con_out = work_dir / f"{tag}.con.xml"
    ct.write(con_out, encoding="utf-8", xml_declaration=True)

    # Note: Let netconvert rebuild signalized cluster tlLogic cleanly for the updated link counts!
    # Keep all-green corridor progression or preserve phase cycle via --tls.default-type static
    # Wait: check what TLS programs exist in base_net first!
    args = [
        "--node-files", rel_ws(nod_out),
        "--edge-files", rel_ws(edg_out),
        "--connection-files", rel_ws(con_out),
        "--output-file", rel_ws(out_net),
        "--offset.disable-normalization", "true",
        "--no-turnarounds", "true",
        "--junctions.corner-detail", "5",
        "--no-warnings", "true",
        "--xml-validation", "never",
    ]
    _run_netconvert(args, log_path=work_dir / f"netconvert_{tag}.log")

    # Sync TLS timings on the 3 cluster junctions to match base_net's simple green/red cycle
    # (in base_net, let's ensure corridor links get green and no dead/red-locked links exist!)
    _sync_anchor_tls(base_net, out_net)

    return {
        "side": side,
        "lanes": lanes,
        "w_lanes": w_lanes,
        "surviving_lane_index": surv_idx,
        "removed_lane_indices": removed_indices,
        "workzone_removed_lanes": [f"{e_chain[1]}_{i}" for i in removed_indices],
        "opposing_removed_lane_index": (w_lanes - 1) if with_borrow else None,
    }


def _sync_anchor_tls(base_net: Path, out_net: Path) -> None:
    """Keep Roma Marconi cluster TLS phases safe and consistent with the corridor progression.

    Key safety rule: any link whose `<request response="..."/>` contains a `'1'`
    (i.e., merges into the same target lane as a higher-priority link) MUST use
    lowercase `'g'` (yield) instead of uppercase `'G'` during green phases so SUMO
    never issues an unsafe-green collision!
    """
    nr = ET.parse(out_net).getroot()
    # Build per-junction set of yielding link indices from <request> elements
    junc_map = {j.get("id"): j for j in nr.findall("junction")}
    # Desired cycle structure matching Roma Marconi S2 anchor:
    # - Downstream exit signal `cluster_39127...`: continuous green (90s) so BORROW_LANE exits freely
    # - Upstream signals `cluster_9144818578...` & `cluster_9144818577...`: 82s green / 3s yellow / 5s red
    corridor_specs = {
        "cluster_391279328_391279332_5551284576_5551284577": [("90", "green")],
        "cluster_9144818578_9144818580": [("82", "green"), ("3", "yellow"), ("5", "red")],
        "cluster_9144818577_9144818579": [("82", "green"), ("3", "yellow"), ("5", "red")],
    }
    for tl in nr.findall("tlLogic"):
        tid = tl.get("id")
        if tid not in corridor_specs:
            continue
        conns = [c for c in nr.findall("connection") if c.get("tl") == tid]
        n_links = max((int(c.get("linkIndex")) for c in conns), default=-1) + 1
        if n_links <= 0:
            continue
        # Identify links that must yield (response has '1')
        yield_links: set[int] = set()
        jel = junc_map.get(tid)
        if jel is not None:
            for req in jel.findall("request"):
                idx = int(req.get("index", "-1"))
                if "1" in (req.get("response") or ""):
                    yield_links.add(idx)
        for p in list(tl.findall("phase")):
            tl.remove(p)
        for dur, kind in corridor_specs[tid]:
            if kind == "green":
                st = "".join("g" if i in yield_links else "G" for i in range(n_links))
            elif kind == "yellow":
                st = "y" * n_links
            else:
                st = "r" * n_links
            ET.SubElement(tl, "phase", {"duration": dur, "state": st})
    ET.ElementTree(nr).write(out_net, encoding="utf-8", xml_declaration=True)


def build_clean_s2_anchor_pair(
    base_net: Path,
    out_borrow_net: Path,
    out_noborrow_net: Path,
    work_dir: Path,
    side: str = "left",
    borrow_id: str = "BORROW_LANE",
    borrow_speed: float = 11.11,
) -> dict[str, Any]:
    """Build both `network.net.xml` and `network_noborrow.net.xml` for S2 anchor `roma_marconi_borrow_004`."""
    work_dir.mkdir(parents=True, exist_ok=True)
    plain_prefix = work_dir / "anchor_base_plain"
    _run_netconvert([
        "-s", rel_ws(base_net),
        "--plain-output-prefix", rel_ws(plain_prefix),
        "--offset.disable-normalization", "true",
        "--no-warnings", "true",
    ], log_path=work_dir / "anchor_export_plain.log")

    meta_b = _build_anchor_single(
        base_net, plain_prefix, out_borrow_net,
        side=side, with_borrow=True, borrow_id=borrow_id, borrow_speed=borrow_speed, work_dir=work_dir,
    )
    _build_anchor_single(
        base_net, plain_prefix, out_noborrow_net,
        side=side, with_borrow=False, borrow_id=borrow_id, borrow_speed=borrow_speed, work_dir=work_dir,
    )
    return meta_b
