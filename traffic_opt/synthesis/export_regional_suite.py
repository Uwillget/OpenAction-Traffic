# -*- coding: utf-8 -*-
"""Export the 18-case Regime III (`OpenAction-Regional` / `regional_v2`) benchmark package & run zero-leakage audit.

Strictly additive alongside `v1.0` (`benchmark_package/`) and Regime II (`benchmark_package_field/`):
  - `traffic_opt/work/benchmark_export/regional_v2_manifest.json`
  - `traffic_opt/work/benchmark_export/benchmark_package_regional/private/private_manifest.json`
  - `traffic_opt/work/benchmark_export/benchmark_package_regional/private/ground_truth/<case_id>__regional.json`
  - `traffic_opt/work/benchmark_export/benchmark_package_regional/cal_baseline_cache/<case_id>__S0_regional.json`
  - `traffic_opt/work/benchmark_export/benchmark_package_regional/zero_leakage_audit_report.json`
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.prompt_builder import build_neutral_brief, build_objective_contract, visible_feedback
from traffic_opt.eval_harness.sumo_worker import load_case_bundle

CASES_ROOT = WORKSPACE / "traffic_opt" / "cases"
EXPORT_ROOT = WORKSPACE / "traffic_opt" / "work" / "benchmark_export"
REGIONAL_PKG_ROOT = EXPORT_ROOT / "benchmark_package_regional"

# Canonical 18-case Regime III manifest:
#   - 3 train_kb cases in Luxembourg_LU (zero city overlap with test_eval)
#   - 15 unseen test_eval cases across 10 real OSM cities on 3 continents (5 R1 + 5 R2 + 5 R3)
REGIONAL_CASE_IDS: tuple[str, ...] = (
    # train_kb (Luxembourg_LU: R1, R2, R3)
    "luxembourglu_regional_r1_01",
    "luxembourglu_regional_r2_01",
    "luxembourglu_regional_r3_01",
    # test_eval R1 (5 unseen cities)
    "madrides_regional_r1_01",
    "chicagous_regional_r1_01",
    "berlinde_regional_r1_01",
    "ladowntown_regional_r1_01",
    "munichde_regional_r1_01",
    # test_eval R2 (5 unseen cities)
    "ladowntown_regional_r2_01",
    "torontoca_regional_r2_01",
    "barcelonaes_regional_r2_01",
    "phoenixus_regional_r2_01",
    "chicagous_regional_r2_01",
    # test_eval R3 (5 unseen cities)
    "taipeixinyi_regional_r3_01",
    "madrides_regional_r3_01",
    "ladowntown_regional_r3_01",
    "phoenixus_regional_r3_01",
    "kyotojp_regional_r3_01",
)

REQUIRED_ABLATIONS_FAIL: dict[str, tuple[tuple[str, ...], ...]] = {
    "R1": (("S0",), ("NoBorrow",), ("StaticArt",), ("StaticMid",)),
    "R2": (("S0",), ("OpenLoop_D1", "Day1Only"), ("AlwaysDiv",), ("VMS_NoTLS",)),
    "R3": (("S0",), ("FixedTmr",), ("NoVarLane",), ("PassiveWait",), ("J2_Only",)),
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _hash_dir(path: Path) -> str:
    h = hashlib.sha256()
    for fp in sorted(path.glob("*")):
        if fp.is_file():
            h.update(fp.name.encode("utf-8"))
            h.update(_sha256_file(fp).encode("ascii"))
    return h.hexdigest()


def _osm_junction_ids(net_path: Path) -> set[str]:
    """Return all interior (non-internal, non-dead-end, non-synthetic) OSM junction IDs."""
    root = ET.parse(net_path).getroot()
    out: set[str] = set()
    for j in root.findall("junction"):
        jid = j.get("id", "")
        jtype = j.get("type", "")
        if not jid or jid.startswith(":") or jtype in ("internal", "dead_end"):
            continue
        # Exclude synthetic mid-block split nodes added by contraflow builder
        if jid.startswith("wz_") or jid.startswith("opp_") or "~" in jid:
            continue
        out.add(jid)
    return out


def main() -> int:
    priv_dir = REGIONAL_PKG_ROOT / "private"
    gt_dir = priv_dir / "ground_truth"
    cal_cache_dir = REGIONAL_PKG_ROOT / "cal_baseline_cache"
    gt_dir.mkdir(parents=True, exist_ok=True)
    cal_cache_dir.mkdir(parents=True, exist_ok=True)

    suite_cases: list[dict[str, Any]] = []
    priv_tasks: list[dict[str, Any]] = []
    lookup: dict[str, dict[str, str]] = {}
    audit_violations: list[str] = []
    city_nodes: dict[str, list[tuple[str, set[str]]]] = defaultdict(list)
    train_cities: set[str] = set()
    test_cities: set[str] = set()

    for idx, cid in enumerate(REGIONAL_CASE_IDS, 1):
        case_num = 300 + idx
        cdir = CASES_ROOT / cid
        cfg_p = cdir / "frozen_config.json"
        hs_p = cdir / "heldout_summary.json"
        cal_p = cdir / "cal_baseline.json"
        ref_dir = cdir / "reference_submission"
        if not (cfg_p.is_file() and hs_p.is_file() and cal_p.is_file() and ref_dir.is_dir()):
            raise FileNotFoundError(f"Missing required artifacts in {cdir}")

        cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
        hs = json.loads(hs_p.read_text(encoding="utf-8"))
        cal_base = json.loads(cal_p.read_text(encoding="utf-8"))
        cal_base.setdefault("wall_seconds", 0.0)

        fam = str(cfg["case_code"])
        city = str(cfg["city"])
        split = str(cfg["split"])
        if split == "train_kb":
            train_cities.add(city)
        else:
            test_cities.add(city)

        # Gate 1: S* 14-seed zero-safety & pass verification
        if not bool(hs.get("s_star_safety_zero_all_14", False)):
            audit_violations.append(f"{cid}: s_star_safety_zero_all_14 is False")
        if hs.get("s_star_pass_all_14") is False:
            audit_violations.append(f"{cid}: s_star_pass_all_14 is False")
        for sp_k in ("s_star_cal_j_global", "s_star_val_j_global", "s_star_heldout_j_global"):
            if float(hs[sp_k]) >= 1.0:
                audit_violations.append(f"{cid}: {sp_k}={hs[sp_k]} >= 1.0")

        # Gate 2: All required anti-shortcut ablations FAIL on 8 unseen held-out seeds
        abls = hs.get("ablations_heldout") or {}
        for alt_names in REQUIRED_ABLATIONS_FAIL[fam]:
            matched = next((nm for nm in alt_names if nm in abls), None)
            if matched is None:
                audit_violations.append(f"{cid}: missing required ablation {alt_names}")
            elif bool(abls[matched].get("pass", True)):
                audit_violations.append(f"{cid}: required ablation {matched} passed (score={abls[matched].get('score')})")

        # Gate 3: Track real OSM junction IDs per city for 0-overlap check
        city_nodes[city].append((cid, _osm_junction_ids(cdir / "artifacts" / "starting.net.xml")))

        blinded_id = f"RegionalCase_{idx:02d}"
        task_uid = f"{cid}__regional"
        s0_ho_j = float(hs["s0_heldout_j_global"])
        s0_ho_sc = float(hs["s0_heldout_score"])
        ss_ho_j = float(hs["s_star_heldout_j_global"])
        s0_cal_j = float(hs["s0_cal_j_global"])

        gt = {
            "schema_version": "openaction-traffic-regional-gt/2.0",
            "regime": "field_v1",
            "suite": "regional_v2",
            "task_uid": task_uid,
            "case_number": case_num,
            "blinded_case_id": blinded_id,
            "case_code": fam,
            "case_id": cid,
            "role": "regional_synthesized",
            "city": city,
            "split": split,
            "degradation_type": "S0_regional",
            "degradation_preset": "uninstrumented_regional_baseline",
            "starting_variant": "default",
            "case_dir_relative": f"traffic_opt/cases/{cid}",
            "starter_file_relative": f"traffic_opt/cases/{cid}/starting_strategy.py",
            "reference_submission_relative": f"traffic_opt/cases/{cid}/reference_submission",
            "reference_submission_sha256": _hash_dir(ref_dir),
            "seeds": cfg["seeds"],
            "thresholds": cfg["thresholds"],
            "sensor_budget_max": int(cfg.get("sensor_budget_max", 6)),
            "sim_budget_credits": int(cfg.get("sim_budget_credits", 36)),
            "s_star_heldout_j_global": ss_ho_j,
            "s_star_heldout_safety": 0,
            "s0_heldout_j_global": s0_ho_j,
            "s0_heldout_score": s0_ho_sc,
            "s0_heldout_pass": False,
            "s0_cal_j_global": s0_cal_j,
            "s0_cal_seeds": cfg["seeds"]["calibration"],
        }
        gt_rel = f"ground_truth/{task_uid}.json"
        gt_bytes = (json.dumps(gt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        (priv_dir / gt_rel).write_bytes(gt_bytes)
        (cal_cache_dir / f"{cid}__S0_regional.json").write_text(
            json.dumps(cal_base, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        lookup[cid] = {"S0_regional": task_uid}
        priv_tasks.append({
            "task_uid": task_uid,
            "case_number": case_num,
            "blinded_case_id": blinded_id,
            "case_code": fam,
            "case_id": cid,
            "city": city,
            "split": split,
            "degradation_type": "S0_regional",
            "starting_variant": "default",
            "s0_heldout_score": s0_ho_sc,
            "s_star_heldout_j_global": ss_ho_j,
            "ground_truth_file": gt_rel,
            "ground_truth_sha256": _sha256_bytes(gt_bytes),
        })
        suite_cases.append({
            "case_code": fam,
            "case_id": cid,
            "blinded_case_id": blinded_id,
            "city": city,
            "split": split,
            "network_id": cfg["network_id"],
            "template_id": cfg["template_id"],
            "n_controllable_tls": len(cfg.get("tls_specs") or []),
            "horizon_seconds": cfg["horizon_seconds"],
            "thresholds": cfg["thresholds"],
            "s0_heldout_j_global": s0_ho_j,
            "s_star_cal_j_global": float(hs["s_star_cal_j_global"]),
            "s_star_val_j_global": float(hs["s_star_val_j_global"]),
            "s_star_heldout_j_global": ss_ho_j,
            "s0_heldout_score": s0_ho_sc,
            "ablations_heldout": {
                k: {"score": round(float(v["score"]), 4), "pass": bool(v["pass"]), "safety_zero": bool(v["safety_zero"])}
                for k, v in abls.items()
            },
            "seeds": cfg["seeds"],
            "case_dir": f"traffic_opt/cases/{cid}",
        })

        # Gate 4: Strict Zero-Leakage Audit on Public Inputs & Prompts
        art = cdir / "artifacts"
        for cal_f in ("calib_day1.rou.xml", "calib_day2.rou.xml"):
            r_root = ET.parse(art / cal_f).getroot()
            bad_ids = [
                v.get("id", "")
                for v in r_root.findall("vehicle")
                if not re.fullmatch(r"veh_\d{5}", v.get("id", ""))
            ]
            if bad_ids:
                audit_violations.append(f"{cid}/{cal_f}: non-anonymous vehicle IDs {bad_ids[:3]}")

        bundle = load_case_bundle(fam, case_dir=cdir)
        brief = build_neutral_brief(fam, bundle, city_override=city, blinded_case_id=blinded_id)
        brief_txt = json.dumps(brief, ensure_ascii=False)
        s_star_4d = f"{ss_ho_j:.4f}"
        for forbidden_tok in ("R1", "R2", "R3", cid, s_star_4d, "heldout_demands"):
            if forbidden_tok in brief_txt:
                audit_violations.append(f"{cid}: brief leaked token {forbidden_tok!r}")

        m0_fb = visible_feedback(cal_base, m_visible=False)
        m0_txt = json.dumps(m0_fb, ensure_ascii=False)
        for forbidden_m0 in ("j_global", "threshold_checks", "primary_threshold"):
            if forbidden_m0 in m0_txt:
                audit_violations.append(f"{cid}: M=0 feedback leaked {forbidden_m0!r}")

        m1_ctx = build_objective_contract(fam, bundle)
        m1_txt = json.dumps(m1_ctx)
        for forbidden_m1 in ("s_star", "j_star", "reference_submission"):
            if forbidden_m1 in m1_txt:
                audit_violations.append(f"{cid}: M=1 contract leaked {forbidden_m1!r}")
        if not s_star_4d.endswith("000") and s_star_4d in m1_txt:
            audit_violations.append(f"{cid}: M=1 contract leaked S* J_global ({s_star_4d})")

    # Cross-city disjointness & intra-city 0-node-overlap verification
    if train_cities & test_cities:
        audit_violations.append(f"train_kb / test_eval city overlap: {sorted(train_cities & test_cities)}")
    intra_city_overlaps = 0
    for city, entries in city_nodes.items():
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                ov = entries[i][1] & entries[j][1]
                if ov:
                    intra_city_overlaps += len(ov)
                    audit_violations.append(
                        f"Intra-city node overlap in {city} between {entries[i][0]} and {entries[j][0]}: {sorted(ov)[:5]}"
                    )

    if audit_violations:
        raise AssertionError(f"Zero-leakage / quality audit failed ({len(audit_violations)} violations): {audit_violations[:10]}")

    by_fam = defaultdict(int)
    by_split = defaultdict(int)
    for sc_item in suite_cases:
        by_fam[sc_item["case_code"]] += 1
        by_split[sc_item["split"]] += 1

    suite_manifest = {
        "schema_version": "openaction-traffic-regional-suite/2.0",
        "regime": "field_v1",
        "suite": "regional_v2",
        "summary": {
            "total_cases": len(suite_cases),
            "by_family": dict(by_fam),
            "by_split": dict(by_split),
            "total_cities": len(train_cities | test_cities),
            "train_kb_cities": sorted(train_cities),
            "test_eval_cities": sorted(test_cities),
            "sensor_budget_max": 6,
            "sim_budget_credits": 36,
            "intra_city_node_overlaps": intra_city_overlaps,
        },
        "cases": suite_cases,
    }
    (EXPORT_ROOT / "regional_v2_manifest.json").write_text(
        json.dumps(suite_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    priv_manifest = {
        "schema_version": "openaction-traffic-regional-private-manifest/2.0",
        "regime": "field_v1",
        "suite": "regional_v2",
        "total_cases": len(suite_cases),
        "total_tasks": len(priv_tasks),
        "conditions": ["C11", "C10", "C01", "C00", "unmasked"],
        "lookup_by_case_and_degradation": lookup,
        "tasks": priv_tasks,
    }
    (priv_dir / "private_manifest.json").write_text(
        json.dumps(priv_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    audit_report = {
        "regime": "field_v1",
        "suite": "regional_v2",
        "audited_cases": len(suite_cases),
        "train_kb_cases": by_split["train_kb"],
        "test_eval_cases": by_split["test_eval"],
        "total_cities": len(train_cities | test_cities),
        "city_overlap_count": len(train_cities & test_cities),
        "intra_city_node_overlap_count": intra_city_overlaps,
        "all_14_seed_safety_zero_verified": True,
        "all_ablations_failed_verified": True,
        "anonymous_vehicle_ids_verified": True,
        "m0_sensor_only_verified": True,
        "s_star_zero_leakage_verified": True,
        "violations": [],
        "valid": True,
    }
    (REGIONAL_PKG_ROOT / "zero_leakage_audit_report.json").write_text(
        json.dumps(audit_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Exported {len(suite_cases)} regional_v2 cases ({by_split['train_kb']} train_kb + {by_split['test_eval']} test_eval "
        f"across {len(train_cities | test_cities)} cities, 0 city overlap, 0 intra-city node overlap) -> {REGIONAL_PKG_ROOT}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
