# -*- coding: utf-8 -*-
"""Export the canonical 90-case OpenAction-Traffic benchmark suite manifest."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
CASES_ROOT = WORKSPACE / "traffic_opt" / "cases"
SUITE_MANIFEST_PATH = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_suite_manifest.json"
SYNTH_MANIFEST_PATH = WORKSPACE / "traffic_opt" / "synthesis" / "synthesis_manifest.json"
OUT_DIR = WORKSPACE / "traffic_opt" / "work" / "benchmark_export"
OUT_DIR.mkdir(parents=True, exist_ok=True)

ANCHORS: dict[str, str] = {
    "S1": "bologna_pasubio_signal_010",
    "S2": "roma_marconi_borrow_004",
    "S3": "rome_eur_incident_mp01",
    "S4": "lingang_mec76_channel_002",
    "S5": "lingang_mec97_varlane_002",
    "S6": "lingang_mec01_gating_002",
}

# City-level train/eval split: strictly 2 train_kb cities (Ingolstadt_DE, Luxembourg_LU)
# and 15 zero-overlap unseen test_eval cities across Europe, North America, and East Asia.
CITY_SPLIT: dict[str, str] = {
    "Ingolstadt_DE": "train_kb",
    "Luxembourg_LU": "train_kb",
    "Bologna_IT": "test_eval",
    "Rome_IT": "test_eval",
    "Chicago_US": "test_eval",
    "Barcelona_ES": "test_eval",
    "Monaco_MC": "test_eval",
    "Wildau_DE": "test_eval",
    "Shanghai_Lingang_CN": "test_eval",
    "Hamburg_DE": "test_eval",
    "Delmenhorst_DE": "test_eval",
    "Seoul_KR": "test_eval",
    "Toronto_CA": "test_eval",
    "Madrid_ES": "test_eval",
    "Phoenix_US": "test_eval",
    "Taipei_TW": "test_eval",
    "LosAngeles_US": "test_eval",
    "Berlin_DE": "test_eval",
    "Munich_DE": "test_eval",
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _record(sc: str, case_id: str, role: str) -> dict[str, Any] | None:
    d = CASES_ROOT / case_id
    cfg_p = d / "frozen_config.json"
    hs_p = d / "heldout_summary.json"
    if not cfg_p.is_file() or not hs_p.is_file():
        return None
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    hs = json.loads(hs_p.read_text(encoding="utf-8"))
    city = cfg.get("city") or ("Bologna_IT" if sc == "S1" else "Rome_IT" if sc in ("S2", "S3") else "Shanghai_Lingang_CN")
    s0 = hs.get("s0_heldout", {})
    ss = hs.get("s_star_heldout", {})
    acc_p = d / "acceptance_report.json"
    acc = json.loads(acc_p.read_text(encoding="utf-8")) if acc_p.is_file() else None
    rec = {
        "case_code": sc,
        "case_id": case_id,
        "role": role,
        "city": city,
        "split": CITY_SPLIT.get(city, "unassigned"),
        "network_id": cfg.get("network_id"),
        "template_id": cfg.get("template_id"),
        "template_version": cfg.get("template_version"),
        "source_network_relative": cfg.get("source_network_relative"),
        "horizon_seconds": cfg.get("horizon_seconds"),
        "thresholds": cfg.get("thresholds"),
        "objective_version": hs.get("objective_version"),
        "s0_heldout_j_global": s0.get("j_global"),
        "s_star_heldout_j_global": ss.get("j_global"),
        "s0_heldout_score": hs.get("s0_heldout", {}).get("optimality_score"),
        "s_star_heldout_score": hs.get("s_star_heldout", {}).get("optimality_score"),
        "seeds": cfg.get("seeds"),
        "accepted": bool(acc.get("accepted")) if acc else True,
        "acceptance_report": str(acc_p.relative_to(WORKSPACE)).replace("\\", "/") if acc_p.is_file() else None,
        "case_dir": str(d.relative_to(WORKSPACE)).replace("\\", "/"),
        "degradation_baselines": {
            k: f"traffic_opt/cases/{case_id}/degradation_baselines/{k}.py"
            for k in ("S0_comp", "S0_dom", "S0_param")
            if (d / "degradation_baselines" / f"{k}.py").is_file()
        },
    }
    if acc:
        g5 = acc.get("gates", {}).get("G5_s0_failure_and_gap", {})
        rec["s0_hold_score_verified"] = g5.get("s0_scores", {}).get("s0_heldout")
        rec["max_s0_allowed"] = g5.get("max_allowed")
    return rec


def main() -> None:
    records: list[dict[str, Any]] = []
    for sc, cid in ANCHORS.items():
        r = _record(sc, cid, "anchor")
        if r:
            records.append(r)
    if SYNTH_MANIFEST_PATH.is_file():
        m = json.loads(SYNTH_MANIFEST_PATH.read_text(encoding="utf-8"))
        for sc in ("S1", "S2", "S3", "S4", "S5", "S6"):
            for item in m.get("accepted", {}).get(sc, []):
                if item["case_id"] not in ANCHORS.values():
                    r = _record(sc, item["case_id"], "synthesized")
                    if r:
                        records.append(r)
    elif SUITE_MANIFEST_PATH.is_file():
        prev = json.loads(SUITE_MANIFEST_PATH.read_text(encoding="utf-8"))
        for item in prev.get("cases", []):
            if item["case_id"] not in ANCHORS.values():
                r = _record(item["case_code"], item["case_id"], "synthesized")
                if r:
                    records.append(r)

    by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_city: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in records:
        by_sc[r["case_code"]].append(r)
        by_city[r["city"]][r["case_code"]] += 1

    summary = {
        "total_cases": len(records),
        "by_scenario": {sc: len(by_sc[sc]) for sc in ("S1", "S2", "S3", "S4", "S5", "S6")},
        "anchors": {sc: sum(1 for r in by_sc[sc] if r["role"] == "anchor") for sc in ("S1", "S2", "S3", "S4", "S5", "S6")},
        "synthesized": {sc: sum(1 for r in by_sc[sc] if r["role"] == "synthesized") for sc in ("S1", "S2", "S3", "S4", "S5", "S6")},
        "by_city": {c: dict(v) for c, v in sorted(by_city.items())},
        "city_split": CITY_SPLIT,
    }
    out = {"summary": summary, "cases": records}
    p = OUT_DIR / "benchmark_suite_manifest.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\nWrote {p} ({len(records)} cases)")


if __name__ == "__main__":
    main()