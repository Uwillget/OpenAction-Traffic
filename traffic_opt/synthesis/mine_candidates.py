# -*- coding: utf-8 -*-
"""Multi-hop geometric candidate site miner for S1-S6 across multi-city real OSM/SUMO road networks."""
from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
POOL_DIR = WORKSPACE / "traffic_opt" / "data" / "networks_pool"
CATALOG_PATH = POOL_DIR / "network_pool_catalog.json"
OUT_DIR = WORKSPACE / "traffic_opt" / "synthesis" / "candidates"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def _parse_shape(shape_str: str) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for tok in (shape_str or "").strip().split():
        ps = tok.split(",")
        if len(ps) >= 2:
            pts.append((float(ps[0]), float(ps[1])))
    return pts


def _angle_deg(p0: tuple[float, float], p1: tuple[float, float]) -> float:
    return math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0])) % 360.0


def _angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def _allows_passenger(lane_el: ET.Element) -> bool:
    alw = (lane_el.get("allow") or "").split()
    dis = (lane_el.get("disallow") or "").split()
    if alw:
        return "passenger" in alw or "all" in alw
    if dis:
        return "passenger" not in dis and "all" not in dis
    return True


def _midpoint(pts: list[tuple[float, float]]) -> tuple[float, float]:
    return pts[len(pts) // 2] if pts else (0.0, 0.0)


def parse_net_graph(net_path: Path) -> dict[str, Any]:
    root = ET.parse(net_path).getroot()
    junctions: dict[str, dict[str, Any]] = {}
    for j in root.findall("junction"):
        jid = j.get("id", "")
        if not jid or jid.startswith(":"):
            continue
        junctions[jid] = {
            "id": jid,
            "type": j.get("type", ""),
            "x": float(j.get("x", "0")),
            "y": float(j.get("y", "0")),
        }

    tls_ids = {t.get("id", "") for t in root.findall("tlLogic")}

    edges: dict[str, dict[str, Any]] = {}
    in_by_node: dict[str, list[str]] = defaultdict(list)
    out_by_node: dict[str, list[str]] = defaultdict(list)
    pair_edges: dict[tuple[str, str], list[str]] = defaultdict(list)

    for e in root.findall("edge"):
        eid = e.get("id", "")
        if not eid or eid.startswith(":") or e.get("function") == "internal":
            continue
        fn, tn = e.get("from", ""), e.get("to", "")
        if not fn or not tn or fn == tn:
            continue
        lanes = sorted(e.findall("lane"), key=lambda x: int(x.get("index", "0")))
        if not lanes:
            continue
        pass_lanes = [l for l in lanes if _allows_passenger(l)]
        if not pass_lanes:
            continue
        length = max(float(l.get("length", "0")) for l in pass_lanes)
        speed = max(float(l.get("speed", "0")) for l in pass_lanes)
        shape = _parse_shape(pass_lanes[0].get("shape", "")) or _parse_shape(e.get("shape", ""))
        if len(shape) < 2 and fn in junctions and tn in junctions:
            shape = [(junctions[fn]["x"], junctions[fn]["y"]), (junctions[tn]["x"], junctions[tn]["y"])]
        heading = _angle_deg(shape[0], shape[-1]) if len(shape) >= 2 else 0.0
        in_heading = _angle_deg(shape[-2], shape[-1]) if len(shape) >= 2 else heading
        out_heading = _angle_deg(shape[0], shape[1]) if len(shape) >= 2 else heading
        edges[eid] = {
            "id": eid,
            "from": fn,
            "to": tn,
            "total_lanes": len(lanes),
            "lanes": len(pass_lanes),
            "has_non_pass_lanes": len(pass_lanes) != len(lanes),
            "length": round(length, 1),
            "speed": round(speed, 2),
            "heading": round(heading, 1),
            "in_heading": round(in_heading, 1),
            "out_heading": round(out_heading, 1),
            "mid": _midpoint(shape),
            "p0": shape[0] if shape else (0.0, 0.0),
            "p1": shape[-1] if shape else (0.0, 0.0),
        }
        in_by_node[tn].append(eid)
        out_by_node[fn].append(eid)
        pair_edges[(fn, tn)].append(eid)

    conns: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    adj_fwd: dict[str, list[str]] = defaultdict(list)
    adj_bwd: dict[str, list[str]] = defaultdict(list)
    for c in root.findall("connection"):
        fe, te = c.get("from", ""), c.get("to", "")
        if fe in edges and te in edges:
            d = (c.get("dir") or "").lower()
            conns[(fe, te)].append({
                "fromLane": int(c.get("fromLane", "0")),
                "toLane": int(c.get("toLane", "0")),
                "dir": d,
                "tl": c.get("tl", ""),
            })
            if d in ("s", "l", "r", "S", "L", "R"):
                if te not in adj_fwd[fe]:
                    adj_fwd[fe].append(te)
                if fe not in adj_bwd[te]:
                    adj_bwd[te].append(fe)

    return {
        "junctions": junctions,
        "tls_ids": tls_ids,
        "edges": edges,
        "in_by_node": in_by_node,
        "out_by_node": out_by_node,
        "pair_edges": pair_edges,
        "conns": conns,
        "adj_fwd": adj_fwd,
        "adj_bwd": adj_bwd,
    }


def _trace_upstream(g: dict[str, Any], start_eid: str, target_len: float = 200.0, max_hops: int = 3, stop_nodes: set[str] | None = None) -> tuple[list[str], float, float]:
    """Trace straightest upstream chain ending at start_eid. Returns (edges_in_travel_order, total_len, min_lane_len_ge_start)."""
    edges = g["edges"]
    stop = stop_nodes or set()
    chain_rev = [start_eid]
    visited_nodes = {edges[start_eid]["to"], edges[start_eid]["from"]}
    tot = edges[start_eid]["length"]
    cur = start_eid
    base_lanes = edges[start_eid]["lanes"]
    ge_base_len = edges[start_eid]["length"]
    still_wide = True

    for _ in range(max_hops):
        if tot >= target_len:
            break
        u = edges[cur]["from"]
        if u in stop:
            break
        # Prefer connected upstream edges going roughly straight into cur
        prev_cands = []
        for pe in g["adj_bwd"].get(cur, []):
            if pe in chain_rev or pe not in edges:
                continue
            if edges[pe]["from"] in visited_nodes:
                continue
            ang = _angle_diff(edges[pe]["in_heading"], edges[cur]["out_heading"])
            if ang <= 45.0:
                prev_cands.append((edges[pe]["lanes"], -ang, edges[pe]["length"], pe))
        if not prev_cands:
            # Fallback to geometric node predecessor if connections missing
            for pe in g["in_by_node"].get(u, []):
                if pe in chain_rev or pe not in edges or edges[pe]["from"] in visited_nodes:
                    continue
                ang = _angle_diff(edges[pe]["in_heading"], edges[cur]["out_heading"])
                if ang <= 35.0:
                    prev_cands.append((edges[pe]["lanes"], -ang, edges[pe]["length"], pe))
        if not prev_cands:
            break
        prev_cands.sort(reverse=True)
        best_pe = prev_cands[0][3]
        chain_rev.append(best_pe)
        visited_nodes.add(edges[best_pe]["from"])
        tot += edges[best_pe]["length"]
        if still_wide and edges[best_pe]["lanes"] >= max(2, base_lanes - 1):
            ge_base_len += edges[best_pe]["length"]
        else:
            still_wide = False
        cur = best_pe
    chain = list(reversed(chain_rev))
    return chain, round(tot, 1), round(ge_base_len, 1)


def _trace_downstream(g: dict[str, Any], start_eid: str, target_len: float = 120.0, max_hops: int = 2, stop_nodes: set[str] | None = None) -> tuple[list[str], float]:
    edges = g["edges"]
    stop = stop_nodes or set()
    chain = [start_eid]
    visited_nodes = {edges[start_eid]["from"], edges[start_eid]["to"]}
    tot = edges[start_eid]["length"]
    cur = start_eid
    for _ in range(max_hops):
        if tot >= target_len:
            break
        v = edges[cur]["to"]
        if v in stop:
            break
        nxt_cands = []
        for ne in g["adj_fwd"].get(cur, []):
            if ne in chain or ne not in edges or edges[ne]["to"] in visited_nodes:
                continue
            ang = _angle_diff(edges[cur]["in_heading"], edges[ne]["out_heading"])
            if ang <= 45.0:
                nxt_cands.append((edges[ne]["lanes"], -ang, edges[ne]["length"], ne))
        if not nxt_cands:
            break
        nxt_cands.sort(reverse=True)
        best_ne = nxt_cands[0][3]
        chain.append(best_ne)
        visited_nodes.add(edges[best_ne]["to"])
        tot += edges[best_ne]["length"]
        cur = best_ne
    return chain, round(tot, 1)


def _classify_4leg_junction(g: dict[str, Any], jid: str, min_main_lanes: int = 3) -> dict[str, Any] | None:
    in_all = [g["edges"][e] for e in g["in_by_node"].get(jid, [])]
    out_all = [g["edges"][e] for e in g["out_by_node"].get(jid, [])]
    if len(in_all) != 4 or len(out_all) != 4:
        return None
    if any(e["lanes"] < 1 or e["length"] < 15.0 for e in in_all):
        return None
    if any(e["lanes"] < 1 or e["length"] < 12.0 for e in out_all):
        return None

    in_es = sorted(in_all, key=lambda e: e["in_heading"])
    for i in range(4):
        diff = (in_es[(i + 1) % 4]["in_heading"] - in_es[i]["in_heading"]) % 360.0
        if not (48.0 <= diff <= 132.0):
            return None

    legs = []
    keep: set[str] = set()
    for e_in in in_es:
        hin = e_in["in_heading"]
        r_e = s_e = l_e = None
        for e_out in out_all:
            if e_out["to"] == e_in["from"]:
                continue
            delta = (e_out["out_heading"] - hin + 180.0) % 360.0 - 180.0
            if -45.0 <= delta <= 45.0:
                s_e = e_out
            elif 45.0 < delta <= 140.0:
                l_e = e_out
            elif -140.0 <= delta < -45.0:
                r_e = e_out
        if not (r_e and s_e and l_e) or len({r_e["id"], s_e["id"], l_e["id"]}) != 3:
            return None
        in_chain, in_tot_len, in_wide_len = _trace_upstream(g, e_in["id"], target_len=240.0, max_hops=3, stop_nodes={jid})
        r_chain, r_tot_len = _trace_downstream(g, r_e["id"], target_len=100.0, max_hops=2, stop_nodes={jid})
        s_chain, s_tot_len = _trace_downstream(g, s_e["id"], target_len=100.0, max_hops=2, stop_nodes={jid})
        l_chain, l_tot_len = _trace_downstream(g, l_e["id"], target_len=100.0, max_hops=2, stop_nodes={jid})
        if in_tot_len < 110.0 or min(r_tot_len, s_tot_len, l_tot_len) < 55.0:
            return None
        keep.update(in_chain)
        keep.update(r_chain)
        keep.update(s_chain)
        keep.update(l_chain)
        legs.append({
            "in_edge": e_in["id"],
            "in_chain": in_chain,
            "in_lanes": e_in["lanes"],
            "in_edge_length": e_in["length"],
            "in_total_length": in_tot_len,
            "in_wide_length": in_wide_len,
            "in_heading": e_in["in_heading"],
            "has_non_pass": e_in["has_non_pass_lanes"],
            "right_edge": r_e["id"],
            "right_chain": r_chain,
            "right_lanes": r_e["lanes"],
            "straight_edge": s_e["id"],
            "straight_chain": s_chain,
            "straight_lanes": s_e["lanes"],
            "left_edge": l_e["id"],
            "left_chain": l_chain,
            "left_lanes": l_e["lanes"],
        })

    pair0 = (legs[0], legs[2])
    pair1 = (legs[1], legs[3])
    s0 = min(pair0[0]["in_lanes"], pair0[1]["in_lanes"]) * 1000 + min(pair0[0]["in_edge_length"], pair0[1]["in_edge_length"])
    s1 = min(pair1[0]["in_lanes"], pair1[1]["in_lanes"]) * 1000 + min(pair1[0]["in_edge_length"], pair1[1]["in_edge_length"])
    main_pair, cross_pair = (pair0, pair1) if s0 >= s1 else (pair1, pair0)
    if min(main_pair[0]["in_lanes"], main_pair[1]["in_lanes"]) < min_main_lanes:
        return None
    return {
        "junction_id": jid,
        "is_tls": jid in g["tls_ids"],
        "keep_edges": sorted(keep),
        "main_pair": list(main_pair),
        "cross_pair": list(cross_pair),
    }


def mine_s4_and_s5(net_info: dict[str, Any], g: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    s4_cands, s5_cands = [], []
    for jid in sorted(g["junctions"]):
        info = _classify_4leg_junction(g, jid, min_main_lanes=3)
        if not info:
            continue
        mp = info["main_pair"]
        cp = info["cross_pair"]
        min_mp_lanes = min(mp[0]["in_lanes"], mp[1]["in_lanes"])
        min_cp_lanes = min(cp[0]["in_lanes"], cp[1]["in_lanes"])
        min_mp_left_recv = min(mp[0]["left_lanes"], mp[1]["left_lanes"])
        min_mp_thru_recv = min(mp[0]["straight_lanes"], mp[1]["straight_lanes"])
        min_mp_edge_len = min(mp[0]["in_edge_length"], mp[1]["in_edge_length"])
        min_mp_tot_len = min(mp[0]["in_total_length"], mp[1]["in_total_length"])
        min_cp_tot_len = min(cp[0]["in_total_length"], cp[1]["in_total_length"])

        # S4: main approaches >= 3 passenger lanes, receiving left exit >= 2 lanes, immediate pocket >= 25m & total >= 120m
        if min_mp_lanes >= 3 and min_cp_lanes >= 1 and min_mp_left_recv >= 2 and min_mp_edge_len >= 25.0 and min_mp_tot_len >= 120.0:
            s4_cands.append({
                "network_id": net_info["network_id"],
                "city": net_info["city"],
                "network_path": net_info["relative_path"],
                "junction_id": jid,
                "is_tls": info["is_tls"],
                "variant": "4plus" if min_mp_lanes >= 4 else "3lane",
                "main_lanes": [mp[0]["in_lanes"], mp[1]["in_lanes"]],
                "cross_lanes": [cp[0]["in_lanes"], cp[1]["in_lanes"]],
                "left_recv_lanes": [mp[0]["left_lanes"], mp[1]["left_lanes"]],
                "min_pocket_len": round(min_mp_edge_len, 1),
                "min_total_len": round(min(min_mp_tot_len, min_cp_tot_len), 1),
                "keep_edges": info["keep_edges"],
                "approaches": {"eb": mp[0], "wb": mp[1], "nb": cp[0], "sb": cp[1]},
            })

        # S5: main approaches >= 3 passenger lanes (5-lane: 1R2S1Var1L, 4-lane: 1R1S1Var1L, 3-lane: 1RS1Var1L), both thru & left exits >= 2
        if min_mp_lanes >= 3 and min_cp_lanes >= 1 and min_mp_thru_recv >= 2 and min_mp_left_recv >= 2 and min_mp_edge_len >= 25.0 and min_mp_tot_len >= 100.0:
            v5 = "5lane" if min_mp_lanes >= 5 else ("4lane" if min_mp_lanes >= 4 else "3lane")
            s5_cands.append({
                "network_id": net_info["network_id"],
                "city": net_info["city"],
                "network_path": net_info["relative_path"],
                "junction_id": jid,
                "is_tls": info["is_tls"],
                "variant": v5,
                "main_lanes": [mp[0]["in_lanes"], mp[1]["in_lanes"]],
                "cross_lanes": [cp[0]["in_lanes"], cp[1]["in_lanes"]],
                "thru_recv_lanes": [mp[0]["straight_lanes"], mp[1]["straight_lanes"]],
                "left_recv_lanes": [mp[0]["left_lanes"], mp[1]["left_lanes"]],
                "min_pocket_len": round(min_mp_edge_len, 1),
                "min_total_len": round(min(min_mp_tot_len, min_cp_tot_len), 1),
                "keep_edges": info["keep_edges"],
                "approaches": {"nb": mp[0], "sb": mp[1], "eb": cp[0], "wb": cp[1]},
            })

    s4_cands.sort(key=lambda x: (min(x["main_lanes"]) >= 4, min(x["cross_lanes"]) >= 2, x["min_pocket_len"] >= 60.0, x["min_total_len"]), reverse=True)
    s5_cands.sort(key=lambda x: (min(x["main_lanes"]) >= 4, min(x["main_lanes"]) >= 5, min(x["cross_lanes"]) >= 2, x["min_pocket_len"] >= 60.0, x["min_total_len"]), reverse=True)
    return s4_cands, s5_cands


def _find_corridor_chain(g: dict[str, Any], j_start: str, first_eid: str, min_len: float = 110.0, max_len: float = 550.0, max_hops: int = 3) -> list[tuple[str, list[str], float, int]]:
    """Starting from edge first_eid leaving j_start, follow straight corridor 1..max_hops to reach a junction with cross traffic."""
    edges = g["edges"]
    results: list[tuple[str, list[str], float, int]] = []
    chain = [first_eid]
    tot = edges[first_eid]["length"]
    min_l = edges[first_eid]["lanes"]
    cur = first_eid
    visited_nodes = {j_start, edges[first_eid]["to"]}

    for hop in range(1, max_hops + 1):
        j_end = edges[cur]["to"]
        # Check if j_end has at least one cross-street incoming edge (angle 45..135 deg)
        has_cross = any(
            45.0 <= _angle_diff(edges[ie]["in_heading"], edges[cur]["in_heading"]) <= 135.0
            for ie in g["in_by_node"].get(j_end, [])
            if ie != cur
        )
        if has_cross and min_len <= tot <= max_len:
            results.append((j_end, list(chain), round(tot, 1), min_l))
            if len(g["in_by_node"].get(j_end, [])) >= 3:
                break
        if tot > max_len or hop == max_hops:
            break
        # Advance straight through intermediate split node
        nxts = []
        for ne in g["adj_fwd"].get(cur, []):
            if ne in chain or ne not in edges or edges[ne]["to"] in visited_nodes:
                continue
            if edges[ne]["lanes"] < 2:
                continue
            ang = _angle_diff(edges[cur]["in_heading"], edges[ne]["out_heading"])
            if ang <= 30.0:
                nxts.append((edges[ne]["lanes"], -ang, ne))
        if not nxts:
            break
        nxts.sort(reverse=True)
        nxt = nxts[0][2]
        chain.append(nxt)
        tot += edges[nxt]["length"]
        min_l = min(min_l, edges[nxt]["lanes"])
        visited_nodes.add(edges[nxt]["to"])
        cur = nxt
    return results


def _find_reverse_chain(g: dict[str, Any], j_dn: str, j_up: str, target_len: float, max_hops: int = 3) -> tuple[list[str], float, int] | None:
    edges = g["edges"]
    queue: list[tuple[list[str], float, int, set[str]]] = []
    for eid in g["out_by_node"].get(j_dn, []):
        if edges[eid]["lanes"] < 2:
            continue
        queue.append(([eid], edges[eid]["length"], edges[eid]["lanes"], {j_dn, edges[eid]["to"]}))
    while queue:
        ch, tot, ml, vis = queue.pop(0)
        last = ch[-1]
        if edges[last]["to"] == j_up:
            if tot <= max(target_len * 1.4, target_len + 120.0):
                return ch, round(tot, 1), ml
            continue
        if len(ch) >= max_hops or tot > target_len * 1.4 + 100.0:
            continue
        for ne in g["adj_fwd"].get(last, []):
            if ne in ch or ne not in edges or edges[ne]["to"] in vis or edges[ne]["lanes"] < 2:
                continue
            if _angle_diff(edges[last]["in_heading"], edges[ne]["out_heading"]) <= 35.0:
                queue.append((ch + [ne], tot + edges[ne]["length"], min(ml, edges[ne]["lanes"]), vis | {edges[ne]["to"]}))
    return None


def mine_s1_and_s6(net_info: dict[str, Any], g: dict[str, Any], max_cands_per_scenario: int = 200) -> tuple[list[dict], list[dict]]:
    s1_cands, s6_cands = [], []
    seen_pairs: set[tuple[str, str]] = set()
    edges = g["edges"]

    def find_cross(jid: str, art_h: float, excl: set[str]) -> list[dict[str, Any]]:
        ins = [
            edges[x] for x in g["in_by_node"].get(jid, [])
            if x not in excl and edges[x]["lanes"] >= 1
            and 45.0 <= _angle_diff(edges[x]["in_heading"], art_h) <= 135.0
            and edges[x]["length"] >= 15.0
        ]
        outs = [
            edges[x] for x in g["out_by_node"].get(jid, [])
            if x not in excl and edges[x]["lanes"] >= 1
            and 45.0 <= _angle_diff(edges[x]["out_heading"], art_h) <= 135.0
            and edges[x]["length"] >= 15.0
        ]
        pairs = []
        for ci in ins:
            matches = [
                co for co in outs
                if co["to"] != ci["from"] and _angle_diff(ci["in_heading"], co["out_heading"]) <= 45.0
            ]
            if not matches:
                continue
            co = max(matches, key=lambda x: x["lanes"])
            in_ch, in_len, _ = _trace_upstream(g, ci["id"], target_len=160.0, max_hops=3, stop_nodes={jid})
            out_ch, out_len = _trace_downstream(g, co["id"], target_len=100.0, max_hops=2, stop_nodes={jid})
            if in_len >= 65.0 and out_len >= 50.0:
                pairs.append({
                    "in_edge": ci["id"], "in_chain": in_ch, "in_lanes": ci["lanes"], "in_len": in_len,
                    "out_edge": co["id"], "out_chain": out_ch, "out_lanes": co["lanes"], "out_len": out_len,
                })
        pairs.sort(key=lambda x: (x["in_lanes"], x["in_len"]), reverse=True)
        return pairs

    # Iterate over junctions with >= 3 incoming edges as potential j_up
    cand_j_ups = [jid for jid in sorted(g["junctions"]) if len(g["in_by_node"].get(jid, [])) >= 3]
    for j_up in cand_j_ups:
        for first_eid in g["out_by_node"].get(j_up, []):
            if edges[first_eid]["lanes"] < 2:
                continue
            for j_dn, mid_chain, mid_len, mid_lanes in _find_corridor_chain(g, j_up, first_eid, min_len=110.0, max_len=520.0, max_hops=3):
                if (j_up, j_dn) in seen_pairs:
                    continue
                rev = _find_reverse_chain(g, j_dn, j_up, mid_len, max_hops=3)
                if not rev:
                    continue
                rev_chain, rev_len, rev_lanes = rev
                if set(mid_chain) & set(rev_chain):
                    continue

                e_mid_start = edges[mid_chain[0]]
                e_mid_end = edges[mid_chain[-1]]
                e_rev_start = edges[rev_chain[0]]
                e_rev_end = edges[rev_chain[-1]]

                up_feeders = [
                    edges[u] for u in g["in_by_node"].get(j_up, [])
                    if u != rev_chain[-1] and edges[u]["lanes"] >= 2
                    and _angle_diff(edges[u]["in_heading"], e_mid_start["out_heading"]) <= 45.0
                ]
                dn_exits = [
                    edges[d] for d in g["out_by_node"].get(j_dn, [])
                    if d != rev_chain[0] and edges[d]["lanes"] >= 2
                    and _angle_diff(e_mid_end["in_heading"], edges[d]["out_heading"]) <= 45.0
                ]
                nb_feeders = [
                    edges[u] for u in g["in_by_node"].get(j_dn, [])
                    if u != mid_chain[-1] and edges[u]["lanes"] >= 2
                    and _angle_diff(edges[u]["in_heading"], e_rev_start["out_heading"]) <= 45.0
                ]
                nb_exits = [
                    edges[d] for d in g["out_by_node"].get(j_up, [])
                    if d != mid_chain[0] and edges[d]["lanes"] >= 2
                    and _angle_diff(e_rev_end["in_heading"], edges[d]["out_heading"]) <= 45.0
                ]
                if not (up_feeders and dn_exits and nb_feeders and nb_exits):
                    continue

                e_up_in = max(up_feeders, key=lambda x: (x["lanes"], x["length"]))
                e_dn_out = max(dn_exits, key=lambda x: (x["lanes"], x["length"]))
                e_nb_in = max(nb_feeders, key=lambda x: (x["lanes"], x["length"]))
                e_nb_out = max(nb_exits, key=lambda x: (x["lanes"], x["length"]))

                stop_pair = {j_up, j_dn}
                sb_in_ch, sb_in_len, _ = _trace_upstream(g, e_up_in["id"], target_len=320.0, max_hops=3, stop_nodes=stop_pair)
                sb_out_ch, sb_out_len = _trace_downstream(g, e_dn_out["id"], target_len=140.0, max_hops=2, stop_nodes=stop_pair)
                nb_in_ch, nb_in_len, _ = _trace_upstream(g, e_nb_in["id"], target_len=240.0, max_hops=3, stop_nodes=stop_pair)
                nb_out_ch, nb_out_len = _trace_downstream(g, e_nb_out["id"], target_len=140.0, max_hops=2, stop_nodes=stop_pair)
                if min(sb_in_len, nb_in_len) < 100.0 or min(sb_out_len, nb_out_len) < 55.0:
                    continue

                excl_up = set(mid_chain) | set(rev_chain) | set(sb_in_ch) | set(nb_out_ch)
                excl_dn = set(mid_chain) | set(rev_chain) | set(sb_out_ch) | set(nb_in_ch)
                cross_up = find_cross(j_up, e_mid_start["heading"], excl_up)
                cross_dn = find_cross(j_dn, e_mid_end["heading"], excl_dn)
                if not (cross_up and cross_dn):
                    continue

                seen_pairs.add((j_up, j_dn))
                seen_pairs.add((j_dn, j_up))

                keep = set(mid_chain) | set(rev_chain) | set(sb_in_ch) | set(sb_out_ch) | set(nb_in_ch) | set(nb_out_ch)
                for p in cross_up[:2]:
                    keep.update(p["in_chain"])
                    keep.update(p["out_chain"])
                for p in cross_dn[:2]:
                    keep.update(p["in_chain"])
                    keep.update(p["out_chain"])

                rec = {
                    "network_id": net_info["network_id"],
                    "city": net_info["city"],
                    "network_path": net_info["relative_path"],
                    "j_up": j_up,
                    "j_dn": j_dn,
                    "both_tls": (j_up in g["tls_ids"] and j_dn in g["tls_ids"]),
                    "mid_chain": mid_chain,
                    "mid_edge": mid_chain[0],
                    "mid_lanes": mid_lanes,
                    "mid_length": mid_len,
                    "rev_chain": rev_chain,
                    "rev_lanes": rev_lanes,
                    "sb_in_chain": sb_in_ch,
                    "sb_in_len": sb_in_len,
                    "sb_out_chain": sb_out_ch,
                    "nb_in_chain": nb_in_ch,
                    "nb_in_len": nb_in_len,
                    "nb_out_chain": nb_out_ch,
                    "cross_up": cross_up[:2],
                    "cross_dn": cross_dn[:2],
                    "keep_edges": sorted(keep),
                }
                if len(s1_cands) < max_cands_per_scenario:
                    s1_cands.append(rec)

                # S6 requires intermediate link 120-460m, E2-capable segment >= 70m, upstream storage >= 140m, and total cross_up lanes >= 2
                tot_cross_up_lanes = sum(x["in_lanes"] for x in cross_up[:2])
                best_e2_edge = max(mid_chain, key=lambda me: edges[me]["length"])
                best_e2_len = edges[best_e2_edge]["length"]
                if len(s6_cands) < max_cands_per_scenario and 120.0 <= mid_len <= 460.0 and best_e2_len >= 70.0 and sb_in_len >= 140.0 and tot_cross_up_lanes >= 2 and mid_lanes >= 2:
                    rec_s6 = dict(rec)
                    rec_s6["e2_edge"] = best_e2_edge
                    rec_s6["e2_edge_length"] = best_e2_len
                    s6_cands.append(rec_s6)

    s1_cands.sort(key=lambda x: (x["both_tls"], len(x["mid_chain"]) == 1, x["mid_lanes"] + x["rev_lanes"], len(x["cross_up"]) + len(x["cross_dn"]), x["sb_in_len"]), reverse=True)
    s6_cands.sort(key=lambda x: (len(x["mid_chain"]) == 1, x["mid_lanes"], len(x["cross_up"]), x["sb_in_len"]), reverse=True)
    return s1_cands, s6_cands


def mine_s2_borrow(net_info: dict[str, Any], g: dict[str, Any]) -> list[dict]:
    cands = []
    seen = set()
    edges = g["edges"]
    cand_edges = [e for e in edges.values() if e["lanes"] >= 2 and 180.0 <= e["length"] <= 950.0]

    for e_wz in cand_edges:
        if e_wz["lanes"] < 2:
            continue
        eid = e_wz["id"]
        fn, tn = e_wz["from"], e_wz["to"]
        if (fn, tn) in seen:
            continue
        opp_list = [
            edges[oe] for oe in g["pair_edges"].get((tn, fn), [])
            if edges[oe]["lanes"] >= 2 and abs(edges[oe]["length"] - e_wz["length"]) <= max(80.0, 0.25 * e_wz["length"])
        ]
        if not opp_list:
            mx, my = e_wz["mid"]
            for oe in cand_edges:
                if oe["id"] == eid or oe["lanes"] < 2:
                    continue
                if abs(_angle_diff(e_wz["heading"], oe["heading"]) - 180.0) > 20.0:
                    continue
                if abs(oe["length"] - e_wz["length"]) > max(90.0, 0.30 * e_wz["length"]):
                    continue
                ox, oy = oe["mid"]
                if math.hypot(mx - ox, my - oy) <= 35.0:
                    opp_list.append(oe)
        if not opp_list:
            continue
        e_opp = max(opp_list, key=lambda x: x["lanes"])

        sb_in = [
            edges[u] for u in g["in_by_node"].get(fn, [])
            if u != e_opp["id"] and edges[u]["lanes"] >= 2
            and _angle_diff(edges[u]["in_heading"], e_wz["out_heading"]) <= 45.0
        ]
        sb_out = [
            edges[d] for d in g["out_by_node"].get(tn, [])
            if d != e_opp["id"] and edges[d]["lanes"] >= 2
            and _angle_diff(e_wz["in_heading"], edges[d]["out_heading"]) <= 45.0
        ]
        nb_in = [
            edges[u] for u in g["in_by_node"].get(e_opp["from"], [])
            if u != eid and edges[u]["lanes"] >= 2
            and _angle_diff(edges[u]["in_heading"], e_opp["out_heading"]) <= 45.0
        ]
        nb_out = [
            edges[d] for d in g["out_by_node"].get(e_opp["to"], [])
            if d != eid and edges[d]["lanes"] >= 2
            and _angle_diff(e_opp["in_heading"], edges[d]["out_heading"]) <= 45.0
        ]
        if not (sb_in and sb_out and nb_in and nb_out):
            continue
        u_sb = max(sb_in, key=lambda x: (x["lanes"], x["length"]))
        d_sb = max(sb_out, key=lambda x: (x["lanes"], x["length"]))
        u_nb = max(nb_in, key=lambda x: (x["lanes"], x["length"]))
        d_nb = max(nb_out, key=lambda x: (x["lanes"], x["length"]))

        sb_in_ch, sb_in_len, _ = _trace_upstream(g, u_sb["id"], target_len=160.0, max_hops=2, stop_nodes={fn, tn})
        sb_out_ch, sb_out_len = _trace_downstream(g, d_sb["id"], target_len=100.0, max_hops=2, stop_nodes={fn, tn})
        nb_in_ch, nb_in_len, _ = _trace_upstream(g, u_nb["id"], target_len=160.0, max_hops=2, stop_nodes={e_opp["from"], e_opp["to"]})
        nb_out_ch, nb_out_len = _trace_downstream(g, d_nb["id"], target_len=100.0, max_hops=2, stop_nodes={e_opp["from"], e_opp["to"]})
        if min(sb_in_len, nb_in_len) < 70.0 or min(sb_out_len, nb_out_len) < 55.0:
            continue

        seen.add((fn, tn))
        seen.add((tn, fn))
        seen.add((e_opp["from"], e_opp["to"]))
        keep = sorted({eid, e_opp["id"]} | set(sb_in_ch) | set(sb_out_ch) | set(nb_in_ch) | set(nb_out_ch))
        cands.append({
            "network_id": net_info["network_id"],
            "city": net_info["city"],
            "network_path": net_info["relative_path"],
            "shared_nodes": (e_opp["from"] == tn and e_opp["to"] == fn),
            "from_node": fn,
            "to_node": tn,
            "workzone_edge": eid,
            "wz_lanes": e_wz["lanes"],
            "wz_length": e_wz["length"],
            "opposing_edge": e_opp["id"],
            "opp_lanes": e_opp["lanes"],
            "opp_length": e_opp["length"],
            "sb_in": u_sb["id"],
            "sb_in_chain": sb_in_ch,
            "sb_out": d_sb["id"],
            "sb_out_chain": sb_out_ch,
            "nb_in": u_nb["id"],
            "nb_in_chain": nb_in_ch,
            "nb_out": d_nb["id"],
            "nb_out_chain": nb_out_ch,
            "keep_edges": keep,
        })
    cands.sort(key=lambda x: (x["shared_nodes"], min(x["wz_lanes"], x["opp_lanes"]), x["wz_lanes"] + x["opp_lanes"], x["wz_length"]), reverse=True)
    return cands


def mine_s3_incident(
    net_info: dict[str, Any],
    g: dict[str, Any],
    max_cands: int = 50,
    allow_node_reuse: bool = False,
    min_len: float = 160.0,
    max_len: float = 750.0,
    max_detour_ratio: float = 2.6,
    max_path_len: int = 5,
    feeder_min_lanes: int = 2,
    feeder_min_len: float = 50.0,
    min_detour_ratio: float = 1.0,
) -> list[dict]:
    cands = []
    adj = g["adj_fwd"]
    edges = g["edges"]
    used_nodes = set()

    for eid, e_inc in edges.items():
        if e_inc["lanes"] < 2 or not (min_len <= e_inc["length"] <= max_len):
            continue
        u_node, v_node = e_inc["from"], e_inc["to"]
        if (not allow_node_reuse) and (u_node in used_nodes or v_node in used_nodes):
            continue
        feeders = [
            edges[fe] for fe in g["in_by_node"].get(u_node, [])
            if edges[fe]["lanes"] >= feeder_min_lanes and edges[fe]["length"] >= feeder_min_len and eid in adj.get(fe, [])
        ]
        if not feeders:
            continue
        best_detour = None
        best_feeder = None
        for fe_obj in sorted(feeders, key=lambda x: (x["lanes"], x["length"]), reverse=True):
            fe = fe_obj["id"]
            queue: list[tuple[list[str], float]] = []
            for nxt in adj.get(fe, []):
                if nxt == eid or nxt not in edges or edges[nxt]["to"] == fe_obj["from"]:
                    continue
                queue.append(([nxt], edges[nxt]["length"]))
            visited_e = {fe, eid}
            found = None
            while queue:
                path, plen = queue.pop(0)
                last_e = path[-1]
                if edges[last_e]["to"] == v_node:
                    if min_detour_ratio <= plen / e_inc["length"] <= max_detour_ratio and len(path) >= 2:
                        found = (path, plen)
                        break
                    continue
                if len(path) >= max_path_len or plen > e_inc["length"] * max_detour_ratio:
                    continue
                for nxt in adj.get(last_e, []):
                    if nxt in visited_e or nxt in path or nxt not in edges:
                        continue
                    if edges[nxt]["lanes"] < 1 or edges[nxt]["to"] == u_node:
                        continue
                    visited_e.add(nxt)
                    queue.append((path + [nxt], plen + edges[nxt]["length"]))
            if found:
                best_feeder = fe_obj
                best_detour = found
                break

        if not (best_feeder and best_detour):
            continue

        detour_edges, detour_len = best_detour
        common_exits = [
            edges[ex] for ex in set(adj.get(eid, [])) & set(adj.get(detour_edges[-1], []))
            if edges[ex]["lanes"] >= 1 and edges[ex]["length"] >= 40.0
        ]
        if not common_exits:
            continue
        exit_e = max(common_exits, key=lambda x: (x["lanes"], x["length"]))
        fe_ch, fe_tot, _ = _trace_upstream(g, best_feeder["id"], target_len=200.0, max_hops=2, stop_nodes={u_node, v_node})
        ex_ch, ex_tot = _trace_downstream(g, exit_e["id"], target_len=100.0, max_hops=2, stop_nodes={u_node, v_node})
        if fe_tot < 90.0 or ex_tot < 50.0:
            continue
        detour_min_lanes = min(edges[x]["lanes"] for x in detour_edges)
        used_nodes.add(u_node)
        used_nodes.add(v_node)

        keep = sorted(set(fe_ch) | {eid} | set(detour_edges) | set(ex_ch))
        cands.append({
            "network_id": net_info["network_id"],
            "city": net_info["city"],
            "network_path": net_info["relative_path"],
            "u_node": u_node,
            "v_node": v_node,
            "feeder_edge": best_feeder["id"],
            "feeder_chain": fe_ch,
            "feeder_lanes": best_feeder["lanes"],
            "feeder_length": fe_tot,
            "incident_edge": eid,
            "incident_lanes": e_inc["lanes"],
            "incident_length": e_inc["length"],
            "detour_edges": detour_edges,
            "detour_length": round(detour_len, 1),
            "detour_min_lanes": detour_min_lanes,
            "exit_edge": exit_e["id"],
            "exit_chain": ex_ch,
            "keep_edges": keep,
        })
        if len(cands) >= max_cands:
            break

    cands.sort(key=lambda x: (x["incident_lanes"] == 2, x["detour_min_lanes"] == 1, -abs(x["detour_length"] / x["incident_length"] - 1.35)), reverse=True)
    return cands


def main() -> None:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["networks"]
    all_cands: dict[str, list[dict]] = {f"S{i}": [] for i in range(1, 7)}

    for net_info in catalog:
        net_path = WORKSPACE / net_info["relative_path"]
        if not net_path.is_file():
            continue
        print(f"Mining {net_info['network_id']} ({net_info['city']}) ...", flush=True)
        g = parse_net_graph(net_path)
        s1, s6 = mine_s1_and_s6(net_info, g)
        s2 = mine_s2_borrow(net_info, g)
        s3 = mine_s3_incident(net_info, g)
        s4, s5 = mine_s4_and_s5(net_info, g)
        print(f"  -> S1={len(s1):3d} | S2={len(s2):3d} | S3={len(s3):3d} | S4={len(s4):3d} | S5={len(s5):3d} | S6={len(s6):3d}", flush=True)
        all_cands["S1"].extend(s1[:12])
        all_cands["S2"].extend(s2[:12])
        all_cands["S3"].extend(s3[:12])
        all_cands["S4"].extend(s4[:12])
        all_cands["S5"].extend(s5[:12])
        all_cands["S6"].extend(s6[:12])

    print("\n=== TOTAL MINED CANDIDATE SITES BY SCENARIO & CITY ===", flush=True)
    for sc in ("S1", "S2", "S3", "S4", "S5", "S6"):
        rows = all_cands[sc]
        by_city: dict[str, int] = defaultdict(int)
        for r in rows:
            by_city[r["city"]] += 1
        out_p = OUT_DIR / f"{sc}_candidates.json"
        out_p.write_text(json.dumps({"scenario": sc, "count": len(rows), "candidates": rows}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"  {sc}: total={len(rows):3d} | cities={dict(sorted(by_city.items()))}", flush=True)


if __name__ == "__main__":
    main()
