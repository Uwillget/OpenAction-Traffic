# -*- coding: utf-8 -*-
"""Bidirectional capacity-envelope, channelization, signal, and route validators for S1-S6.

Red-line philosophy (Option 1 - Bidirectional Cross-Section Capacity Budget):
  - FORBIDDEN: adding new roads outside existing road footprints, expanding total
    bidirectional physical lane count at any corridor cross-section above the initial
    network, increasing lane speed limits, altering fixed demand/OD/departures, or
    tampering with exogenous event closures (workzone / incident / fixed downstream TLS).
  - ALLOWED: reconfiguring lane topology, edge splits, lane connections, permissions,
    and bidirectional lane reallocation (contraflow / tidal / reversible lanes) so long
    as every road cross-section preserves `submitted_bidir_lanes(p) <= start_bidir_lanes(p)`.
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class EdgeGeom:
    edge_id: str
    from_node: str
    to_node: str
    num_lanes: int
    max_speed: float
    length: float
    polyline: list[tuple[float, float]]
    lane_ids: list[str]
    disallowed: dict[str, str]


def _parse_shape(shape_str: str) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for tok in (shape_str or "").strip().split():
        parts = tok.split(",")
        if len(parts) >= 2:
            pts.append((float(parts[0]), float(parts[1])))
    return pts


def _parse_network_edges(net_path: Path) -> tuple[ET.Element, dict[str, EdgeGeom]]:
    root = ET.parse(net_path).getroot()
    # Align all geometries to un-offset world coordinates (x - ox, y - oy) using <location netOffset="ox,oy"/>
    # so standard `netconvert` invocations without `--offset.disable-normalization true` stay frame-aligned.
    ox, oy = 0.0, 0.0
    loc = root.find("location")
    if loc is not None and loc.get("netOffset"):
        parts = [p.strip() for p in loc.get("netOffset", "").split(",")]
        if len(parts) >= 2:
            try:
                ox, oy = float(parts[0]), float(parts[1])
            except ValueError:
                ox, oy = 0.0, 0.0

    jcoords: dict[str, tuple[float, float]] = {}
    for j in root.findall("junction"):
        jid = j.get("id", "")
        if jid and j.get("x") is not None and j.get("y") is not None:
            jcoords[jid] = (float(j.get("x")) - ox, float(j.get("y")) - oy)

    edges: dict[str, EdgeGeom] = {}
    for e in root.findall("edge"):
        eid = e.get("id", "")
        if not eid or eid.startswith(":") or e.get("function") == "internal":
            continue
        lanes = sorted(e.findall("lane"), key=lambda x: int(x.get("index", "0")))
        if not lanes:
            continue
        mid_lane = lanes[len(lanes) // 2]
        raw_poly = _parse_shape(mid_lane.get("shape", "")) or _parse_shape(e.get("shape", ""))
        poly = [(px - ox, py - oy) for px, py in raw_poly]
        if len(poly) < 2:
            fn, tn = e.get("from", ""), e.get("to", "")
            if fn in jcoords and tn in jcoords:
                poly = [jcoords[fn], jcoords[tn]]
        length = max(float(l.get("length", "0")) for l in lanes)
        max_speed = max(float(l.get("speed", "0")) for l in lanes)
        edges[eid] = EdgeGeom(
            edge_id=eid,
            from_node=e.get("from", ""),
            to_node=e.get("to", ""),
            num_lanes=len(lanes),
            max_speed=max_speed,
            length=length,
            polyline=poly,
            lane_ids=[l.get("id", "") for l in lanes],
            disallowed={l.get("id", ""): (l.get("disallow") or "") for l in lanes},
        )
    return root, edges


def _point_to_segment_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _point_to_polyline_dist(px: float, py: float, poly: list[tuple[float, float]]) -> float:
    if not poly:
        return 1e9
    if len(poly) == 1:
        return math.hypot(px - poly[0][0], py - poly[0][1])
    best = 1e9
    for i in range(len(poly) - 1):
        d = _point_to_segment_dist(px, py, poly[i][0], poly[i][1], poly[i + 1][0], poly[i + 1][1])
        if d < best:
            best = d
    return best


def _sample_polyline_pose(poly: list[tuple[float, float]], frac: float) -> tuple[float, float, float, float] | None:
    """Return (px, py, tx, ty) at arc-length fraction `frac` along polyline."""
    if len(poly) < 2:
        return None
    segs = []
    total = 0.0
    for i in range(len(poly) - 1):
        ax, ay = poly[i]
        bx, by = poly[i + 1]
        L = math.hypot(bx - ax, by - ay)
        if L > 1e-6:
            segs.append((ax, ay, bx, by, L))
            total += L
    if total <= 1e-6:
        return None
    target = max(0.0, min(total, frac * total))
    acc = 0.0
    for ax, ay, bx, by, L in segs:
        if acc + L >= target - 1e-9:
            u = max(0.0, min(1.0, (target - acc) / L))
            return (ax + u * (bx - ax), ay + u * (by - ay), (bx - ax) / L, (by - ay) / L)
        acc += L
    ax, ay, bx, by, L = segs[-1]
    return (bx, by, (bx - ax) / L, (by - ay) / L)


def _edge_crosses_section(
    edge: EdgeGeom,
    px: float,
    py: float,
    tx: float,
    ty: float,
    lateral_radius: float,
    cos_min: float = 0.85,
) -> bool:
    """True iff edge polyline intersects the cross-section plane through (px,py) normal to (tx,ty)
    within `lateral_radius` and approximately parallel to the corridor axis (either direction).
    """
    poly = edge.polyline
    if len(poly) < 2:
        return False
    for i in range(len(poly) - 1):
        ax, ay = poly[i]
        bx, by = poly[i + 1]
        seg_dx, seg_dy = bx - ax, by - ay
        seg_len = math.hypot(seg_dx, seg_dy)
        if seg_len <= 1e-6:
            continue
        cos_ang = abs((seg_dx * tx + seg_dy * ty) / seg_len)
        if cos_ang < cos_min:
            continue
        da = (ax - px) * tx + (ay - py) * ty
        db = (bx - px) * tx + (by - py) * ty
        if (da <= 1e-6 and db >= -1e-6) or (da >= -1e-6 and db <= 1e-6):
            denom = da - db
            u = 0.5 if abs(denom) <= 1e-9 else max(0.0, min(1.0, da / denom))
            ix = ax + u * seg_dx
            iy = ay + u * seg_dy
            # Perpendicular (lateral) distance to (px, py)
            lat = abs(-(ix - px) * ty + (iy - py) * tx)
            if lat <= lateral_radius:
                return True
    return False


def validate_capacity_envelope(
    start_net: Path,
    submitted_net: Path,
    demand_path: Path,
    routes_path: Path | None = None,
    exogenous_closed_lanes: dict[str, str] | None = None,
    lateral_radius: float = 22.0,
    footprint_radius: float = 18.0,
) -> dict[str, Any]:
    """Enforce bidirectional cross-section lane budget (Option 1).

    Checks:
      1. Every submitted edge lies within existing road footprint (no new roads/bypasses).
      2. At every corridor cross-section slice, total bidirectional lane count in
         submitted_net <= total bidirectional lane count in start_net.
      3. No submitted edge exceeds the local maximum lane speed of start_net at its slice.
      4. Total network lane-meters does not expand (> 1.03x + 60 m tolerance for splits).
      5. Exogenous workzone/incident closed lanes remain closed in the static network.
      6. All origin/destination edges referenced by demand/routes still exist.
    """
    _, start_edges = _parse_network_edges(start_net)
    _, sub_edges = _parse_network_edges(submitted_net)

    if not sub_edges:
        raise ValueError("Submitted network.net.xml contains no non-internal edges.")

    # Fast path: identical edge geometry & lane counts & speeds & exogenous closures
    identical_skeleton = set(start_edges) == set(sub_edges) and all(
        start_edges[eid].num_lanes == sub_edges[eid].num_lanes
        and abs(start_edges[eid].max_speed - sub_edges[eid].max_speed) <= 0.05
        and abs(start_edges[eid].length - sub_edges[eid].length) <= 0.5
        for eid in start_edges
    )

    if not identical_skeleton:
        start_list = list(start_edges.values())
        sub_list = list(sub_edges.values())

        # 1. Footprint check: no brand-new road outside existing road corridors
        for se in sub_list:
            if se.edge_id in start_edges:
                continue
            for frac in (0.15, 0.5, 0.85):
                pose = _sample_polyline_pose(se.polyline, frac)
                if pose is None:
                    continue
                px, py, _, _ = pose
                d_min = min(_point_to_polyline_dist(px, py, st.polyline) for st in start_list)
                if d_min > footprint_radius:
                    raise ValueError(
                        f"Capacity red-line violation: new edge {se.edge_id!r} lies {d_min:.1f}m "
                        f"outside existing road footprint (max {footprint_radius:.1f}m). "
                        "Adding new roads or bypasses is forbidden."
                    )

        # 2 & 3. Cross-section bidirectional lane budget + speed limit ceiling
        # Compute per-edge adaptive lateral radius from reverse-node pairs in start_net so
        # wide divided boulevards (e.g., 30-42m median) group both carriageways into one
        # bidirectional road cross-section without merging unrelated parallel streets.
        edge_radius: dict[str, float] = {}
        for eid, e in start_edges.items():
            rad = lateral_radius
            for oid, o in start_edges.items():
                if oid == eid:
                    continue
                if e.from_node == o.to_node and e.to_node == o.from_node:
                    for frac in (0.25, 0.5, 0.75):
                        p1 = _sample_polyline_pose(e.polyline, frac)
                        if p1 is None:
                            continue
                        # Perpendicular distance from p1 to reverse polyline o
                        d_rev = _point_to_polyline_dist(p1[0], p1[1], o.polyline)
                        if d_rev <= 50.0:
                            rad = max(rad, d_rev + 6.0)
            edge_radius[eid] = rad

        sample_poses: list[tuple[str, float, float, float, float, float]] = []
        for e in start_list:
            rad = edge_radius.get(e.edge_id, lateral_radius)
            for frac in (0.25, 0.5, 0.75):
                pose = _sample_polyline_pose(e.polyline, frac)
                if pose is not None:
                    sample_poses.append((e.edge_id, *pose, rad))
        for e in sub_list:
            pose = _sample_polyline_pose(e.polyline, 0.5)
            if pose is not None:
                rad = edge_radius.get(e.edge_id, lateral_radius)
                if e.edge_id not in edge_radius and start_list:
                    nearest_st = min(start_list, key=lambda st: _point_to_polyline_dist(pose[0], pose[1], st.polyline))
                    rad = max(rad, edge_radius.get(nearest_st.edge_id, lateral_radius))
                sample_poses.append((e.edge_id, *pose, rad))

        for ref_eid, px, py, tx, ty, rad in sample_poses:
            st_matches = [e for e in start_list if _edge_crosses_section(e, px, py, tx, ty, rad)]
            sub_matches = [e for e in sub_list if _edge_crosses_section(e, px, py, tx, ty, rad)]
            c_start = sum(e.num_lanes for e in st_matches)
            c_sub = sum(e.num_lanes for e in sub_matches)
            if c_sub > c_start:
                raise ValueError(
                    f"Capacity red-line violation near edge {ref_eid!r}: bidirectional cross-section "
                    f"lane budget exceeded ({c_sub} submitted lanes > {c_start} initial lanes). "
                    "Reallocating existing lanes (e.g., contraflow/reversible) is allowed only when "
                    "total bidirectional cross-section lanes do not increase."
                )
            if st_matches and sub_matches:
                max_spd_start = max(e.max_speed for e in st_matches)
                max_spd_sub = max(e.max_speed for e in sub_matches)
                if max_spd_sub > max_spd_start + 0.05:
                    raise ValueError(
                        f"Capacity red-line violation near edge {ref_eid!r}: submitted lane speed "
                        f"{max_spd_sub:.2f} m/s exceeds initial speed ceiling {max_spd_start:.2f} m/s."
                    )

        # 4. Total lane-meter conservation ceiling (prevents micro-edge overlap exploits)
        start_lm = sum(e.num_lanes * e.length for e in start_list)
        sub_lm = sum(e.num_lanes * e.length for e in sub_list)
        if sub_lm > start_lm * 1.03 + 60.0:
            raise ValueError(
                f"Capacity red-line violation: total network lane-meters expanded "
                f"({sub_lm:.1f} m > allowed ceiling {start_lm * 1.03 + 60.0:.1f} m)."
            )

    # 5. Exogenous closed lanes (e.g. S2 workzone) must remain closed
    if exogenous_closed_lanes:
        all_sub_dis = {}
        for e in sub_edges.values():
            all_sub_dis.update(e.disallowed)
        for lid, req_tok in exogenous_closed_lanes.items():
            if lid not in all_sub_dis:
                raise ValueError(f"Exogenous event lane {lid!r} was removed from network.net.xml.")
            dis_val = all_sub_dis[lid]
            if req_tok not in dis_val.split() and "all" not in dis_val.split():
                raise ValueError(
                    f"Exogenous event red-line violation: lane {lid!r} must remain closed "
                    f"(disallow={req_tok!r}), got disallow={dis_val!r}."
                )

    # 6. Check all route edges exist in submitted network
    r_path = routes_path if (routes_path is not None and routes_path.is_file()) else demand_path
    r_root = ET.parse(r_path).getroot()
    sub_ids = set(sub_edges)
    for v in r_root.findall("vehicle"):
        rt = v.find("route")
        if rt is None:
            continue
        for eid in (rt.get("edges") or "").split():
            if eid not in sub_ids:
                raise ValueError(f"Route edge {eid!r} for vehicle {v.get('id')!r} missing in network.net.xml.")

    return {
        "identical_skeleton": identical_skeleton,
        "start_edges": len(start_edges),
        "submitted_edges": len(sub_edges),
    }


def _parse_junction_conflict_graph(net_path: Path) -> dict[str, dict[str, Any]]:
    """Parse each non-internal junction's type, ordered connections (via intLanes), and <request> matrices."""
    root = ET.parse(net_path).getroot()
    via_to_conn: dict[str, tuple[str, str, str, str]] = {}
    for c in root.findall("connection"):
        via = c.get("via") or ""
        fr = c.get("from") or ""
        to = c.get("to") or ""
        if via and fr and not fr.startswith(":"):
            via_to_conn[via] = (fr, to, str(c.get("fromLane") or "0"), str(c.get("toLane") or "0"))

    out: dict[str, dict[str, Any]] = {}
    for j in root.findall("junction"):
        jid = j.get("id") or ""
        if not jid or jid.startswith(":") or j.get("type") == "internal":
            continue
        int_lanes = [tok for tok in (j.get("intLanes") or "").split() if tok]
        reqs: dict[int, tuple[str, str]] = {}
        for rq in j.findall("request"):
            idx = int(rq.get("index", "-1"))
            if idx >= 0:
                reqs[idx] = (rq.get("response") or "", rq.get("foes") or "")
        conns_by_idx: dict[int, tuple[str, str, str, str]] = {}
        for idx, il in enumerate(int_lanes):
            if il in via_to_conn:
                conns_by_idx[idx] = via_to_conn[il]
        out[jid] = {
            "type": j.get("type") or "",
            "conns_by_idx": conns_by_idx,
            "reqs": reqs,
        }
    return out


def validate_junction_conflict_integrity(start_net: Path, submitted_net: Path) -> None:
    """Prevent manual tampering with SUMO junction <request response="..." foes="..."/> conflict matrices.

    Enforces three physics-preserving invariants:
      1. Unchanged-junction lock: if a junction's connection set {(from, to, fromLane, toLane)} is
         identical to start_net, its junction type and every <request> (response, foes) pair must match.
      2. Monotonic conflict conservation: for every surviving ordered pair of connections (c_a, c_b)
         at an existing junction (identical from/to/fromLane/toLane), if c_b was a foe (or yield
         response) of c_a in start_net, it cannot be erased in submitted_net.
      3. Same-target-lane merge guard: at any junction in submitted_net, two distinct connections
         merging into the exact same (to, toLane) must mark each other in `foes`.
    """
    st_j = _parse_junction_conflict_graph(start_net)
    sub_j = _parse_junction_conflict_graph(submitted_net)

    def _bit(bits: str, idx: int) -> bool:
        pos = len(bits) - 1 - idx
        return 0 <= pos < len(bits) and bits[pos] == "1"

    for jid, sj in sub_j.items():
        # Rule 3: any two distinct connections merging into the same (to, toLane) must be mutual foes
        conns_by_idx = sj["conns_by_idx"]
        reqs = sj["reqs"]
        if reqs and conns_by_idx:
            by_target: dict[tuple[str, str], list[int]] = {}
            for idx, ctup in conns_by_idx.items():
                by_target.setdefault((ctup[1], ctup[3]), []).append(idx)
            for tgt, idxs in by_target.items():
                if len(idxs) >= 2:
                    for a in idxs:
                        if a not in reqs:
                            continue
                        _, fa = reqs[a]
                        for b in idxs:
                            if a == b:
                                continue
                            if not _bit(fa, b):
                                raise ValueError(
                                    f"Junction conflict-matrix violation at {jid!r}: merging connections "
                                    f"{conns_by_idx[a]} and {conns_by_idx[b]} share target lane {tgt} "
                                    "but do not mark each other as foes in <request>."
                                )

        if jid not in st_j:
            continue
        oj = st_j[jid]
        o_set = set(oj["conns_by_idx"].values())
        s_set = set(conns_by_idx.values())

        # Rule 1: unchanged junction must keep exact type and <request> table
        if o_set == s_set and o_set:
            if sj["type"] != oj["type"]:
                raise ValueError(
                    f"Junction conflict-matrix violation at unchanged junction {jid!r}: "
                    f"type altered from {oj['type']!r} to {sj['type']!r}."
                )
            o_sig = {
                oj["conns_by_idx"][i]: (
                    {oj["conns_by_idx"][j] for j in oj["conns_by_idx"] if _bit(oj["reqs"].get(i, ("", ""))[0], j)},
                    {oj["conns_by_idx"][j] for j in oj["conns_by_idx"] if _bit(oj["reqs"].get(i, ("", ""))[1], j)},
                )
                for i in oj["conns_by_idx"]
            }
            s_sig = {
                conns_by_idx[i]: (
                    {conns_by_idx[j] for j in conns_by_idx if _bit(reqs.get(i, ("", ""))[0], j)},
                    {conns_by_idx[j] for j in conns_by_idx if _bit(reqs.get(i, ("", ""))[1], j)},
                )
                for i in conns_by_idx
            }
            if o_sig != s_sig:
                raise ValueError(
                    f"Junction conflict-matrix violation at unchanged junction {jid!r}: "
                    "manual tampering with <request response/foes> conflict bits is forbidden."
                )
            continue

        # Rule 2: surviving connection pairs at modified junctions cannot drop existing foe/yield bits
        o_c2i = {c: i for i, c in oj["conns_by_idx"].items()}
        s_c2i = {c: i for i, c in conns_by_idx.items()}
        common = set(o_c2i) & set(s_c2i)
        is_tls_j = "traffic_light" in sj["type"]
        for ca in common:
            oa, sa = o_c2i[ca], s_c2i[ca]
            o_resp, o_foes = oj["reqs"].get(oa, ("", ""))
            s_resp, s_foes = reqs.get(sa, ("", ""))
            for cb in common:
                if ca == cb:
                    continue
                ob, sb = o_c2i[cb], s_c2i[cb]
                if _bit(o_foes, ob) and not _bit(s_foes, sb):
                    raise ValueError(
                        f"Junction conflict-matrix violation at {jid!r}: surviving conflict foe between "
                        f"{ca} and {cb} was erased in submitted network.net.xml."
                    )
                if (not is_tls_j) and _bit(o_resp, ob) and not _bit(s_resp, sb):
                    raise ValueError(
                        f"Junction conflict-matrix violation at unsignalized junction {jid!r}: "
                        f"yield response of {ca} to {cb} was erased in submitted network.net.xml."
                    )


def validate_s4_channelization_rules(net_path: Path, cfg: dict[str, Any]) -> None:
    """Enforce declared S4 engineering channelization rules on MEC00076.

    Rules (all physically standard & declared in S4 scenario conditions):
      1. Monotonic lateral lane order from outer lane 0 to inner lane N-1: Right -> Through -> Left.
      2. Each movement group's approach lane count <= receiving exit edge's lane count.
      3. Multi-lane left-turn approaches must connect to distinct receiving lanes (no merge-deadlock).
    """
    j_id = str(cfg.get("tls_id") or cfg["junction_id"])
    root = ET.parse(net_path).getroot()
    exit_lanes: dict[str, int] = {}
    for e in root.findall("edge"):
        eid = e.get("id", "")
        if eid and not eid.startswith(":"):
            exit_lanes[eid] = len(e.findall("lane"))

    order_rank = {"r": 0, "s": 1, "l": 2}
    for app_name, app in cfg["approaches"].items():
        in_e = app["in_edge"]
        conns = [
            c for c in root.findall("connection")
            if c.get("from") == in_e and c.get("tl") == j_id
        ]
        if not conns:
            raise ValueError(f"S4 channelization error: approach {app_name} ({in_e}) has no signalized connections.")
        by_lane: dict[int, list[tuple[str, str, int]]] = {}
        left_targets: list[tuple[int, str, int]] = []
        for c in conns:
            fl = int(c.get("fromLane", "0"))
            tl = int(c.get("toLane", "0"))
            to_e = c.get("to", "")
            d = (c.get("dir") or "").lower()
            if d not in order_rank:
                continue
            by_lane.setdefault(fl, []).append((d, to_e, tl))
            if d == "l":
                left_targets.append((fl, to_e, tl))
        # Monotonic R -> S -> L across lanes 0..N-1
        max_rank_so_far = -1
        for fl in sorted(by_lane):
            ranks = sorted(order_rank[d] for d, _, _ in by_lane[fl])
            if ranks[0] < max_rank_so_far:
                raise ValueError(
                    f"S4 channelization violation on {app_name} ({in_e}): non-monotonic turn order "
                    f"at lane {fl} (must follow Right -> Through -> Left from lane 0 inward)."
                )
            max_rank_so_far = max(max_rank_so_far, ranks[-1])
        # Receiving exit lane count & distinct left-turn receiving lanes
        if left_targets:
            left_from_lanes = sorted({fl for fl, _, _ in left_targets})
            left_to_edges = {to_e for _, to_e, _ in left_targets}
            for to_e in left_to_edges:
                n_exit = exit_lanes.get(to_e, 0)
                if len(left_from_lanes) > n_exit:
                    raise ValueError(
                        f"S4 channelization violation on {app_name}: {len(left_from_lanes)} left-turn "
                        f"approach lanes exceed receiving exit {to_e!r} lane count ({n_exit})."
                    )
            left_to_lanes = {(to_e, tl) for _, to_e, tl in left_targets}
            if len(left_from_lanes) > 1 and len(left_to_lanes) < len(left_from_lanes):
                raise ValueError(
                    f"S4 channelization violation on {app_name}: dual left-turn lanes must connect "
                    "to distinct receiving exit lanes."
                )


def validate_routes_fixed_demand(
    demand_path: Path,
    submitted_routes: Path,
    network_path: Path | None = None,
) -> None:
    """Verify fixed vehicle set, depart times, vTypes, depart attributes, and origin/destination.

    Origin edge must match exactly. Destination matches if either the final edge ID is identical
    OR (when network_path is given) both final edges terminate at the same destination junction
    (e.g., parallel-street detour rejoining the corridor at the same node).
    """
    edge_to_node: dict[str, str] = {}
    if network_path is not None and network_path.is_file():
        nroot = ET.parse(network_path).getroot()
        for e in nroot.findall("edge"):
            eid = e.get("id", "")
            if eid and not eid.startswith(":"):
                edge_to_node[eid] = e.get("to", "")

    def parse_vehs(p: Path) -> dict[str, dict[str, Any]]:
        root = ET.parse(p).getroot()
        if root.findall("flow") or root.findall("trip"):
            raise ValueError("routes.rou.xml may not declare <flow> or <trip> elements.")
        out: dict[str, dict[str, Any]] = {}
        for v in root.findall("vehicle"):
            vid = v.get("id")
            if not vid:
                raise ValueError("Every <vehicle> must have an id.")
            if vid in out:
                raise ValueError(f"Duplicate vehicle id: {vid}")
            rt = v.find("route")
            if rt is None or not (rt.get("edges") or "").strip():
                raise ValueError(f"Vehicle {vid} missing <route edges=.../>.")
            edges = rt.get("edges").split()
            out[vid] = {
                "depart": round(float(v.get("depart", "0")), 3),
                "type": v.get("type", ""),
                "departLane": v.get("departLane", ""),
                "departSpeed": v.get("departSpeed", ""),
                "origin": edges[0],
                "dest": edges[-1],
                "edges": edges,
            }
        return out

    base = parse_vehs(demand_path)
    sub = parse_vehs(submitted_routes)
    if set(base) != set(sub):
        raise ValueError(f"routes.rou.xml changed the vehicle set ({len(sub)} vs {len(base)}).")
    for vid, bv in base.items():
        sv = sub[vid]
        if abs(bv["depart"] - sv["depart"]) > 1e-3:
            raise ValueError(f"Vehicle {vid} depart changed ({sv['depart']} vs {bv['depart']}).")
        for attr in ("type", "departLane", "departSpeed", "origin"):
            if bv[attr] != sv[attr]:
                raise ValueError(f"Vehicle {vid} {attr} changed ({sv[attr]!r} vs {bv[attr]!r}).")
        if bv["dest"] != sv["dest"]:
            b_to = edge_to_node.get(bv["dest"], "")
            s_to = edge_to_node.get(sv["dest"], "")
            if not (b_to and s_to and b_to == s_to):
                raise ValueError(
                    f"Vehicle {vid} destination changed ({sv['dest']!r} -> node {s_to!r} "
                    f"vs {bv['dest']!r} -> node {b_to!r})."
                )


def _phase_kind(state: str) -> str:
    if any(ch in "gG" for ch in state):
        return "green"
    if any(ch in "yY" for ch in state):
        return "yellow"
    if state and all(ch in "rRuUsS" for ch in state):
        return "all_red"
    return "other"


def validate_signal_programs(
    case_code: str,
    cfg: dict[str, Any],
    tll_path: Path,
    network_path: Path,
    base_network_path: Path,
) -> dict[str, list[str]]:
    """Validate signal programs for S1, S4, S5, S6 (S2/S3 have no controllable TLS)."""
    if case_code in ("S2", "S3"):
        return {}

    root = ET.parse(tll_path).getroot()
    if root.tag != "additional":
        raise ValueError("tll.xml must have an <additional> root element.")

    net_root = ET.parse(network_path).getroot()

    def expected_len(tid: str) -> int:
        conns = [c for c in net_root.findall("connection") if c.get("tl") == tid]
        return max((int(c.get("linkIndex", "0")) for c in conns), default=-1) + 1

    if case_code == "S1":
        # Preserve phase states, clearance durations, cycle, and min green on all configured S1 TLS junctions
        base_root = ET.parse(base_network_path).getroot()
        base_tls = {tl.get("id"): tl for tl in base_root.findall("tlLogic")}
        sig = cfg.get("signal_constraints") or {}
        tls_entries = cfg.get("tls") or [{"id": "232"}, {"id": "233"}]
        default_adj = {int(i) for i in sig.get("adjustable_green_indices", [0, 4])}
        default_min_g = float(sig.get("min_green_seconds", 10.0))
        default_cycle = float(sig.get("cycle_seconds", 90.0))
        allowed: dict[str, list[str]] = {str(t["id"]): [] for t in tls_entries}
        for t_entry in tls_entries:
            tid = str(t_entry["id"])
            adj_indices = {int(i) for i in t_entry.get("green_phase_indices", default_adj)}
            min_green = float(t_entry.get("min_green_seconds", default_min_g))
            cycle = float(t_entry.get("cycle_seconds", default_cycle))
            nodes = [tl for tl in root.findall("tlLogic") if tl.get("id") == tid]
            if not nodes:
                raise ValueError(f"S1 tll.xml must define at least one tlLogic program for TLS {tid!r}.")
            b_phases = base_tls[tid].findall("phase")
            seen: set[str] = set()
            for tl in nodes:
                pid = tl.get("programID") or ""
                if not pid:
                    raise ValueError(f"S1 TLS {tid}: missing programID.")
                if pid in seen:
                    raise ValueError(f"S1 TLS {tid}: duplicate programID {pid!r}.")
                seen.add(pid)
                phs = tl.findall("phase")
                if len(phs) != len(b_phases):
                    raise ValueError(f"S1 TLS {tid}/{pid}: expected {len(b_phases)} phases, got {len(phs)}.")
                dur_sum = 0.0
                for idx, (ph, bph) in enumerate(zip(phs, b_phases)):
                    st = ph.get("state") or ""
                    bst = bph.get("state") or ""
                    if st != bst:
                        raise ValueError(f"S1 TLS {tid}/{pid} phase {idx}: phase state must remain {bst!r}, got {st!r}.")
                    d = float(ph.get("duration", "0"))
                    bd = float(bph.get("duration", "0"))
                    if idx in adj_indices:
                        if d < min_green:
                            raise ValueError(f"S1 TLS {tid}/{pid} phase {idx}: main green {d}s < {min_green}s.")
                    else:
                        if abs(d - bd) > 1e-6:
                            raise ValueError(f"S1 TLS {tid}/{pid} phase {idx}: non-main phase duration must stay {bd}s, got {d}s.")
                    dur_sum += d
                if abs(dur_sum - cycle) > 1e-6:
                    raise ValueError(f"S1 TLS {tid}/{pid}: cycle duration {dur_sum}s != {cycle}s.")
                allowed[tid].append(pid)
        return allowed

    if case_code in ("S4", "S5", "S6"):
        sig = cfg["signal_constraints"]
        if case_code == "S4":
            tls_id, n_green = str(cfg.get("tls_id") or cfg["junction_id"]), 4
        elif case_code == "S5":
            tls_id, n_green = str(cfg.get("tls_id") or cfg["junction_id"]), 4
        else:
            tls_id, n_green = str(cfg.get("upstream_tls_id") or cfg["upstream_gating_junction"]), 2
        nodes = [tl for tl in root.findall("tlLogic") if tl.get("id") == tls_id]
        if not nodes:
            raise ValueError(f"{case_code} tll.xml must define at least one tlLogic for {tls_id!r}.")
        exp_len = expected_len(tls_id)
        cycle = float(sig["cycle_seconds"])
        total_green = float(sig["total_green_seconds"])
        min_green = float(sig["min_green_seconds"])
        yellow = float(sig["yellow_seconds"])
        all_red = float(sig["all_red_seconds"])
        seen: set[str] = set()
        ids: list[str] = []
        for tl in nodes:
            pid = tl.get("programID") or ""
            if not pid:
                raise ValueError(f"{case_code} TLS {tls_id}: missing programID.")
            if pid in seen:
                raise ValueError(f"{case_code} TLS {tls_id}: duplicate programID {pid!r}.")
            seen.add(pid)
            phs = tl.findall("phase")
            if len(phs) != n_green * 3:
                raise ValueError(
                    f"{case_code} TLS {tls_id}/{pid}: expected {n_green * 3} phases "
                    f"({n_green} green/yellow/all-red groups), got {len(phs)}."
                )
            g_sum = d_sum = 0.0
            for ph in phs:
                st = ph.get("state") or ""
                if exp_len > 0 and len(st) != exp_len:
                    raise ValueError(
                        f"{case_code} TLS {tls_id}/{pid}: phase state length {len(st)} != "
                        f"{exp_len} controlled links in network.net.xml."
                    )
            for g in range(n_green):
                blk = phs[g * 3 : g * 3 + 3]
                kinds = [_phase_kind(p.get("state") or "") for p in blk]
                if kinds != ["green", "yellow", "all_red"]:
                    raise ValueError(f"{case_code} TLS {tls_id}/{pid}: group {g + 1} has kinds {kinds}, expected green/yellow/all_red.")
                gd, yd, rd = (float(blk[k].get("duration", "0")) for k in range(3))
                if gd < min_green:
                    raise ValueError(f"{case_code} TLS {tls_id}/{pid}: green {gd}s < min_green {min_green}s.")
                if abs(yd - yellow) > 1e-6:
                    raise ValueError(f"{case_code} TLS {tls_id}/{pid}: yellow {yd}s != {yellow}s.")
                if abs(rd - all_red) > 1e-6:
                    raise ValueError(f"{case_code} TLS {tls_id}/{pid}: all-red {rd}s != {all_red}s.")
                g_sum += gd
                d_sum += gd + yd + rd
            if abs(g_sum - total_green) > 1e-6:
                raise ValueError(f"{case_code} TLS {tls_id}/{pid}: sum(green)={g_sum}s != {total_green}s.")
            if abs(d_sum - cycle) > 1e-6:
                raise ValueError(f"{case_code} TLS {tls_id}/{pid}: cycle={d_sum}s != {cycle}s.")
            ids.append(pid)
        return {tls_id: ids}

    if case_code in ("F1", "F2", "F3", "R1", "R2", "R3"):
        tls_specs = cfg.get("tls_specs") or []
        allowed_f: dict[str, list[str]] = {}
        for ts in tls_specs:
            tls_id = str(ts["id"])
            nodes = [tl for tl in root.findall("tlLogic") if tl.get("id") == tls_id]
            if not nodes:
                # Allowed if starting.tll.xml supplies the unchanged program for this junction
                continue
            n_green = int(ts["n_green_groups"])
            cycle = float(ts["cycle_seconds"])
            total_green = float(ts["total_green_seconds"])
            min_green = float(ts.get("min_green_seconds", 10.0))
            yellow = float(ts.get("yellow_seconds", 3.0))
            all_red = float(ts.get("all_red_seconds", 2.0))
            exp_len = expected_len(tls_id)
            seen_f: set[str] = set()
            ids_f: list[str] = []
            for tl in nodes:
                pid = tl.get("programID") or ""
                if not pid:
                    raise ValueError(f"{case_code} TLS {tls_id}: missing programID.")
                if pid in seen_f:
                    raise ValueError(f"{case_code} TLS {tls_id}: duplicate programID {pid!r}.")
                seen_f.add(pid)
                phs = tl.findall("phase")
                if len(phs) != n_green * 3:
                    raise ValueError(
                        f"{case_code} TLS {tls_id}/{pid}: expected {n_green * 3} phases "
                        f"({n_green} green/yellow/all-red groups), got {len(phs)}."
                    )
                g_sum = d_sum = 0.0
                for ph in phs:
                    st = ph.get("state") or ""
                    if exp_len > 0 and len(st) != exp_len:
                        raise ValueError(
                            f"{case_code} TLS {tls_id}/{pid}: phase state length {len(st)} != "
                            f"{exp_len} controlled links in submitted network.net.xml."
                        )
                for g in range(n_green):
                    blk = phs[g * 3 : g * 3 + 3]
                    kinds = [_phase_kind(p.get("state") or "") for p in blk]
                    if kinds != ["green", "yellow", "all_red"]:
                        raise ValueError(
                            f"{case_code} TLS {tls_id}/{pid}: group {g + 1} has kinds {kinds}, expected green/yellow/all_red."
                        )
                    gd, yd, rd = (float(blk[k].get("duration", "0")) for k in range(3))
                    if gd < min_green:
                        raise ValueError(f"{case_code} TLS {tls_id}/{pid}: green {gd}s < min_green {min_green}s.")
                    if abs(yd - yellow) > 1e-6:
                        raise ValueError(f"{case_code} TLS {tls_id}/{pid}: yellow {yd}s != {yellow}s.")
                    if abs(rd - all_red) > 1e-6:
                        raise ValueError(f"{case_code} TLS {tls_id}/{pid}: all-red {rd}s != {all_red}s.")
                    g_sum += gd
                    d_sum += gd + yd + rd
                if abs(g_sum - total_green) > 1e-6:
                    raise ValueError(f"{case_code} TLS {tls_id}/{pid}: sum(green)={g_sum}s != {total_green}s.")
                if abs(d_sum - cycle) > 1e-6:
                    raise ValueError(f"{case_code} TLS {tls_id}/{pid}: cycle={d_sum}s != {cycle}s.")
                ids_f.append(pid)
            allowed_f[tls_id] = ids_f
        return allowed_f

    raise ValueError(f"Unsupported case: {case_code}")
