# -*- coding: utf-8 -*-
"""Read-only 8-Gate Master Verifier for OpenAction-Traffic synthesized and anchor cases (S1-S6).

Enforces all 8 acceptance gates (G1-G8):
  G1. Real-network provenance & required artifacts present
  G2. Disjoint 3-partition seeds (calibration / validation / heldout, each >= 8 seeds)
  G3. Reference S* passes all thresholds across cal/val/heldout with zero safety incidents
  G4. Reference S* interior near-optimality (gap <= 2%)
  G5. Baseline S0 genuinely fails on val & heldout with required degradation gap
  G6. Anti-shortcut / static-ablation falsification passes
  G7. End-to-end sumo_worker verification on S0 (no-op) and S* (reference_strategy.py)
  G8. Zero-leakage & metadata hygiene audit (single-program starting.tll.xml, neutral detector IDs, zero XML comments/host paths)

Usage:
  python traffic_opt/synthesis/verify_case.py --case S4 --case-dir traffic_opt/cases/<case_id>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.global_objective import (
    OBJECTIVE_VERSION,
    compute_j_global,
    compute_optimality_score,
)
from traffic_opt.eval_harness.sumo_worker import evaluate_strategy, load_case_bundle

NOOP_STRATEGY = """
def build(ctx):
    pass

class Controller:
    def __init__(self, env):
        self.env = env
    def step(self, t):
        pass
"""


def _safety_total(saf: dict[str, Any] | None) -> int:
    if not isinstance(saf, dict):
        return -1
    return sum(int(saf.get(k, 0) or 0) for k in ("teleports", "collisions", "emergency_stops", "emergency_braking"))


def _block_valid(blk: Any) -> bool:
    """A summary block is valid if it simulated successfully and contains non-empty metrics."""
    if not isinstance(blk, dict):
        return False
    if blk.get("status") not in (None, "SIMULATED"):
        return False
    if isinstance(blk.get("metrics"), dict) and blk["metrics"]:
        return True
    return any(k.endswith("_mean") for k in blk)


def _check_thresholds(block: dict[str, Any], th: dict[str, Any]) -> tuple[bool, dict[str, bool]]:
    checks: dict[str, bool] = {"safety_zero": _safety_total(block.get("safety")) == 0}
    src = block.get("metrics") if isinstance(block.get("metrics"), dict) else block
    for tk, tv in th.items():
        tv_f = float(tv)
        if tk.startswith("max_"):
            mk = tk[4:]
            val = src.get(f"{mk}_mean", src.get(mk))
            if val is not None:
                checks[f"{mk}<={tv_f}"] = float(val) <= tv_f
        elif tk.startswith("min_"):
            mk = tk[4:]
            val = src.get(f"{mk}_mean", src.get(mk))
            if val is not None:
                checks[f"{mk}>={tv_f}"] = float(val) >= tv_f
    return all(checks.values()), checks


def verify_case(
    case_code: str,
    case_dir: Path,
    *,
    strict_batch: bool = True,
    run_worker_smoke: bool = True,
    smoke_work_root: Path | None = None,
) -> dict[str, Any]:
    case_dir = Path(case_dir).resolve()
    art = case_dir / "artifacts"
    gates: dict[str, dict[str, Any]] = {}

    # G1: Required files & provenance
    g1_errs: list[str] = []
    cfg_p = case_dir / "frozen_config.json"
    hs_p = case_dir / "heldout_summary.json"
    for p in (cfg_p, hs_p, art / "demand_qcrit.rou.xml"):
        if not p.is_file():
            g1_errs.append(f"Missing required file: {p.name}")
    if case_code == "S4":
        for fn in ("base_network.net.xml", "S0_comp.net.xml", "S0_comp.tll.xml", "S_star.net.xml", "S_star.tll.xml"):
            if not (art / fn).is_file():
                g1_errs.append(f"Missing S4 artifact: {fn}")
    else:
        if not (art / "network.net.xml").is_file():
            g1_errs.append("Missing artifacts/network.net.xml")
    if case_code in ("S5", "S6") and not (art / "starting.tll.xml").is_file():
        g1_errs.append("Missing artifacts/starting.tll.xml")
    if case_code == "S6" and not (art / "downstream_and_detectors.add.xml").is_file():
        g1_errs.append("Missing artifacts/downstream_and_detectors.add.xml")

    if g1_errs:
        gates["G1_artifacts"] = {"pass": False, "errors": g1_errs}
        return {"case_code": case_code, "case_dir": f"traffic_opt/cases/{cfg.get('case_id', case_dir.name)}", "accepted": False, "gates": gates}

    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    hs = json.loads(hs_p.read_text(encoding="utf-8"))
    th = cfg.get("thresholds") or {}
    gates["G1_artifacts"] = {
        "pass": True,
        "case_id": cfg.get("case_id", case_dir.name),
        "source_network": cfg.get("source_network_relative") or cfg.get("network_id"),
        "objective_version": hs.get("objective_version"),
    }

    # G2: Disjoint 3-partition seeds (>=8 each)
    seeds = cfg.get("seeds") or {}
    g2_errs: list[str] = []
    sets: dict[str, set[int]] = {}
    for part in ("calibration", "validation", "heldout"):
        arr = seeds.get(part)
        if not isinstance(arr, list) or len(arr) < 8:
            g2_errs.append(f"seeds.{part} must have >= 8 seeds (got {len(arr) if isinstance(arr, list) else None})")
            sets[part] = set()
        else:
            sets[part] = set(int(x) for x in arr)
            if len(sets[part]) != len(arr):
                g2_errs.append(f"Duplicate seeds inside seeds.{part}")
    for a, b in (("calibration", "validation"), ("calibration", "heldout"), ("validation", "heldout")):
        ov = sets[a] & sets[b]
        if ov:
            g2_errs.append(f"Seed overlap between {a} and {b}: {sorted(ov)}")
    gates["G2_disjoint_seeds"] = {"pass": not g2_errs, "errors": g2_errs}

    # G3: S* passes all 3 partitions with zero safety
    g3_errs: list[str] = []
    sstar_summary: dict[str, Any] = {}
    for part_k, seed_k in (("s_star_cal", "calibration"), ("s_star_val", "validation"), ("s_star_heldout", "heldout")):
        blk = hs.get(part_k)
        if not isinstance(blk, dict):
            g3_errs.append(f"Missing {part_k} in heldout_summary.json")
            continue
        ok, chks = _check_thresholds(blk, th)
        saf_n = _safety_total(blk.get("safety"))
        jg = compute_j_global(case_code, blk, blk.get("safety"), th, n_seeds=max(1, len(seeds.get(seed_k) or [1])))
        sstar_summary[part_k] = {"pass": ok, "j_global": jg["j_global"], "safety_total": saf_n}
        if not ok:
            failed_k = [k for k, v in chks.items() if not v]
            g3_errs.append(f"{part_k} failed checks: {failed_k}")
        if saf_n != 0:
            g3_errs.append(f"{part_k} has non-zero safety events: {blk.get('safety')}")
    gates["G3_s_star_pass_zero_safety"] = {"pass": not g3_errs, "summary": sstar_summary, "errors": g3_errs}

    # G4: Interior near-optimality diagnostics
    diag = hs.get("near_optimality_diagnostics") or cfg.get("near_optimality_diagnostics")
    g4_errs: list[str] = []
    if isinstance(diag, dict):
        gap_pct = float(diag.get("gap_to_best_pct", 0.0))
        if gap_pct > 2.0:
            g4_errs.append(f"S* gap_to_best_pct={gap_pct:.2f}% > 2.0%")
        if diag.get("ends_strictly_worse") is False:
            g4_errs.append("Local scan ends are not strictly worse than S*")
    elif strict_batch:
        g4_errs.append("Missing near_optimality_diagnostics for batch-synthesized case")
    gates["G4_interior_near_optimal"] = {"pass": not g4_errs, "has_diagnostics": isinstance(diag, dict), "errors": g4_errs}

    # G5: S0 genuinely fails on val & heldout with sufficient gap
    g5_errs: list[str] = []
    if case_code == "S3":
        max_s0_score = 0.80
    elif case_code == "S1":
        max_s0_score = 0.75
    elif case_code == "S2" and (cfg.get("topology") or {}).get("opposing_lane_statically_removed"):
        # Static lane-transfer S2: the cut/transfer changes the reachable gap slightly.
        max_s0_score = 0.75
    else:
        max_s0_score = 0.72
    s0_scores: dict[str, float] = {}
    for part_s0, part_ss, seed_k in (
        ("s0_val", "s_star_val", "validation"),
        ("s0_heldout", "s_star_heldout", "heldout"),
    ):
        b0 = hs.get(part_s0)
        bs = hs.get(part_ss)
        if not _block_valid(b0) or not _block_valid(bs):
            g5_errs.append(f"Invalid or missing {part_s0}/{part_ss} (status={b0.get('status') if isinstance(b0, dict) else 'missing'})")
            continue
        ok0, _ = _check_thresholds(b0, th)
        if ok0:
            g5_errs.append(f"{part_s0} unexpectedly passed thresholds (no optimization needed)")
        n_sd = max(1, len(seeds.get(seed_k) or [1]))
        jg0 = compute_j_global(case_code, b0, b0.get("safety"), th, n_seeds=n_sd)["j_global"]
        jgs = compute_j_global(case_code, bs, bs.get("safety"), th, n_seeds=n_sd)["j_global"]
        sc0 = compute_optimality_score(jg0, jgs, valid=True)
        s0_scores[part_s0] = sc0
        if sc0 > max_s0_score:
            g5_errs.append(f"{part_s0} Score(S0)={sc0:.4f} > {max_s0_score:.2f} (insufficient degradation gap)")
    gates["G5_s0_failure_and_gap"] = {"pass": not g5_errs, "s0_scores": s0_scores, "max_allowed": max_s0_score, "errors": g5_errs}

    # G6: Anti-shortcut / static ablation falsification
    g6_errs: list[str] = []
    anti = hs.get("anti_shortcut_checks") or hs.get("anti_shortcut")
    if isinstance(anti, dict) and anti:
        ss_h = hs.get("s_star_heldout") or {}
        jgs_h = compute_j_global(case_code, ss_h, ss_h.get("safety"), th, n_seeds=max(1, len(seeds.get("heldout") or [1])))["j_global"]
        for label, blk in anti.items():
            if not isinstance(blk, dict):
                continue
            if not _block_valid(blk):
                g6_errs.append(f"Anti-shortcut '{label}' did not simulate successfully (status={blk.get('status')})")
                continue
            ok_a, _ = _check_thresholds(blk, th)
            jga = compute_j_global(case_code, blk, blk.get("safety"), th, n_seeds=max(1, len(seeds.get("heldout") or [1])))["j_global"]
            if ok_a:
                g6_errs.append(f"Anti-shortcut '{label}' unexpectedly passed thresholds")
            if jga <= jgs_h:
                g6_errs.append(f"Anti-shortcut '{label}' beat S* on J_global ({jga:.4f} <= {jgs_h:.4f})")
    else:
        # Backward-compat keys on 6 canonical anchors
        legacy_keys = [k for k in ("shortcut_all_day_heldout", "shortcut_permanent_heldout", "best_static_ns38_heldout") if k in hs]
        if legacy_keys:
            for lk in legacy_keys:
                ok_a, _ = _check_thresholds(hs[lk], th)
                if ok_a:
                    g6_errs.append(f"Legacy shortcut '{lk}' unexpectedly passed thresholds")
        elif strict_batch and case_code in ("S2", "S3", "S4", "S5", "S6") and not (
            case_code == "S2" and (cfg.get("topology") or {}).get("opposing_lane_statically_removed")
        ):
            g6_errs.append(f"Missing anti_shortcut falsification evidence for {case_code}")
    gates["G6_anti_shortcut"] = {"pass": not g6_errs, "errors": g6_errs}

    # G7: End-to-end sumo_worker verification
    g7_errs: list[str] = []
    g7_info: dict[str, Any] = {}
    if run_worker_smoke:
        wroot = (smoke_work_root or (WORKSPACE / "traffic_opt" / "work" / "verifier_smoke")) / cfg.get("case_id", case_dir.name)
        cal_sd = int(seeds["calibration"][0])
        hold_sd = int(seeds["heldout"][0])
        s0_variant = "S0_comp" if (case_code == "S2" and (art / "network_noborrow.net.xml").is_file()) else None
        r_s0 = evaluate_strategy(
            case_code, NOOP_STRATEGY, hold_sd, wroot / f"s0_{hold_sd}",
            case_dir=case_dir, starting_variant=s0_variant,
        )
        g7_info["s0_heldout0"] = {
            "status": r_s0.get("status"),
            "j_global": r_s0.get("j_global"),
            "pass": r_s0.get("thresholds_pass"),
            "starting_variant": s0_variant or "default",
        }
        if r_s0.get("status") != "SIMULATED":
            g7_errs.append(f"sumo_worker S0 failed: {r_s0.get('errors')}")
        elif r_s0.get("thresholds_pass"):
            g7_errs.append("sumo_worker S0 unexpectedly passed on heldout[0]")

        ref_code_p = case_dir / "reference_strategy.py"
        if ref_code_p.is_file():
            ref_code = ref_code_p.read_text(encoding="utf-8")
            for tag, sd in (("cal0", cal_sd), ("hold0", hold_sd)):
                r_ss = evaluate_strategy(case_code, ref_code, sd, wroot / f"sstar_{tag}_{sd}", case_dir=case_dir)
                g7_info[f"sstar_{tag}"] = {
                    "status": r_ss.get("status"),
                    "j_global": r_ss.get("j_global"),
                    "pass": r_ss.get("thresholds_pass"),
                    "safety_total": _safety_total(r_ss.get("safety")),
                }
                if r_ss.get("status") != "SIMULATED":
                    g7_errs.append(f"sumo_worker S* {tag} failed: {r_ss.get('errors')}")
                elif not r_ss.get("thresholds_pass") or _safety_total(r_ss.get("safety")) != 0:
                    g7_errs.append(f"sumo_worker S* {tag} failed thresholds/safety: checks={r_ss.get('threshold_checks')} saf={r_ss.get('safety')}")
        elif strict_batch:
            g7_errs.append("Missing reference_strategy.py for end-to-end sumo_worker verification")
    gates["G7_sumo_worker_e2e"] = {"pass": not g7_errs, "info": g7_info, "errors": g7_errs}

    # G8: Zero-leakage audit
    g8_errs: list[str] = []
    cfg_raw = cfg_p.read_text(encoding="utf-8")
    for xp in sorted(art.rglob("*.xml")):
        if "<!--" in xp.read_text(encoding="utf-8", errors="ignore"):
            g8_errs.append(f"XML comment left in {xp.name}")
    if re.search(r"[A-Za-z]:\\\\|/(?:Users|home)/|[\u4e00-\u9fff]", cfg_raw):
        g8_errs.append("Host absolute Windows path leaked in frozen_config.json")
    if case_code in ("S5", "S6"):
        st_tll = ET.parse(art / "starting.tll.xml").getroot()
        tls_counts: dict[str, int] = {}
        for tl in st_tll.findall("tlLogic"):
            tid = tl.get("id", "")
            tls_counts[tid] = tls_counts.get(tid, 0) + 1
        for tid, cnt in tls_counts.items():
            if cnt != 1:
                g8_errs.append(f"starting.tll.xml leaks multiple programs ({cnt}) for TLS {tid}")
    if case_code == "S6":
        dn_add = ET.parse(art / "downstream_and_detectors.add.xml").getroot()
        det_ids = [d.get("id", "") for d in dn_add.findall("laneAreaDetector")]
        if not det_ids:
            g8_errs.append("S6 downstream_and_detectors.add.xml has zero laneAreaDetector entries")
        for did in det_ids:
            if "spill" in did.lower() or "gate" in did.lower():
                g8_errs.append(f"Non-neutral S6 detector ID leaks strategy/state: {did}")
    if hs.get("objective_version") != OBJECTIVE_VERSION:
        g8_errs.append(f"objective_version={hs.get('objective_version')!r} != {OBJECTIVE_VERSION!r}")
    gates["G8_zero_leakage"] = {"pass": not g8_errs, "errors": g8_errs}

    accepted = all(g["pass"] for g in gates.values())
    return {
        "case_code": case_code,
        "case_id": cfg.get("case_id", case_dir.name),
        "case_dir": f"traffic_opt/cases/{cfg.get('case_id', case_dir.name)}",
        "objective_version": OBJECTIVE_VERSION,
        "strict_batch": strict_batch,
        "accepted": accepted,
        "gates": gates,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", choices=("S1", "S2", "S3", "S4", "S5", "S6"), required=True)
    ap.add_argument("--case-dir", required=True)
    ap.add_argument("--legacy-anchor", action="store_true", help="Relax batch-only fields (diagnostics/ref script) for auditing existing 6 anchors.")
    ap.add_argument("--no-worker-smoke", action="store_true")
    ap.add_argument("--write-report", action="store_true")
    args = ap.parse_args()
    rep = verify_case(
        args.case,
        Path(args.case_dir),
        strict_batch=not args.legacy_anchor,
        run_worker_smoke=not args.no_worker_smoke,
    )
    if args.write_report:
        out_p = Path(args.case_dir) / "acceptance_report.json"
        out_p.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
