"""Production builder for multi-path real-urban S3 (Incident Blockage + Multi-Detour Route Selection) cases.

Takes calibrated interior-node-disjoint multi-path urban winners (each on a real 80-230 edge
OSM/SUMO city district with >=2 parallel detours: `detour_A` low background traffic vs
`detour_B` high exogenous background traffic), and performs full zero-leakage synthesis:
  1. Exact TraCI 1D U-curve scan on `cal8` over diversion share `r in [0.0..1.0]` on `detour_A`.
  2. Verifies `S*` interior near-optimality (`gap <= 2.0%`, `ends_strictly_worse=True`, `0` safety
     events across `cal8` & `val8`, `arr >= 0.995`).
  3. Freezes thresholds strictly from `cal8 + val8` `S*`.
  4. Calibrates ALL 3 controlled degradation types on `cal8 + val8` targeting `Score <= 0.60` & FAIL:
     - `S0_comp`: No diversion (`share = 0.0`) -> main arterial collapses.
     - `S0_dom`: Wrong-path diversion onto tempting shorter congested `detour_B` (`share = r*`) -> collapses.
     - `S0_param`: Right path `detour_A` with misconfigured share/window -> fails with `Score <= 0.60`.
  5. Verifies double anti-shortcut falsification (`permanent_detour_A` AND `wrong_detour_B`).
  6. Runs one-shot `heldout8` evaluation on `S*`, all 3 degradations, and both anti-shortcuts.
  7. Writes full case directory (`artifacts/`, `frozen_config.json`, `reference_strategy.py`,
     `heldout_summary.json`) + `traffic_opt/configs/<cid>.json` mirror, and runs `verify_case.py`
     (`G1-G8` including `sumo_worker` E2E smoke test).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

WS = Path(__file__).resolve().parents[2]
if str(WS) not in sys.path:
    sys.path.insert(0, str(WS))
from traffic_opt.eval_harness.sumo_env import resolve_sumo_home

SUMO_TOOLS = resolve_sumo_home(None) / "tools"
if str(SUMO_TOOLS) not in sys.path:
    sys.path.insert(0, str(SUMO_TOOLS))

import sumolib  # noqa: E402
from traffic_opt.eval_harness.global_objective import OBJECTIVE_VERSION, compute_j_global, compute_optimality_score  # noqa: E402
from traffic_opt.synthesis.multipath_s3_core import (  # noqa: E402
    eval_s3_seeds as _raw_eval_s3_seeds,
    generate_multipath_demand,
    make_diverted_routes,
)
from traffic_opt.synthesis.verify_case import verify_case  # noqa: E402


def eval_s3_seeds(net_p: Path, rou_p: Path, seeds: list[int], ev: dict, horizon: int, cw: tuple[float, float], work_dir: Path, tag: str = "run", max_workers: int = 8) -> dict[str, Any]:
    m, s = _raw_eval_s3_seeds(net_p, rou_p, seeds, ev, horizon, cw, work_dir, tag=tag, max_workers=max_workers)
    return {"metrics": m, "safety": s}


def _load_all_used_seeds(exclude_case_ids: set[str] | None = None) -> set[int]:
    exclude = exclude_case_ids or set()
    used: set[int] = set()
    cases_dir = WS / "traffic_opt/cases"
    for p in cases_dir.glob("*/frozen_config.json"):
        cid = p.parent.name
        if cid in exclude:
            continue
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
            sd = cfg.get("seeds") or {}
            for k in ("calibration", "validation", "heldout"):
                for s in sd.get(k) or []:
                    used.add(int(s))
        except Exception:
            pass
    return used


def allocate_disjoint_seeds(used: set[int], start_base: int = 33000) -> dict[str, list[int]]:
    base = start_base
    while True:
        cal = list(range(base, base + 8))
        val = list(range(base + 100, base + 108))
        hold = list(range(base + 200, base + 208))
        all_s = set(cal + val + hold)
        if not (all_s & used):
            used.update(all_s)
            return {"calibration": cal, "validation": val, "heldout": hold}
        base += 300


def _check_s3_pass(m: dict[str, Any], saf: dict[str, int], th: dict[str, float]) -> bool:
    return (
        float(m["cohort_travel_time"]) <= float(th["max_cohort_travel_time"])
        and float(m["post_clear_travel_time"]) <= float(th["max_post_clear_travel_time"])
        and float(m["arrival_ratio"]) >= float(th["min_arrival_ratio"])
        and sum(int(saf.get(k, 0)) for k in ("collisions", "teleports", "emergency_stops", "emergency_braking")) == 0
    )


def _format_block(res: dict[str, Any], th: dict[str, float], n_seeds: int) -> dict[str, Any]:
    m = dict(res["metrics"])
    saf = dict(res["safety"])
    jg = compute_j_global("S3", m, saf, th, n_seeds=n_seeds)
    ok = _check_s3_pass(m, saf, th)
    return {
        "status": "SIMULATED",
        "pass": ok,
        "metrics": m,
        "cohort_travel_time_mean": m["cohort_travel_time"],
        "incident_travel_time_mean": m["incident_travel_time"],
        "post_clear_travel_time_mean": m["post_clear_travel_time"],
        "arrival_ratio_mean": m["arrival_ratio"],
        "safety": saf,
        "safety_total": sum(int(saf.get(k, 0)) for k in ("collisions", "teleports", "emergency_stops", "emergency_braking")),
        "j_global": jg["j_global"],
        "j_global_breakdown": jg,
    }


def make_reference_strategy_code(
    main_mid: list[str],
    detour_edges: list[str],
    share: float,
    t0: float,
    t1: float,
) -> str:
    return f'''"""Reference S* open-action strategy for multi-path S3 incident diversion.

Routes a deterministic {share:.2f} fraction of main-corridor vehicles departing in
[{t0:.1f}s, {t1:.1f}s) onto the low-background parallel detour while leaving all
exogenous background streams untouched and restoring the main corridor upon clearance.
"""

import hashlib
import xml.etree.ElementTree as ET

MAIN_MID = {main_mid!r}
DETOUR_EDGES = {detour_edges!r}
DIVERSION_SHARE = {share:.4f}
WINDOW_BEGIN = {t0:.1f}
WINDOW_END = {t1:.1f}


def _hash_u01(vid: str) -> float:
    h = hashlib.sha256(f"divert:{{vid}}".encode("utf-8")).digest()[:8]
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
    xml_out = '<?xml version="1.0" encoding="UTF-8"?>\\n' + ET.tostring(root, encoding="unicode") + "\\n"
    ctx.write_text("routes.rou.xml", xml_out)
'''


def _lookup_source_sha256(network_id: str) -> tuple[str, str]:
    cat_p = WS / "traffic_opt/data/networks_pool/network_pool_catalog.json"
    cat = json.loads(cat_p.read_text(encoding="utf-8"))
    for n in cat.get("networks", []):
        if n.get("network_id") == network_id:
            return str(n.get("relative_path", "")), str(n.get("sha256", ""))
    return "", ""


def synthesize_one_multipath_s3(
    win: dict[str, Any],
    case_id: str,
    seeds: dict[str, list[int]],
    work_root: Path,
) -> dict[str, Any]:
    work_dir = work_root / case_id
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    net_src = Path(win["net_path"])
    net_p = work_dir / "network.net.xml"
    shutil.copy2(net_src, net_p)

    main_route = list(win["main_route"])
    main_mid = list(win["main_mid_edges"])
    detour_a = list(win["detour_good"]["edges"])
    detour_b = list(win["detour_decoy"]["edges"])
    bg_decoy_route = list(win["bg_decoy_route"])
    bg_good_route = list(win["bg_good_route"])

    # 0) Wardrop U-curve auto-balancer on cal8 ONLY (zero leakage!):
    # Ensure detour_A has realistic moderate background load (strictly < 0.65 * bg_decoy) so
    # share=1.00 (100% diversion) genuinely overloads detour_A and curves back up into a sharp
    # interior Wardrop optimum r* in [0.45, 0.80] with 0 safety events!
    horizon = 1800
    cw = (120.0, 960.0)
    cal_seeds = seeds["calibration"]
    val_seeds = seeds["validation"]
    hold_seeds = seeds["heldout"]

    ev = {
        "type": "incident_lane_blockage",
        "description": (
            f"An incident blocks the right lane ({win['event']['closed_lane']}) of the 2-lane arterial "
            f"section {win['incident_edge']} and restricts the remaining lane ({win['event']['open_lane']}) "
            f"to {win['open_lane_speed']:.1f} m/s from t=120 s to t=600 s. Two edge-disjoint parallel "
            f"detour corridors exist in the surrounding urban street grid with heterogeneous background traffic."
        ),
        "onset": 120,
        "clear": 600,
        "closed_lane": win["event"]["closed_lane"],
        "open_lane": win["event"]["open_lane"],
        "open_lane_speed": float(win["open_lane_speed"]),
        "feed_lane": win["event"]["feed_lane"],
        "merge_target_lane_index": int(win["event"].get("merge_target_lane_index", 1)),
        "owner": "exogenous_event",
        "mechanism": "TraCI lane.setDisallowed + lane.setMaxSpeed at onset, restored at clear",
    }

    bg_decoy_vph = float(win["bg_decoy_vph"])
    base_bg_good = float(win["bg_good_vph"])
    bg_good_grid = [base_bg_good]
    for cand_bg in (380.0, 540.0, 700.0, 860.0, 960.0):
        if cand_bg > base_bg_good + 30.0 and cand_bg <= 0.75 * bg_decoy_vph:
            bg_good_grid.append(cand_bg)
    base_ols = float(win["open_lane_speed"])
    ols_grid = [base_ols]
    if base_ols < 2.1 and not win.get("lock_ols"):
        ols_grid.append(round(base_ols + 0.6, 1))

    chosen_bg_good = base_bg_good
    chosen_ols = base_ols
    chosen_main_pre = 0.0
    dem_p = work_dir / "demand_qcrit.rou.xml"
    counts = None
    probe_ok = False
    for ols_try in ols_grid:
        ev_try = dict(ev, open_lane_speed=ols_try)
        for bg_g in bg_good_grid:
            cnt = generate_multipath_demand(
                dem_p, main_route, bg_decoy_route, bg_good_route,
                0.0, float(win["main_inc_vph"]), float(win["main_post_vph"]), float(win["main_tail_vph"]),
                bg_decoy_vph, bg_g,
            )
            r_mid = work_dir / "probe_mid.rou.xml"
            r_end = work_dir / "probe_100.rou.xml"
            make_diverted_routes(dem_p, r_mid, main_mid, detour_a, 0.65, 100.0, 580.0)
            make_diverted_routes(dem_p, r_end, main_mid, detour_a, 1.00, 100.0, 580.0)
            pm = eval_s3_seeds(net_p, r_mid, cal_seeds[:4], ev_try, horizon, cw, work_dir / f"pr_mid_{int(ols_try*10)}_{int(bg_g)}", max_workers=4)
            pe = eval_s3_seeds(net_p, r_end, cal_seeds[:4], ev_try, horizon, cw, work_dir / f"pr_100_{int(ols_try*10)}_{int(bg_g)}", max_workers=4)
            if pm["metrics"]["arrival_ratio"] >= 0.995 and sum(pm["safety"].values()) == 0:
                if pe["metrics"]["cohort_travel_time"] > pm["metrics"]["cohort_travel_time"] * 1.05 or sum(pe["safety"].values()) > 0:
                    p0 = eval_s3_seeds(net_p, dem_p, cal_seeds[:4], ev_try, horizon, cw, work_dir / f"pr_000_{int(ols_try*10)}_{int(bg_g)}", max_workers=4)
                    if (p0["metrics"]["cohort_travel_time"] > pm["metrics"]["cohort_travel_time"] * 1.25
                            or p0["metrics"]["post_clear_travel_time"] > pm["metrics"]["post_clear_travel_time"] * 1.35):
                        chosen_bg_good = bg_g
                        chosen_ols = ols_try
                        ev = ev_try
                        counts = cnt
                        probe_ok = True
                        break
        if probe_ok:
            break
    if not probe_ok:
        counts = generate_multipath_demand(
            dem_p, main_route, bg_decoy_route, bg_good_route,
            0.0, float(win["main_inc_vph"]), float(win["main_post_vph"]), float(win["main_tail_vph"]),
            bg_decoy_vph, chosen_bg_good,
        )
    ev["description"] = (
        f"An incident blocks the right lane ({ev['closed_lane']}) of the 2-lane arterial "
        f"section {win['incident_edge']} and restricts the remaining lane ({ev['open_lane']}) "
        f"to {chosen_ols:.1f} m/s from t=120 s to t=600 s. Two edge-disjoint parallel "
        f"detour corridors exist in the surrounding urban street grid with heterogeneous background traffic."
    )

    # 1) Exact TraCI U-curve scan on cal8 over share in [0.0 .. 1.0]
    scan_shares = [0.0, 0.20, 0.35, 0.50, 0.60, 0.70, 0.80, 0.90, 1.00]
    scan_rows = []
    for sh in scan_shares:
        rp = work_dir / f"scan_sh_{int(round(sh*100)):03d}.rou.xml"
        make_diverted_routes(dem_p, rp, main_mid, detour_a, sh, 100.0, 580.0)
        res = eval_s3_seeds(net_p, rp, cal_seeds, ev, horizon, cw, work_dir / f"cal_sh_{int(round(sh*100)):03d}", max_workers=8)
        scan_rows.append((sh, res))

    # Pick interior candidate share with 0 safety and lowest cohort_travel_time (tie-break post_clear)
    interior_safe = [
        (sh, res) for sh, res in scan_rows
        if 0.25 <= sh <= 0.85
        and res["metrics"]["arrival_ratio"] >= 0.995
        and sum(res["safety"].values()) == 0
    ]
    if not interior_safe:
        return {"ok": False, "case_id": case_id, "reason": "no 0-safety interior share on cal8"}

    # Verify val8 safety for top candidates in order of cal8 travel time
    interior_safe.sort(key=lambda x: (x[1]["metrics"]["cohort_travel_time"], x[1]["metrics"]["post_clear_travel_time"]))
    chosen = None
    for sh, cal_res in interior_safe[:4]:
        rp = work_dir / f"scan_sh_{int(round(sh*100)):03d}.rou.xml"
        val_res = eval_s3_seeds(net_p, rp, val_seeds, ev, horizon, cw, work_dir / f"val_sh_{int(round(sh*100)):03d}")
        if val_res["metrics"]["arrival_ratio"] >= 0.995 and sum(val_res["safety"].values()) == 0:
            chosen = (sh, cal_res, val_res, rp)
            break
    if chosen is None:
        return {"ok": False, "case_id": case_id, "reason": "no 0-safety interior share on val8"}

    r_star, cal_ss, val_ss, sstar_rou = chosen

    # Freeze thresholds strictly from cal8 + val8 S*
    max_coh = max(cal_ss["metrics"]["cohort_travel_time"], val_ss["metrics"]["cohort_travel_time"])
    max_post = max(cal_ss["metrics"]["post_clear_travel_time"], val_ss["metrics"]["post_clear_travel_time"])
    th = {
        "max_cohort_travel_time": round(max_coh * 1.15, 1),
        "max_post_clear_travel_time": round(max_post * 1.15, 1),
        "min_arrival_ratio": 0.99,
    }

    # Build near-optimality U-curve diagnostics on cal8 with frozen thresholds
    grid_diag = []
    for sh, res in scan_rows:
        jg = compute_j_global("S3", res["metrics"], res["safety"], th, n_seeds=len(cal_seeds))["j_global"]
        grid_diag.append({
            "share": sh,
            "j_global": round(jg, 4),
            "cohort_travel_time": res["metrics"]["cohort_travel_time"],
            "post_clear_travel_time": res["metrics"]["post_clear_travel_time"],
            "arrival_ratio": res["metrics"]["arrival_ratio"],
            "safety_total": sum(res["safety"].values()),
        })
    j_star_cal = next(x["j_global"] for x in grid_diag if abs(x["share"] - r_star) < 1e-6)
    j_best_grid = min(x["j_global"] for x in grid_diag)
    gap_pct = max(0.0, (j_star_cal - j_best_grid) / max(1e-9, j_best_grid) * 100.0)
    left_end = grid_diag[0]["j_global"]
    right_end = grid_diag[-1]["j_global"]
    # Also ensure right_end (share=1.0) is strictly worse OR check if 1.0 beats r_star
    ends_strictly_worse = (left_end > j_star_cal) and (right_end > j_star_cal)
    if gap_pct > 2.0 or not ends_strictly_worse:
        # Check if shifting r_star to grid minimum (if interior and val8 safe) fixes it
        best_pt = min(grid_diag, key=lambda x: x["j_global"])
        if 0.20 <= best_pt["share"] <= 0.90 and best_pt["safety_total"] == 0:
            sh2 = best_pt["share"]
            rp2 = work_dir / f"scan_sh_{int(round(sh2*100)):03d}.rou.xml"
            val2 = eval_s3_seeds(net_p, rp2, val_seeds, ev, horizon, cw, work_dir / f"val_sh_{int(round(sh2*100)):03d}_b")
            if val2["metrics"]["arrival_ratio"] >= 0.995 and sum(val2["safety"].values()) == 0:
                r_star = sh2
                cal_ss = next(r for s, r in scan_rows if abs(s - sh2) < 1e-6)
                val_ss = val2
                sstar_rou = rp2
                max_coh = max(cal_ss["metrics"]["cohort_travel_time"], val_ss["metrics"]["cohort_travel_time"])
                max_post = max(cal_ss["metrics"]["post_clear_travel_time"], val_ss["metrics"]["post_clear_travel_time"])
                th = {
                    "max_cohort_travel_time": round(max_coh * 1.15, 1),
                    "max_post_clear_travel_time": round(max_post * 1.15, 1),
                    "min_arrival_ratio": 0.99,
                }
                for g, (_, res) in zip(grid_diag, scan_rows):
                    g["j_global"] = round(compute_j_global("S3", res["metrics"], res["safety"], th, n_seeds=len(cal_seeds))["j_global"], 4)
                j_star_cal = next(x["j_global"] for x in grid_diag if abs(x["share"] - r_star) < 1e-6)
                j_best_grid = min(x["j_global"] for x in grid_diag)
                gap_pct = max(0.0, (j_star_cal - j_best_grid) / max(1e-9, j_best_grid) * 100.0)
                ends_strictly_worse = (grid_diag[0]["j_global"] > j_star_cal) and (grid_diag[-1]["j_global"] > j_star_cal)

    if gap_pct > 2.0 or not ends_strictly_worse:
        return {
            "ok": False,
            "case_id": case_id,
            "reason": f"U-curve check failed: r*={r_star} gap={gap_pct:.2f}% ends_worse={ends_strictly_worse} grid={[(g['share'], g['j_global']) for g in grid_diag]}",
        }

    # 2) Calibrate ALL 3 degradations on val8 (S0_comp, S0_dom = wrong_detour_B, S0_param = bad share/window on detour_A)
    ss_val_blk = _format_block(val_ss, th, len(val_seeds))
    jg_ss_val = ss_val_blk["j_global"]

    # S0_comp: share = 0.0
    comp_val_res = eval_s3_seeds(net_p, dem_p, val_seeds, ev, horizon, cw, work_dir / "val_s0_comp")
    comp_val_blk = _format_block(comp_val_res, th, len(val_seeds))
    comp_val_sc = compute_optimality_score(comp_val_blk["j_global"], jg_ss_val, True)

    # S0_dom: wrong_detour_B (divert r_star onto congested detour_B during [100, 580))
    dom_rou = work_dir / "s0_dom_wrong_detour_b.rou.xml"
    make_diverted_routes(dem_p, dom_rou, main_mid, detour_b, r_star, 100.0, 580.0)
    dom_val_res = eval_s3_seeds(net_p, dom_rou, val_seeds, ev, horizon, cw, work_dir / "val_s0_dom")
    dom_val_blk = _format_block(dom_val_res, th, len(val_seeds))
    dom_val_sc = compute_optimality_score(dom_val_blk["j_global"], jg_ss_val, True)

    # S0_param: search clean misconfigured parameter sets on detour_A targeting FAIL & Score <= 0.56
    param_candidates = [
        ("under_divert_15", 0.15, 100.0, 580.0),
        ("under_divert_10", 0.10, 100.0, 580.0),
        ("late_and_overextend", r_star, 300.0, 1200.0),
        ("late_onset_340", r_star, 340.0, 1100.0),
        ("overextend_all_post", r_star, 100.0, 1400.0),
    ]
    best_param = None
    for pname, psh, pt0, pt1 in param_candidates:
        pr = work_dir / f"s0_param_{pname}.rou.xml"
        make_diverted_routes(dem_p, pr, main_mid, detour_a, psh, pt0, pt1)
        pres = eval_s3_seeds(net_p, pr, val_seeds, ev, horizon, cw, work_dir / f"val_s0_param_{pname}", max_workers=6)
        pblk = _format_block(pres, th, len(val_seeds))
        psc = compute_optimality_score(pblk["j_global"], jg_ss_val, True)
        if not pblk["pass"]:
            dist = abs(psc - 0.42) if psc <= 0.58 else (10.0 + psc)
            cand_p = (dist, pname, psh, pt0, pt1, pr, pblk, psc)
            if best_param is None or cand_p[0] < best_param[0]:
                best_param = cand_p
            if 0.22 <= psc <= 0.54:
                break
    if best_param is None:
        return {"ok": False, "case_id": case_id, "reason": "no failing S0_param found on val8"}
    _, pname, psh, pt0, pt1, param_rou, param_val_blk, param_val_sc = best_param

    # Anti-shortcut: permanent_detour_A ([0, 1800])
    perm_rou = work_dir / "anti_perm_detour_a.rou.xml"
    make_diverted_routes(dem_p, perm_rou, main_mid, detour_a, r_star, 0.0, float(horizon))

    if comp_val_blk["pass"] or dom_val_blk["pass"] or comp_val_sc > 0.60 or dom_val_sc > 0.60 or param_val_sc > 0.62:
        return {
            "ok": False,
            "case_id": case_id,
            "reason": (
                f"val8 degradation weak: comp={comp_val_sc:.3f}(pass={comp_val_blk['pass']}), "
                f"dom={dom_val_sc:.3f}(pass={dom_val_blk['pass']}), param={param_val_sc:.3f}(pass={param_val_blk['pass']})"
            ),
        }

    # 3) ONE-SHOT heldout8 evaluation AFTER freezing!
    hold_ss = eval_s3_seeds(net_p, sstar_rou, hold_seeds, ev, horizon, cw, work_dir / "hold_sstar")
    hold_ss_blk = _format_block(hold_ss, th, len(hold_seeds))
    if not hold_ss_blk["pass"]:
        return {"ok": False, "case_id": case_id, "reason": f"S* failed heldout8: {hold_ss_blk}"}

    hold_comp = eval_s3_seeds(net_p, dem_p, hold_seeds, ev, horizon, cw, work_dir / "hold_s0_comp")
    hold_comp_blk = _format_block(hold_comp, th, len(hold_seeds))
    hold_dom = eval_s3_seeds(net_p, dom_rou, hold_seeds, ev, horizon, cw, work_dir / "hold_s0_dom")
    hold_dom_blk = _format_block(hold_dom, th, len(hold_seeds))
    hold_param = eval_s3_seeds(net_p, param_rou, hold_seeds, ev, horizon, cw, work_dir / "hold_s0_param")
    hold_param_blk = _format_block(hold_param, th, len(hold_seeds))
    hold_perm = eval_s3_seeds(net_p, perm_rou, hold_seeds, ev, horizon, cw, work_dir / "hold_anti_perm")
    hold_perm_blk = _format_block(hold_perm, th, len(hold_seeds))

    jg_ss_h = hold_ss_blk["j_global"]
    sc_comp_h = compute_optimality_score(hold_comp_blk["j_global"], jg_ss_h, True)
    sc_dom_h = compute_optimality_score(hold_dom_blk["j_global"], jg_ss_h, True)
    sc_param_h = compute_optimality_score(hold_param_blk["j_global"], jg_ss_h, True)
    sc_perm_h = compute_optimality_score(hold_perm_blk["j_global"], jg_ss_h, True)

    if (
        hold_comp_blk["pass"] or hold_dom_blk["pass"] or hold_param_blk["pass"] or hold_perm_blk["pass"]
        or sc_comp_h > 0.62 or sc_dom_h > 0.62 or sc_param_h > 0.65
    ):
        return {
            "ok": False,
            "case_id": case_id,
            "reason": (
                f"heldout8 gate failed: comp={sc_comp_h:.3f}({hold_comp_blk['pass']}) "
                f"dom={sc_dom_h:.3f}({hold_dom_blk['pass']}) param={sc_param_h:.3f}({hold_param_blk['pass']}) "
                f"perm={sc_perm_h:.3f}({hold_perm_blk['pass']})"
            ),
        }

    # 4) Write formal case directory & config mirror
    case_dir = WS / "traffic_opt/cases" / case_id
    art_dir = case_dir / "artifacts"
    if case_dir.exists():
        shutil.rmtree(case_dir)
    art_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(net_p, art_dir / "network.net.xml")
    shutil.copy2(dem_p, art_dir / "demand_qcrit.rou.xml")

    src_rel, src_sha = _lookup_source_sha256(win["network_id"])
    # Neutral candidate_detours list (shuffled order by length so shorter decoy is detour_1, longer optimal is detour_2)
    candidate_detours = [
        {
            "detour_id": "detour_1",
            "edges": detour_b,
            "length_m": win["detour_decoy"]["length"],
            "min_lanes": win["detour_decoy"]["min_lanes"],
        },
        {
            "detour_id": "detour_2",
            "edges": detour_a,
            "length_m": win["detour_good"]["length"],
            "min_lanes": win["detour_good"]["min_lanes"],
        },
    ]

    frozen_cfg = {
        "case_id": case_id,
        "case_code": "S3",
        "template_id": "incident_multipath_diversion_v2",
        "template_version": "1.0.0",
        "city": win["city"],
        "network_id": win["network_id"],
        "horizon_seconds": horizon,
        "cohort_window": [120, 960],
        "include_depart_delay": True,
        "time_to_teleport": 900,
        "merge_assist_seconds": 30,
        "merge_assist_pre_seconds": 30,
        "provenance": {
            "source_network": src_rel or win["network_path"],
            "source_network_sha256": src_sha,
            "extracted_edge_count": win["edges"],
            "interior_node_disjoint_detours": True,
            "signature": f"S3:{win['city']}:{win['incident_edge']}",
        },
        "event": ev,
        "topology": {
            "incident_edge": win["incident_edge"],
            "incident_lane": ev["closed_lane"],
            "approach_edge": win["approach_edge"],
            "exit_edge": win["exit_edge"],
            "main_mid_edges": main_mid,
            "main_route": main_route,
            "alternative_path": detour_a,
            "decoy_path": detour_b,
            "candidate_detours": candidate_detours,
            "upstream_storage_m": win["pre_len"],
        },
        "demand": {
            "main_pre_vph": chosen_main_pre,
            "main_inc_vph": win["main_inc_vph"],
            "main_post_vph": win["main_post_vph"],
            "main_tail_vph": win["main_tail_vph"],
            "bg_decoy_vph": bg_decoy_vph,
            "bg_good_vph": chosen_bg_good,
            "counts": counts,
        },
        "reference": {
            "share": r_star,
            "response_begin": 100,
            "response_end": 580,
            "detour_id": "detour_2",
            "detour_edges": detour_a,
        },
        "starting": {
            "share": 0.0,
            "response_begin": 120,
            "response_end": 600,
        },
        "degradations": {
            "S0_comp": {
                "type": "component_missing",
                "description": "No incident diversion active (share=0.0); all main traffic queues behind the blocked lane.",
                "share": 0.0,
                "detour_id": None,
                "response_begin": 120,
                "response_end": 600,
            },
            "S0_dom": {
                "type": "dominant_wrong_detour",
                "description": "Naive shortest-path diversion sends incident traffic onto congested detour_1 (high exogenous background load).",
                "share": r_star,
                "detour_id": "detour_1",
                "detour_edges": detour_b,
                "response_begin": 100,
                "response_end": 580,
            },
            "S0_param": {
                "type": "parameter_misconfigured",
                "description": f"Uses low-load detour_2 but with misconfigured parameters ({pname}: share={psh:.2f}, window=[{pt0:.0f},{pt1:.0f})).",
                "preset": pname,
                "share": psh,
                "detour_id": "detour_2",
                "detour_edges": detour_a,
                "response_begin": int(pt0),
                "response_end": int(pt1),
            },
        },
        "thresholds": th,
        "seeds": seeds,
        "global_objective": {
            "name": "J_global",
            "version": OBJECTIVE_VERSION,
            "sense": "minimize",
            "units": "dimensionless",
            "formula": (
                f"J_global(S) = (0.70*(cohort_travel_time/{th['max_cohort_travel_time']}) + "
                f"0.30*(post_clear_travel_time/{th['max_post_clear_travel_time']})) + P_guard(S) + P_safe(S)"
            ),
            "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
        },
    }
    (case_dir / "frozen_config.json").write_text(json.dumps(frozen_cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    (WS / "traffic_opt/configs" / f"{case_id}.json").write_text(json.dumps(frozen_cfg, indent=2, ensure_ascii=False), encoding="utf-8")

    # Write reference_strategy.py
    ref_code = make_reference_strategy_code(main_mid, detour_a, r_star, 100.0, 580.0)
    (case_dir / "reference_strategy.py").write_text(ref_code, encoding="utf-8")

    # Write heldout_summary.json
    cal_ss_blk = _format_block(cal_ss, th, len(cal_seeds))
    heldout_summary = {
        "case_id": case_id,
        "case_code": "S3",
        "objective_version": OBJECTIVE_VERSION,
        "s_star_cal": cal_ss_blk,
        "s_star_val": ss_val_blk,
        "s_star_heldout": hold_ss_blk,
        "s0_val": comp_val_blk,
        "s0_heldout": hold_comp_blk,
        "degradations": {
            "S0_comp": {
                "val": {**comp_val_blk, "score": round(comp_val_sc, 4)},
                "heldout": {**hold_comp_blk, "score": round(sc_comp_h, 4)},
            },
            "S0_dom": {
                "val": {**dom_val_blk, "score": round(dom_val_sc, 4)},
                "heldout": {**hold_dom_blk, "score": round(sc_dom_h, 4)},
            },
            "S0_param": {
                "val": {**param_val_blk, "score": round(param_val_sc, 4)},
                "heldout": {**hold_param_blk, "score": round(sc_param_h, 4)},
            },
        },
        "anti_shortcut": {
            "permanent_detour_A": {**hold_perm_blk, "score": round(sc_perm_h, 4)},
            "wrong_detour_B": {**hold_dom_blk, "score": round(sc_dom_h, 4)},
        },
        "near_optimality_diagnostics": {
            "parameter": "diversion_share_detour_2",
            "s_star_value": r_star,
            "s_star_j_global_cal": j_star_cal,
            "best_grid_j_global_cal": j_best_grid,
            "gap_to_best_pct": round(gap_pct, 3),
            "ends_strictly_worse": ends_strictly_worse,
            "local_scan_cal": grid_diag,
        },
    }
    (case_dir / "heldout_summary.json").write_text(json.dumps(heldout_summary, indent=2, ensure_ascii=False), encoding="utf-8")

    # 5) Run Master Verifier (G1-G8 + sumo_worker E2E)
    report = verify_case("S3", case_dir, strict_batch=True, run_worker_smoke=True)
    (case_dir / "acceptance_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "ok": bool(report["accepted"]),
        "case_id": case_id,
        "city": win["city"],
        "network_id": win["network_id"],
        "edges": win["edges"],
        "r_star": r_star,
        "scores_heldout": {
            "S0_comp": round(sc_comp_h, 4),
            "S0_dom": round(sc_dom_h, 4),
            "S0_param": round(sc_param_h, 4),
            "perm_detour": round(sc_perm_h, 4),
        },
        "gap_pct": round(gap_pct, 3),
        "accepted": report["accepted"],
        "failed_gates": [k for k, v in report["gates"].items() if not v["pass"]],
        "gates": report["gates"],
    }


def main():
    win_files = [
        WS / "traffic_opt/work/s3_multipath_v2/fast_cal_v3_winners.json",
        WS / "traffic_opt/work/s3_multipath_v2/fast_cal_ing_winners.json",
        WS / "traffic_opt/work/s3_multipath_v2/fast_cal_bcn_winners.json",
    ]
    winners = []
    seen = set()
    for wp in win_files:
        if not wp.is_file():
            continue
        for w in json.loads(wp.read_text(encoding="utf-8")):
            k = (w["city"], w["incident_edge"])
            if k not in seen:
                seen.add(k)
                winners.append(w)
    print(f"Loaded {len(winners)} unique fast-calibrated multi-path S3 winners across {len({w['city'] for w in winners})} cities", flush=True)
    if not winners:
        print("No winners to build!")
        sys.exit(1)

    # Select up to 12 diverse winners (prioritize city diversity: spread across Barcelona, Chicago, Rome, Luxembourg, Ingolstadt, Delmenhorst)
    # Exclude old S3 batch case IDs when checking used seeds only AFTER we decide replacements
    used_seeds = _load_all_used_seeds()
    work_root = WS / "traffic_opt/work/s3_multipath_v2/build_v3"
    results = []
    city_counts: dict[str, int] = {}

    # Sort winners to diversify cities (round-robin by city, best comp+wrong+perm first within each city)
    by_city: dict[str, list[dict]] = {}
    for w in winners:
        by_city.setdefault(w["city"], []).append(w)
    for lst in by_city.values():
        lst.sort(key=lambda w: (w["comp_score"] + w["wrong_score"] + w["perm_score"]))

    ordered = []
    while any(by_city.values()):
        for city in sorted(list(by_city.keys())):
            if by_city[city]:
                ordered.append(by_city[city].pop(0))
            else:
                del by_city[city]

    accepted_list = []
    for idx, w in enumerate(ordered):
        if len(accepted_list) >= 9:
            break
        nid = w["network_id"]
        city_counts[nid] = city_counts.get(nid, 0) + 1
        cid = f"{nid}_incident_mp{city_counts[nid]:02d}"
        seeds = allocate_disjoint_seeds(used_seeds, start_base=33000 + idx * 300)
        print(f"\n>>> Building [{len(accepted_list)+1}/9] {cid} ({w['city']}, inc={w['incident_edge']}, e={w['edges']})...", flush=True)
        res = synthesize_one_multipath_s3(w, cid, seeds, work_root)
        results.append(res)
        if res.get("ok"):
            accepted_list.append(res)
            print(
                f"  [ACCEPTED] {cid} | r*={res['r_star']} gap={res['gap_pct']}% | "
                f"heldout scores: comp={res['scores_heldout']['S0_comp']} dom={res['scores_heldout']['S0_dom']} "
                f"param={res['scores_heldout']['S0_param']} perm={res['scores_heldout']['perm_detour']}",
                flush=True,
            )
        else:
            print(f"  [REJECTED] {cid}: {res.get('reason') or res.get('failed_gates')}", flush=True)
            # Clean up rejected case dir/config
            cdir = WS / "traffic_opt/cases" / cid
            if cdir.exists():
                shutil.rmtree(cdir)
            cfg_m = WS / "traffic_opt/configs" / f"{cid}.json"
            if cfg_m.is_file():
                cfg_m.unlink()

    out_sum = WS / "traffic_opt/work/s3_multipath_v2/build_v3_summary.json"
    out_sum.write_text(json.dumps({"accepted": accepted_list, "all_attempts": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n=== SUMMARY: ACCEPTED {len(accepted_list)} / 9 -> {out_sum} ===", flush=True)


if __name__ == "__main__":
    main()
