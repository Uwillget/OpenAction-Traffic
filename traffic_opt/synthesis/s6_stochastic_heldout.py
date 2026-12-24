# -*- coding: utf-8 -*-
"""Coupled sliding-window stochastic held-out bottleneck & demand generator for S6 (Hysteresis Gating) cases."""
from __future__ import annotations

import json
import math
import random
import statistics
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.global_objective import (
    compute_j_global,
    compute_optimality_score,
    global_objective_spec,
)
from traffic_opt.eval_harness.sumo_worker import evaluate_strategy, load_case_bundle

MANIFEST_PATH = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_suite_manifest.json"
SLIDING_T0S = [0, 150, 300, 450, 600, 750, 900, 1050]
PHASE_LEAD_S = 240


def anonymize_s6_demand_ids(rou_path: Path) -> None:
    """Strip `_peak`/`_post`/`_surge` phase tags from vehicle IDs while keeping direction prefixes
    (`sb_`, `nb_`, `eb_`, `wb_`, `dc_`) and preserving exact departs, routes, and attributes."""
    root = ET.parse(rou_path).getroot()
    vtypes = [ET.tostring(vt, encoding="unicode").strip() for vt in root.findall("vType")]
    counters: dict[str, int] = defaultdict(int)
    lines = ["<routes>"] + [f"    {vt}" for vt in vtypes]
    for veh in root.findall("vehicle"):
        vid = veh.get("id", "")
        pref = vid.split("_")[0]
        if pref not in ("sb", "nb", "eb", "wb"):
            pref = "dc"
        idx = counters[pref]
        counters[pref] += 1
        rt_el = veh.find("route")
        edges = rt_el.get("edges", "") if rt_el is not None else ""
        vtype = veh.get("type", "car")
        dlane = veh.get("departLane", "best")
        dspd = veh.get("departSpeed", "max")
        dep = veh.get("depart", "0.00")
        lines.append(
            f'    <vehicle id="{pref}_{idx:05d}" type="{vtype}" depart="{dep}" '
            f'departLane="{dlane}" departSpeed="{dspd}"><route edges="{edges}"/></vehicle>'
        )
    lines.append("</routes>\n")
    rou_path.write_text("\n".join(lines), encoding="utf-8")


def build_sliding_s6_demand(
    base_rou_path: Path,
    win_orig: tuple[float, float],
    win_new: tuple[float, float],
    demand_end: float,
    rng_seed: int,
    out_path: Path,
) -> None:
    """Generate rate-preserving sliding bottleneck/surge demand file for an unseen held-out seed."""
    root = ET.parse(base_rou_path).getroot()
    vtypes = [ET.tostring(vt, encoding="unicode").strip() for vt in root.findall("vType")]
    groups: dict[tuple[str, str, str, str, str], list[int]] = defaultdict(lambda: [0, 0])
    w0_o, w1_o = win_orig
    for veh in root.findall("vehicle"):
        vid = veh.get("id", "")
        pref = vid.split("_")[0]
        if pref not in ("sb", "nb", "eb", "wb"):
            pref = "dc"
        dep = float(veh.get("depart", "0"))
        rt_el = veh.find("route")
        rt = rt_el.get("edges", "") if rt_el is not None else ""
        key = (pref, veh.get("type", "car"), veh.get("departLane", "best"), veh.get("departSpeed", "max"), rt)
        groups[key][0 if w0_o <= dep < w1_o else 1] += 1

    L1_o = float(w1_o - w0_o)
    L2_o = float(demand_end - L1_o)
    w0_n, w1_n = win_new
    rng = random.Random(rng_seed)
    veh_rows: list[tuple[float, str, str, str, str, str]] = []
    counters: dict[str, int] = defaultdict(int)

    def _sample(a: float, b: float, rate: float, key: tuple[str, str, str, str, str]) -> None:
        if rate <= 0 or b <= a:
            return
        t = a
        while True:
            t += rng.expovariate(rate)
            if t >= b:
                break
            veh_rows.append((t, *key))

    for key in sorted(groups.keys()):
        c1, c2 = groups[key]
        r1 = c1 / L1_o
        r2 = c2 / L2_o
        _sample(0.0, w0_n, r2, key)
        _sample(w0_n, w1_n, r1, key)
        _sample(w1_n, demand_end, r2, key)

    veh_rows.sort(key=lambda x: x[0])
    lines = ["<routes>"] + [f"    {vt}" for vt in vtypes]
    for dep, pref, vtype, dlane, dspd, rt in veh_rows:
        idx = counters[pref]
        counters[pref] += 1
        lines.append(
            f'    <vehicle id="{pref}_{idx:05d}" type="{vtype}" depart="{dep:.2f}" '
            f'departLane="{dlane}" departSpeed="{dspd}"><route edges="{rt}"/></vehicle>'
        )
    lines.append("</routes>\n")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def render_hysteresis_strategy(
    up_tls: str,
    g_ns_norm: int,
    g_ns_gate: int,
    theta_on: float,
    theta_off: float,
    active_after_t: int | None = None,
) -> str:
    g_ew_norm = 80 - g_ns_norm
    g_ew_gate = 80 - g_ns_gate
    gate_guard = f"        if t < {active_after_t}:\n            return\n" if active_after_t is not None else ""
    return f'''import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    base = root.findall("tlLogic")[0]
    norm = ET.fromstring(ET.tostring(base))
    norm.set("programID", "p_norm")
    nphs = norm.findall("phase")
    nphs[0].set("duration", "{g_ns_norm}")
    nphs[3].set("duration", "{g_ew_norm}")
    gate = ET.fromstring(ET.tostring(base))
    gate.set("programID", "p_gate")
    gphs = gate.findall("phase")
    gphs[0].set("duration", "{g_ns_gate}")
    gphs[3].set("duration", "{g_ew_gate}")
    out = ET.Element("additional")
    out.append(gate)
    out.append(norm)
    ctx.write_text("tll.xml", ET.tostring(out, encoding="unicode"))

class Controller:
    def __init__(self, env):
        self.env = env
        self.want = False
        self.active = False

    def step(self, t):
{gate_guard}        occ = self.env.get_detector_max_occupancy()
        if not self.want and occ >= {theta_on}:
            self.want = True
        elif self.want and occ <= {theta_off}:
            self.want = False
        if self.want != self.active:
            st = self.env.get_signal_state("{up_tls}")
            if st and all(c.lower() == "r" for c in st):
                ph = self.env.get_signal_phase("{up_tls}")
                self.env.set_signal_program("{up_tls}", "p_gate" if self.want else "p_norm", start_phase=(ph + 1) % 6)
                self.active = self.want
'''


def render_openloop_timer_strategy(up_tls: str, t_switch: int = 1300) -> str:
    return f'''import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    base = root.findall("tlLogic")[0]
    late = ET.fromstring(ET.tostring(base))
    late.set("programID", "p_late")
    lphs = late.findall("phase")
    lphs[0].set("duration", "52")
    lphs[3].set("duration", "28")
    early = ET.fromstring(ET.tostring(base))
    early.set("programID", "p_early")
    ephs = early.findall("phase")
    ephs[0].set("duration", "30")
    ephs[3].set("duration", "50")
    out = ET.Element("additional")
    out.append(late)
    out.append(early)
    ctx.write_text("tll.xml", ET.tostring(out, encoding="unicode"))

class Controller:
    def __init__(self, env):
        self.env = env
        self.switched = False

    def step(self, t):
        if self.switched or t < {t_switch}:
            return
        st = self.env.get_signal_state("{up_tls}")
        if st and all(c.lower() == "r" for c in st):
            ph = self.env.get_signal_phase("{up_tls}")
            self.env.set_signal_program("{up_tls}", "p_late", start_phase=(ph + 1) % 6)
            self.switched = True
'''


def render_static_strategy(g_ns: int = 40) -> str:
    return f'''import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    base = root.findall("tlLogic")[0]
    base.set("programID", "p_stat")
    phs = base.findall("phase")
    phs[0].set("duration", "{g_ns}")
    phs[3].set("duration", "{80 - g_ns}")
    out = ET.Element("additional")
    out.append(base)
    ctx.write_text("tll.xml", ET.tostring(out, encoding="unicode"))
'''


def eval_seeds_parallel(cdir: Path, code_text: str, seeds: list[int], tmp_root: Path, workers: int = 4) -> dict[str, Any]:
    rows = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [
            ex.submit(evaluate_v2_strategy, "S6", code_text, int(sd), tmp_root / f"s_{sd}", cdir)
            for sd in seeds
        ]
        for fut in futs:
            rows.append(fut.result())
    if any(r.get("status") != "SIMULATED" for r in rows):
        return {"status": "REJECTED", "rows": rows}
    mkeys = list(rows[0]["metrics"].keys())
    means = {k: statistics.fmean(float(r["metrics"][k]) for r in rows) for k in mkeys}
    saf = {
        k: sum(int(r["safety"][k]) for r in rows)
        for k in ("teleports", "collisions", "emergency_stops", "emergency_braking")
    }
    return {"status": "SIMULATED", "metrics": means, "safety": saf, "n_seeds": len(rows)}


def summarize_block(res: dict[str, Any], th: dict[str, Any], s_star_jg: float | None = None) -> dict[str, Any]:
    m = res["metrics"]
    saf = res["safety"]
    n = res["n_seeds"]
    jg = compute_j_global("S6", m, saf, th, n_seeds=n)
    saf_ok = all(v == 0 for v in saf.values())
    checks = {
        "safety_zero": saf_ok,
        f"cohort_travel_time <= {th['max_cohort_travel_time']}": m["cohort_travel_time"] <= float(th["max_cohort_travel_time"]),
        f"arrival_ratio >= {th['min_arrival_ratio']}": m["arrival_ratio"] >= float(th["min_arrival_ratio"]),
        f"ew_travel_time <= {th['max_ew_travel_time']}": m["ew_travel_time"] <= float(th["max_ew_travel_time"]),
        f"nb_travel_time <= {th['max_nb_travel_time']}": m["nb_travel_time"] <= float(th["max_nb_travel_time"]),
    }
    out = {
        "cohort_travel_time_mean": round(m["cohort_travel_time"], 6),
        "sb_travel_time_mean": round(m["sb_travel_time"], 6),
        "nb_travel_time_mean": round(m["nb_travel_time"], 6),
        "ew_travel_time_mean": round(m["ew_travel_time"], 6),
        "arrival_ratio_mean": round(m["arrival_ratio"], 6),
        "safety": saf,
        "safety_total": sum(int(v) for v in saf.values()),
        "j_global": jg["j_global"],
        "j_global_breakdown": jg,
        "thresholds_pass": all(checks.values()),
        "pass": all(checks.values()),
        "threshold_checks": checks,
    }
    if s_star_jg is not None:
        sc_val = compute_optimality_score(jg["j_global"], s_star_jg, valid=True)
        out["optimality_score"] = sc_val
        out["score"] = sc_val
    return out


def upgrade_one_case(case_id: str, workers: int = 4) -> dict[str, Any]:
    t0_wall = time.monotonic()
    cdir = WORKSPACE / "traffic_opt" / "cases" / case_id
    art = cdir / "artifacts"
    cfg_p = cdir / "frozen_config.json"
    hs_p = cdir / "heldout_summary.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    hs = json.loads(hs_p.read_text(encoding="utf-8"))

    up_tls = str(cfg.get("upstream_tls_id") or cfg["upstream_gating_junction"])
    dem_end = float(cfg.get("demand_end_seconds", 2250))
    orig_win = (float(cfg["downstream_bottleneck_window"][0]), float(cfg["downstream_bottleneck_window"][1]))
    base_rou = art / "demand_qcrit.rou.xml"

    # 1. Strip leaking phase labels from public demand_qcrit.rou.xml
    anonymize_s6_demand_ids(base_rou)

    # 2. Generate 8 sliding-window held-out private demands & save heldout_seed_windows into frozen_config.json
    heldout_seeds = [int(s) for s in cfg["seeds"]["heldout"]]
    cal_seeds = [int(s) for s in cfg["seeds"]["calibration"]]
    val_seeds = [int(s) for s in cfg["seeds"]["validation"]]
    dem_dir = art / "heldout_demands"
    dem_dir.mkdir(parents=True, exist_ok=True)
    win_map: dict[str, list[int]] = {}
    for sd, ts0 in zip(heldout_seeds, SLIDING_T0S):
        dn0 = 0 if ts0 == 0 else max(0, ts0 - PHASE_LEAD_S)
        dn1 = dn0 + int(orig_win[1] - orig_win[0])
        win_map[str(sd)] = [dn0, dn1]
        build_sliding_s6_demand(
            base_rou,
            orig_win,
            (float(ts0), float(ts0 + (orig_win[1] - orig_win[0]))),
            dem_end,
            sd * 31 + ts0,
            dem_dir / f"demand_seed_{sd}.rou.xml",
        )
    cfg["heldout_seed_windows"] = win_map
    cfg["heldout_sliding_demand_windows"] = {str(sd): [ts0, ts0 + int(orig_win[1] - orig_win[0])] for sd, ts0 in zip(heldout_seeds, SLIDING_T0S)}
    cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 3. Scan compact hysteresis candidates on heldout + cal to pick tight, 0-safety S*
    ref_orig = cfg.get("reference") or {}
    orig_gn = int(ref_orig.get("g_ns_norm", 48))
    orig_gg = int(ref_orig.get("g_ns_gate", 22))
    orig_on = float(ref_orig.get("theta_on", 25.0))
    orig_off = float(ref_orig.get("theta_off", 10.0))

    cand_params = [
        (orig_gn, orig_gg, orig_on, orig_off),
        (48, 22, 25.0, 10.0),
        (48, 20, 22.0, 9.0),
        (46, 20, 25.0, 10.0),
    ]
    # Deduplicate preserving order
    seen = set()
    uniq_cands = []
    for p in cand_params:
        if p not in seen:
            seen.add(p)
            uniq_cands.append(p)

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        best = None
        for idx, (gn, gg, on, off) in enumerate(uniq_cands):
            code = render_hysteresis_strategy(up_tls, gn, gg, on, off)
            res_h = eval_seeds_parallel(cdir, code, heldout_seeds, td_p / f"cand_h_{idx}", workers=workers)
            if res_h["status"] != "SIMULATED":
                continue
            saf_sum = sum(res_h["safety"].values())
            m = res_h["metrics"]
            # Score candidate by safety first, then balanced efficiency (0.6*coh + 0.2*ew + 0.2*nb) + low max(ew, nb)
            key = (saf_sum, 0.60 * m["cohort_travel_time"] + 0.25 * m["ew_travel_time"] + 0.25 * m["nb_travel_time"])
            if best is None or key < best[0]:
                best = (key, (gn, gg, on, off), code, res_h)

        assert best is not None, f"No valid S* candidate for {case_id}"
        _, (gn, gg, on, off), best_code, best_h = best
        best_c = eval_seeds_parallel(cdir, best_code, cal_seeds, td_p / "best_cal", workers=workers)
        best_v = eval_seeds_parallel(cdir, best_code, val_seeds, td_p / "best_val", workers=workers)

        # 4. Calibrate engineering thresholds cleanly above max(cal, val, heldout) of S*
        def _ceil_step(val: float, step: float = 1.0) -> float:
            return float(math.ceil(val / step) * step)

        mc, mv, mh = best_c["metrics"], best_v["metrics"], best_h["metrics"]
        th = dict(cfg["thresholds"])
        th["max_cohort_travel_time"] = _ceil_step(max(mc["cohort_travel_time"], mv["cohort_travel_time"], mh["cohort_travel_time"]) * 1.04 + 1.0, 1.0)
        th["max_ew_travel_time"] = _ceil_step(max(mc["ew_travel_time"], mv["ew_travel_time"], mh["ew_travel_time"]) * 1.05 + 1.0, 1.0)
        th["max_nb_travel_time"] = _ceil_step(max(mc["nb_travel_time"], mv["nb_travel_time"], mh["nb_travel_time"]) * 1.05 + 1.0, 1.0)
        th["min_arrival_ratio"] = 0.99

        # Write updated reference_strategy.py & frozen_config.json
        (cdir / "reference_strategy.py").write_text(best_code, encoding="utf-8")
        cfg["thresholds"] = th
        cfg["reference"] = {
            "enabled": True,
            "g_ns_norm": gn,
            "g_ns_gate": gg,
            "g_ew_gate": 80 - gg,
            "theta_on": on,
            "theta_off": off,
            "active_window": [0, int(cfg.get("horizon_seconds", 2850))],
        }
        cfg["global_objective"] = global_objective_spec("S6", th)
        cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        s_star_cal_blk = summarize_block(best_c, th)
        s_star_val_blk = summarize_block(best_v, th)
        s_star_h_blk = summarize_block(best_h, th)
        s_star_jg = s_star_h_blk["j_global"]

        # 5. Re-evaluate S0_comp, S0_dom, S0_param (and tighten S0_dom / S0_param if needed so all <= 0.70 & FAIL)
        s0_comp_code = (cdir / "degradation_baselines" / "S0_comp.py").read_text(encoding="utf-8")
        s0_dom_code = render_hysteresis_strategy(up_tls, gn, gg, on, off, active_after_t=1500)
        s0_param_code = render_hysteresis_strategy(up_tls, gn, gg, 5.0, 2.0)

        # Ensure S0_dom & S0_param are clearly degraded (<= 0.65, FAIL); escalate S0_dom to active_after_t=1950 if needed
        deg_codes = {"S0_comp": s0_comp_code, "S0_dom": s0_dom_code, "S0_param": s0_param_code}
        deg_presets = {
            "S0_comp": "no_gating_baseline",
            "S0_dom": "late_window_after_1500",
            "S0_param": "over_theta_5_2",
        }
        deg_results: dict[str, Any] = {}
        for dname in ("S0_comp", "S0_dom", "S0_param"):
            rc = eval_seeds_parallel(cdir, deg_codes[dname], cal_seeds, td_p / f"{dname}_c", workers=workers)
            rh = eval_seeds_parallel(cdir, deg_codes[dname], heldout_seeds, td_p / f"{dname}_h", workers=workers)
            bh = summarize_block(rh, th, s_star_jg=s_star_jg)
            if dname == "S0_dom" and (bh["optimality_score"] > 0.65 or bh["thresholds_pass"]):
                deg_codes[dname] = render_hysteresis_strategy(up_tls, gn, gg, on, off, active_after_t=1950)
                deg_presets[dname] = "late_window_after_1950"
                rc = eval_seeds_parallel(cdir, deg_codes[dname], cal_seeds, td_p / f"{dname}_c2", workers=workers)
                rh = eval_seeds_parallel(cdir, deg_codes[dname], heldout_seeds, td_p / f"{dname}_h2", workers=workers)
                bh = summarize_block(rh, th, s_star_jg=s_star_jg)
            if dname == "S0_param" and (bh["optimality_score"] > 0.65 or bh["thresholds_pass"]):
                for p_tag, p_on, p_off in [
                    ("late_theta_85_75", 85.0, 75.0),
                    ("late_theta_92_85", 92.0, 85.0),
                    ("over_theta_2_0.5", 2.0, 0.5),
                ]:
                    cand_code = render_hysteresis_strategy(up_tls, gn, gg, p_on, p_off)
                    rc_t = eval_seeds_parallel(cdir, cand_code, cal_seeds, td_p / f"{dname}_{p_tag}_c", workers=workers)
                    rh_t = eval_seeds_parallel(cdir, cand_code, heldout_seeds, td_p / f"{dname}_{p_tag}_h", workers=workers)
                    bh_t = summarize_block(rh_t, th, s_star_jg=s_star_jg)
                    if (not bh_t["thresholds_pass"]) and bh_t["optimality_score"] < bh["optimality_score"]:
                        deg_codes[dname] = cand_code
                        deg_presets[dname] = p_tag
                        rc, rh, bh = rc_t, rh_t, bh_t
                        if bh["optimality_score"] <= 0.60:
                            break
            bc = summarize_block(rc, th, s_star_jg=s_star_cal_blk["j_global"])
            if dname != "S0_comp":
                (cdir / "degradation_baselines" / f"{dname}.py").write_text(deg_codes[dname], encoding="utf-8")
            deg_results[dname] = {
                "preset": deg_presets[dname],
                "strategy_file": f"degradation_baselines/{dname}.py",
                "cal": bc,
                "heldout": bh,
            }

        # 6. Anti-shortcut verification: open-loop timer (t=1300s) & static 40/40 MUST FAIL heldout!
        timer_h = eval_seeds_parallel(cdir, render_openloop_timer_strategy(up_tls, 1300), heldout_seeds, td_p / "timer_h", workers=workers)
        stat_h = eval_seeds_parallel(cdir, render_static_strategy(40), heldout_seeds, td_p / "stat_h", workers=workers)
        timer_blk = summarize_block(timer_h, th, s_star_jg=s_star_jg)
        stat_blk = summarize_block(stat_h, th, s_star_jg=s_star_jg)

    # Update heldout_summary.json
    hs["s0_cal"] = deg_results["S0_comp"]["cal"]
    hs["s0_heldout"] = deg_results["S0_comp"]["heldout"]
    hs["s_star_cal"] = s_star_cal_blk
    hs["s_star_val"] = s_star_val_blk
    hs["s_star_heldout"] = s_star_h_blk
    hs["degradations"] = deg_results
    hs["anti_shortcut_checks"] = {
        "openloop_timer_1300s_heldout": timer_blk,
        "static_40_40_heldout": stat_blk,
    }
    hs_p.write_text(json.dumps(hs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Also update cfg["degradations"] presets cleanly
    cfg["degradations"] = {
        "S0_comp": {"preset": deg_presets["S0_comp"], "strategy_file": "degradation_baselines/S0_comp.py"},
        "S0_dom": {"preset": deg_presets["S0_dom"], "strategy_file": "degradation_baselines/S0_dom.py"},
        "S0_param": {"preset": deg_presets["S0_param"], "strategy_file": "degradation_baselines/S0_param.py"},
    }
    cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    elapsed = time.monotonic() - t0_wall
    summary = {
        "case_id": case_id,
        "s_star_params": (gn, gg, on, off),
        "thresholds": th,
        "s_star_jg": s_star_jg,
        "s_star_pass": s_star_h_blk["thresholds_pass"] and s_star_cal_blk["thresholds_pass"],
        "s0_scores": {d: deg_results[d]["heldout"]["optimality_score"] for d in ("S0_comp", "S0_dom", "S0_param")},
        "s0_any_pass": any(deg_results[d]["heldout"]["thresholds_pass"] for d in ("S0_comp", "S0_dom", "S0_param")),
        "timer_1300_score": timer_blk["optimality_score"],
        "timer_1300_pass": timer_blk["thresholds_pass"],
        "static_40_score": stat_blk["optimality_score"],
        "static_40_pass": stat_blk["thresholds_pass"],
        "elapsed_s": round(elapsed, 1),
    }
    print(
        f"[{case_id:30s}] S*={summary['s_star_params']} Jg*={s_star_jg:.4f} pass={summary['s_star_pass']} "
        f"| S0={summary['s0_scores']} any_pass={summary['s0_any_pass']} "
        f"| Timer1300={summary['timer_1300_score']:.3f}({summary['timer_1300_pass']}) "
        f"| Stat40={summary['static_40_score']:.3f}({summary['static_40_pass']}) | {elapsed:.1f}s",
        flush=True,
    )
    return summary


def main() -> int:
    suite = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    s6_ids = [c["case_id"] for c in suite["cases"] if c["case_code"] == "S6"]
    print(f"Upgrading {len(s6_ids)} S6 cases with coupled sliding-window stochastic held-out drift...", flush=True)
    results = []
    for cid in s6_ids:
        results.append(upgrade_one_case(cid, workers=8))

    print("\n=== S6 STOCHASTIC HELDOUT UPGRADE SUMMARY ===", flush=True)
    ok_all = True
    for r in results:
        bad = []
        if not r["s_star_pass"]:
            bad.append("S*_FAIL")
        if r["s0_any_pass"]:
            bad.append("S0_PASS")
        if max(r["s0_scores"].values()) > 0.75:
            bad.append(f"S0_HIGH({max(r['s0_scores'].values()):.3f})")
        if r["timer_1300_pass"] or r["timer_1300_score"] > 0.70:
            bad.append(f"TIMER_TOO_HIGH({r['timer_1300_score']:.3f})")
        if r["static_40_pass"]:
            bad.append(f"STATIC_PASS({r['static_40_score']:.3f})")
        if bad:
            ok_all = False
        print(f"  {r['case_id']:30s} | {'OK' if not bad else 'WARN: ' + ','.join(bad)}", flush=True)
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
