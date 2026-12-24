# -*- coding: utf-8 -*-
"""Zero-Rerun Statistical & Red-Teaming Analysis Suite for OpenAction-Traffic.

Computes post-hoc statistical audits strictly from logged episode telemetry and
heldout_summary.json files (zero API cost, zero SUMO reruns):
  1. Paired Wilcoxon signed-rank p-values + 10,000-resample Paired Bootstrap 95% CI
  2. Active-Edit vs. Untouched-Fallback Safe0% decomposition (Recovery-Safety Trade-Off)
  3. Prior-Only (C10) < Blind (C00) forensic decomposition on S5/S6 (Partial-Guidance Trap)
  4. Equal-weight City-Macro Average on unseen test_eval
  5. J_global +/-50% weight & penalty multiplier sensitivity (Spearman rho + rank invariance)
  6. 1.2-clipping rate, unclipped median/IQR, PeakTok > 16k share, and median first-exceed-16k step
  7. Vendor-agnostic Det-PrefixReuse% vs. Live API-Cache% across all context modes
  8. Empirical local interior-peak audit across all canonical cases
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness import global_objective as go


def _rec(fe: dict[str, Any]) -> float:
    if "normalized_recovery" in fe:
        return float(fe["normalized_recovery"])
    sc = float(fe["optimality_score"])
    s0 = float(fe.get("s0_baseline_score", 0.0))
    return max(0.0, min(1.0, (sc - s0) / max(1e-6, 1.0 - s0)))


def _dpos(fe: dict[str, Any]) -> float:
    if "delta_score_pos" in fe:
        return float(fe["delta_score_pos"])
    return max(0.0, float(fe["optimality_score"]) - float(fe.get("s0_baseline_score", 0.0)))


def _wilcoxon_signed_rank_two_sided(xs: list[float], ys: list[float]) -> dict[str, float]:
    """Exact/normal-approx two-sided Wilcoxon signed-rank test (zero external deps)."""
    diffs = [x - y for x, y in zip(xs, ys) if abs(x - y) > 1e-12]
    n = len(diffs)
    if n == 0:
        return {"n_nonzero": 0, "W_plus": 0.0, "z": 0.0, "p_two_sided": 1.0}
    abs_d = sorted((abs(d), i, d > 0) for i, d in enumerate(diffs))
    # Assign average ranks for ties
    ranks = [0.0] * n
    i = 0
    tie_corr = 0.0
    while i < n:
        j = i
        while j + 1 < n and abs(abs_d[j + 1][0] - abs_d[i][0]) <= 1e-12:
            j += 1
        avg_r = 0.5 * (i + 1 + j + 1)
        t_cnt = j - i + 1
        if t_cnt > 1:
            tie_corr += (t_cnt ** 3 - t_cnt)
        for k in range(i, j + 1):
            ranks[k] = avg_r
        i = j + 1
    w_plus = sum(r for r, (_, _, pos) in zip(ranks, abs_d) if pos)
    mu = n * (n + 1) / 4.0
    var = (n * (n + 1) * (2 * n + 1) - 0.5 * tie_corr) / 24.0
    if var <= 0:
        return {"n_nonzero": n, "W_plus": round(w_plus, 2), "z": 0.0, "p_two_sided": 1.0}
    # Continuity correction
    z = (abs(w_plus - mu) - 0.5) / math.sqrt(var)
    p = math.erfc(max(0.0, z) / math.sqrt(2.0))
    return {"n_nonzero": n, "W_plus": round(w_plus, 2), "z": round(z, 4), "p_two_sided": float(f"{p:.4e}")}


def _paired_bootstrap_ci(xs: list[float], ys: list[float], n_boot: int = 10000, seed: int = 2027) -> dict[str, float]:
    rng = random.Random(seed)
    diffs = [x - y for x, y in zip(xs, ys)]
    n = len(diffs)
    if n == 0:
        return {"mean_diff": 0.0, "ci_lo": 0.0, "ci_hi": 0.0}
    obs = statistics.fmean(diffs)
    means = []
    for _ in range(n_boot):
        s = 0.0
        for _ in range(n):
            s += diffs[rng.randrange(n)]
        means.append(s / n)
    means.sort()
    lo = means[int(0.025 * n_boot)]
    hi = means[int(0.975 * n_boot)]
    return {"mean_diff": round(obs, 4), "ci_lo": round(lo, 4), "ci_hi": round(hi, 4)}


def _spearman_rho(xs: list[float], ys: list[float]) -> float:
    def _rank(vals: list[float]) -> list[float]:
        indexed = sorted(enumerate(vals), key=lambda t: t[1])
        r = [0.0] * len(vals)
        i = 0
        while i < len(vals):
            j = i
            while j + 1 < len(vals) and abs(indexed[j + 1][1] - indexed[i][1]) <= 1e-12:
                j += 1
            avg = 0.5 * (i + j) + 1.0
            for k in range(i, j + 1):
                r[indexed[k][0]] = avg
            i = j + 1
        return r

    rx, ry = _rank(xs), _rank(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return round(num / max(1e-12, den), 5)


def _compute_perturbed_j(
    case_code: str,
    metrics: dict[str, Any],
    safety: dict[str, Any] | None,
    thresholds: dict[str, Any],
    n_seeds: int,
    alpha_tt_mult: float = 1.0,
    alpha_arr_mult: float = 1.0,
    prim_w_mult: float = 1.0,
) -> float:
    m = go._normalize_metrics_dict(metrics)
    base_w = dict(go.EFF_WEIGHTS[case_code])
    primary = go.PRIMARY_METRIC_NAME[case_code]
    if len(base_w) > 1 and abs(prim_w_mult - 1.0) > 1e-9:
        new_pw = min(0.95, max(0.25, base_w[primary] * prim_w_mult))
        rem_old = 1.0 - base_w[primary]
        rem_new = 1.0 - new_pw
        weights = {}
        for k, v in base_w.items():
            weights[k] = new_pw if k == primary else (v * rem_new / max(1e-9, rem_old))
    else:
        weights = base_w

    j_eff = sum(w * (m[mk] / float(thresholds[f"max_{mk}"])) for mk, w in weights.items())
    p_guard = 0.0
    for tk, tv in thresholds.items():
        tv_f = float(tv)
        if tv_f <= 0:
            continue
        if tk.startswith("max_"):
            mk = tk[4:]
            if mk != primary and mk in m:
                p_guard += (3.0 * alpha_tt_mult) * max(0.0, (m[mk] - tv_f) / tv_f)
        elif tk.startswith("min_"):
            mk = tk[4:]
            if mk in m:
                p_guard += (5.0 * alpha_arr_mult) * max(0.0, (tv_f - m[mk]) / tv_f)
    saf = safety or {}
    p_safe = sum(sw * float(saf.get(sk, 0) or 0) / max(1, int(n_seeds)) for sk, sw in go.SAFETY_WEIGHTS.items())
    return j_eff + p_guard + p_safe


def _is_untouched_fallback(ep_dir: Path, ep: dict[str, Any]) -> bool:
    sub_dir = ep_dir / "workspace" / "submission"
    has_sub_files = sub_dir.is_dir() and any(fp.is_file() for fp in sub_dir.iterdir())
    if not has_sub_files:
        return True
    fe = ep["final_eval"]
    s0 = float(fe.get("s0_baseline_score", 0.0))
    sc = float(fe["optimality_score"])
    return bool(fe.get("valid")) and abs(sc - s0) <= 1e-4 and abs(float(fe.get("delta_score", 0.0))) <= 1e-4


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--run-dir",
        type=Path,
        default=WORKSPACE / "traffic_opt/work/workspace_eval_runs/full_openaction_deepseek-v4.1-flash",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=WORKSPACE / "traffic_opt/results/deepseek_v41_flash_stats",
    )
    args = ap.parse_args()

    manifest = json.loads((WORKSPACE / "traffic_opt/work/benchmark_export/benchmark_suite_manifest.json").read_text(encoding="utf-8"))
    case_meta: dict[str, dict[str, Any]] = {}
    for c in manifest["cases"]:
        cid = c["case_id"]
        cdir = WORKSPACE / "traffic_opt/cases" / cid
        cfg = json.loads((cdir / "frozen_config.json").read_text(encoding="utf-8"))
        hs = json.loads((cdir / "heldout_summary.json").read_text(encoding="utf-8"))
        case_meta[cid] = {"entry": c, "cfg": cfg, "hs": hs}

    # Load Track 1 (supports both 90-case eff_none_unbounded layout and legacy layout)
    t1: dict[str, dict[str, tuple[Path, dict[str, Any]]]] = {c: {} for c in ("C11", "C10", "C01", "C00")}
    cells_root = args.run_dir / "cells"
    for cond in ("C11", "C10", "C01", "C00"):
        pats = (
            f"*/*/S0_comp/{cond}/full_context/none/eff_none_unbounded/rep_01/episode_summary.json",
            f"*/*/S0_comp/{cond}/full_context/none/rep_01/episode_summary.json",
        )
        for gpat in pats:
            for p in sorted(cells_root.glob(gpat)):
                ep = json.loads(p.read_text(encoding="utf-8"))
                t1[cond].setdefault(ep["case_id"], (p.parent, ep))

    cids_all = sorted(t1["C11"].keys())
    cids_no_s2 = [cid for cid in cids_all if t1["C11"][cid][1]["case_code"] != "S2"]
    assert len(cids_all) >= 60, f"Expected >=60 Track 1 cases, got {len(cids_all)}"

    out: dict[str, Any] = {"run_dir": str(args.run_dir), "n_track1_cases": len(cids_all)}

    # 1. Paired Wilcoxon & Paired Bootstrap 95% CI
    stat_tests: dict[str, Any] = {}
    for subset_name, cids in ((f"all_{len(cids_all)}", cids_all), (f"excl_S2_{len(cids_no_s2)}", cids_no_s2)):
        sub_res = {}
        for cmp_cond in ("C10", "C01", "C00"):
            pair_res = {}
            for mname, fn in (
                ("score", lambda e: float(e["final_eval"]["optimality_score"])),
                ("delta_pos", lambda e: _dpos(e["final_eval"])),
                ("rec_pct", lambda e: _rec(e["final_eval"]) * 100.0),
            ):
                xs = [fn(t1["C11"][cid][1]) for cid in cids]
                ys = [fn(t1[cmp_cond][cid][1]) for cid in cids]
                pair_res[mname] = {
                    "c11_mean": round(statistics.fmean(xs), 4),
                    f"{cmp_cond.lower()}_mean": round(statistics.fmean(ys), 4),
                    "bootstrap_95ci": _paired_bootstrap_ci(xs, ys),
                    "wilcoxon": _wilcoxon_signed_rank_two_sided(xs, ys),
                }
            sub_res[f"C11_vs_{cmp_cond}"] = pair_res
        stat_tests[subset_name] = sub_res
    out["1_paired_significance"] = stat_tests

    # 2. Active-Edit vs. Untouched-Fallback Safe0% Breakdown
    safe_decomp = {}
    for cond in ("C11", "C10", "C01", "C00"):
        active, untouched = [], []
        for cid in cids_all:
            ep_dir, ep = t1[cond][cid]
            if _is_untouched_fallback(ep_dir, ep):
                untouched.append(ep)
            else:
                active.append(ep)
        all_eps = active + untouched
        safe_decomp[cond] = {
            "total_n": len(all_eps),
            "overall_safe0_pct": round(100.0 * sum(1 for e in all_eps if e["final_eval"].get("safety_pass")) / len(all_eps), 2),
            "active_edit_n": len(active),
            "active_edit_pct": round(100.0 * len(active) / len(all_eps), 1),
            "active_safe0_pct": round(100.0 * sum(1 for e in active if e["final_eval"].get("safety_pass")) / max(1, len(active)), 2),
            "active_rejected_n": sum(1 for e in active if not e["final_eval"].get("valid")),
            "active_valid_safe0_pct": round(
                100.0 * sum(1 for e in active if e["final_eval"].get("valid") and e["final_eval"].get("safety_pass"))
                / max(1, sum(1 for e in active if e["final_eval"].get("valid"))),
                2,
            ),
            "untouched_n": len(untouched),
            "untouched_safe0_pct": round(100.0 * sum(1 for e in untouched if e["final_eval"].get("safety_pass")) / max(1, len(untouched)), 2),
        }
    out["2_recovery_safety_decomposition"] = safe_decomp

    # 3. Prior-Only (C10) < Blind (C00) Forensic Autopsy on S5 & S6
    c10_vs_c00_autopsy = {}
    for sc in ("S5", "S6"):
        sc_cids = [cid for cid in cids_all if t1["C11"][cid][1]["case_code"] == sc]
        comp = {}
        for cond in ("C11", "C10", "C01", "C00"):
            eps = [t1[cond][cid][1] for cid in sc_cids]
            valid_eps = [e for e in eps if e["final_eval"].get("valid") and e["final_eval"].get("j_global_breakdown")]
            j_effs = [float(e["final_eval"]["j_global_breakdown"]["j_eff"]) for e in valid_eps]
            p_guards = [float(e["final_eval"]["j_global_breakdown"]["p_guard"]) for e in valid_eps]
            p_safes = [float(e["final_eval"]["j_global_breakdown"]["p_safe"]) for e in valid_eps]
            j_tots = [float(e["final_eval"]["j_global"]) for e in valid_eps]
            sec_key = "ew_travel_time"
            sec_breaches = sum(
                1 for e in valid_eps
                if any(k.startswith(f"{sec_key} <=") and (not v) for k, v in (e["final_eval"].get("threshold_checks") or {}).items())
            )
            comp[cond] = {
                "n": len(eps),
                "valid_n": len(valid_eps),
                "rec_pct": round(100.0 * statistics.fmean(_rec(e["final_eval"]) for e in eps), 2),
                "score_mean": round(statistics.fmean(float(e["final_eval"]["optimality_score"]) for e in eps), 4),
                "j_eff_mean": round(statistics.fmean(j_effs), 3) if j_effs else None,
                "p_guard_mean": round(statistics.fmean(p_guards), 3) if p_guards else None,
                "p_safe_mean": round(statistics.fmean(p_safes), 3) if p_safes else None,
                "j_global_mean": round(statistics.fmean(j_tots), 3) if j_tots else None,
                "ew_guardrail_breaches": sec_breaches,
            }
        c10_vs_c00_autopsy[sc] = comp
    out["3_partial_guidance_trap_S5_S6"] = c10_vs_c00_autopsy

    # 4. Equal-Weight 7-City City-Macro Average on test_eval
    test_cities = sorted({case_meta[cid]["entry"]["city"] for cid in cids_all if case_meta[cid]["entry"]["split"] == "test_eval"})
    city_macro = {}
    for cond in ("C11", "C10", "C01", "C00"):
        per_city = {}
        for city in test_cities:
            ccids = [cid for cid in cids_all if case_meta[cid]["entry"]["city"] == city]
            eps = [t1[cond][cid][1] for cid in ccids]
            per_city[city] = {
                "n": len(eps),
                "score": round(statistics.fmean(float(e["final_eval"]["optimality_score"]) for e in eps), 4),
                "rec_pct": round(100.0 * statistics.fmean(_rec(e["final_eval"]) for e in eps), 2),
                "pass_pct": round(100.0 * statistics.fmean(1.0 if e["final_eval"].get("recovery") else 0.0 for e in eps), 2),
            }
        city_macro[cond] = {
            "city_macro_score": round(statistics.fmean(v["score"] for v in per_city.values()), 4),
            "city_macro_rec_pct": round(statistics.fmean(v["rec_pct"] for v in per_city.values()), 2),
            "city_macro_pass_pct": round(statistics.fmean(v["pass_pct"] for v in per_city.values()), 2),
            "per_city": per_city,
        }
    out["4_city_macro_test_eval_7cities"] = city_macro

    # 5. J_global +/-50% Sensitivity Audit across all 240 Track 1 episodes
    perturb_configs = [
        ("baseline", 1.0, 1.0, 1.0),
        ("alpha_tt_minus50", 0.5, 1.0, 1.0),
        ("alpha_tt_plus50", 1.5, 1.0, 1.0),
        ("alpha_arr_minus50", 1.0, 0.5, 1.0),
        ("alpha_arr_plus50", 1.0, 1.5, 1.0),
        ("both_alpha_minus50", 0.5, 0.5, 1.0),
        ("both_alpha_plus50", 1.5, 1.5, 1.0),
        ("prim_w_minus25", 1.0, 1.0, 0.75),
        ("prim_w_plus20", 1.0, 1.0, 1.20),
    ]
    def _score_vec(a_tt: float, a_arr: float, pw: float) -> tuple[list[float], dict[str, float], dict[str, float]]:
        vec = []
        cond_scores: dict[str, list[float]] = {c: [] for c in ("C11", "C10", "C01", "C00")}
        cond_recs: dict[str, list[float]] = {c: [] for c in ("C11", "C10", "C01", "C00")}
        for cond in ("C11", "C10", "C01", "C00"):
            for cid in cids_all:
                ep = t1[cond][cid][1]
                fe = ep["final_eval"]
                sc = ep["case_code"]
                cm = case_meta[cid]
                th = cm["cfg"]["thresholds"]
                ss = cm["hs"]["s_star_heldout"]
                ss_m = ss.get("metrics") if isinstance(ss.get("metrics"), dict) else ss
                j_star = _compute_perturbed_j(sc, ss_m, ss.get("safety"), th, 8, a_tt, a_arr, pw)
                dh = cm["hs"]["degradations"]["S0_comp"]["heldout"]
                dh_m = dh.get("metrics") if isinstance(dh.get("metrics"), dict) else dh
                j_s0 = _compute_perturbed_j(sc, dh_m, dh.get("safety"), th, 8, a_tt, a_arr, pw)
                s0_sc = go.compute_optimality_score(j_s0, j_star, valid=True)
                if fe.get("valid") and fe.get("metrics"):
                    j_val = _compute_perturbed_j(sc, fe["metrics"], fe.get("safety"), th, 8, a_tt, a_arr, pw)
                    score = go.compute_optimality_score(j_val, j_star, valid=True)
                else:
                    score = 0.0
                rec_val = max(0.0, min(1.0, (score - s0_sc) / max(1e-6, 1.0 - s0_sc))) * 100.0
                vec.append(score)
                cond_scores[cond].append(score)
                cond_recs[cond].append(rec_val)
        return (
            vec,
            {c: round(statistics.fmean(v), 4) for c, v in cond_scores.items()},
            {c: round(statistics.fmean(v), 2) for c, v in cond_recs.items()},
        )

    base_vec, _, _ = _score_vec(1.0, 1.0, 1.0)
    sens_rows = {}
    for name, att, aarr, pw in perturb_configs:
        vec, csc, crec = _score_vec(att, aarr, pw)
        mono_sc = csc["C11"] > csc["C10"] > csc["C01"] > csc["C00"]
        mono_rec = crec["C11"] > crec["C10"] > crec["C01"] > crec["C00"]
        sens_rows[name] = {
            "spearman_rho_240ep": _spearman_rho(base_vec, vec),
            "cond_score": csc,
            "cond_rec_pct": crec,
            "strict_monotonic_score": mono_sc,
            "strict_monotonic_rec": mono_rec,
        }
    out["5_j_global_sensitivity"] = sens_rows

    # 6. 1.2-Clipping Rate, Unclipped Median/IQR, and 16k Crossing Distribution
    clip_and_ctx = {}
    for cond in ("C11", "C10", "C01", "C00"):
        unclipped = []
        clipped_n = 0
        exceed_16k = 0
        first_16k_steps = []
        peaks = []
        for cid in cids_all:
            ep_dir, ep = t1[cond][cid]
            fe = ep["final_eval"]
            sc = float(fe["optimality_score"])
            if sc >= 1.1999:
                clipped_n += 1
            if fe.get("valid") and fe.get("j_global") and fe["j_global"] > 0:
                j_star = float(case_meta[cid]["hs"]["s_star_heldout"]["j_global"])
                unclipped.append(j_star / float(fe["j_global"]))
            else:
                unclipped.append(0.0)
            pk = int((ep.get("context_metrics") or {}).get("peak_working_tokens", 0))
            peaks.append(pk)
            if pk > 16000:
                exceed_16k += 1
            # Inspect step files for first >16k step
            first_st = None
            for sp in sorted((ep_dir / "steps").glob("step_*.json")):
                sr = json.loads(sp.read_text(encoding="utf-8"))
                est = int((sr.get("context_meta") or {}).get("est_tokens", 0))
                if est > 16000:
                    first_st = int(sr.get("step", 0))
                    break
            if first_st is not None:
                first_16k_steps.append(first_st)
        su = sorted(unclipped)
        q25 = su[len(su) // 4]
        q50 = statistics.median(su)
        q75 = su[(3 * len(su)) // 4]
        clip_and_ctx[cond] = {
            "clip_1p2_count": clipped_n,
            "clip_1p2_pct": round(100.0 * clipped_n / len(cids_all), 2),
            "unclipped_median": round(q50, 4),
            "unclipped_iqr": [round(q25, 4), round(q75, 4)],
            "peak_tok_mean": round(statistics.fmean(peaks), 1),
            "exceed_16k_count": exceed_16k,
            "exceed_16k_pct": round(100.0 * exceed_16k / len(cids_all), 1),
            "first_exceed_16k_median_step": round(statistics.median(first_16k_steps), 1) if first_16k_steps else None,
        }
    out["6_clipping_and_16k_pressure"] = clip_and_ctx

    # 7. Vendor-Agnostic Det-PrefixReuse% vs Live API-Cache% across Track 2 & Track 3
    prefix_table = {}
    for label, glob_pat, split_filter in (
        ("T2_full_context", "*/*/S0_comp/C11/full_context/none/*rep_01/episode_summary.json", None),
        ("T2_sliding_window", "*/*/S0_comp/C11/sliding_window/none/*rep_01/episode_summary.json", None),
        ("T2_compaction", "*/*/S0_comp/C11/compaction/none/*rep_01/episode_summary.json", None),
        ("T2_offloading", "*/*/S0_comp/C11/offloading/none/*rep_01/episode_summary.json", None),
        ("T2_clm", "*/*/S0_comp/C11/clm/none/*rep_01/episode_summary.json", None),
        ("T3_Base_CLM", "*/*/S0_comp/C11/clm/none/*rep_01/episode_summary.json", "test_eval"),
        ("T3_CLM_plus_KB", "*/*/S0_comp/C11/clm/retrieve*/*rep_01/episode_summary.json", "test_eval"),
        ("T3_CLM_PSC_no_KB", "*/*/S0_comp/C11/clm_psc/none/*rep_01/episode_summary.json", "test_eval"),
        ("T3_CLM_PSC_plus_KB", "*/*/S0_comp/C11/clm_psc/retrieve*/*rep_01/episode_summary.json", "test_eval"),
    ):
        eps = []
        for p in sorted(cells_root.glob(glob_pat)):
            ep = json.loads(p.read_text(encoding="utf-8"))
            if split_filter and ep.get("split") != split_filter:
                continue
            eps.append(ep)
        if not eps:
            continue
        det_pref = statistics.fmean(float(e["context_metrics"].get("mean_prefix_reuse_ratio", 0.0)) for e in eps) * 100.0
        pt = sum(int(e["efficiency"]["prompt_tokens"]) for e in eps)
        ct = sum(int(e["efficiency"].get("cached_tokens", 0)) for e in eps)
        prefix_table[label] = {
            "n": len(eps),
            "det_prefix_reuse_pct": round(det_pref, 2),
            "api_cache_hit_pct": round(100.0 * ct / max(1, pt), 2),
            "cost_usd": round(sum(float(e["efficiency"]["api_cost_usd"]) for e in eps), 3),
        }
    out["7_dual_prefix_metrics"] = prefix_table

    # 8. Stage 4 Local Interior-Peak Audit across all cases
    s4_diag = {"total_cases": len(case_meta), "has_near_opt_diag": 0, "ends_strictly_worse_count": 0, "gaps_pct": []}
    for cid, cm in case_meta.items():
        nod = cm["hs"].get("near_optimality_diagnostics")
        if isinstance(nod, dict):
            s4_diag["has_near_opt_diag"] += 1
            if nod.get("ends_strictly_worse"):
                s4_diag["ends_strictly_worse_count"] += 1
            if isinstance(nod.get("gap_to_best_pct"), (int, float)):
                s4_diag["gaps_pct"].append(float(nod["gap_to_best_pct"]))
    s4_diag["gap_to_best_median_pct"] = round(statistics.median(s4_diag["gaps_pct"]), 3) if s4_diag["gaps_pct"] else None
    s4_diag["gap_to_best_max_pct"] = round(max(s4_diag["gaps_pct"]), 3) if s4_diag["gaps_pct"] else None
    del s4_diag["gaps_pct"]
    out["8_stage4_local_peak_audit"] = s4_diag

    # Save JSON + concise Markdown summary
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "zero_rerun_paper_stats.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    n_tot = len(cids_all)
    lines = ["# Zero-Rerun Statistical Summary (OpenAction-Traffic)\n"]
    lines.append(f"## 1. Paired Wilcoxon & 10,000-Bootstrap 95% CI (Track 1, n={n_tot} & excl. S2 n={len(cids_no_s2)})")
    for sub in stat_tests:
        lines.append(f"### `{sub}`")
        lines.append("| Pair | Metric | C11 | Other | Mean Diff [95% CI] | Wilcoxon p (two-sided) |")
        lines.append("|---|---|---:|---:|---:|---:|")
        for pair, pr in stat_tests[sub].items():
            for mk in ("score", "delta_pos", "rec_pct"):
                r = pr[mk]
                ci = r["bootstrap_95ci"]
                w = r["wilcoxon"]
                other_k = [k for k in r if k.endswith("_mean") and k != "c11_mean"][0]
                lines.append(
                    f"| {pair} | {mk} | {r['c11_mean']:.4f} | {r[other_k]:.4f} | "
                    f"{ci['mean_diff']:+.4f} [{ci['ci_lo']:+.4f}, {ci['ci_hi']:+.4f}] | `{w['p_two_sided']}` |"
                )
    lines.append("\n## 2. Recovery-Safety Trade-Off Decomposition (Active Edits vs. Untouched Fallback)")
    lines.append("| Cond | Overall Safe0% | Active Edits | Active Safe0% | Active Valid Safe0% | Untouched | Untouched Safe0% |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for cond, r in safe_decomp.items():
        lines.append(
            f"| {cond} | {r['overall_safe0_pct']:.1f}% | {r['active_edit_n']}/{n_tot} ({r['active_edit_pct']:.1f}%) | "
            f"{r['active_safe0_pct']:.1f}% | {r['active_valid_safe0_pct']:.1f}% | {r['untouched_n']}/{n_tot} | {r['untouched_safe0_pct']:.1f}% |"
        )
    lines.append("\n## 3. Partial-Guidance Trap Autopsy (S5 & S6: C10 vs. C00)")
    for sc in ("S5", "S6"):
        lines.append(f"### `{sc}`")
        lines.append("| Cond | Valid | Rec% | Score | J_eff | P_guard | P_safe | J_global | EW Guardrail Breaches |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for cond, r in c10_vs_c00_autopsy[sc].items():
            lines.append(
                f"| {cond} | {r['valid_n']}/{r['n']} | {r['rec_pct']:.1f}% | {r['score_mean']:.3f} | "
                f"{r['j_eff_mean']} | {r['p_guard_mean']} | {r['p_safe_mean']} | {r['j_global_mean']} | {r['ew_guardrail_breaches']} |"
            )
    lines.append(f"\n## 4. Equal-Weight {len(test_cities)}-City Macro Average (Unseen `test_eval`)")
    lines.append("| Cond | City-Macro Score | City-Macro Rec% | City-Macro Pass% |")
    lines.append("|---|---:|---:|---:|")
    for cond, r in city_macro.items():
        lines.append(f"| {cond} | {r['city_macro_score']:.4f} | {r['city_macro_rec_pct']:.2f}% | {r['city_macro_pass_pct']:.2f}% |")
    lines.append(f"\n## 5. J_global +/-50% Sensitivity ({n_tot * 4} Track 1 Episodes)")
    lines.append("| Perturbation | Spearman rho | C11>C10>C01>C00 (Score) | C11>C10>C01>C00 (Rec%) | Rec% (C11/C10/C01/C00) |")
    lines.append("|---|---:|---:|---:|---|")
    for name, r in sens_rows.items():
        cr = r["cond_rec_pct"]
        lines.append(
            f"| {name} | {r['spearman_rho_240ep']:.5f} | {r['strict_monotonic_score']} | {r['strict_monotonic_rec']} | "
            f"{cr['C11']:.1f} / {cr['C10']:.1f} / {cr['C01']:.1f} / {cr['C00']:.1f} |"
        )
    lines.append("\n## 6. 1.2-Clipping, Unclipped Median/IQR & 16k Crossing Pressure")
    lines.append("| Cond | Clip 1.2 | Unclipped Median [IQR] | PeakTok Mean | >16k Share | Median 1st >16k Step |")
    lines.append("|---|---:|---|---:|---:|---:|")
    for cond, r in clip_and_ctx.items():
        lines.append(
            f"| {cond} | {r['clip_1p2_count']}/{n_tot} ({r['clip_1p2_pct']:.1f}%) | "
            f"{r['unclipped_median']:.3f} [{r['unclipped_iqr'][0]:.3f}, {r['unclipped_iqr'][1]:.3f}] | "
            f"{r['peak_tok_mean']:.0f} | {r['exceed_16k_count']}/60 ({r['exceed_16k_pct']:.1f}%) | {r['first_exceed_16k_median_step']} |"
        )
    lines.append("\n## 7. Dual Prefix Reuse Metrics (Vendor-Agnostic Det-PrefixReuse% vs Live API-Cache%)")
    lines.append("| Arm | n | Det-PrefixReuse% | API-Cache% | Cost ($) |")
    lines.append("|---|---:|---:|---:|---:|")
    for label, r in prefix_table.items():
        lines.append(f"| {label} | {r['n']} | {r['det_prefix_reuse_pct']:.2f}% | {r['api_cache_hit_pct']:.2f}% | {r['cost_usd']:.3f} |")

    md_path = args.out_dir / "zero_rerun_paper_stats.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
