# -*- coding: utf-8 -*-
"""Run all 90 cases x 3 degradation baselines = 270 starting strategies on calibration[:2]
seeds via sumo_worker.py to:
  1. End-to-end verify all 270 starter scripts simulate cleanly (SIMULATED).
  2. Cache exact M=1 contract telemetry AND M=0 raw roadside sensor telemetry
     strictly from calibration seeds (zero validation/heldout leakage).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.global_objective import compute_j_global
from traffic_opt.eval_harness.sumo_worker import evaluate_strategy, load_case_bundle

MANIFEST_PATH = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_suite_manifest.json"
CACHE_DIR = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_package" / "cal_baseline_cache"
WORK_DIR = WORKSPACE / "traffic_opt" / "work" / "cal_baseline_runs"
DEGS = ("S0_comp", "S0_dom", "S0_param")


def _aggregate_cal(case_code: str, bundle: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows or any(r.get("status") != "SIMULATED" for r in rows):
        errs = []
        for r in rows:
            errs.extend(r.get("errors") or [])
        return {"status": "REJECTED", "valid": False, "errors": errs[:5]}
    cfg = bundle["config"]
    spec = bundle["spec"]
    th = cfg["thresholds"]
    pri_vals = [float(r["primary_metric_value"]) for r in rows]
    pri_mean = statistics.fmean(pri_vals)
    metric_keys = list(rows[0]["metrics"].keys())
    mean_metrics = {k: round(statistics.fmean(float(r["metrics"][k]) for r in rows), 4) for k in metric_keys}
    saf = {
        k: sum(int(r["safety"][k]) for r in rows)
        for k in ("teleports", "collisions", "emergency_stops", "emergency_braking")
    }
    saf_ok = all(v == 0 for v in saf.values())
    checks: dict[str, bool] = {"safety_zero": saf_ok}
    for tk, tv in th.items():
        if tk.startswith("max_"):
            mk = tk[4:]
            if mk in mean_metrics:
                checks[f"{mk} <= {tv}"] = mean_metrics[mk] <= float(tv)
        elif tk.startswith("min_"):
            mk = tk[4:]
            if mk in mean_metrics:
                checks[f"{mk} >= {tv}"] = mean_metrics[mk] >= float(tv)
    jg = compute_j_global(case_code, mean_metrics, saf, th, n_seeds=len(rows))
    return {
        "status": "SIMULATED",
        "valid": True,
        "case_code": case_code,
        "case_id": spec.case_id,
        "seeds": [int(r["seed"]) for r in rows],
        "primary_metric_name": spec.primary_metric,
        "primary_metric_value": round(pri_mean, 4),
        "primary_threshold": float(rows[0]["primary_threshold"]),
        "j_global": jg["j_global"],
        "j_global_breakdown": jg,
        "metrics": mean_metrics,
        "safety": saf,
        "safety_pass": saf_ok,
        "thresholds_pass": all(checks.values()),
        "threshold_checks": checks,
        "diagnostics": rows[0]["diagnostics"],
        "raw_sensor_telemetry": rows[0]["raw_sensor_telemetry"],
        "wall_seconds": round(sum(float(r.get("wall_seconds") or 0) for r in rows), 2),
    }


def _eval_one_task(case_code: str, case_id: str, deg: str, n_cal: int) -> tuple[str, dict[str, Any]]:
    cdir = WORKSPACE / "traffic_opt" / "cases" / case_id
    out_p = CACHE_DIR / f"{case_id}__{deg}.json"
    if out_p.is_file():
        cached = json.loads(out_p.read_text(encoding="utf-8"))
        if cached.get("status") == "SIMULATED" and len(cached.get("seeds") or []) == n_cal:
            return f"{case_id}__{deg}", cached

    bundle = load_case_bundle(case_code, case_dir=cdir)
    cal_seeds = list(bundle["seeds"]["calibration"][:n_cal])
    code = (cdir / "degradation_baselines" / f"{deg}.py").read_text(encoding="utf-8")
    sv = "S0_comp" if (case_code == "S2" and deg == "S0_comp") else None
    rows = []
    for sd in cal_seeds:
        wd = WORK_DIR / f"{case_id}__{deg}" / f"s_{sd}"
        r = evaluate_strategy(case_code, code, int(sd), wd, case_dir=cdir, starting_variant=sv)
        rows.append(r)
        if r.get("status") != "SIMULATED":
            break
    agg = _aggregate_cal(case_code, bundle, rows)
    agg["starting_variant"] = sv or "default"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(agg, ensure_ascii=False, indent=2), encoding="utf-8")
    return f"{case_id}__{deg}", agg


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-cal", type=int, default=2)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args(argv)

    suite = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tasks = [(c["case_code"], c["case_id"], d) for c in suite["cases"] for d in DEGS]
    t0 = time.monotonic()
    ok = 0
    fails = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(_eval_one_task, sc, cid, d, args.n_cal): (sc, cid, d) for sc, cid, d in tasks}
        done_n = 0
        for fut in as_completed(futs):
            done_n += 1
            key, agg = fut.result()
            if agg.get("status") == "SIMULATED":
                ok += 1
            else:
                fails.append((key, agg.get("errors")))
            if done_n % 30 == 0 or done_n == len(tasks):
                print(f"  [{done_n:3d}/{len(tasks)}] ok={ok} fails={len(fails)} elapsed={time.monotonic()-t0:.1f}s", flush=True)

    print(f"\nCalibration baseline collection done: {ok}/{len(tasks)} SIMULATED, {len(fails)} FAILED ({time.monotonic()-t0:.1f}s)", flush=True)
    for k, e in fails[:10]:
        print(f"  [FAIL] {k}: {e}", flush=True)
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
