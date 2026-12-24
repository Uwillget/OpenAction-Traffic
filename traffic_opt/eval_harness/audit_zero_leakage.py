# -*- coding: utf-8 -*-
"""Comprehensive programmatic Zero-Leakage & Integrity Audit for the 90-case x 3-degradation
x 5-condition (C11/C10/C01/C00 + unmasked) OpenAction-Traffic benchmark package.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
PKG_ROOT = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_package"
PUB_ROOT = PKG_ROOT / "public"
PRIV_ROOT = PKG_ROOT / "private"

FORBIDDEN_PUBLIC_KEYS = {
    "s_star", "s_star_heldout", "s_star_val", "s_star_heldout_j_global",
    "s0_heldout", "s0_heldout_j_global", "s0_heldout_score",
    "reference", "reference_strategy", "reference_solution", "reference_strategy_sha256",
    "heldout", "heldout_seeds", "validation", "validation_seeds",
    "degradation_type", "degradation_preset", "degradations",
    "decoy", "decoy_path", "alternative_path", "good_detour",
    "candidate_layouts", "splits_am", "splits_clear", "splits_pm",
    "downstream_bottleneck_ns_green", "downstream_bottleneck_ew_green",
    "answer", "ground_truth", "t_switch_ref", "labels",
}

FORBIDDEN_PUBLIC_FILENAMES = {
    "S0_comp", "S0_dom", "S0_param", "reference_strategy", "heldout",
    "validation", "frozen_config", "acceptance_report", "ground_truth", "s_star",
}

HOST_AND_INTERNAL_PATTERNS = [
    (r"[A-Za-z]:\\", "windows_abs_path"),
    (r"/(?:Users|home)/[A-Za-z0-9._-]+/", "posix_home_path"),
    (r"[\u4e00-\u9fff]", "non_ascii_cjk_char"),
    (r"\bS0_comp\b", "deg_label_S0_comp"),
    (r"\bS0_dom\b", "deg_label_S0_dom"),
    (r"\bS0_param\b", "deg_label_S0_param"),
    (r"\bdeg_s1\b", "internal_deg_s1"),
    (r"\breference_strategy\b", "reference_strategy_ref"),
    (r"\bS_star\b", "S_star_identifier"),
    (r"\bdecoy\b", "decoy_label"),
]

M0_FORBIDDEN_TOKENS = [
    "j_global", "j_global_breakdown", "engineering_thresholds", "thresholds_pass",
    "threshold_checks", "primary_metric", "primary_threshold",
    "cohort_travel_time", "post_clear_travel_time", "southbound_travel_time",
    "northbound_travel_time", "ns_travel_time", "ew_travel_time", "nb_travel_time",
    "cost_per_vehicle_seconds", "min_arrival_ratio", "max_cohort_travel_time",
    "max_ew_travel_time", "max_ns_travel_time", "max_nb_travel_time",
    "max_post_clear_travel_time", "max_southbound_travel_time",
    "max_northbound_travel_time", "max_cost_per_vehicle_seconds",
]

S0_FORBIDDEN_PHRASES = [
    "target strategy family", "contraflow", "hysteresis", "green wave",
    "re-channelization", "1r1s2l", "parallel-corridor diversion",
    "clearance state machine", "queue gating", "offset optimization",
    "decoy", "good_detour",
]


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _scan_keys(obj: Any, path: str, hits: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in FORBIDDEN_PUBLIC_KEYS:
                hits.append(f"{path}.{k}")
            _scan_keys(v, f"{path}.{k}", hits)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _scan_keys(item, f"{path}[{i}]", hits)


def main() -> int:
    pub_m = json.loads((PUB_ROOT / "public_manifest.json").read_text(encoding="utf-8"))
    priv_m = json.loads((PRIV_ROOT / "private_manifest.json").read_text(encoding="utf-8"))

    checks: dict[str, dict[str, Any]] = {}
    all_errors: list[str] = []

    def record(name: str, passed: bool, detail: Any) -> None:
        checks[name] = {"pass": passed, "detail": detail}
        if not passed:
            all_errors.append(f"{name}: {detail}")

    # 1. Counts & SHA-256 Checksum Integrity (supports both 60-map/180-task and 90-map/270-task suites)
    sha_fails = []
    n_tasks = len(pub_m["tasks"])
    n_priv = len(priv_m["tasks"])
    n_maps = len({e["case_id"] for e in pub_m["tasks"]})
    exp_tasks = n_maps * 3
    exp_prompts = exp_tasks * 5
    exp_seeds = n_maps * 24
    n_prompts = 0
    for entry in pub_m["tasks"]:
        tf = PUB_ROOT / entry["task_file"]
        if not tf.is_file() or _sha256_file(tf) != entry["task_sha256"]:
            sha_fails.append(entry["task_file"])
            continue
        t_obj = json.loads(tf.read_text(encoding="utf-8"))
        for cond, pinfo in t_obj["prompt_conditions"].items():
            n_prompts += 1
            for kind, sha_k in (("json", "json_sha256"), ("md", "md_sha256")):
                fp = PUB_ROOT / pinfo[kind]
                if not fp.is_file() or _sha256_file(fp) != pinfo[sha_k]:
                    sha_fails.append(pinfo[kind])
    for entry in priv_m["tasks"]:
        gf = PRIV_ROOT / entry["ground_truth_file"]
        if not gf.is_file() or _sha256_file(gf) != entry["ground_truth_sha256"]:
            sha_fails.append(entry["ground_truth_file"])
    record(
        "A1_counts_and_sha256",
        n_maps >= 60 and n_tasks == exp_tasks and n_priv == exp_tasks and n_prompts == exp_prompts and not sha_fails,
        {"maps": n_maps, "public_tasks": n_tasks, "private_gt": n_priv, "prompt_packages": n_prompts, "sha_failures": sha_fails[:10]},
    )

    # 2. Public/Private Isolation & Blinded Slot Verification
    key_leaks = []
    fname_leaks = []
    for fp in PUB_ROOT.rglob("*"):
        if not fp.is_file():
            continue
        rel = str(fp.relative_to(PUB_ROOT)).replace("\\", "/")
        for bad in FORBIDDEN_PUBLIC_FILENAMES:
            if bad in rel:
                fname_leaks.append(rel)
        if fp.suffix == ".json":
            _scan_keys(json.loads(fp.read_text(encoding="utf-8")), rel, key_leaks)
    slot_dist: dict[str, Counter] = defaultdict(Counter)
    for entry in priv_m["tasks"]:
        slot = entry["task_uid"].split("__")[-1]
        slot_dist[entry["degradation_type"]][slot] += 1
    blinded_ok = all(len(cnt) == 3 for cnt in slot_dist.values())
    record(
        "A2_public_private_isolation_and_blinding",
        not key_leaks and not fname_leaks and blinded_ok,
        {
            "forbidden_key_leaks": key_leaks[:10],
            "forbidden_filename_leaks": fname_leaks[:10],
            "slot_distribution": {k: dict(v) for k, v in slot_dist.items()},
        },
    )

    # 3. Global 1440 Seed Disjointness & Zero Validation/Heldout Seed Leakage in Prompts
    seen_seeds: dict[int, list[str]] = defaultdict(list)
    seed_leaks = []
    host_leaks = []
    m0_leaks = []
    m1_sstar_leaks = []
    s0_leaks = []
    s1_param_leaks = []
    unmasked_leaks = []
    invariance_fails = []

    gt_by_uid = {
        e["task_uid"]: json.loads((PRIV_ROOT / e["ground_truth_file"]).read_text(encoding="utf-8"))
        for e in priv_m["tasks"]
    }
    cases_seen_for_seeds = set()
    for uid, gt in gt_by_uid.items():
        cid = gt["case_id"]
        if cid not in cases_seen_for_seeds:
            cases_seen_for_seeds.add(cid)
            for sset in ("calibration", "validation", "heldout"):
                for sd in gt["seeds"][sset]:
                    seen_seeds[int(sd)].append(f"{cid}:{sset}")

        private_seeds = [int(s) for s in gt["seeds"]["validation"]] + [int(s) for s in gt["seeds"]["heldout"]]
        long_priv_seeds = [s for s in private_seeds if s >= 1000]
        long_seed_re = re.compile(r"(?<![0-9.])(?:" + "|".join(str(s) for s in long_priv_seeds) + r")(?![0-9.])") if long_priv_seeds else None
        short_priv_seeds = [s for s in private_seeds if s < 1000]
        short_seed_ctx_re = re.compile(r"seed[^\n]{0,40}\b(?:" + "|".join(str(s) for s in short_priv_seeds) + r")\b", re.IGNORECASE) if short_priv_seeds else None
        sstar_j_str = f"{gt['s_star_heldout_j_global']:.4f}"

        # Load all 5 condition payloads for invariance & masking checks
        payloads: dict[str, dict[str, Any]] = {}
        mds: dict[str, str] = {}
        for cond in ("C11", "C10", "C01", "C00", "unmasked"):
            p_json = PUB_ROOT / "prompts" / uid / f"{cond}.json"
            p_md = PUB_ROOT / "prompts" / uid / f"{cond}.md"
            pl = json.loads(p_json.read_text(encoding="utf-8"))
            md = p_md.read_text(encoding="utf-8")
            payloads[cond] = pl
            mds[cond] = md

            # Seed leakage check (any >=4-digit private seed anywhere, or any <4-digit seed in a seed context)
            if long_seed_re:
                m_sd = long_seed_re.search(md)
                if m_sd:
                    seed_leaks.append((uid, cond, m_sd.group(0)))
            if short_seed_ctx_re:
                m_sd = short_seed_ctx_re.search(md)
                if m_sd:
                    seed_leaks.append((uid, cond, m_sd.group(0)))

            # Host path, internal ID & 1..90 title/case_id blinding check
            for pat, tag in HOST_AND_INTERNAL_PATTERNS:
                if re.search(pat, md):
                    host_leaks.append((uid, cond, tag))
            brief_e = pl.get("scenario_brief_E") or {}
            if "scenario_id" in brief_e:
                host_leaks.append((uid, cond, "scenario_id_exposed_in_E"))
            pub_cid = str(brief_e.get("case_id") or "")
            m_cn = re.fullmatch(r"Case_(\d{2})", pub_cid)
            if not m_cn or not (1 <= int(m_cn.group(1)) <= n_maps):
                host_leaks.append((uid, cond, f"unblinded_case_id:{pub_cid}"))
            first_line = (md.splitlines()[0] if md else "").lower()
            loc_str = str(brief_e.get("location") or "").lower()
            if cid.lower() in first_line or cid.lower() in loc_str:
                host_leaks.append((uid, cond, f"raw_cid_in_header_or_location:{cid}"))
            if re.search(r"\bs[1-6]\b|borrow|gating|varlane|channel|signal|incident|e90", first_line + " " + loc_str):
                host_leaks.append((uid, cond, f"strategy_keyword_in_header_or_location:{first_line[:60]}|{loc_str}"))

            # M=0 contract leakage check
            if cond in ("C10", "C00"):
                if pl["objective_contract_M"] is not None:
                    m0_leaks.append((uid, cond, "objective_contract_M_not_None"))
                fb_keys = set(pl["baseline_feedback"].keys())
                if not fb_keys.issubset({"status", "note", "raw_sensor_telemetry", "wall_seconds"}):
                    m0_leaks.append((uid, cond, f"extra_fb_keys={fb_keys}"))
                low_md = md.lower()
                for tok in M0_FORBIDDEN_TOKENS:
                    if tok in low_md:
                        m0_leaks.append((uid, cond, f"token:{tok}"))

            # M=1 completeness & zero S* value check
            if cond in ("C11", "C01", "unmasked"):
                if not pl["objective_contract_M"] or "engineering_thresholds" not in pl["objective_contract_M"]:
                    m1_sstar_leaks.append((uid, cond, "missing_contract"))
                m_txt = json.dumps(pl["objective_contract_M"]) + json.dumps(pl["baseline_feedback"])
                if sstar_j_str in m_txt and sstar_j_str not in ("1.0000", "0.0000"):
                    # Guard against coincidental 4-decimal match only if not in thresholds
                    if sstar_j_str not in json.dumps(gt["thresholds"]):
                        m1_sstar_leaks.append((uid, cond, f"sstar_j_found:{sstar_j_str}"))

            # S=0 strategy-family leakage check (scan everything BEFORE starter code)
            if cond in ("C01", "C00"):
                if pl["strategy_context_S"] is not None:
                    s0_leaks.append((uid, cond, "strategy_context_S_not_None"))
                pre_starter = md.split("### Starting `strategy.py`")[0].lower()
                for phr in S0_FORBIDDEN_PHRASES:
                    if phr in pre_starter:
                        s0_leaks.append((uid, cond, f"phrase:{phr}"))
                if gt.get("degradation_type") == "S0_comp":
                    for kw in ("borrow", "gating", "varlane", "channel"):
                        if kw in pre_starter:
                            s0_leaks.append((uid, cond, f"s0_comp_kw:{kw}"))

            # S=1 parameter-free hint check
            if cond in ("C11", "C10"):
                sh = str(pl["strategy_context_S"] or "")
                if "\n" in sh.strip() or re.search(r"\d+%|\d+\s*-\s*\d+", sh):
                    s1_param_leaks.append((uid, cond, sh[:80]))

            # Unmasked neutrality check (no decoy/winner labels or bg vph numbers)
            if cond == "unmasked":
                stxt = json.dumps(pl["strategy_context_S"]).lower()
                for bad in ("decoy", "good_detour", "bg_decoy_vph", "bg_good_vph", "optimal_share", "reference"):
                    if bad in stxt:
                        unmasked_leaks.append((uid, bad))

        # Cross-condition invariance across C11/C10/C01/C00 (+ E & starter in unmasked)
        ref_E = json.dumps(payloads["C11"]["scenario_brief_E"], sort_keys=True)
        ref_st = payloads["C11"]["starter_code"]
        ref_sys = payloads["C11"]["system_prompt"]
        for cond in ("C10", "C01", "C00", "unmasked"):
            if json.dumps(payloads[cond]["scenario_brief_E"], sort_keys=True) != ref_E:
                invariance_fails.append((uid, cond, "E_mismatch"))
            if payloads[cond]["starter_code"] != ref_st:
                invariance_fails.append((uid, cond, "starter_mismatch"))
            if payloads[cond]["system_prompt"] != ref_sys:
                invariance_fails.append((uid, cond, "sys_mismatch"))

    seed_collisions = {k: v for k, v in seen_seeds.items() if len(v) > 1}
    record(
        "A3_global_seed_disjointness_and_zero_leak",
        len(seen_seeds) == exp_seeds and not seed_collisions and not seed_leaks,
        {"unique_seeds": len(seen_seeds), "expected_seeds": exp_seeds, "collisions": len(seed_collisions), "prompt_seed_leaks": seed_leaks[:10]},
    )
    record("A4_zero_host_path_and_internal_id_leak", not host_leaks, {"count": len(host_leaks), "samples": host_leaks[:10]})
    record("A5_M0_strict_contract_masking", not m0_leaks, {"count": len(m0_leaks), "samples": m0_leaks[:10]})
    record("A6_M1_contract_complete_zero_Sstar", not m1_sstar_leaks, {"count": len(m1_sstar_leaks), "samples": m1_sstar_leaks[:10]})
    record("A7_S0_strict_strategy_masking", not s0_leaks, {"count": len(s0_leaks), "samples": s0_leaks[:10]})
    record("A8_S1_parameter_free_and_unmasked_neutral", not s1_param_leaks and not unmasked_leaks, {"s1_param_leaks": s1_param_leaks[:10], "unmasked_leaks": unmasked_leaks[:10]})
    record("A9_cross_condition_invariance", not invariance_fails, {"count": len(invariance_fails), "samples": invariance_fails[:10]})

    # 4. City-level split disjointness & scenario coverage
    split_cities: dict[str, set[str]] = defaultdict(set)
    split_scenarios: dict[str, Counter] = defaultdict(Counter)
    unassigned = []
    for e in pub_m["tasks"]:
        if e["split"] not in ("train_kb", "test_eval"):
            unassigned.append(e["case_id"])
        split_cities[e["split"]].add(e["city"])
        split_scenarios[e["split"]][e["case_code"]] += 1
    city_overlap = split_cities["train_kb"] & split_cities["test_eval"]
    cov_ok = all(
        split_scenarios["train_kb"][sc] >= 6 and split_scenarios["test_eval"][sc] >= 15
        for sc in ("S1", "S2", "S3", "S4", "S5", "S6")
    )
    record(
        "A10_city_split_disjointness_and_coverage",
        not unassigned and not city_overlap and cov_ok,
        {
            "train_kb_cities": sorted(split_cities["train_kb"]),
            "test_eval_cities": sorted(split_cities["test_eval"]),
            "city_overlap": sorted(city_overlap),
            "train_kb_tasks_by_scenario": dict(sorted(split_scenarios["train_kb"].items())),
            "test_eval_tasks_by_scenario": dict(sorted(split_scenarios["test_eval"].items())),
        },
    )

    # 5. Case XML comment & JSON metadata host-path hygiene across all canonical cases
    xml_comment_leaks = []
    case_json_path_leaks = []
    for cid in sorted(cases_seen_for_seeds):
        cdir = WORKSPACE / "traffic_opt" / "cases" / cid
        for xp in sorted((cdir / "artifacts").rglob("*.xml")):
            xtxt = xp.read_text(encoding="utf-8", errors="ignore")
            if "<!--" in xtxt:
                xml_comment_leaks.append(f"{cid}/artifacts/{xp.name}")
        for fn in ("frozen_config.json", "heldout_summary.json", "acceptance_report.json"):
            jp = cdir / fn
            if jp.is_file():
                jtxt = jp.read_text(encoding="utf-8")
                if re.search(r"[A-Za-z]:\\\\|/(?:Users|home)/|[\u4e00-\u9fff]", jtxt):
                    case_json_path_leaks.append(f"{cid}/{fn}")
    record(
        "A11_case_xml_and_metadata_hygiene",
        not xml_comment_leaks and not case_json_path_leaks,
        {"xml_comment_leaks": xml_comment_leaks[:10], "case_json_path_leaks": case_json_path_leaks[:10]},
    )

    report = {
        "schema_version": "openaction-traffic-zero-leakage-audit/1.0",
        "all_passed": len(all_errors) == 0,
        "checks_passed": sum(1 for v in checks.values() if v["pass"]),
        "checks_total": len(checks),
        "checks": checks,
    }
    out_p = PKG_ROOT / "zero_leakage_audit_report.json"
    out_p.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("=== ZERO-LEAKAGE & INTEGRITY AUDIT ===")
    for k, v in checks.items():
        st = "PASS" if v["pass"] else "FAIL"
        print(f"  [{st}] {k}: {v['detail']}")
    print(f"\nOVERALL: {'ALL PASS' if report['all_passed'] else 'FAILED'} ({report['checks_passed']}/{report['checks_total']})")
    print(f"Saved report -> {out_p}")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
