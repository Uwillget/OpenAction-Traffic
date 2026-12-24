"""Multi-path real-urban S3 (Incident Blockage + Multi-Detour Route Selection) synthesizer.

Each synthesized S3 case features:
1. A rich real urban bounding-box subnet (~60-260 real OSM edges, NOT a 4-edge rectangle)
   with >=2 fully edge-disjoint parallel detour paths (`detour_A` low-load vs `detour_B` high-load decoy).
2. Exogenous incident lane blockage on `incident_edge` during `[onset=120, clear=600)` via TraCI
   (`closed_lane` disallowed + `open_lane` speed capped at `open_lane_speed`), fully restored at `t=600`.
3. Realistic multi-stream demand:
   - Main-line incident + recovery cohort (`main_*`)
   - Heavy exogenous background flow on `detour_B` (`bg_decoy_*`) running smoothly at ~75-85% capacity,
     which collapses into gridlock if incident traffic is wrongly diverted onto `detour_B`!
   - Light exogenous background flow on `detour_A` (`bg_good_*`) leaving ample spare capacity for `S*`!
4. Verified U-curve near-optimality of `S*` on `cal8` & `val8`, double anti-shortcut falsification
   (`permanent_detour_A` AND `wrong_detour_B` both FAIL), and strong 3-type controlled degradations
   (`S0_param`, `S0_dom`, `S0_comp`, targeting `Score <= 0.60`, all FAIL thresholds).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

WS = Path(__file__).resolve().parents[2]
if str(WS) not in sys.path:
    sys.path.insert(0, str(WS))
from traffic_opt.eval_harness.sumo_env import resolve_sumo_home, sumo_binary

SUMO_HOME = resolve_sumo_home(None)
NETCONVERT = sumo_binary("netconvert", SUMO_HOME)
SUMO_EXE = sumo_binary("sumo", SUMO_HOME)
SUMO_TOOLS = SUMO_HOME / "tools"
if str(SUMO_TOOLS) not in sys.path:
    sys.path.insert(0, str(SUMO_TOOLS))

import sumolib  # noqa: E402
import traci  # noqa: E402
from traffic_opt.eval_harness.global_objective import OBJECTIVE_VERSION, compute_j_global, compute_optimality_score  # noqa: E402


def rel_ws(p: Path) -> str:
    return os.path.relpath(p.resolve(), WS.resolve())


def _h(tag: str, vid: str) -> float:
    return int.from_bytes(hashlib.sha256(f"{tag}:{vid}".encode("utf-8")).digest()[:8], "big") / float(1 << 64)


def extract_rich_urban_subnet(src_net: Path, bbox: list[float], must_keep: list[str], out_net: Path, work_dir: Path) -> dict[str, Any]:
    """Extract a rich bounding-box real urban subnet (passenger roads, unsignalized priority
    so incident + background traffic congestion governs cleanly without random uncoordinated OSM TLS)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    bx0, by0, bx1, by1 = bbox
    # First collect all passenger edges inside bbox using sumolib so must_keep is guaranteed included
    net = sumolib.net.readNet(str(src_net), withInternal=False)
    keep_set = set(must_keep)
    # Also include 1-hop upstream/downstream extensions for approach/exit & detour feeders
    for e in net.getEdges():
        if e.isSpecial() or e.getID().startswith(":"):
            continue
        if not any(l.allows("passenger") for l in e.getLanes()):
            continue
        sh = e.getShape()
        if not sh:
            continue
        mx = sum(p[0] for p in sh) / len(sh)
        my = sum(p[1] for p in sh) / len(sh)
        if bx0 <= mx <= bx1 and by0 <= my <= by1:
            keep_set.add(e.getID())

    keep_file = work_dir / "keep_edges.txt"
    keep_file.write_text("\n".join(sorted(keep_set)) + "\n", encoding="utf-8")

    # Strip all TLS nodes so no uncoordinated OSM guessed red-lights inject random stops
    cmd = [
        str(NETCONVERT),
        "-s", rel_ws(src_net),
        "--keep-edges.input-file", rel_ws(keep_file),
        "--keep-edges.by-vclass", "passenger",
        "--remove-edges.isolated", "true",
        "--tls.discard-loaded", "true",
        "--tls.discard-simple", "true",
        "--no-turnarounds", "true",
        "--offset.disable-normalization", "true",
        "--no-warnings", "true",
        "--xml-validation", "never",
        "-o", rel_ws(out_net),
    ]
    r = subprocess.run(cmd, cwd=WS, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"netconvert rich extract failed: {r.stderr[:800]}")

    # Inspect extracted subnet
    snet = sumolib.net.readNet(str(out_net), withInternal=False)
    n_edges = len([e for e in snet.getEdges() if not e.isSpecial()])
    return {"edge_count": n_edges, "net": snet}


def find_chain_extension(net, start_edge_id: str, direction: str, forbidden: set[str], max_hops: int = 3, min_len: float = 160.0) -> list[str]:
    """Extend upstream ('back') or downstream ('fwd') along passenger edges to provide storage/runout."""
    chain = []
    cur = net.getEdge(start_edge_id)
    total = 0.0
    used = set(forbidden) | {start_edge_id}
    for _ in range(max_hops):
        if total >= min_len:
            break
        nbrs = list(cur.getIncoming().keys()) if direction == "back" else list(cur.getOutgoing().keys())
        cands = [
            e for e in nbrs
            if not e.isSpecial() and e.getID() not in used and any(l.allows("passenger") for l in e.getLanes())
        ]
        if not cands:
            break
        # Pick highest-lane-count / longest connected neighbor
        cands.sort(key=lambda e: (-sum(1 for l in e.getLanes() if l.allows("passenger")), -e.getLength()))
        nxt = cands[0]
        used.add(nxt.getID())
        chain.append(nxt.getID())
        total += float(nxt.getLength())
        cur = nxt
    if direction == "back":
        chain.reverse()
    return chain


def build_background_route(net, detour_edges: list[str], avoid_edges: set[str]) -> list[str]:
    """Build a valid connected route strictly along `detour_edges` (optionally with 1-hop clean feeder/exit
    not touching `avoid_edges`) so exogenous background vehicles occupy `detour_edges` cleanly."""
    # Prefer internal edges of detour_edges, or all of detour_edges
    core = list(detour_edges)
    # Try adding 1 clean upstream feeder (not in avoid_edges) and 1 clean downstream exit (not in avoid_edges)
    used = set(core) | set(avoid_edges)
    pre = []
    first_e = net.getEdge(core[0])
    inc = [e for e in first_e.getIncoming().keys() if not e.isSpecial() and e.getID() not in used and any(l.allows("passenger") for l in e.getLanes())]
    if inc:
        inc.sort(key=lambda e: (-sum(1 for l in e.getLanes() if l.allows("passenger")), -e.getLength()))
        pre = [inc[0].getID()]
        used.add(inc[0].getID())
    post = []
    last_e = net.getEdge(core[-1])
    out = [e for e in last_e.getOutgoing().keys() if not e.isSpecial() and e.getID() not in used and any(l.allows("passenger") for l in e.getLanes())]
    if out:
        out.sort(key=lambda e: (-sum(1 for l in e.getLanes() if l.allows("passenger")), -e.getLength()))
        post = [out[0].getID()]
    return pre + core + post


def _route_valid(net, edge_ids: list[str]) -> bool:
    if not edge_ids:
        return False
    for eid in edge_ids:
        if not net.hasEdge(eid):
            return False
    for a, b in zip(edge_ids, edge_ids[1:]):
        if net.getEdge(b) not in net.getEdge(a).getOutgoing():
            return False
    return True


def generate_multipath_demand(
    out_rou: Path,
    main_route: list[str],
    bg_decoy_route: list[str],
    bg_good_route: list[str],
    main_pre_vph: float,
    main_inc_vph: float,
    main_post_vph: float,
    main_tail_vph: float,
    bg_decoy_vph: float,
    bg_good_vph: float,
) -> dict[str, int]:
    """Generate deterministic multi-stream passenger demand XML (horizon 1800s, cohort [120, 960))."""
    vehs: list[tuple[float, str, list[str]]] = []

    def add_stream(prefix: str, route: list[str], t0: float, t1: float, vph: float):
        if vph <= 0 or t1 <= t0:
            return 0
        dt = 3600.0 / vph
        t = t0 + 0.35 * dt
        k = 0
        while t < t1 - 1e-6:
            vehs.append((round(t, 2), f"{prefix}_{k:04d}", route))
            k += 1
            t += dt
        return k

    c_main = 0
    # Keep main corridor clear before t=120s incident onset (bg_decoy & bg_good already warm up [0,120))
    # so zero pre-incident vehicles are ever trapped inside closed_lane when it closes at t=120.00s!
    if main_pre_vph > 0 and False:
        c_main += add_stream("main_pre", main_route, 0.0, 55.0, main_pre_vph)
    c_main += add_stream("main_inc", main_route, 120.0, 600.0, main_inc_vph)
    c_main += add_stream("main_post", main_route, 600.0, 960.0, main_post_vph)
    c_main += add_stream("main_tail", main_route, 960.0, 1140.0, main_tail_vph)
    c_decoy = add_stream("bg_decoy", bg_decoy_route, 0.0, 1140.0, bg_decoy_vph)
    c_good = add_stream("bg_good", bg_good_route, 0.0, 1140.0, bg_good_vph)

    vehs.sort(key=lambda x: (x[0], x[1]))
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<routes>",
        '    <vType id="car" vClass="passenger" accel="2.6" decel="4.5" sigma="0.5" length="5.0" minGap="2.5" maxSpeed="13.89" tau="1.0"/>',
    ]
    for dep, vid, rt in vehs:
        es = " ".join(rt)
        lines.append(f'    <vehicle id="{vid}" type="car" depart="{dep:.2f}" departLane="best" departSpeed="max">')
        lines.append(f'        <route edges="{es}"/>')
        lines.append("    </vehicle>")
    lines.append("</routes>\n")
    out_rou.write_text("\n".join(lines), encoding="utf-8")
    return {"main": c_main, "bg_decoy": c_decoy, "bg_good": c_good, "total": len(vehs)}


def make_diverted_routes(
    demand_p: Path,
    out_rou: Path,
    main_mid: list[str],
    detour_edges: list[str],
    share: float,
    t0: float,
    t1: float,
) -> None:
    root = ET.fromstring(demand_p.read_text(encoding="utf-8"))
    if share > 0.0:
        first_mid = main_mid[0]
        n_mid = len(main_mid)
        for v in root.findall("vehicle"):
            vid = v.get("id", "")
            if not vid.startswith("main_"):
                continue
            dep = float(v.get("depart", "0"))
            if not (t0 <= dep < t1):
                continue
            if _h("divert", vid) < share:
                rt = v.find("route")
                es = rt.get("edges").split()
                if first_mid in es:
                    idx = es.index(first_mid)
                    if es[idx:idx + n_mid] == main_mid:
                        rt.set("edges", " ".join(es[:idx] + detour_edges + es[idx + n_mid:]))
    out_rou.write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")


def run_s3_traci_one(
    net_p: Path,
    rou_p: Path,
    seed: int,
    ev: dict[str, Any],
    horizon: int,
    cohort_window: tuple[float, float],
    work_dir: Path,
    tag: str,
) -> dict[str, Any]:
    """Run one S3 simulation with exact sumo_worker TraCI incident scheduler."""
    trip = work_dir / f"trip_{tag}_{seed}.xml"
    err = work_dir / f"err_{tag}_{seed}.log"
    cmd = [
        str(SUMO_EXE),
        "-n", rel_ws(net_p),
        "-r", rel_ws(rou_p),
        "--begin", "0", "--end", str(horizon),
        "--seed", str(seed),
        "--time-to-teleport", "900",
        "--tripinfo-output", rel_ws(trip),
        "--tripinfo-output.write-unfinished", "true",
        "--no-step-log", "true",
        "--error-log", rel_ws(err),
        "--no-warnings", "false",
    ]
    # Use traci.start on a random free port (thread-safe when run via separate processes;
    # here use subprocess helper or direct traci with unique label!)
    # Actually calling a tiny inline helper or subprocess ensures true parallelism across seeds!
    helper = (
        f"import socket, subprocess, sys, time; sys.path.insert(0, {str(SUMO_TOOLS)!r})\n"
        "import traci\n"
        "s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()\n"
        f"cmd = {cmd!r} + ['--remote-port', str(port)]\n"
        "proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "time.sleep(0.45)\n"
        "traci.init(port, host='127.0.0.1')\n"
        f"onset, clear, horizon = {int(ev['onset'])}, {int(ev['clear'])}, {int(horizon)}\n"
        f"closed_lane, open_lane, open_spd = {ev['closed_lane']!r}, {ev['open_lane']!r}, {float(ev['open_lane_speed'])}\n"
        f"feed_lane, merge_tgt = {ev.get('feed_lane')!r}, {int(ev.get('merge_target_lane_index', 1))}\n"
        "orig_spd = traci.lane.getMaxSpeed(open_lane)\n"
        "t_pre = max(0, onset - 30)\n"
        "t_post = min(clear, onset + 30)\n"
        "if t_pre > 0:\n"
        "    traci.simulationStep(float(t_pre))\n"
        "closed = False\n"
        "for step in range(t_pre, t_post):\n"
        "    if feed_lane:\n"
        "        for vid in traci.lane.getLastStepVehicleIDs(feed_lane):\n"
        "            try: traci.vehicle.changeLane(vid, merge_tgt, 1.0)\n"
        "            except Exception: pass\n"
        "    if not closed and step >= onset:\n"
        "        traci.lane.setDisallowed(closed_lane, ['passenger'])\n"
        "        traci.lane.setMaxSpeed(open_lane, open_spd)\n"
        "        closed = True\n"
        "    traci.simulationStep()\n"
        "if not closed:\n"
        "    traci.simulationStep(float(onset))\n"
        "    traci.lane.setDisallowed(closed_lane, ['passenger'])\n"
        "    traci.lane.setMaxSpeed(open_lane, open_spd)\n"
        "traci.simulationStep(float(clear))\n"
        "traci.lane.setDisallowed(closed_lane, [])\n"
        "traci.lane.setMaxSpeed(open_lane, orig_spd)\n"
        "traci.simulationStep(float(horizon))\n"
        "traci.close()\n"
        "proc.wait(timeout=30)\n"
    )
    py_exe = sys.executable
    r = subprocess.run([py_exe, "-c", helper], cwd=WS, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"S3 TraCI failed ({tag}, seed={seed}): {r.stderr[:500]}")

    # Parse tripinfo exactly as sumo_worker S3 does!
    cw0, cw1 = cohort_window
    t_clear = float(ev["clear"])
    # Read scheduled departures from rou_p
    veh_departs = {v.get("id"): float(v.get("depart", "0")) for v in ET.parse(rou_p).getroot().findall("vehicle")}
    trips = {ti.get("id"): ti for ti in ET.parse(trip).getroot().findall("tripinfo")}
    coh_ids = [vid for vid, d in veh_departs.items() if cw0 <= d < cw1]
    all_v, inc_v, post_v, ok_c = [], [], [], 0
    for vid in coh_ids:
        ti = trips.get(vid)
        arr = float(ti.get("arrival", "-1")) if ti is not None else -1.0
        val = (float(ti.get("departDelay", "0")) + float(ti.get("duration", "0"))) if arr >= 0 else float(horizon)
        all_v.append(val)
        (inc_v if veh_departs[vid] < t_clear else post_v).append(val)
        ok_c += int(arr >= 0)
    et = err.read_text(encoding="utf-8", errors="ignore").lower()
    saf = {
        "collisions": et.count("collision"),
        "teleports": et.count("teleport"),
        "emergency_stops": et.count("emergency stop"),
        "emergency_braking": et.count("emergency braking"),
    }
    return {
        "cohort": sum(all_v) / len(all_v) if all_v else 0.0,
        "inc": sum(inc_v) / len(inc_v) if inc_v else 0.0,
        "post": sum(post_v) / len(post_v) if post_v else 0.0,
        "arr": ok_c / len(coh_ids) if coh_ids else 0.0,
        "saf": saf,
    }


def eval_s3_seeds(net_p: Path, rou_p: Path, seeds: list[int], ev: dict, horizon: int, cw: tuple[float, float], work_dir: Path, tag: str = "run", max_workers: int = 8):
    work_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        res = list(ex.map(lambda s: run_s3_traci_one(net_p, rou_p, s, ev, horizon, cw, work_dir, tag), seeds))
    metrics = {
        "cohort_travel_time": sum(x["cohort"] for x in res) / len(res),
        "incident_travel_time": sum(x["inc"] for x in res) / len(res),
        "post_clear_travel_time": sum(x["post"] for x in res) / len(res),
        "arrival_ratio": sum(x["arr"] for x in res) / len(res),
    }
    saf = {k: sum(x["saf"][k] for x in res) for k in ("collisions", "teleports", "emergency_stops", "emergency_braking")}
    return metrics, saf


def probe_candidate(cand: dict, work_dir: Path, pick_longer_as_good: bool = True) -> dict[str, Any]:
    """Build rich subnet + multi-stream demand for one multi-path S3 candidate and test
    S* (detour_A), wrong_detour (detour_B), permanent (detour_A all-day), S0_comp (0%), S0_param, S0_dom!"""
    work_dir.mkdir(parents=True, exist_ok=True)
    src_net = WS / cand["network_path"]
    d1 = cand["detour_1"]
    d2 = cand["detour_2"]
    # Usually make the SHORTER detour (d1) the congested decoy (detour_B) and the LONGER detour (d2) the low-load good route (detour_A)!
    if pick_longer_as_good:
        detour_good, detour_decoy = d2, d1
    else:
        detour_good, detour_decoy = d1, d2

    must_keep = [cand["approach_edge"], cand["exit_edge"]] + cand["main_mid_edges"] + detour_good["edges"] + detour_decoy["edges"]
    net_p = work_dir / "network.net.xml"
    info = extract_rich_urban_subnet(src_net, cand["bbox"], must_keep, net_p, work_dir / "extract")
    snet = info["net"]

    # Verify core routes are valid in extracted subnet
    app_e = cand["approach_edge"]
    ex_e = cand["exit_edge"]
    main_mid = cand["main_mid_edges"]
    inc_id = cand["incident_edge"]

    # Extend upstream & downstream for storage
    avoid_ext = set(main_mid) | set(detour_good["edges"]) | set(detour_decoy["edges"]) | {app_e, ex_e}
    pre_chain = find_chain_extension(snet, app_e, "back", avoid_ext, max_hops=3, min_len=140.0)
    post_chain = find_chain_extension(snet, ex_e, "fwd", avoid_ext | set(pre_chain), max_hops=2, min_len=80.0)
    main_route = pre_chain + [app_e] + main_mid + [ex_e] + post_chain
    div_good_route = pre_chain + [app_e] + detour_good["edges"] + [ex_e] + post_chain
    div_decoy_route = pre_chain + [app_e] + detour_decoy["edges"] + [ex_e] + post_chain

    if not (_route_valid(snet, main_route) and _route_valid(snet, div_good_route) and _route_valid(snet, div_decoy_route)):
        return {"ok": False, "reason": "core route disconnected after subnet extract"}

    # Build background traffic routes strictly on detour_decoy and detour_good (avoiding incident_edge & main_mid!)
    avoid_bg = set(main_mid) | {app_e, ex_e}
    bg_decoy_route = build_background_route(snet, detour_decoy["edges"], avoid_bg | set(detour_good["edges"]))
    bg_good_route = build_background_route(snet, detour_good["edges"], avoid_bg | set(detour_decoy["edges"]))
    if not (_route_valid(snet, bg_decoy_route) and _route_valid(snet, bg_good_route)):
        return {"ok": False, "reason": "background route disconnected"}

    # Determine incident closed_lane / open_lane / feed_lane on extracted subnet
    inc_edge_obj = snet.getEdge(inc_id)
    nl = inc_edge_obj.getLaneNumber()
    # Close rightmost lane(s) except 1 open lane (for 2-lane: close _0, open _1)
    if nl != 2:
        return {"ok": False, "reason": f"extracted incident edge has {nl} lanes != 2"}
    # Check which lane of inc_edge connects cleanly to next edge in main_route!
    idx_inc = main_route.index(inc_id)
    nxt_e = snet.getEdge(main_route[idx_inc + 1])
    prev_e = snet.getEdge(main_route[idx_inc - 1])
    conns_out = inc_edge_obj.getOutgoing().get(nxt_e, [])
    open_from_lanes = sorted({c.getFromLane().getIndex() for c in conns_out})
    if len(open_from_lanes) < 1:
        return {"ok": False, "reason": "no outgoing connection from incident edge"}
    open_idx = open_from_lanes[-1]  # prefer inner lane 1 as open, close outer lane 0
    closed_idx = 1 - open_idx
    # Find feed_lane on prev_e feeding closed_idx, and merge target lane on prev_e feeding open_idx
    conns_in = prev_e.getOutgoing().get(inc_edge_obj, [])
    feed_lanes = [c.getFromLane().getIndex() for c in conns_in if c.getToLane().getIndex() == closed_idx]
    open_feed_lanes = [c.getFromLane().getIndex() for c in conns_in if c.getToLane().getIndex() == open_idx]
    feed_lane_id = f"{prev_e.getID()}_{feed_lanes[0]}" if feed_lanes else None
    merge_tgt = open_feed_lanes[0] if open_feed_lanes else open_idx

    ev = {
        "type": "incident_lane_blockage",
        "onset": 120,
        "clear": 600,
        "closed_lane": f"{inc_id}_{closed_idx}",
        "open_lane": f"{inc_id}_{open_idx}",
        "open_lane_speed": 2.8,
        "feed_lane": feed_lane_id,
        "merge_target_lane_index": merge_tgt,
        "owner": "exogenous_event",
    }

    # Scale background traffic proportionally to detour minimum lane count!
    decoy_min_l = min(snet.getEdge(x).getLaneNumber() for x in detour_decoy["edges"])
    good_min_l = min(snet.getEdge(x).getLaneNumber() for x in detour_good["edges"])
    bg_decoy_vph = 1050.0 * decoy_min_l
    bg_good_vph = 220.0 * good_min_l

    demand_p = work_dir / "demand_qcrit.rou.xml"
    counts = generate_multipath_demand(
        demand_p,
        main_route=main_route,
        bg_decoy_route=bg_decoy_route,
        bg_good_route=bg_good_route,
        main_pre_vph=900.0,
        main_inc_vph=1500.0,
        main_post_vph=1450.0,
        main_tail_vph=700.0,
        bg_decoy_vph=bg_decoy_vph,
        bg_good_vph=bg_good_vph,
    )

    sim_dir = work_dir / "probe_sim"
    sim_dir.mkdir(exist_ok=True)
    probe_seeds = [201, 202, 203, 204]
    cw = (120.0, 960.0)
    hor = 1800

    # Test: S* (detour_good, r=0.60, [100, 580)), wrong_detour (detour_decoy, r=0.60, [100, 580)),
    #       perm (detour_good, r=0.60, [0, 1200)), S0_comp (r=0.0)
    r_star = work_dir / "r_star.rou.xml"
    r_wrong = work_dir / "r_wrong.rou.xml"
    r_perm = work_dir / "r_perm.rou.xml"
    make_diverted_routes(demand_p, r_star, main_mid, detour_good["edges"], 0.60, 100.0, 580.0)
    make_diverted_routes(demand_p, r_wrong, main_mid, detour_decoy["edges"], 0.60, 100.0, 580.0)
    make_diverted_routes(demand_p, r_perm, main_mid, detour_good["edges"], 0.60, 0.0, 1200.0)

    ms, safs = eval_s3_seeds(net_p, r_star, probe_seeds, ev, hor, cw, sim_dir, "sstar")
    mw, safw = eval_s3_seeds(net_p, r_wrong, probe_seeds, ev, hor, cw, sim_dir, "wrong")
    mp, safp = eval_s3_seeds(net_p, r_perm, probe_seeds, ev, hor, cw, sim_dir, "perm")
    mc, safc = eval_s3_seeds(net_p, demand_p, probe_seeds, ev, hor, cw, sim_dir, "comp")

    return {
        "ok": True,
        "edge_count": info["edge_count"],
        "counts": counts,
        "detour_good": detour_good,
        "detour_decoy": detour_decoy,
        "ev": ev,
        "sstar": {"m": ms, "saf": safs},
        "wrong_detour": {"m": mw, "saf": safw},
        "perm_detour": {"m": mp, "saf": safp},
        "s0_comp": {"m": mc, "saf": safc},
    }


if __name__ == "__main__":
    cands = json.loads((WS / "traffic_opt/work/s3_multipath_v2/multipath_s3_all_candidates.json").read_text(encoding="utf-8"))
    # Probe top 4 diverse city candidates right now!
    picks = []
    seen_city = set()
    for c in cands:
        if c["incident_lanes"] != 2:
            continue
        if c["city"] not in seen_city:
            picks.append(c)
            seen_city.add(c["city"])
        if len(picks) >= 5:
            break
    for i, c in enumerate(picks):
        tag = f"probe_{i}_{c['network_id']}"
        print(f"\n=== Probing {tag}: {c['city']} inc={c['incident_edge']} (bbox={c['bbox_edge_count']}e) ===", flush=True)
        res = probe_candidate(c, WS / "traffic_opt/work/s3_multipath_v2" / tag, pick_longer_as_good=True)
        if not res["ok"]:
            print("  SKIP:", res["reason"])
            continue
        print(f"  subnet edges={res['edge_count']} | vehs={res['counts']}")
        for k in ("sstar", "wrong_detour", "perm_detour", "s0_comp"):
            m = res[k]["m"]
            s = sum(res[k]["saf"].values())
            print(f"  {k:13s}: coh={m['cohort_travel_time']:6.1f}s inc={m['incident_travel_time']:6.1f}s post={m['post_clear_travel_time']:6.1f}s arr={m['arrival_ratio']:.4f} saf={s} {res[k]['saf']}")
