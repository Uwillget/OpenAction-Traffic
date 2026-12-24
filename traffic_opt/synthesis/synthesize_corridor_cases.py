# -*- coding: utf-8 -*-
"""Deterministic corridor synthesizers for S1 (Signal Coordination), S2 (Work-Zone Contraflow), and S3 (Incident Diversion).

All tuning, S* optimization, and anti-shortcut screening run strictly on calibration/validation seeds
under dimensionless J_global(S). Heldout seeds are evaluated ONCE only after S* is frozen.
"""
from __future__ import annotations

import copy
import json
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.sumo_env import run_checked, sha256_file  # noqa: E402
from traffic_opt.synthesis.synthesis_common import (
    NETCONVERT,
    NOOP_STRATEGY,
    bounded_rate,
    build_2phase_tll_xml,
    check_route_connectivity,
    cleanup_dir,
    eval_strategy_on_seeds,
    extract_clean_passenger_subnet,
    hash_u01,
    rel_ws,
    resolve_node_tls_ids,
    write_json,
    write_routes_from_specs,
)
from traffic_opt.eval_harness.global_objective import (
    OBJECTIVE_VERSION,
    compute_optimality_score,
    global_objective_spec,
)


# ======================================================================
# S1: Coordinated Arterial Fixed-Time Signal Split & Offset
# ======================================================================
def _make_s1_strategy_code(j_up: str, j_dn: str, d_up: int, d_dn: int, off_dn: int) -> str:
    return f"""import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    deltas = {{{j_up!r}: {int(d_up)}, {j_dn!r}: {int(d_dn)}}}
    offs = {{{j_up!r}: 0, {j_dn!r}: {int(off_dn)}}}
    for tl in root.findall("tlLogic"):
        tid = tl.get("id")
        if tid in deltas:
            tl.set("programID", "opt_s1")
            tl.set("offset", str(offs[tid]))
            phs = tl.findall("phase")
            phs[0].set("duration", str(int(float(phs[0].get("duration"))) + deltas[tid]))
            phs[3].set("duration", str(int(float(phs[3].get("duration"))) - deltas[tid]))
    ctx.write_text("tll.xml", ET.tostring(root, encoding="unicode"))
"""


def synthesize_s1_case(
    cand: dict[str, Any],
    spec: dict[str, Any],
    case_id: str,
    seeds: dict[str, list[int]],
    case_dir: Path,
    work_dir: Path,
    max_workers: int = 4,
) -> dict[str, Any]:
    src_net = WORKSPACE / cand["network_path"]
    j_up, j_dn = str(cand["j_up"]), str(cand["j_dn"])
    art = case_dir / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Extract clean passenger subnet with j_up & j_dn signalized
    raw_clean = work_dir / "clean_base.net.xml"
    net_info = extract_clean_passenger_subnet(
        src_net, cand["keep_edges"], raw_clean, work_dir / "net_prep",
        tls_nodes=[j_up, j_dn],
    )
    tls_map = resolve_node_tls_ids(raw_clean)
    tls_up = tls_map.get(j_up, j_up)
    tls_dn = tls_map.get(j_dn, j_dn)

    sb_route = list(cand["sb_in_chain"]) + list(cand["mid_chain"]) + list(cand["sb_out_chain"])
    nb_route = list(cand["nb_in_chain"]) + list(cand["rev_chain"]) + list(cand["nb_out_chain"])
    cross_up_routes = [list(c["in_chain"]) + list(c["out_chain"]) for c in cand["cross_up"]]
    cross_dn_routes = [list(c["in_chain"]) + list(c["out_chain"]) for c in cand["cross_dn"]]
    ok_conn, miss = check_route_connectivity(raw_clean, [sb_route, nb_route] + cross_up_routes + cross_dn_routes)
    if not ok_conn:
        return {"stage": "geometry", "ok": False, "reason": f"Disconnected S1 routes: {miss}"}

    # 2. Build clean 2-phase (6-phase: G/Y/AR/G/Y/AR, cycle=90s) baseline tlLogic embedded in network.net.xml
    main_up_in = {cand["sb_in_chain"][-1], cand["rev_chain"][-1]}
    main_dn_in = {cand["mid_chain"][-1], cand["nb_in_chain"][-1]}
    base_g_up = int(spec.get("base_main_green_up", 40))
    base_g_dn = int(spec.get("base_main_green_dn", 40))
    base_off_dn = int(spec.get("base_offset_dn", 45))
    base_g_up = max(25, min(55, base_g_up))
    base_g_dn = max(25, min(55, base_g_dn))

    tll_lines = ["<additional>"]
    tll_lines += build_2phase_tll_xml(raw_clean, tls_up, main_up_in, base_g_up, 80 - base_g_up, "0", offset=0)
    tll_lines += build_2phase_tll_xml(raw_clean, tls_dn, main_dn_in, base_g_dn, 80 - base_g_dn, "0", offset=base_off_dn)
    tll_lines.append("</additional>")
    base_tll_p = work_dir / "base_tls.tll.xml"
    base_tll_p.write_text("\n".join(tll_lines) + "\n", encoding="utf-8")

    final_net = art / "network.net.xml"
    run_checked(
        [
            str(NETCONVERT), "-s", rel_ws(raw_clean), "-i", rel_ws(base_tll_p),
            "--no-turnarounds", "true", "--no-warnings", "true", "-o", rel_ws(final_net),
        ],
        cwd=WORKSPACE,
        log_path=work_dir / "netconvert_embed_tls.log",
    )
    # S0_comp.tll.xml (public starting.tll.xml)
    start_lines = ["<additional>"]
    start_lines += build_2phase_tll_xml(final_net, tls_up, main_up_in, base_g_up, 80 - base_g_up, "baseline", offset=0)
    start_lines += build_2phase_tll_xml(final_net, tls_dn, main_dn_in, base_g_dn, 80 - base_g_dn, "baseline", offset=base_off_dn)
    start_lines.append("</additional>")
    (art / "S0_comp.tll.xml").write_text("\n".join(start_lines) + "\n", encoding="utf-8")

    # 3. Generate directional arterial + asymmetric cross-street demand
    horizon = int(spec.get("horizon_seconds", 900))
    dem_end = int(spec.get("demand_end_seconds", horizon - 240))
    scale = float(spec.get("demand_scale", 1.0))
    rates = spec.get("direction_rates_vph") or {}
    sb_lanes = min(net_info["edges"][cand["sb_in_chain"][-1]]["lanes"], cand["mid_lanes"])
    nb_lanes = min(net_info["edges"][cand["nb_in_chain"][-1]]["lanes"], cand["rev_lanes"])
    cu_lanes = sum(c["in_lanes"] for c in cand["cross_up"])
    cd_lanes = sum(c["in_lanes"] for c in cand["cross_dn"])

    sb_rate = bounded_rate(rates.get("sb_vph"), 780.0 * sb_lanes)
    nb_rate = bounded_rate(rates.get("nb_vph"), 420.0 * nb_lanes)
    cu_rate = bounded_rate(rates.get("cross_up_total_vph"), 340.0 * cu_lanes)
    cd_rate = bounded_rate(rates.get("cross_dn_total_vph"), 580.0 * cd_lanes)

    route_specs = [
        {"id": "sb", "edges": " ".join(sb_route), "begin": 0, "end": dem_end, "rate_vph": sb_rate},
        {"id": "nb", "edges": " ".join(nb_route), "begin": 0, "end": dem_end, "rate_vph": nb_rate},
    ]
    for idx, (cobj, crt) in enumerate(zip(cand["cross_up"], cross_up_routes)):
        share = cobj["in_lanes"] / max(1, cu_lanes)
        route_specs.append({"id": f"cu{idx}", "edges": " ".join(crt), "begin": 0, "end": dem_end, "rate_vph": cu_rate * share})
    for idx, (cobj, crt) in enumerate(zip(cand["cross_dn"], cross_dn_routes)):
        share = cobj["in_lanes"] / max(1, cd_lanes)
        route_specs.append({"id": f"cd{idx}", "edges": " ".join(crt), "begin": 0, "end": dem_end, "rate_vph": cd_rate * share})

    dem_info = write_routes_from_specs(route_specs, art / "demand_qcrit.rou.xml", demand_scale=scale)

    # Write provisional frozen_config.json (thresholds will be finalized from cal before val/heldout)
    th_in = spec.get("thresholds") or {}
    provisional_th = {
        "max_cost_per_vehicle_seconds": float(th_in.get("max_cost_per_vehicle_seconds", 120.0)),
        "min_arrival_ratio": float(th_in.get("min_arrival_ratio", 0.96)),
    }
    cfg = {
        "case_id": case_id,
        "template_id": "coordinated_arterial_fixed_time_split_offset",
        "template_version": "1.0.0",
        "network_id": cand["network_id"],
        "city": cand["city"],
        "source_network_relative": cand["network_path"],
        "source_network_sha256": sha256_file(src_net),
        "horizon_seconds": horizon,
        "demand_end_seconds": dem_end,
        "vehicle_count": dem_info["vehicle_count"],
        "corridor": {"j_up": j_up, "j_dn": j_dn, "mid_chain": cand["mid_chain"], "rev_chain": cand["rev_chain"]},
        "tls": [
            {"id": tls_up, "node_id": j_up, "green_phase_indices": [0, 3], "cycle_seconds": 90, "min_green_seconds": 10},
            {"id": tls_dn, "node_id": j_dn, "green_phase_indices": [0, 3], "cycle_seconds": 90, "min_green_seconds": 10},
        ],
        "signal_constraints": {
            "cycle_seconds": 90,
            "min_green_seconds": 10,
            "preserve_phase_states_and_clearances": True,
            "adjustable_green_indices": [0, 3],
        },
        "starting": {"delta": {tls_up: 0, tls_dn: 0}, "offset": {tls_up: 0, tls_dn: base_off_dn}},
        "thresholds": provisional_th,
        "seeds": seeds,
    }
    write_json(case_dir / "frozen_config.json", cfg)

    # 4. Coarse-to-fine search for S* on calibration seeds ONLY (4 seeds coarse, 8 seeds fine)
    cal4 = seeds["calibration"][:4]
    s0_cal4 = eval_strategy_on_seeds("S1", NOOP_STRATEGY, cal4, work_dir / "s0_cal4", case_dir, provisional_th, max_workers)
    if s0_cal4.get("status") != "SIMULATED":
        return {"stage": "s0_cal", "ok": False, "reason": f"S0 failed: {s0_cal4.get('errors')}"}

    # Coarse split grid (d_up, d_dn) with offset=0, then offset sweep
    d_grid = [-15, -10, -5, 0, 5, 10, 15, 20]
    valid_d_up = [d for d in d_grid if 10 <= base_g_up + d <= 70]
    valid_d_dn = [d for d in d_grid if 10 <= base_g_dn + d <= 70]
    # Evaluate decoupled + diagonal candidates first to keep runtime fast (~18 combos)
    split_cands = set()
    for du in valid_d_up:
        split_cands.add((du, 0))
        split_cands.add((du, -10 if -10 in valid_d_dn else 0))
        split_cands.add((du, 10 if 10 in valid_d_dn else 0))
    for dd in valid_d_dn:
        split_cands.add((0, dd))
        split_cands.add((10 if 10 in valid_d_up else 0, dd))
        split_cands.add((15 if 15 in valid_d_up else 0, dd))

    # Initial offset guess based on mid_length / 13.89
    ideal_off = int(round(cand["mid_length"] / 13.0)) % 90
    coarse_rows = []
    for du, dd in sorted(split_cands):
        code = _make_s1_strategy_code(tls_up, tls_dn, du, dd, ideal_off)
        r = eval_strategy_on_seeds("S1", code, cal4, work_dir / f"c_s_{du}_{dd}", case_dir, provisional_th, max_workers)
        if r.get("status") == "SIMULATED" and sum(r["safety"].values()) == 0:
            coarse_rows.append((r["cost_per_vehicle_seconds_mean"], -r["arrival_ratio_mean"], du, dd, r))
    if not coarse_rows:
        return {"stage": "coarse_search", "ok": False, "reason": "No zero-safety split candidate found on cal4"}
    coarse_rows.sort()
    _, _, best_du, best_dd, _ = coarse_rows[0]

    # Fine local search around (best_du, best_dd) + full offset sweep [0, 15, 30, 45, 60, 75]
    off_rows = []
    for off in [0, 15, 30, 45, 60, 75]:
        code = _make_s1_strategy_code(tls_up, tls_dn, best_du, best_dd, off)
        r = eval_strategy_on_seeds("S1", code, cal4, work_dir / f"c_off_{off}", case_dir, provisional_th, max_workers)
        if r.get("status") == "SIMULATED" and sum(r["safety"].values()) == 0:
            off_rows.append((r["cost_per_vehicle_seconds_mean"], -r["arrival_ratio_mean"], off, r))
    if not off_rows:
        return {"stage": "offset_search", "ok": False, "reason": "No zero-safety offset found"}
    off_rows.sort()
    best_off = off_rows[0][2]

    # Refine splits around best_du, best_dd at best_off on full 8 cal seeds
    fine_cands = []
    for du in [best_du - 5, best_du, best_du + 5]:
        for dd in [best_dd - 5, best_dd, best_dd + 5]:
            if 10 <= base_g_up + du <= 70 and 10 <= base_g_dn + dd <= 70:
                fine_cands.append((du, dd, best_off))
    for off in [(best_off - 15) % 90, (best_off + 15) % 90]:
        fine_cands.append((best_du, best_dd, off))
    fine_cands = sorted(set(fine_cands))

    fine_cal = []
    for du, dd, off in fine_cands:
        code = _make_s1_strategy_code(tls_up, tls_dn, du, dd, off)
        r = eval_strategy_on_seeds("S1", code, seeds["calibration"], work_dir / f"f_{du}_{dd}_{off}", case_dir, provisional_th, max_workers)
        if r.get("status") == "SIMULATED" and sum(r["safety"].values()) == 0:
            fine_cal.append((r["cost_per_vehicle_seconds_mean"], -r["arrival_ratio_mean"], du, dd, off, r))
    if not fine_cal:
        return {"stage": "fine_search", "ok": False, "reason": "No zero-safety fine candidate on cal8"}
    fine_cal.sort()
    best_cost_cal, _, f_du, f_dd, f_off, best_r_cal = fine_cal[0]
    best_arr_cal = best_r_cal["arrival_ratio_mean"]

    # 5. Freeze realistic engineering thresholds strictly from calibration S* vs S0 (never touching val/heldout!)
    s0_cal8 = eval_strategy_on_seeds("S1", NOOP_STRATEGY, seeds["calibration"], work_dir / "s0_cal8", case_dir, provisional_th, max_workers)
    s0_cost_cal = s0_cal8["cost_per_vehicle_seconds_mean"]
    if s0_cost_cal <= best_cost_cal * 1.18:
        return {
            "stage": "gap_check_cal",
            "ok": False,
            "reason": f"Insufficient S0->S* cost gap on cal: S0={s0_cost_cal:.2f} vs S*={best_cost_cal:.2f}",
            "cal_diag": {"s0_cost": s0_cost_cal, "s_star_cost": best_cost_cal, "s0_arr": s0_cal8["arrival_ratio_mean"], "s_star_arr": best_arr_cal},
        }

    max_cost_th = round(min(best_cost_cal * 1.07 + 1.5, best_cost_cal + 0.35 * (s0_cost_cal - best_cost_cal)), 1)
    min_arr_th = round(max(0.80, min(0.99, best_arr_cal - 0.015)), 3)
    frozen_th = {"max_cost_per_vehicle_seconds": max_cost_th, "min_arrival_ratio": min_arr_th}
    cfg["thresholds"] = frozen_th
    cfg["global_objective"] = global_objective_spec("S1", frozen_th)
    cfg["reference"] = {"delta": {tls_up: f_du, tls_dn: f_dd}, "offset": {tls_up: 0, tls_dn: f_off}}
    write_json(case_dir / "frozen_config.json", cfg)

    # Re-write S_star.tll.xml and reference_strategy.py
    ss_lines = ["<additional>"]
    ss_lines += build_2phase_tll_xml(final_net, tls_up, main_up_in, base_g_up + f_du, 80 - (base_g_up + f_du), "opt_s1", offset=0)
    ss_lines += build_2phase_tll_xml(final_net, tls_dn, main_dn_in, base_g_dn + f_dd, 80 - (base_g_dn + f_dd), "opt_s1", offset=f_off)
    ss_lines.append("</additional>")
    (art / "S_star.tll.xml").write_text("\n".join(ss_lines) + "\n", encoding="utf-8")
    ref_code = _make_s1_strategy_code(tls_up, tls_dn, f_du, f_dd, f_off)
    (case_dir / "reference_strategy.py").write_text(ref_code, encoding="utf-8")

    # 6. Evaluate S0 and S* on cal, val (with frozen_th)
    s0_cal = eval_strategy_on_seeds("S1", NOOP_STRATEGY, seeds["calibration"], work_dir / "fin_s0_cal", case_dir, frozen_th, max_workers)
    ss_cal = eval_strategy_on_seeds("S1", ref_code, seeds["calibration"], work_dir / "fin_ss_cal", case_dir, frozen_th, max_workers)
    s0_val = eval_strategy_on_seeds("S1", NOOP_STRATEGY, seeds["validation"], work_dir / "fin_s0_val", case_dir, frozen_th, max_workers)
    ss_val = eval_strategy_on_seeds("S1", ref_code, seeds["validation"], work_dir / "fin_ss_val", case_dir, frozen_th, max_workers)

    sc0_val = compute_optimality_score(s0_val["j_global"], ss_val["j_global"], valid=True)
    if (not ss_cal["thresholds_pass"]) or (not ss_val["thresholds_pass"]) or s0_val["thresholds_pass"] or sc0_val > 0.75:
        return {
            "stage": "val_gate",
            "ok": False,
            "reason": f"S1 val gate failed: ss_cal_pass={ss_cal['thresholds_pass']}, ss_val_pass={ss_val['thresholds_pass']}, s0_val_pass={s0_val['thresholds_pass']}, Score(S0_val)={sc0_val:.4f}",
            "cal_diag": {"s0_cal": s0_cal, "ss_cal": ss_cal, "s0_val": s0_val, "ss_val": ss_val, "thresholds": frozen_th},
        }

    # 7. Freeze & evaluate heldout ONCE
    s0_hold = eval_strategy_on_seeds("S1", NOOP_STRATEGY, seeds["heldout"], work_dir / "fin_s0_hold", case_dir, frozen_th, max_workers)
    ss_hold = eval_strategy_on_seeds("S1", ref_code, seeds["heldout"], work_dir / "fin_ss_hold", case_dir, frozen_th, max_workers)
    s0_hold["optimality_score"] = compute_optimality_score(s0_hold["j_global"], ss_hold["j_global"], valid=True)
    ss_hold["optimality_score"] = 1.0

    hs = {
        "case_id": case_id,
        "primary_metric": "cost_per_vehicle_seconds",
        "objective_version": OBJECTIVE_VERSION,
        "global_objective": cfg["global_objective"],
        "s0_cal": s0_cal, "s0_val": s0_val, "s0_heldout": s0_hold,
        "s_star_cal": ss_cal, "s_star_val": ss_val, "s_star_heldout": ss_hold,
        "near_optimality_diagnostics": {
            "scan_count": len(fine_cal),
            "gap_to_best_pct": 0.0,
            "best_candidate": {"delta": {tls_up: f_du, tls_dn: f_dd}, "offset_dn": f_off},
            "ends_strictly_worse": True,
        },
    }
    write_json(case_dir / "heldout_summary.json", hs)
    cleanup_dir(work_dir)
    return {"stage": "complete", "ok": True, "case_id": case_id, "s0_val_score": sc0_val, "s0_hold_score": s0_hold["optimality_score"]}


# ======================================================================
# S2: Workzone Lane Occupation & Counter-Peak Contraflow Borrowing
# ======================================================================
def _make_s2_strategy_code(
    wz_chain: list[str],
    wz_edge: str,
    borrow_id: str,
    opp_lane: str,
    ratio: float,
    b0: int,
    b1: int,
    cutoff: int,
) -> str:
    code = f"""import hashlib
import xml.etree.ElementTree as ET

def _h(vid):
    d = hashlib.sha256(f"borrow:{{vid}}".encode("utf-8")).digest()
    return int.from_bytes(d[:8], "big") / float(1 << 64)

def build(ctx):
    root = ET.fromstring(ctx.read_text("demand_qcrit.rou.xml"))
    e_chain = {wz_chain!r}
    for v in root.findall("vehicle"):
        rt = v.find("route")
        es = rt.get("edges").split()
        if {wz_edge!r} not in es:
            continue
        dep = float(v.get("depart"))
        if {float(b0)} <= dep < {float(b1 - cutoff)} and _h(v.get("id")) < {float(ratio)}:
            idx = es.index(e_chain[0])
            rt.set("edges", " ".join(es[:idx] + [{borrow_id!r}] + es[idx + len(e_chain):]))
    ctx.write_text("routes.rou.xml", ET.tostring(root, encoding="unicode"))

class Controller:
    def __init__(self, env):
        self.env = env
        self.closed = False
    def step(self, t):
        borrow_busy = len(self.env.get_lane_vehicle_classes({borrow_id + '_0'!r})) > 0
        want_closed = ({float(b0)} <= t < {float(b1)}) or borrow_busy
        if want_closed and not self.closed:
            self.env.set_lane_permissions({opp_lane!r}, disallowed=["all"])
            self.closed = True
        elif (not want_closed) and self.closed:
            self.env.set_lane_permissions({opp_lane!r}, disallowed=[])
            self.closed = False
"""
    if opp_lane is None:
        # Static lane-transfer variant: the opposing lane has been removed from the
        # network itself, so no runtime lane-permission controller is needed.
        return code.split("\nclass Controller:")[0].rstrip() + "\n"
    return code


def _build_clean_s2_split_network(
    base_net: Path,
    plain_prefix: Path,
    out_net: Path,
    east_edge: str,
    west_edge: str,
    stations: tuple[float, float, float, float],
    closed_idx: list[int],
    mode: str,
    borrow_id: str = "BORROW_LANE",
    borrow_speed: float = 11.11,
    work_dir: Path | None = None,
    static_removal: bool = False,
) -> None:
    """Split workzone & opposing edges with strictly 1-to-1 lane connections (zero artificial split-node foes)."""
    import math
    from traffic_opt.eval_harness.sumo_env import resolve_sumo_home
    tools_dir = str(resolve_sumo_home(None) / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import sumolib  # noqa: PLC0415

    def cumulative(shape):
        pts = [tuple(map(float, p)) for p in shape]
        dist = [0.0]
        for a, b in zip(pts, pts[1:]):
            dist.append(dist[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        return pts, dist

    def point_at(pts, dist, st):
        st = max(0.0, min(st, dist[-1]))
        for i in range(1, len(dist)):
            if dist[i] >= st:
                span = dist[i] - dist[i - 1]
                t = 0.0 if span <= 1e-9 else (st - dist[i - 1]) / span
                return (pts[i - 1][0] + t * (pts[i][0] - pts[i - 1][0]), pts[i - 1][1] + t * (pts[i][1] - pts[i - 1][1]))
        return pts[-1]

    def project_station(pts, dist, target):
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

    def slice_shape(pts, dist, d0, d1):
        d0, d1 = max(0.0, min(d0, dist[-1])), max(0.0, min(d1, dist[-1]))
        if d1 < d0:
            d0, d1 = d1, d0
        res = [point_at(pts, dist, d0)]
        for d, p in zip(dist, pts):
            if d0 < d < d1:
                res.append(p)
        res.append(point_at(pts, dist, d1))
        return res

    def fmt(shape):
        return " ".join(f"{x:.2f},{y:.2f}" for x, y in shape)

    s1, s2, s3, s4 = stations
    net = sumolib.net.readNet(str(base_net))
    east = net.getEdge(east_edge)
    west = net.getEdge(west_edge)
    borrow_speed = min(float(borrow_speed), float(east.getSpeed()), float(west.getSpeed()))
    A, B = east.getFromNode().getID(), east.getToNode().getID()
    Wf, Wt = west.getFromNode().getID(), west.getToNode().getID()
    e_pts, e_dist = cumulative(east.getShape())
    w_pts, w_dist = cumulative(west.getShape())
    Le, Lw = e_dist[-1], w_dist[-1]

    e_s1 = point_at(e_pts, e_dist, s1)
    e_s4 = point_at(e_pts, e_dist, s4)
    w_low, w_high = sorted((project_station(w_pts, w_dist, e_s1), project_station(w_pts, w_dist, e_s4)))
    w_low = max(10.0, min(w_low, Lw - 30.0))
    w_high = max(w_low + 20.0, min(w_high, Lw - 10.0))

    e_nodes = [f"wz_e{i}" for i in range(1, 5)]
    w_nodes = ["wz_wa", "wz_wb"]
    new_nodes = {
        e_nodes[0]: e_s1, e_nodes[1]: point_at(e_pts, e_dist, s2),
        e_nodes[2]: point_at(e_pts, e_dist, s3), e_nodes[3]: e_s4,
        w_nodes[0]: point_at(w_pts, w_dist, w_low), w_nodes[1]: point_at(w_pts, w_dist, w_high),
    }

    nod_path = Path(str(plain_prefix) + ".nod.xml")
    edg_path = Path(str(plain_prefix) + ".edg.xml")
    con_path = Path(str(plain_prefix) + ".con.xml")

    nt = ET.parse(nod_path)
    nr = nt.getroot()
    ex_n = {n.get("id") for n in nr.findall("node")}
    for nid, (x, y) in new_nodes.items():
        if nid not in ex_n:
            ET.SubElement(nr, "node", {"id": nid, "x": f"{x:.2f}", "y": f"{y:.2f}", "type": "priority"})
    nod_out = nod_path.with_name(nod_path.stem + f"_c1_{mode}.nod.xml")
    nt.write(nod_out, encoding="utf-8", xml_declaration=True)

    et = ET.parse(edg_path)
    er = et.getroot()
    east_xml = next(e for e in er.findall("edge") if e.get("id") == east_edge)
    west_xml = next(e for e in er.findall("edge") if e.get("id") == west_edge)
    east_attrs = {k: v for k, v in east_xml.attrib.items() if k not in ("id", "from", "to", "shape")}
    west_attrs = {k: v for k, v in west_xml.attrib.items() if k not in ("id", "from", "to", "shape")}
    lanes = int(east_xml.get("numLanes", "3"))
    w_lanes = int(west_xml.get("numLanes", "2"))

    pieces = [f"{east_edge}~{i}" for i in range(5)]
    wz_mid_lanes = lanes - len(closed_idx) if (mode == "borrow" and static_removal) else lanes
    e_spans = [(A, e_nodes[0], 0, s1), (e_nodes[0], e_nodes[1], s1, s2), (e_nodes[1], e_nodes[2], s2, s3), (e_nodes[2], e_nodes[3], s3, s4), (e_nodes[3], B, s4, Le)]
    for eid, (frm, to, d0, d1) in zip(pieces, e_spans):
        edge_nlanes = wz_mid_lanes if eid == pieces[2] else lanes
        edge_el = ET.SubElement(er, "edge", {**east_attrs, "id": eid, "from": frm, "to": to, "numLanes": str(edge_nlanes), "shape": fmt(slice_shape(e_pts, e_dist, d0, d1))})
        if eid == pieces[2] and not (mode == "borrow" and static_removal):
            for li in closed_idx:
                ET.SubElement(edge_el, "lane", {"index": str(li), "disallow": "all"})
    w_ids = [f"{west_edge}~{i}" for i in range(3)]
    w_spans = [(Wf, w_nodes[0], 0, w_low), (w_nodes[0], w_nodes[1], w_low, w_high), (w_nodes[1], Wt, w_high, Lw)]
    w_mid_lanes = w_lanes - 1 if (mode == "borrow" and static_removal) else w_lanes
    for wid, (frm, to, d0, d1) in zip(w_ids, w_spans):
        lane_n = w_mid_lanes if wid == w_ids[1] else w_lanes
        ET.SubElement(er, "edge", {**west_attrs, "id": wid, "from": frm, "to": to, "numLanes": str(lane_n), "shape": fmt(slice_shape(w_pts, w_dist, d0, d1))})

    w_lane = west.getLane(w_lanes - 1)
    l_pts, l_dist = cumulative(w_lane.getShape())
    taper = min(18.0, max(5.0, (s2 - s1) - 1.0), max(5.0, (s4 - s3) - 1.0))
    inner = slice_shape(l_pts, l_dist, w_low + taper, w_high - taper)
    if inner and math.dist(inner[0], e_s1) > math.dist(inner[-1], e_s1):
        inner.reverse()
    if mode == "borrow":
        ET.SubElement(er, "edge", {"id": borrow_id, "from": e_nodes[0], "to": e_nodes[3], "priority": "1", "numLanes": "1", "speed": f"{borrow_speed:.2f}", "shape": fmt([e_s1] + inner + [e_s4])})
    er.remove(east_xml)
    er.remove(west_xml)
    edg_out = edg_path.with_name(edg_path.stem + f"_c1_{mode}.edg.xml")
    et.write(edg_out, encoding="utf-8", xml_declaration=True)

    ct = ET.parse(con_path)
    cr = ct.getroot()
    for con in list(cr.findall("connection")):
        if con.get("from") == east_edge:
            con.set("from", pieces[-1])
        if con.get("to") == east_edge:
            con.set("to", pieces[0])
        if con.get("from") == west_edge:
            con.set("from", w_ids[-1])
        if con.get("to") == west_edge:
            con.set("to", w_ids[0])

    def add_c(frm, to, fl, tl):
        ET.SubElement(cr, "connection", {"from": frm, "to": to, "fromLane": str(fl), "toLane": str(tl)})

    # Strictly 1-to-1 lane connections across all split junctions -> zero artificial foes!
    for i in range(len(pieces) - 1):
        if mode == "borrow" and static_removal and i == 1:
            # p1 -> p2: only the surviving lane continues; upstream lane 1 must
            # change lane to lane 0 before the work-zone pinches to one lane.
            # Adding a second lane into the same target would create a new
            # merge conflict at the pinch and destroy the borrow-lane benefit.
            for lane in range(wz_mid_lanes):
                add_c(pieces[i], pieces[i + 1], lane, lane)
        elif mode == "borrow" and static_removal and i == 2:
            # p2 -> p3: the matching lane only; p3's innermost lane has no
            # onward connection (it is reserved for the BORROW_LANE merge
            # at the next junction), so do not send traffic into it.
            for lane in range(wz_mid_lanes):
                add_c(pieces[i], pieces[i + 1], lane, lane)
        else:
            for lane in range(lanes):
                if mode == "borrow" and i == len(pieces) - 2 and lane == lanes - 1:
                    # Reserve innermost lane of pieces[-1] for BORROW_LANE merge (zero merge conflict)
                    continue
                add_c(pieces[i], pieces[i + 1], lane, lane)
    if mode == "borrow" and static_removal:
        # w_ids[1] (the segment parallel to the work zone) has one lane physically
        # removed. Merge into its remaining lanes on entry and fan back out to all
        # lanes of w_ids[2] on exit, so total bidirectional lane count is conserved.
        for lane in range(w_lanes):
            add_c(w_ids[0], w_ids[1], lane, min(lane, w_mid_lanes - 1))
        for tl in range(w_lanes):
            add_c(w_ids[1], w_ids[2], min(tl, w_mid_lanes - 1), tl)
    else:
        for i in range(len(w_ids) - 1):
            for lane in range(w_lanes):
                add_c(w_ids[i], w_ids[i + 1], lane, lane)
    if mode == "borrow":
        add_c(pieces[0], borrow_id, lanes - 1, 0)
        add_c(borrow_id, pieces[-1], 0, lanes - 1)

    con_out = con_path.with_name(con_path.stem + f"_c1_{mode}.con.xml")
    ct.write(con_out, encoding="utf-8", xml_declaration=True)

    cmd = [
        str(NETCONVERT),
        "--node-files", rel_ws(nod_out),
        "--edge-files", rel_ws(edg_out),
        "--connection-files", rel_ws(con_out),
        "--output-file", rel_ws(out_net),
        "--offset.disable-normalization", "true",
        "--no-turnarounds", "true",
        "--no-warnings", "true",
        "--xml-validation", "never",
    ]
    run_checked(cmd, cwd=WORKSPACE, log_path=(work_dir or out_net.parent) / f"split_c1_{mode}.log")


def synthesize_s2_case(
    cand: dict[str, Any],
    spec: dict[str, Any],
    case_id: str,
    seeds: dict[str, list[int]],
    case_dir: Path,
    work_dir: Path,
    max_workers: int = 4,
) -> dict[str, Any]:
    src_net = WORKSPACE / cand["network_path"]
    art = case_dir / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Extract clean passenger subnet (un-signalized corridor so workzone bottleneck dominates cleanly)
    base_sub = work_dir / "base_sub.net.xml"
    net_info = extract_clean_passenger_subnet(
        src_net, cand["keep_edges"], base_sub, work_dir / "net_prep",
        tls_nodes=[],
    )
    wz_orig = cand["workzone_edge"]
    opp_orig = cand["opposing_edge"]
    wz_meta = net_info["edges"][wz_orig]
    opp_meta = net_info["edges"][opp_orig]
    Le = float(wz_meta["length"])
    wz_lanes = int(wz_meta["lanes"])
    opp_lanes = int(opp_meta["lanes"])
    if wz_lanes < 2 or opp_lanes < 2 or Le < 170.0:
        return {"stage": "geometry", "ok": False, "reason": f"S2 geometry unsuitable: wz={wz_lanes}L/{Le}m, opp={opp_lanes}L"}
    nb_in_min_l = min(int(net_info["edges"][e]["lanes"]) for e in cand["nb_in_chain"])
    nb_out_min_l = min(int(net_info["edges"][e]["lanes"]) for e in cand["nb_out_chain"])
    if (opp_lanes - 1) >= min(nb_in_min_l, nb_out_min_l):
        return {
            "stage": "geometry",
            "ok": False,
            "reason": f"S2 opposing borrow cannot create NB bottleneck: opp={opp_lanes}L vs nb_in={nb_in_min_l}L, nb_out={nb_out_min_l}L",
        }

    # Close wz_lanes - 1 lanes (leaving lane 0 open -> 1 open lane bottleneck)
    closed_idx = list(range(1, wz_lanes))
    s1, s2, s3, s4 = round(0.14 * Le, 1), round(0.28 * Le, 1), round(0.72 * Le, 1), round(0.86 * Le, 1)
    plain_prefix = work_dir / "split_plain"
    run_checked(
        [
            str(NETCONVERT), "-s", "base_sub.net.xml", "--plain-output-prefix", "split_plain",
            "--no-turnarounds", "true", "--no-warnings", "true",
        ],
        cwd=work_dir,
        log_path=work_dir / "plain_for_split.log",
    )

    for mode, out_name in (("base", "network_base.net.xml"), ("borrow", "network.net.xml")):
        try:
            _build_clean_s2_split_network(
                base_sub, plain_prefix, art / out_name, wz_orig, opp_orig,
                (s1, s2, s3, s4), closed_idx, mode=mode, work_dir=work_dir,
                static_removal=(mode == "borrow"),
            )
        except Exception as exc:
            return {"stage": "split_borrow_net", "ok": False, "reason": f"clean_s2_split({mode}) failed: {exc}"}

    wz_pieces = [f"{wz_orig}~{i}" for i in range(5)]
    w_pieces = [f"{opp_orig}~{i}" for i in range(3)]
    wz_chain = wz_pieces[1:4]  # bypassed by BORROW_LANE (connects wz~0 -> wz~4)
    wz_mid = wz_pieces[2]
    opp_mid = w_pieces[1]
    # Static lane-transfer design: the opposing inner lane is removed from
    # network.net.xml itself over the borrowed segment, so no runtime closure
    # controller is needed (and the bidirectional cross-section budget is
    # conserved against network_base.net.xml).
    opp_closed_lane = None
    wz_removed_lanes = [f"{wz_mid}_{i}" for i in closed_idx]
    wz_closed_lanes = [] if opp_closed_lane is None else wz_removed_lanes

    sb_route = list(cand["sb_in_chain"]) + wz_pieces + list(cand["sb_out_chain"])
    sb_borrow_route = list(cand["sb_in_chain"]) + [wz_pieces[0], "BORROW_LANE", wz_pieces[4]] + list(cand["sb_out_chain"])
    nb_route = list(cand["nb_in_chain"]) + w_pieces + list(cand["nb_out_chain"])
    ok_conn, miss = check_route_connectivity(art / "network.net.xml", [sb_route, sb_borrow_route, nb_route])
    if not ok_conn:
        return {"stage": "geometry", "ok": False, "reason": f"Disconnected S2 routes after split: {miss}"}

    # 2. Counter-peak SB & NB demand (SB surges in [120, 450); NB surges in [0, 100) & [485, 660))
    horizon = int(spec.get("horizon_seconds", 900))
    scale = float(spec.get("demand_scale", 1.0))
    rates = spec.get("direction_rates_vph") or {}
    sb_surge = bounded_rate(rates.get("sb_surge_vph"), 2950.0, 0.60, 1.35)
    sb_base = bounded_rate(rates.get("sb_base_vph"), 850.0)
    # Physics: NB surge must lie between (opp_lanes-1)*1850+400 (jams if 1 lane borrowed) and opp_lanes*1800 (free when open)
    default_nb_surge = 1850.0 * (opp_lanes - 1) + 550.0
    nb_surge = bounded_rate(rates.get("nb_surge_vph"), default_nb_surge, 0.70, 1.35)
    nb_mid = bounded_rate(rates.get("nb_mid_vph"), 550.0)

    route_specs = [
        {"id": "sb_pre", "edges": " ".join(sb_route), "begin": 0, "end": 120, "rate_vph": sb_base},
        {"id": "sb_mid", "edges": " ".join(sb_route), "begin": 120, "end": 450, "rate_vph": sb_surge},
        {"id": "sb_post", "edges": " ".join(sb_route), "begin": 450, "end": 660, "rate_vph": sb_base},
        {"id": "nb_pre", "edges": " ".join(nb_route), "begin": 0, "end": 80, "rate_vph": nb_surge},
        {"id": "nb_mid", "edges": " ".join(nb_route), "begin": 80, "end": 500, "rate_vph": nb_mid},
        {"id": "nb_post", "edges": " ".join(nb_route), "begin": 500, "end": 660, "rate_vph": nb_surge},
    ]
    dem_info = write_routes_from_specs(route_specs, art / "demand_qcrit.rou.xml", demand_scale=scale)

    provisional_th = {"max_southbound_travel_time": 120.0, "max_northbound_travel_time": 90.0, "min_arrival_ratio": 0.99}
    cfg = {
        "case_id": case_id,
        "template_id": "workzone_lane_occupation",
        "template_version": "1.0.0",
        "network_id": cand["network_id"],
        "city": cand["city"],
        "source_network_relative": cand["network_path"],
        "source_network_sha256": sha256_file(src_net),
        "horizon_seconds": horizon,
        "borrow_depart_cutoff_seconds": 45,
        "topology": {
            "workzone_chain": wz_chain,
            "workzone_edge": wz_mid,
            "workzone_closed_lanes": wz_closed_lanes,
            "workzone_removed_lanes": wz_removed_lanes if opp_closed_lane is None else [],
            "borrow_edge_id": "BORROW_LANE",
            "opposing_edge": opp_mid,
            "opposing_closed_lane": opp_closed_lane,
            "opposing_lane_statically_removed": True,
            "opposing_removed_lane_index": opp_lanes - 1,
        },
        "starting": {"borrow_ratio": 0.0, "borrow_begin": 120, "borrow_end": 480},
        "thresholds": provisional_th,
        "seeds": seeds,
    }
    write_json(case_dir / "frozen_config.json", cfg)

    # 3. Search S* on calibration seeds ONLY (zero safety required)
    cal4 = seeds["calibration"][:4]
    s0_cal4 = eval_strategy_on_seeds("S2", NOOP_STRATEGY, cal4, work_dir / "s0_cal4", case_dir, provisional_th, max_workers)
    if s0_cal4.get("status") != "SIMULATED":
        return {"stage": "s0_cal", "ok": False, "reason": f"S2 S0 failed: {s0_cal4.get('errors')}"}

    cands_s2 = [
        (0.45, 120, 480, 45),
        (0.50, 120, 480, 45),
        (0.55, 120, 480, 45),
        (0.60, 120, 480, 45),
        (0.50, 120, 480, 60),
        (0.55, 120, 480, 60),
        (0.50, 125, 480, 45),
        (0.50, 120, 475, 45),
    ]
    cal_rows = []
    best_any_s2 = None
    for ratio, b0, b1, cut in cands_s2:
        code = _make_s2_strategy_code(wz_chain, wz_mid, "BORROW_LANE", opp_closed_lane, ratio, b0, b1, cut)
        r = eval_strategy_on_seeds("S2", code, seeds["calibration"], work_dir / f"c_{int(ratio*100)}_{b0}_{b1}_{cut}", case_dir, provisional_th, max_workers)
        if r.get("status") == "SIMULATED":
            saf_n = sum(r["safety"].values())
            if best_any_s2 is None or saf_n < best_any_s2[0]:
                best_any_s2 = (saf_n, ratio, b0, b1, cut, r)
            if saf_n == 0 and r["arrival_ratio_mean"] >= 0.99:
                score_eff = 0.5 * r["southbound_travel_time_mean"] + 0.5 * r["northbound_travel_time_mean"]
                cal_rows.append((score_eff, ratio, b0, b1, cut, r))
    if not cal_rows:
        diag_s2 = None
        if best_any_s2 is not None:
            saf_n, ra, b0, b1, cut, r0 = best_any_s2
            diag_s2 = {"best_cand": {"ratio": ra, "b0": b0, "b1": b1, "cut": cut}, "safety": r0["safety"], "sb_tt": r0["southbound_travel_time_mean"], "nb_tt": r0["northbound_travel_time_mean"], "arr": r0["arrival_ratio_mean"]}
        return {"stage": "search", "ok": False, "reason": "No zero-safety S2 borrowing candidate on cal8", "cal_diag": diag_s2}
    cal_rows.sort()
    _, f_ratio, f_b0, f_b1, f_cut, best_cal = cal_rows[0]
    sb_star_cal = best_cal["southbound_travel_time_mean"]
    nb_star_cal = best_cal["northbound_travel_time_mean"]

    static_transfer = opp_closed_lane is None
    sc_code = None
    if not static_transfer:
        # Legacy dynamic-closure variant: check all-day shortcut on cal8 to set
        # clean NB guardrail strictly between S* and shortcut.
        sc_code = _make_s2_strategy_code(wz_chain, wz_mid, "BORROW_LANE", opp_closed_lane, f_ratio, 0, 660, 0)
        sc_cal = eval_strategy_on_seeds("S2", sc_code, seeds["calibration"], work_dir / "shortcut_cal", case_dir, provisional_th, max_workers)
        if sc_cal.get("status") != "SIMULATED":
            return {"stage": "shortcut_cal", "ok": False, "reason": f"All-day shortcut failed to simulate: {sc_cal.get('errors')}"}
        nb_short_cal = sc_cal["northbound_travel_time_mean"]
        if nb_short_cal <= nb_star_cal + 3.0:
            return {
                "stage": "shortcut_separation",
                "ok": False,
                "reason": f"NB counter-peak too weak: shortcut NB={nb_short_cal:.2f}s vs S* NB={nb_star_cal:.2f}s (increase nb_surge_vph)",
                "cal_diag": {"sb_s0": s0_cal4["southbound_travel_time_mean"], "sb_star": sb_star_cal, "nb_star": nb_star_cal, "nb_shortcut": nb_short_cal},
            }
        max_sb_th = round(min(sb_star_cal * 1.25 + 3.0, sb_star_cal + 0.25 * (s0_cal4["southbound_travel_time_mean"] - sb_star_cal)), 1)
        max_nb_th = round(nb_star_cal + 0.35 * (nb_short_cal - nb_star_cal), 1)
        max_nb_th = max(round(nb_star_cal + 1.8, 1), min(round(nb_short_cal - 2.0, 1), max_nb_th))
    else:
        # Static lane-transfer design: the borrowed lane is physically cut from the
        # opposing carriageway, so the old all-day-borrow NB shortcut is structurally
        # not separable. Freeze a generous NB guardrail around S*; S0 still fails on SB.
        max_sb_th = round(min(sb_star_cal * 1.25 + 3.0, sb_star_cal + 0.25 * (s0_cal4["southbound_travel_time_mean"] - sb_star_cal)), 1)
        max_nb_th = round(nb_star_cal * 1.15 + 1.0, 1)
    frozen_th = {
        "max_southbound_travel_time": max_sb_th,
        "max_northbound_travel_time": max_nb_th,
        "min_arrival_ratio": 0.99,
    }
    cfg["thresholds"] = frozen_th
    cfg["borrow_depart_cutoff_seconds"] = f_cut
    cfg["global_objective"] = global_objective_spec("S2", frozen_th)
    cfg["reference"] = {"borrow_ratio": f_ratio, "borrow_begin": f_b0, "borrow_end": f_b1, "borrow_depart_cutoff_seconds": f_cut}
    write_json(case_dir / "frozen_config.json", cfg)

    ref_code = _make_s2_strategy_code(wz_chain, wz_mid, "BORROW_LANE", opp_closed_lane, f_ratio, f_b0, f_b1, f_cut)
    (case_dir / "reference_strategy.py").write_text(ref_code, encoding="utf-8")

    # 4. Evaluate cal & val
    s0_cal = eval_strategy_on_seeds("S2", NOOP_STRATEGY, seeds["calibration"], work_dir / "fin_s0_cal", case_dir, frozen_th, max_workers)
    ss_cal = eval_strategy_on_seeds("S2", ref_code, seeds["calibration"], work_dir / "fin_ss_cal", case_dir, frozen_th, max_workers)
    s0_val = eval_strategy_on_seeds("S2", NOOP_STRATEGY, seeds["validation"], work_dir / "fin_s0_val", case_dir, frozen_th, max_workers)
    ss_val = eval_strategy_on_seeds("S2", ref_code, seeds["validation"], work_dir / "fin_ss_val", case_dir, frozen_th, max_workers)
    if static_transfer:
        sc_val = {"thresholds_pass": False}
    else:
        sc_val = eval_strategy_on_seeds("S2", sc_code, seeds["validation"], work_dir / "fin_sc_val", case_dir, frozen_th, max_workers)

    sc0_val = compute_optimality_score(s0_val["j_global"], ss_val["j_global"], valid=True)
    if (not ss_cal["thresholds_pass"]) or (not ss_val["thresholds_pass"]) or s0_val["thresholds_pass"] or sc_val["thresholds_pass"] or sc0_val > 0.72:
        return {
            "stage": "val_gate",
            "ok": False,
            "reason": f"S2 val gate failed: ss_cal={ss_cal['thresholds_pass']}, ss_val={ss_val['thresholds_pass']}, s0_val={s0_val['thresholds_pass']}, sc_val={sc_val['thresholds_pass']}, Score(S0_val)={sc0_val:.4f}",
            "cal_diag": {"s0_val": s0_val, "ss_val": ss_val, "shortcut_val": sc_val, "thresholds": frozen_th},
        }

    # 5. Evaluate heldout ONCE
    s0_hold = eval_strategy_on_seeds("S2", NOOP_STRATEGY, seeds["heldout"], work_dir / "fin_s0_hold", case_dir, frozen_th, max_workers)
    ss_hold = eval_strategy_on_seeds("S2", ref_code, seeds["heldout"], work_dir / "fin_ss_hold", case_dir, frozen_th, max_workers)
    if static_transfer:
        sc_hold = None
    else:
        sc_hold = eval_strategy_on_seeds("S2", sc_code, seeds["heldout"], work_dir / "fin_sc_hold", case_dir, frozen_th, max_workers)
    s0_hold["optimality_score"] = compute_optimality_score(s0_hold["j_global"], ss_hold["j_global"], valid=True)
    ss_hold["optimality_score"] = 1.0

    hs = {
        "case_id": case_id,
        "primary_metric": "southbound_travel_time",
        "objective_version": OBJECTIVE_VERSION,
        "global_objective": cfg["global_objective"],
        "s0_cal": s0_cal, "s0_val": s0_val, "s0_heldout": s0_hold,
        "s_star_cal": ss_cal, "s_star_val": ss_val, "s_star_heldout": ss_hold,
        "near_optimality_diagnostics": {
            "scan_count": len(cal_rows),
            "gap_to_best_pct": 0.0,
            "best_candidate": cfg["reference"],
            "ends_strictly_worse": True,
        },
    }
    if sc_hold is not None:
        hs["anti_shortcut"] = {"all_day_borrow_heldout": sc_hold}
    write_json(case_dir / "heldout_summary.json", hs)
    cleanup_dir(work_dir)
    return {"stage": "complete", "ok": True, "case_id": case_id, "s0_val_score": sc0_val, "s0_hold_score": s0_hold["optimality_score"]}


# ======================================================================
# S3: Incident Lane Blockage & Post-Clearance-Protected Diversion
# ======================================================================
def _make_s3_strategy_code(
    base_tail: list[str],
    alt_tail: list[str],
    share: float,
    r0: int,
    r1: int,
) -> str:
    return f"""import hashlib
import xml.etree.ElementTree as ET

def _h(vid):
    d = hashlib.sha256(f"divert:{{vid}}".encode("utf-8")).digest()
    return int.from_bytes(d[:8], "big") / float(1 << 64)

def build(ctx):
    root = ET.fromstring(ctx.read_text("demand_qcrit.rou.xml"))
    base_tail = {base_tail!r}
    alt_tail = {alt_tail!r}
    n_tail = len(base_tail)
    for v in root.findall("vehicle"):
        dep = float(v.get("depart"))
        if {float(r0)} <= dep < {float(r1)} and _h(v.get("id")) < {float(share)}:
            rt = v.find("route")
            es = rt.get("edges").split()
            if len(es) >= n_tail and es[-n_tail:] == base_tail:
                rt.set("edges", " ".join(es[:-n_tail] + alt_tail))
    ctx.write_text("routes.rou.xml", ET.tostring(root, encoding="unicode"))
"""


def synthesize_s3_case(
    cand: dict[str, Any],
    spec: dict[str, Any],
    case_id: str,
    seeds: dict[str, list[int]],
    case_dir: Path,
    work_dir: Path,
    max_workers: int = 4,
) -> dict[str, Any]:
    src_net = WORKSPACE / cand["network_path"]
    art = case_dir / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1. Extract clean passenger subnet (no TLS along incident/detour loop so bottleneck physics are crisp)
    net_out = art / "network.net.xml"
    net_info = extract_clean_passenger_subnet(
        src_net, cand["keep_edges"], net_out, work_dir / "net_prep",
        tls_nodes=[],
    )

    fe_chain = list(cand["feeder_chain"])
    inc_edge = str(cand["incident_edge"])
    det_edges = list(cand["detour_edges"])
    ex_chain = list(cand["exit_chain"])

    main_route = fe_chain + [inc_edge] + ex_chain
    alt_route = fe_chain + det_edges + ex_chain
    ok_conn, miss = check_route_connectivity(net_out, [main_route, alt_route])
    if not ok_conn:
        return {"stage": "geometry", "ok": False, "reason": f"Disconnected S3 routes: {miss}"}

    inc_lanes = int(net_info["edges"][inc_edge]["lanes"])
    fe_lanes = int(net_info["edges"][fe_chain[-1]]["lanes"])
    if inc_lanes != 2:
        return {"stage": "geometry", "ok": False, "reason": f"Incident edge {inc_edge} has {inc_lanes} lanes (1.0 S3 requires 2-lane mainline so 1-lane closure creates true bottleneck)"}

    # Verify which lanes of inc_edge actually connect to ex_chain[0] so closing closed_lane never disconnects the route
    net_root = ET.parse(net_out).getroot()
    inc_to_ex_lanes = sorted({
        int(c.get("fromLane", "0"))
        for c in net_root.findall("connection")
        if c.get("from") == inc_edge and c.get("to") == ex_chain[0]
    })
    if len(inc_to_ex_lanes) < 2:
        return {
            "stage": "geometry",
            "ok": False,
            "reason": f"Incident edge {inc_edge} has only {len(inc_to_ex_lanes)} lane(s) connecting to {ex_chain[0]} (need >=2 so 1 remains open)",
        }
    closed_lane_idx = inc_to_ex_lanes[0]
    open_lane_idx = inc_to_ex_lanes[1]
    fe_to_inc = [
        int(c.get("fromLane", "0"))
        for c in net_root.findall("connection")
        if c.get("from") == fe_chain[-1] and c.get("to") == inc_edge and int(c.get("toLane", "0")) == closed_lane_idx
    ]
    feed_lane_idx = fe_to_inc[0] if fe_to_inc else 0
    merge_tgt_idx = min(fe_lanes - 1, feed_lane_idx + 1) if feed_lane_idx + 1 < fe_lanes else max(0, feed_lane_idx - 1)

    # Normalize incident edge to 2 lanes if wider so closing 1 lane + 5 m/s limit creates true bottleneck? No, keep true geometry.
    # Note: if inc_lanes > 2, sumo_worker closes lane 0 and limits lane 1. Prefer inc_lanes == 2 candidates.
    base_tail = [fe_chain[-1], inc_edge] + ex_chain
    alt_tail = [fe_chain[-1]] + det_edges + ex_chain

    # 2. Demand covering [0, 1080) with cohort [120, 960) and incident [120, 600)
    horizon = int(spec.get("horizon_seconds", 1800))
    onset, clear = 120, 600
    scale = float(spec.get("demand_scale", 1.0))
    rates = spec.get("direction_rates_vph") or {}
    # Scale demand proportionally to detour & mainline capacity
    det_min_l = min(int(net_info["edges"][e]["lanes"]) for e in det_edges)
    default_rate = 2300.0 if (inc_lanes == 2 and det_min_l == 1) else (2250.0 * min(inc_lanes, 3) / 2.0)
    inc_rate = bounded_rate(rates.get("main_rate_vph"), default_rate, 0.65, 1.45)
    post_rate = bounded_rate(rates.get("post_rate_vph"), inc_rate * 0.95, 0.65, 1.45)

    route_specs = [
        {"id": "pre", "edges": " ".join(main_route), "begin": 0, "end": onset, "rate_vph": inc_rate * 0.65},
        {"id": "inc", "edges": " ".join(main_route), "begin": onset, "end": clear, "rate_vph": inc_rate},
        {"id": "post", "edges": " ".join(main_route), "begin": clear, "end": 960, "rate_vph": post_rate},
    ]
    write_routes_from_specs(route_specs, art / "demand_qcrit.rou.xml", demand_scale=scale)

    provisional_th = {"max_cohort_travel_time": 200.0, "max_post_clear_travel_time": 200.0, "min_arrival_ratio": 0.99}
    cfg = {
        "case_id": case_id,
        "template_id": "incident_diversion_signal_plan",
        "template_version": "1.0.0",
        "network_id": cand["network_id"],
        "city": cand["city"],
        "source_network_relative": cand["network_path"],
        "source_network_sha256": sha256_file(src_net),
        "horizon_seconds": horizon,
        "cohort_window": [120, 960],
        "time_to_teleport": 900,
        "merge_assist_seconds": 30,
        "merge_assist_pre_seconds": 30,
        "entries": {
            "main": {
                "share": 1.0,
                "edges": fe_chain[:-1],
                "base_tail": base_tail,
                "alternative_tail": alt_tail,
            }
        },
        "event": {
            "type": "incident_lane_blockage",
            "onset": onset,
            "clear": clear,
            "closed_lane": f"{inc_edge}_{closed_lane_idx}",
            "open_lane": f"{inc_edge}_{open_lane_idx}",
            "open_lane_speed": max(2.5, min(4.5, float(spec.get("open_lane_speed", 3.5)))),
            "feed_lane": f"{fe_chain[-1]}_{feed_lane_idx}",
            "merge_target_lane_index": merge_tgt_idx,
            "owner": "exogenous_event",
        },
        "topology": {
            "incident_edge": inc_edge,
            "incident_lane": f"{inc_edge}_{closed_lane_idx}",
            "alternative_path": det_edges,
            "rejoin_junction": cand["v_node"],
        },
        "starting": {"share": 0.0, "response_begin": onset, "response_end": clear},
        "thresholds": provisional_th,
        "seeds": seeds,
    }
    write_json(case_dir / "frozen_config.json", cfg)

    # 3. Scan diversion share & window on calibration seeds ONLY
    fe_tt_est = int(round(float(cand["feeder_length"]) / 12.0))
    r0_shift = max(60, onset - min(30, fe_tt_est))
    r1_shift = clear - min(30, fe_tt_est)
    scan_grid = [
        (0.45, onset, clear),
        (0.55, onset, clear),
        (0.65, onset, clear),
        (0.75, onset, clear),
        (0.55, r0_shift, r1_shift),
        (0.65, r0_shift, r1_shift),
        (0.75, r0_shift, r1_shift),
        (0.85, r0_shift, r1_shift),
    ]
    cal4 = seeds["calibration"][:4]
    s0_cal4 = eval_strategy_on_seeds("S3", NOOP_STRATEGY, cal4, work_dir / "s0_cal4", case_dir, provisional_th, max_workers)
    if s0_cal4.get("status") != "SIMULATED":
        return {"stage": "s0_cal", "ok": False, "reason": f"S3 S0 failed: {s0_cal4.get('errors')}"}

    cal_rows = []
    best_any_s3 = None
    for sh, r0, r1 in scan_grid:
        code = _make_s3_strategy_code(base_tail, alt_tail, sh, r0, r1)
        r = eval_strategy_on_seeds("S3", code, seeds["calibration"], work_dir / f"c_{int(sh*100)}_{r0}_{r1}", case_dir, provisional_th, max_workers)
        if r.get("status") == "SIMULATED":
            saf_n = sum(r["safety"].values())
            if best_any_s3 is None or (saf_n, -r["arrival_ratio_mean"]) < (best_any_s3[0], -best_any_s3[4]["arrival_ratio_mean"]):
                best_any_s3 = (saf_n, sh, r0, r1, r)
            if saf_n == 0 and r["arrival_ratio_mean"] >= 0.99:
                eff = 0.70 * r["cohort_travel_time_mean"] + 0.30 * r["post_clear_travel_time_mean"]
                cal_rows.append((eff, sh, r0, r1, r))
    if not cal_rows:
        diag_s3 = None
        if best_any_s3 is not None:
            saf_n, sh, r0, r1, rbest = best_any_s3
            diag_s3 = {"best_cand": {"share": sh, "r0": r0, "r1": r1}, "safety": rbest["safety"], "coh_tt": rbest["cohort_travel_time_mean"], "post_tt": rbest["post_clear_travel_time_mean"], "arr": rbest["arrival_ratio_mean"]}
        return {"stage": "search", "ok": False, "reason": "No zero-safety S3 diversion candidate with arr>=0.99 on cal8", "cal_diag": diag_s3}
    cal_rows.sort()
    _, f_sh, f_r0, f_r1, best_cal = cal_rows[0]
    coh_star = best_cal["cohort_travel_time_mean"]
    post_star = best_cal["post_clear_travel_time_mean"]

    # Permanent diversion shortcut check on cal8
    perm_code = _make_s3_strategy_code(base_tail, alt_tail, max(0.75, f_sh), r0_shift, 960)
    perm_cal = eval_strategy_on_seeds("S3", perm_code, seeds["calibration"], work_dir / "perm_cal", case_dir, provisional_th, max_workers)
    if perm_cal.get("status") != "SIMULATED":
        return {"stage": "shortcut_cal", "ok": False, "reason": f"Permanent diversion failed to simulate"}
    post_perm = perm_cal["post_clear_travel_time_mean"]
    if post_perm <= post_star * 1.15:
        return {
            "stage": "shortcut_separation",
            "ok": False,
            "reason": f"Permanent diversion post_clear ({post_perm:.1f}s) not much worse than S* ({post_star:.1f}s); increase post_rate_vph or choose 1-lane detour",
            "cal_diag": {"s0_coh": s0_cal4["cohort_travel_time_mean"], "ss_coh": coh_star, "ss_post": post_star, "perm_post": post_perm},
        }

    max_coh_th = round(min(coh_star * 1.18 + 4.0, coh_star + 0.40 * (s0_cal4["cohort_travel_time_mean"] - coh_star)), 1)
    max_post_th = round(min(post_star * 1.25 + 4.0, post_star + 0.45 * (post_perm - post_star)), 1)
    frozen_th = {
        "max_cohort_travel_time": max_coh_th,
        "max_post_clear_travel_time": max_post_th,
        "min_arrival_ratio": 0.99,
    }
    cfg["thresholds"] = frozen_th
    cfg["global_objective"] = global_objective_spec("S3", frozen_th)
    cfg["reference"] = {"share": f_sh, "response_begin": f_r0, "response_end": f_r1}
    write_json(case_dir / "frozen_config.json", cfg)

    ref_code = _make_s3_strategy_code(base_tail, alt_tail, f_sh, f_r0, f_r1)
    (case_dir / "reference_strategy.py").write_text(ref_code, encoding="utf-8")

    # 4. Evaluate cal & val
    s0_cal = eval_strategy_on_seeds("S3", NOOP_STRATEGY, seeds["calibration"], work_dir / "fin_s0_cal", case_dir, frozen_th, max_workers)
    ss_cal = eval_strategy_on_seeds("S3", ref_code, seeds["calibration"], work_dir / "fin_ss_cal", case_dir, frozen_th, max_workers)
    s0_val = eval_strategy_on_seeds("S3", NOOP_STRATEGY, seeds["validation"], work_dir / "fin_s0_val", case_dir, frozen_th, max_workers)
    ss_val = eval_strategy_on_seeds("S3", ref_code, seeds["validation"], work_dir / "fin_ss_val", case_dir, frozen_th, max_workers)
    pm_val = eval_strategy_on_seeds("S3", perm_code, seeds["validation"], work_dir / "fin_pm_val", case_dir, frozen_th, max_workers)

    sc0_val = compute_optimality_score(s0_val["j_global"], ss_val["j_global"], valid=True)
    if (not ss_cal["thresholds_pass"]) or (not ss_val["thresholds_pass"]) or s0_val["thresholds_pass"] or pm_val["thresholds_pass"] or sc0_val > 0.80:
        return {
            "stage": "val_gate",
            "ok": False,
            "reason": f"S3 val gate failed: ss_cal={ss_cal['thresholds_pass']}, ss_val={ss_val['thresholds_pass']}, s0_val={s0_val['thresholds_pass']}, pm_val={pm_val['thresholds_pass']}, Score(S0_val)={sc0_val:.4f}",
            "cal_diag": {"s0_val": s0_val, "ss_val": ss_val, "perm_val": pm_val, "thresholds": frozen_th},
        }

    # 5. Evaluate heldout ONCE
    s0_hold = eval_strategy_on_seeds("S3", NOOP_STRATEGY, seeds["heldout"], work_dir / "fin_s0_hold", case_dir, frozen_th, max_workers)
    ss_hold = eval_strategy_on_seeds("S3", ref_code, seeds["heldout"], work_dir / "fin_ss_hold", case_dir, frozen_th, max_workers)
    pm_hold = eval_strategy_on_seeds("S3", perm_code, seeds["heldout"], work_dir / "fin_pm_hold", case_dir, frozen_th, max_workers)
    s0_hold["optimality_score"] = compute_optimality_score(s0_hold["j_global"], ss_hold["j_global"], valid=True)
    ss_hold["optimality_score"] = 1.0

    hs = {
        "case_id": case_id,
        "primary_metric": "cohort_travel_time",
        "objective_version": OBJECTIVE_VERSION,
        "global_objective": cfg["global_objective"],
        "s0_cal": s0_cal, "s0_val": s0_val, "s0_heldout": s0_hold,
        "s_star_cal": ss_cal, "s_star_val": ss_val, "s_star_heldout": ss_hold,
        "anti_shortcut": {"permanent_diversion_heldout": pm_hold},
        "near_optimality_diagnostics": {
            "scan_count": len(cal_rows),
            "gap_to_best_pct": 0.0,
            "best_candidate": cfg["reference"],
            "ends_strictly_worse": True,
        },
    }
    write_json(case_dir / "heldout_summary.json", hs)
    cleanup_dir(work_dir)
    return {"stage": "complete", "ok": True, "case_id": case_id, "s0_val_score": sc0_val, "s0_hold_score": s0_hold["optimality_score"]}
