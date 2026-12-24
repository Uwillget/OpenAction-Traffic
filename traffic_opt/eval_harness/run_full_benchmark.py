# -*- coding: utf-8 -*-
"""Unified Deduplicating Full Benchmark Orchestrator for OpenAction-Traffic (openaction-traffic/1.0).

Frozen Option-A Protocol (90 real-city OSM maps, 17 cities, 270 tasks, 18 train_kb / 72 unseen test_eval):
  - Track 1   (T1)  : 90 maps x 4 masks (C11/C10/C01/C00), full_context, S0_comp, T=30, eff=none   = 360 logical (360 new)
  - Track 1-B (T1B) : 18 stratified unseen x 3 degs (S0_comp/dom/param), C11, full, T=30, eff=none =  54 logical ( 36 new)
  - Track 2   (T2)  : 90 maps x 5 canonical CLM modes, C11, 16k budget, S0_comp, T=30, eff=none    = 450 logical (360 new)
  - Track 2-B (T2B) : 18 stratified unseen x 3 modes (full/clm/clm_psc), C00, 16k, T=30, eff=none  =  54 logical ( 36 new)
  - Track 3   (T3)  : 72 unseen test_eval x 2x2 {clm, clm_psc} x {No-KB, KB-L2}, C11, 16k, T=30    = 288 logical (216 new)
  ------------------------------------------------------------------------------------------------------------------------
  MAIN MATRIX (--tracks main) : 1,206 logical cells -> 198 shared reused -> 1,008 unique episodes/model!

  - Track 2-C (T2C) : 18 stratified unseen x 2x2 {none@16k, medium@65k} x {full, clm_psc@32k}, C11 =  72 logical ( 54 new)
  - Track 3-B (T3B) : 18 stratified unseen x {No-KB, L1, L2, L3}, clm_psc@16k, C11, T=30, eff=none =  72 logical ( 36 new)
  ------------------------------------------------------------------------------------------------------------------------
  FULL SUITE  (--tracks all)  : 1,350 logical cells -> 252 shared reused -> 1,098 unique episodes/model!

Every episode runs once at `max_steps=30 --checkpoint-steps 10,20` (yielding @10/@20/@30 learning curves),
JSON mode (`use_native_tools=False`), SSE streaming (`use_stream=True`), generous `max_tokens` (16384 for
`eff=none`, 65536 for `eff=medium`), and 1x zero-step-penalty format retry. Re-running the exact command
safely skips completed cells and resumes seamlessly.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.llm_client import LLMConfig, OpenAICompatClient
from traffic_opt.eval_harness.workspace_harness import (
    BASE_URL_DEFAULT,
    MODEL_DEFAULT,
    PKG_ROOT,
    RUN_ROOT,
    run_workspace_episode,
)

# Fixed, deterministic 18-case stratified unseen test_eval subset (3 per scenario S1-S6:
# 6 anchors + 12 diverse multi-city unseen maps spanning 11 distinct unseen cities across 3 continents).
STRATIFIED_18_CASE_IDS: tuple[str, ...] = (
    # S1 (Bologna, Seoul, Madrid)
    "bologna_pasubio_signal_010",
    "seoul_gangnam_signal_e90_01",
    "madrid_salamanca_signal_e90_01",
    # S2 (Rome, Delmenhorst, Phoenix)
    "roma_marconi_borrow_004",
    "delmenhorst_de_borrow_b048",
    "phoenix_central_borrow_e90_01",
    # S3 (Rome, Barcelona, Toronto)
    "rome_eur_incident_mp01",
    "barcelona_eixample_incident_mp01",
    "toronto_downtown_incident_e90_01",
    # S4 (Shanghai, Munich, Phoenix)
    "lingang_mec76_channel_002",
    "munich_central_channel_e90_01",
    "phoenix_central_channel_e90_01",
    # S5 (Shanghai, Los Angeles, Toronto)
    "lingang_mec97_varlane_002",
    "la_downtown_varlane_e90_01",
    "toronto_downtown_varlane_e90_01",
    # S6 (Shanghai, Berlin, Rome)
    "lingang_mec01_gating_002",
    "berlin_mitte_gating_e90_01",
    "rome_eur_gating_b024",
)

# 6-episode cross-mode sanity slice executed first to verify cache hit rate, speed, and schema
SANITY_6_KEYS: tuple[tuple[str, str, str, str, str, str, str, int], ...] = (
    ("bologna_pasubio_signal_010", "S0_comp", "C11", "full_context", "none",     "none", "none", 16000),
    ("roma_marconi_borrow_004",    "S0_comp", "C11", "clm_psc",      "retrieve", "L2",   "none", 16000),
    ("rome_eur_incident_mp01",     "S0_comp", "C00", "full_context", "none",     "none", "none", 16000),
    ("lingang_mec76_channel_002",  "S0_comp", "C11", "compaction",   "none",     "none", "none", 16000),
    ("lingang_mec97_varlane_002",  "S0_comp", "C11", "clm_psc",      "retrieve", "L2",   "none", 16000),
    ("lingang_mec01_gating_002",   "S0_comp", "C11", "clm",          "none",     "none", "none", 16000),
)

ALL_TRACK_NAMES = ("T1", "T1B", "T2", "T2B", "T3", "T2C", "T3B")
MAIN_TRACK_NAMES = ("T1", "T1B", "T2", "T2B", "T3")


@dataclass(frozen=True)
class CellSpec:
    case_code: str
    case_id: str
    degradation: str
    condition: str
    context_mode: str
    kb_mode: str            # "none" or "retrieve"
    kb_tier: str            # "none", "L1", "L2", "L3"
    reasoning_effort: str   # "none" or "medium"
    context_budget: int     # 16000 (standard) or 32000 (T2C synergy)

    def key(self) -> tuple[str, str, str, str, str, str, str, int]:
        # Canonicalize full_context budget to 16000 since full_context is unbounded
        eff_bud = 16000 if self.context_mode == "full_context" else self.context_budget
        eff_tier = self.kb_tier if self.kb_mode == "retrieve" else "none"
        return (
            self.case_id,
            self.degradation,
            self.condition,
            self.context_mode,
            self.kb_mode,
            eff_tier,
            self.reasoning_effort,
            eff_bud,
        )

    def rel_dir(self) -> Path:
        kb_tag = f"{self.kb_mode}_{self.kb_tier}" if self.kb_mode == "retrieve" else "none"
        bud_tag = "unbounded" if self.context_mode == "full_context" else f"b{self.context_budget // 1000}k"
        cfg_tag = f"eff_{self.reasoning_effort}_{bud_tag}"
        return (
            Path("cells")
            / self.case_code
            / self.case_id
            / self.degradation
            / self.condition
            / self.context_mode
            / kb_tag
            / cfg_tag
            / "rep_01"
        )


def load_gt_index() -> dict[tuple[str, str], dict[str, Any]]:
    priv_m = json.loads((PKG_ROOT / "private" / "private_manifest.json").read_text(encoding="utf-8"))
    idx: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in priv_m["tasks"]:
        gt = json.loads((PKG_ROOT / "private" / entry["ground_truth_file"]).read_text(encoding="utf-8"))
        idx[(gt["case_id"], gt["degradation_type"])] = gt
    return idx


def build_track_specs(
    gt_index: dict[tuple[str, str], dict[str, Any]],
    selected_tracks: set[str],
    base_budget: int = 16000,
    synergy_budget: int = 32000,
    default_kb_tier: str = "L2",
) -> tuple[dict[str, list[CellSpec]], list[CellSpec]]:
    all_90_gts = sorted(
        [gt for (cid, deg), gt in gt_index.items() if deg == "S0_comp"],
        key=lambda g: (g["case_code"], 0 if g["role"] == "anchor" else 1, g["case_id"]),
    )
    test_72_gts = [gt for gt in all_90_gts if gt["split"] == "test_eval"]
    strat_set = set(STRATIFIED_18_CASE_IDS)
    strat_18_gts = [gt for gt in all_90_gts if gt["case_id"] in strat_set]

    assert len(all_90_gts) == 90, f"Expected 90 canonical cases, got {len(all_90_gts)}"
    assert len(test_72_gts) == 72, f"Expected 72 unseen test_eval cases, got {len(test_72_gts)}"
    assert len(strat_18_gts) == 18, f"Expected 18 stratified unseen cases, got {len(strat_18_gts)}"
    assert all(g["split"] == "test_eval" for g in strat_18_gts), "All stratified 18 cases must be unseen test_eval!"

    tracks: dict[str, list[CellSpec]] = {k: [] for k in ALL_TRACK_NAMES}

    # T1: 90 maps x 4 masks (C11, C10, C01, C00), full_context, S0_comp, eff=none
    for cond in ("C11", "C10", "C01", "C00"):
        for gt in all_90_gts:
            tracks["T1"].append(CellSpec(gt["case_code"], gt["case_id"], "S0_comp", cond, "full_context", "none", "none", "none", base_budget))

    # T1B: 18 stratified unseen x 3 degradations (S0_comp, S0_dom, S0_param), C11, full_context, eff=none
    for deg in ("S0_comp", "S0_dom", "S0_param"):
        for gt in strat_18_gts:
            tracks["T1B"].append(CellSpec(gt["case_code"], gt["case_id"], deg, "C11", "full_context", "none", "none", "none", base_budget))

    # T2: 90 maps x 5 canonical CLM modes, C11, 16k budget, S0_comp, eff=none
    for cm in ("full_context", "sliding_window", "compaction", "offloading", "clm"):
        for gt in all_90_gts:
            tracks["T2"].append(CellSpec(gt["case_code"], gt["case_id"], "S0_comp", "C11", cm, "none", "none", "none", base_budget))

    # T2B: 18 stratified unseen x 3 modes (full_context, clm, clm_psc), C00, 16k budget, S0_comp, eff=none
    for cm in ("full_context", "clm", "clm_psc"):
        for gt in strat_18_gts:
            tracks["T2B"].append(CellSpec(gt["case_code"], gt["case_id"], "S0_comp", "C00", cm, "none", "none", "none", base_budget))

    # T3: 72 unseen test_eval x 2x2 {clm, clm_psc} x {No-KB, KB-L2}, C11, 16k budget, S0_comp, eff=none
    for cm, kb, tier in (
        ("clm", "none", "none"),
        ("clm", "retrieve", default_kb_tier),
        ("clm_psc", "none", "none"),
        ("clm_psc", "retrieve", default_kb_tier),
    ):
        for gt in test_72_gts:
            tracks["T3"].append(CellSpec(gt["case_code"], gt["case_id"], "S0_comp", "C11", cm, kb, tier, "none", base_budget))

    # T2C: 18 stratified unseen x 2x2 {eff=none, eff=medium@65k} x {full_context, clm_psc@32k}, C11, No-KB
    for cm, eff, bud in (
        ("full_context", "none",   base_budget),
        ("full_context", "medium", base_budget),
        ("clm_psc",      "none",   synergy_budget),
        ("clm_psc",      "medium", synergy_budget),
    ):
        for gt in strat_18_gts:
            tracks["T2C"].append(CellSpec(gt["case_code"], gt["case_id"], "S0_comp", "C11", cm, "none", "none", eff, bud))

    # T3B: 18 stratified unseen x {No-KB, L1, L2, L3}, clm_psc@16k, C11, eff=none
    for kb, tier in (("none", "none"), ("retrieve", "L1"), ("retrieve", "L2"), ("retrieve", "L3")):
        for gt in strat_18_gts:
            tracks["T3B"].append(CellSpec(gt["case_code"], gt["case_id"], "S0_comp", "C11", "clm_psc", kb, tier, "none", base_budget))

    # Deduplicate in priority order: Sanity-6 first, then T1 -> T1B -> T2 -> T2B -> T3 -> T3B -> T2C
    unique_map: dict[tuple[str, str, str, str, str, str, str, int], CellSpec] = {}
    ordered_unique: list[CellSpec] = []

    def _add(spec: CellSpec) -> None:
        k = spec.key()
        if k not in unique_map:
            unique_map[k] = spec
            ordered_unique.append(spec)

    selected_lookup: dict[tuple[str, str, str, str, str, str, str, int], CellSpec] = {}
    for tname in ALL_TRACK_NAMES:
        if tname in selected_tracks:
            for sp in tracks[tname]:
                selected_lookup.setdefault(sp.key(), sp)

    for sk in SANITY_6_KEYS:
        if sk in selected_lookup:
            _add(selected_lookup[sk])

    for tname in ("T1", "T1B", "T2", "T2B", "T3", "T3B", "T2C"):
        if tname not in selected_tracks:
            continue
        for sp in tracks[tname]:
            _add(sp)

    return tracks, ordered_unique


def _mean(vals: list[float]) -> float:
    return round(statistics.fmean(vals), 4) if vals else 0.0


def _summarize_group(eps: list[dict[str, Any]]) -> dict[str, Any]:
    if not eps:
        return {"n": 0}
    scores = [float(e["final_eval"]["optimality_score"]) for e in eps]
    s0s = [float(e["final_eval"].get("s0_baseline_score", 0.0)) for e in eps]
    deltas = [float(e["final_eval"]["delta_score"]) for e in eps]
    deltas_pos = [
        float(e["final_eval"].get("delta_score_pos", max(0.0, sc - s0)))
        for e, sc, s0 in zip(eps, scores, s0s)
    ]
    norm_recs = [
        float(e["final_eval"].get("normalized_recovery", max(0.0, min(1.0, (sc - s0) / max(1e-6, 1.0 - s0)))))
        for e, sc, s0 in zip(eps, scores, s0s)
    ]
    passes = [1.0 if e["final_eval"].get("recovery") else 0.0 for e in eps]
    valid = [1.0 if e["final_eval"].get("valid") else 0.0 for e in eps]
    saf_zero = [1.0 if e["final_eval"].get("safety_pass") else 0.0 for e in eps]
    costs = [float(e["efficiency"]["api_cost_usd"]) for e in eps]
    steps = [float(e["efficiency"]["steps_used"]) for e in eps]
    truncs = sum(int(e["efficiency"].get("length_truncations", 0)) for e in eps)
    perrs = sum(int(e["efficiency"].get("parse_errors", 0)) for e in eps)
    tok_in = sum(int(e["efficiency"]["prompt_tokens"]) for e in eps)
    tok_cached = sum(int(e["efficiency"].get("cached_tokens", 0)) for e in eps)
    tok_tot = sum(int(e["efficiency"]["total_tokens"]) for e in eps)
    s10 = [float(e["checkpoint_evals"]["step_10"]["optimality_score"]) for e in eps if "step_10" in (e.get("checkpoint_evals") or {})]
    s20 = [float(e["checkpoint_evals"]["step_20"]["optimality_score"]) for e in eps if "step_20" in (e.get("checkpoint_evals") or {})]
    peaks = [float(e["context_metrics"].get("peak_working_tokens", 0)) for e in eps if e.get("context_metrics")]
    pref = [float(e["context_metrics"].get("mean_prefix_reuse_ratio", 0)) for e in eps if e.get("context_metrics")]
    clm_ed = [float(e["context_metrics"].get("clm_edits_applied", 0)) for e in eps if e.get("context_metrics")]
    psc_rb = [float(e["context_metrics"].get("psc_rollbacks", 0)) for e in eps if e.get("context_metrics")]
    fcs = []
    for e in eps:
        cs = [s["step"] for s in (e.get("steps_summary") or []) if s.get("tool") == "run_cal"]
        if cs:
            fcs.append(cs[0])
    tot_cost = sum(costs)
    return {
        "n": len(eps),
        "score_mean": _mean(scores),
        "delta_mean": _mean(deltas),
        "delta_pos_mean": _mean(deltas_pos),
        "norm_recovery_pct": round(statistics.fmean(norm_recs) * 100.0, 2),
        "pass_rate": round(statistics.fmean(passes) * 100.0, 2),
        "valid_rate": round(statistics.fmean(valid) * 100.0, 2),
        "safety_zero_rate": round(statistics.fmean(saf_zero) * 100.0, 2),
        "score_at_10": _mean(s10),
        "score_at_20": _mean(s20),
        "steps_mean": round(statistics.fmean(steps), 2),
        "first_cal_mean": round(statistics.fmean(fcs), 1) if fcs else -1.0,
        "truncations": truncs,
        "parse_errors": perrs,
        "cost_total_usd": round(tot_cost, 4),
        "cost_mean_usd": round(statistics.fmean(costs), 4),
        "gain_per_dollar": round(sum(deltas_pos) / max(tot_cost, 1e-6), 3),
        "cache_hit_pct": round((tok_cached / max(1, tok_in)) * 100.0, 2),
        "total_tokens": tok_tot,
        "peak_working_tok_mean": round(statistics.fmean(peaks), 1) if peaks else 0.0,
        "prefix_reuse_mean": _mean(pref),
        "clm_edits_mean": round(statistics.fmean(clm_ed), 2) if clm_ed else 0.0,
        "psc_rollbacks_mean": round(statistics.fmean(psc_rb), 2) if psc_rb else 0.0,
    }


def write_tables(run_dir: Path, tracks: dict[str, list[CellSpec]], model: str) -> dict[str, Any]:
    loaded: dict[tuple[str, str, str, str, str, str, str, int], dict[str, Any]] = {}
    for sp_list in tracks.values():
        for sp in sp_list:
            k = sp.key()
            if k in loaded:
                continue
            p = run_dir / sp.rel_dir() / "episode_summary.json"
            if p.is_file():
                try:
                    loaded[k] = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    pass

    tables: dict[str, Any] = {
        "model": model,
        "protocol_version": "openaction-traffic/1.0",
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "completed_unique_cells": len(loaded),
        "T1": {},
        "T1B": {},
        "T2": {},
        "T2B": {},
        "T3": {},
        "T2C": {},
        "T3B": {},
    }

    for cond in ("C11", "C10", "C01", "C00"):
        eps = [loaded[sp.key()] for sp in tracks["T1"] if sp.condition == cond and sp.key() in loaded]
        tables["T1"][cond] = _summarize_group(eps)

    for deg in ("S0_comp", "S0_dom", "S0_param"):
        eps = [loaded[sp.key()] for sp in tracks["T1B"] if sp.degradation == deg and sp.key() in loaded]
        tables["T1B"][deg] = _summarize_group(eps)

    for cm in ("full_context", "sliding_window", "compaction", "offloading", "clm"):
        eps = [loaded[sp.key()] for sp in tracks["T2"] if sp.context_mode == cm and sp.key() in loaded]
        tables["T2"][cm] = _summarize_group(eps)

    for cm in ("full_context", "clm", "clm_psc"):
        eps = [loaded[sp.key()] for sp in tracks["T2B"] if sp.context_mode == cm and sp.key() in loaded]
        tables["T2B"][cm] = _summarize_group(eps)

    for label, cm, kb in (
        ("Base_CLM", "clm", "none"),
        ("CLM_plus_KB_L2", "clm", "retrieve"),
        ("CLM_PSC_no_KB", "clm_psc", "none"),
        ("CLM_PSC_plus_KB_L2", "clm_psc", "retrieve"),
    ):
        eps = [loaded[sp.key()] for sp in tracks["T3"] if sp.context_mode == cm and sp.kb_mode == kb and sp.key() in loaded]
        tables["T3"][label] = _summarize_group(eps)

    for label, cm, eff in (
        ("Full_eff_none",      "full_context", "none"),
        ("Full_eff_medium",    "full_context", "medium"),
        ("PSC32_eff_none",     "clm_psc",      "none"),
        ("PSC32_eff_medium",   "clm_psc",      "medium"),
    ):
        eps = [loaded[sp.key()] for sp in tracks["T2C"] if sp.context_mode == cm and sp.reasoning_effort == eff and sp.key() in loaded]
        tables["T2C"][label] = _summarize_group(eps)

    for label, kb, tier in (
        ("No_KB", "none", "none"),
        ("KB_L1", "retrieve", "L1"),
        ("KB_L2", "retrieve", "L2"),
        ("KB_L3", "retrieve", "L3"),
    ):
        eps = [loaded[sp.key()] for sp in tracks["T3B"] if sp.kb_mode == kb and (kb == "none" or sp.kb_tier == tier) and sp.key() in loaded]
        tables["T3B"][label] = _summarize_group(eps)

    (run_dir / "tables_summary.json").write_text(json.dumps(tables, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md_lines = [
        f"# OpenAction-Traffic (`benchmark-v1.0-frozen`) Full Summary — `{model}`",
        f"- Generated: `{tables['generated_at']}` | Completed unique cells: `{tables['completed_unique_cells']}`",
        "",
    ]

    def _emit_tbl(title: str, rows: dict[str, dict[str, Any]]) -> None:
        md_lines.append(f"## {title}")
        md_lines.append("| Setting | n | @10 | @20 | Final Score | ΔScore+ | Rec% | Pass% | Safe0% | 1stCal | Tr/PE | Cache% | Cost($) | Gain+/$ | PeakTok |")
        md_lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for name, st in rows.items():
            if st.get("n", 0) == 0:
                md_lines.append(f"| {name} | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - |")
            else:
                fc = f"{st['first_cal_mean']:.1f}" if st.get("first_cal_mean", -1) > 0 else "-"
                md_lines.append(
                    f"| {name} | {st['n']} | {st['score_at_10']:.4f} | {st['score_at_20']:.4f} | "
                    f"{st['score_mean']:.4f} | {st['delta_pos_mean']:+.4f} | {st['norm_recovery_pct']:.1f}% | "
                    f"{st['pass_rate']:.1f}% | {st['safety_zero_rate']:.1f}% | {fc} | "
                    f"{st['truncations']}/{st['parse_errors']} | {st['cache_hit_pct']:.1f}% | "
                    f"{st['cost_total_usd']:.3f} | {st['gain_per_dollar']:.2f} | {st['peak_working_tok_mean']:.0f} |"
                )
        md_lines.append("")

    _emit_tbl("Track 1 — Masking Diagnostic (90 maps, full_context, S0_comp, T=30, eff=none)", tables["T1"])
    _emit_tbl("Track 1-B — Degradation Sensitivity (18 unseen maps, C11, full_context, T=30, eff=none)", tables["T1B"])
    _emit_tbl("Track 2 — 5 Canonical Context Managers (90 maps, C11, 16k, S0_comp, T=30, eff=none)", tables["T2"])
    _emit_tbl("Track 2-B — C00 × Context Interaction (18 unseen maps, C00, 16k, S0_comp, T=30, eff=none)", tables["T2B"])
    _emit_tbl("Track 3 — Dual-Pillar 2x2 Ablation (72 unseen maps, C11, 16k, KB-L2, T=30, eff=none)", tables["T3"])
    _emit_tbl("Track 2-C — Thinking × Context Synergy (18 unseen maps, C11, No-KB, T=30, eff=none vs medium@65k)", tables["T2C"])
    _emit_tbl("Track 3-B — KB Abstraction Ladder (18 unseen maps, C11, CLM-PSC@16k, No-KB/L1/L2/L3)", tables["T3B"])

    (run_dir / "tables_summary.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return tables


def _parse_tracks(tracks_arg: str) -> set[str]:
    low = tracks_arg.strip().lower()
    if low == "all":
        return set(ALL_TRACK_NAMES)
    if low == "main":
        return set(MAIN_TRACK_NAMES)
    if low == "synergy":
        return {"T2C", "T3B"}
    out = {t.strip().upper() for t in tracks_arg.split(",") if t.strip()}
    unknown = out - set(ALL_TRACK_NAMES)
    if unknown:
        raise SystemExit(f"Unknown track(s): {sorted(unknown)}; valid: {ALL_TRACK_NAMES} or all|main|synergy")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Deduplicated Full Benchmark Runner (benchmark-v1.0-frozen, Option A)")
    ap.add_argument("--model", default=MODEL_DEFAULT)
    ap.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", BASE_URL_DEFAULT))
    ap.add_argument("--api-key", default=os.environ.get("EVAL_API_KEY", ""))
    ap.add_argument("--run-name", default="")
    ap.add_argument("--tracks", default="all", help="all (1098) | main (1008) | synergy (T2C,T3B) | comma-separated T1,T1B,T2,T2B,T3,T2C,T3B")
    ap.add_argument("--max-steps", type=int, default=30)
    ap.add_argument("--checkpoint-steps", default="10,20")
    ap.add_argument("--context-budget", type=int, default=16000)
    ap.add_argument("--synergy-budget", type=int, default=32000)
    ap.add_argument("--kb-tier", default="L2", choices=("L1", "L2", "L3"))
    ap.add_argument("--cal-seeds", type=int, default=2)
    ap.add_argument("--episode-workers", type=int, default=12)
    ap.add_argument("--sim-workers", type=int, default=2)
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--max-tokens", type=int, default=16384, help="Output limit for base-effort cells")
    ap.add_argument("--thinking-max-tokens", type=int, default=65536, help="Output limit for thinking-effort cells")
    ap.add_argument("--base-effort", default="none", help="API reasoning_effort for base cells (none|low|omit; use 'low' for always-thinking models)")
    ap.add_argument("--thinking-effort", default="medium", help="API reasoning_effort for T2C thinking cells (medium|high|max|omit)")
    ap.add_argument("--llm-timeout", type=int, default=300)
    ap.add_argument("--price-in", type=float, default=None)
    ap.add_argument("--price-out", type=float, default=None)
    ap.add_argument("--sanity-limit", type=int, default=0, help="If >0, run at most N pending episodes and exit")
    ap.add_argument("--dry-run", action="store_true", help="Verify manifest/counts and exit without calling API")
    ap.add_argument("--summary-only", action="store_true")
    args = ap.parse_args(argv)

    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", args.model).strip("_").lower()
    run_name = args.run_name or f"v1_frozen_{slug}_s{args.max_steps}"
    run_dir = RUN_ROOT / run_name

    selected_tracks = _parse_tracks(args.tracks)
    gt_index = load_gt_index()
    tracks, unique_specs = build_track_specs(
        gt_index,
        selected_tracks,
        base_budget=args.context_budget,
        synergy_budget=args.synergy_budget,
        default_kb_tier=args.kb_tier,
    )

    logical_sel = sum(len(tracks[t]) for t in selected_tracks)
    if args.dry_run:
        print(
            f"[DRY-RUN] openaction-traffic/1.0 | model={args.model} | tracks={sorted(selected_tracks)}\n"
            f"  Logical cells (selected): {logical_sel}\n"
            f"  Unique deduplicated     : {len(unique_specs)} (shared reused: {logical_sel - len(unique_specs)})\n"
            f"  Per-track logical counts: { {t: len(tracks[t]) for t in ALL_TRACK_NAMES if t in selected_tracks} }\n"
            f"  Defaults                : T={args.max_steps}, kb_tier={args.kb_tier}, max_tok={args.max_tokens}/{args.thinking_max_tokens}, budget={args.context_budget}/{args.synergy_budget}"
        )
        return 0

    run_dir.mkdir(parents=True, exist_ok=True)
    manifest_info = {
        "protocol_version": "openaction-traffic/1.0",
        "model": args.model,
        "run_name": run_name,
        "max_steps": args.max_steps,
        "checkpoint_steps": [int(x) for x in args.checkpoint_steps.split(",") if x.strip()],
        "context_budget_tokens": args.context_budget,
        "synergy_budget_tokens": args.synergy_budget,
        "default_kb_tier": args.kb_tier,
        "max_tokens_none": args.max_tokens,
        "max_tokens_thinking": args.thinking_max_tokens,
        "api_base_effort": args.base_effort,
        "api_thinking_effort": args.thinking_effort,
        "cal_seeds": args.cal_seeds,
        "selected_tracks": sorted(selected_tracks),
        "logical_counts": {k: len(v) for k, v in tracks.items()},
        "unique_episode_count": len(unique_specs),
        "stratified_18_case_ids": list(STRATIFIED_18_CASE_IDS),
    }
    (run_dir / "experiment_manifest.json").write_text(json.dumps(manifest_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.summary_only:
        tables = write_tables(run_dir, tracks, args.model)
        print(f"Summary written -> {run_dir / 'tables_summary.md'} ({tables['completed_unique_cells']} cells)")
        return 0

    if not args.api_key:
        raise SystemExit("Missing API key: set EVAL_API_KEY or pass --api-key.")

    ckpts = [int(x.strip()) for x in args.checkpoint_steps.split(",") if x.strip()]
    done_specs = [sp for sp in unique_specs if (run_dir / sp.rel_dir() / "episode_summary.json").is_file()]
    pending_specs = [sp for sp in unique_specs if not (run_dir / sp.rel_dir() / "episode_summary.json").is_file()]
    if args.sanity_limit > 0:
        pending_specs = pending_specs[: args.sanity_limit]

    print(
        f"=== OpenAction-Traffic openaction-traffic/1.0 | model={args.model} | run={run_name} ===\n"
        f"Tracks: {sorted(selected_tracks)} | Total unique: {len(unique_specs)} | Done: {len(done_specs)} | Pending: {len(pending_specs)}\n"
        f"Steps: {args.max_steps} (ckpts={ckpts}) | Budgets: {args.context_budget}/{args.synergy_budget} | KB={args.kb_tier} | Efforts: {args.base_effort}/{args.thinking_effort} | Workers: {args.episode_workers}x{args.sim_workers}",
        flush=True,
    )

    if not pending_specs:
        write_tables(run_dir, tracks, args.model)
        print("All selected episodes already completed! Tables refreshed.", flush=True)
        return 0

    lock = threading.Lock()
    stats = {"done": 0, "err": 0, "cost": 0.0, "in_tok": 0, "cached_tok": 0, "pass": 0}
    t_start = time.monotonic()
    err_log = run_dir / "errors.jsonl"

    def _run_cell(sp: CellSpec) -> None:
        ep_dir = run_dir / sp.rel_dir()
        sum_p = ep_dir / "episode_summary.json"
        if sum_p.is_file():
            return
        gt = gt_index[(sp.case_id, sp.degradation)]
        eff_max_tok = args.thinking_max_tokens if sp.reasoning_effort != "none" else args.max_tokens
        api_effort = args.thinking_effort if sp.reasoning_effort != "none" else args.base_effort
        extra_body = {} if api_effort == "omit" else {"reasoning_effort": api_effort}
        client = OpenAICompatClient(LLMConfig(
            model=args.model,
            base_url=args.base_url,
            api_key=args.api_key,
            temperature=args.temperature,
            max_tokens=eff_max_tok,
            timeout_seconds=args.llm_timeout,
            max_retries=5,
            extra_body=extra_body,
            use_stream=True,
        ))
        try:
            ep = run_workspace_episode(
                gt=gt,
                condition=sp.condition,
                context_mode=sp.context_mode,
                repeat_idx=1,
                client=client,
                ep_dir=ep_dir,
                max_steps=args.max_steps,
                checkpoint_steps=ckpts,
                context_budget_tokens=sp.context_budget,
                cal_seeds_count=args.cal_seeds,
                sim_workers=args.sim_workers,
                price_in=args.price_in,
                price_out=args.price_out,
                kb_mode=sp.kb_mode,
                kb_top_k=1,
                kb_tier=(sp.kb_tier if sp.kb_mode == "retrieve" else args.kb_tier),
                use_native_tools=False,
                max_format_retries=1,
            )
            fe = ep["final_eval"]
            ef = ep["efficiency"]
            in_t = int(ef.get("prompt_tokens", 0))
            ca_t = int(ef.get("cached_tokens", 0))
            ch_pct = (ca_t / max(1, in_t)) * 100.0
            with lock:
                stats["done"] += 1
                stats["cost"] += float(ef.get("api_cost_usd", 0.0))
                stats["in_tok"] += in_t
                stats["cached_tok"] += ca_t
                stats["pass"] += 1 if fe.get("recovery") else 0
                cur = stats["done"] + stats["err"]
                elapsed = time.monotonic() - t_start
                eta_min = ((elapsed / max(1, cur)) * (len(pending_specs) - cur)) / 60.0
                agg_ch = (stats["cached_tok"] / max(1, stats["in_tok"])) * 100.0
                kb_disp = f"{sp.kb_mode}:{sp.kb_tier}" if sp.kb_mode == "retrieve" else "none"
                print(
                    f"[{len(done_specs)+stats['done']:4d}/{len(unique_specs)}] "
                    f"{sp.case_code}/{sp.case_id[:22]:22s}/{sp.degradation}/{sp.condition}/{sp.context_mode:14s}/{kb_disp:11s}/eff={sp.reasoning_effort:6s} "
                    f"| sc={fe['optimality_score']:.4f} pass={str(fe['recovery']):5s} st={ef['steps_used']:2d}/{ef['max_steps']} "
                    f"| cache={ch_pct:4.1f}%(avg={agg_ch:4.1f}%) ${ef['api_cost_usd']:.4f} (tot=${stats['cost']:.2f}) ETA={eta_min:.1f}m",
                    flush=True,
                )
                if stats["done"] % 10 == 0 or cur == len(pending_specs):
                    write_tables(run_dir, tracks, args.model)
        except Exception as exc:
            with lock:
                stats["err"] += 1
                rec = {
                    "ts": dt.datetime.now().isoformat(timespec="seconds"),
                    "cell": list(sp.key()),
                    "error": repr(exc),
                    "traceback": traceback.format_exc()[-1200:],
                }
                with err_log.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                print(f"[ERR] {sp.key()} -> {exc}", flush=True)

    with ThreadPoolExecutor(max_workers=max(1, args.episode_workers)) as ex:
        futs = [ex.submit(_run_cell, sp) for sp in pending_specs]
        for fut in as_completed(futs):
            fut.result()

    tables = write_tables(run_dir, tracks, args.model)
    tot_min = (time.monotonic() - t_start) / 60.0
    agg_ch = (stats["cached_tok"] / max(1, stats["in_tok"])) * 100.0
    print(
        f"\n=== BATCH FINISHED in {tot_min:.1f}m | done={stats['done']} err={stats['err']} "
        f"| pass={stats['pass']}/{max(1, stats['done'])} | avg_cache={agg_ch:.1f}% | batch_cost=${stats['cost']:.3f} "
        f"| total_completed={tables['completed_unique_cells']}/{len(unique_specs)} ===",
        flush=True,
    )
    print(f"Tables -> {run_dir / 'tables_summary.md'}", flush=True)
    return 0 if stats["err"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
