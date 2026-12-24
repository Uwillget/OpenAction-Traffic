# -*- coding: utf-8 -*-
"""Package the complete 90-case x 3-degradation x 5-condition (C11/C10/C01/C00 + unmasked)
OpenAction-Traffic LLM benchmark with strict Public / Private isolation and blinded degradation slots.

Outputs under `traffic_opt/work/benchmark_export/benchmark_package/`:
  public/
    public_manifest.json
    tasks/<task_uid>.json                  (270 blinded public task specs)
    prompts/<task_uid>/<cond>.json         (1,350 structured prompt payloads)
    prompts/<task_uid>/<cond>.md           (1,350 rendered initial Markdown prompts)
  private/
    private_manifest.json                  (270 private ground-truth scoring specs + slot mapping)
    ground_truth/<task_uid>.json           (270 per-task private evaluation keys)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.prompt_builder import (
    ALL_CONDITIONS,
    build_initial_prompt,
    build_neutral_brief,
)
from traffic_opt.eval_harness.sumo_worker import load_case_bundle

MANIFEST_PATH = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_suite_manifest.json"
PKG_ROOT = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_package"
CAL_CACHE_DIR = PKG_ROOT / "cal_baseline_cache"
DEGS = ("S0_comp", "S0_dom", "S0_param")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _blinded_slot_order(case_id: str) -> list[str]:
    """Deterministic per-case permutation of (S0_comp, S0_dom, S0_param) so public
    slot labels (slot1, slot2, slot3) cannot be correlated with degradation category."""
    scored = sorted(
        DEGS,
        key=lambda d: hashlib.sha256(f"openaction-traffic-slot:{case_id}:{d}".encode("utf-8")).hexdigest(),
    )
    return scored


def _assign_blinded_case_numbers(cases: list[dict[str, Any]]) -> dict[str, int]:
    """Deterministic SHA-256 permutation mapping each canonical case_id to a neutral
    1..N integer (`Case_01`..`Case_90`) so task numbers cannot be correlated with S1..S6."""
    ordered = sorted(
        (str(c["case_id"]) for c in cases),
        key=lambda cid: hashlib.sha256(f"openaction-traffic-case-num:{cid}".encode("utf-8")).hexdigest(),
    )
    return {cid: idx for idx, cid in enumerate(ordered, 1)}


def _public_input_files(case_code: str, cdir: Path, starting_variant: str | None) -> list[dict[str, Any]]:
    art = cdir / "artifacts"
    if case_code == "S1":
        mapping = {
            "starting.net.xml": art / "network.net.xml",
            "starting.tll.xml": art / "S0_comp.tll.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif case_code == "S2":
        start_net = (art / "network_noborrow.net.xml") if starting_variant == "S0_comp" else (art / "network.net.xml")
        mapping = {
            "starting.net.xml": start_net,
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif case_code == "S3":
        mapping = {
            "starting.net.xml": art / "network.net.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif case_code == "S4":
        mapping = {
            "base_network.net.xml": art / "base_network.net.xml",
            "starting.net.xml": art / "S0_comp.net.xml",
            "starting.tll.xml": art / "S0_comp.tll.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif case_code == "S5":
        mapping = {
            "starting.net.xml": art / "network.net.xml",
            "starting.tll.xml": art / "starting.tll.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif case_code == "S6":
        mapping = {
            "starting.net.xml": art / "network.net.xml",
            "starting.tll.xml": art / "starting.tll.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    else:
        raise ValueError(f"Unsupported case_code: {case_code}")

    out = []
    for pub_name, real_path in mapping.items():
        assert real_path.is_file(), f"Missing public artifact {real_path}"
        out.append({
            "public_name": pub_name,
            "bytes": real_path.stat().st_size,
            "sha256": _sha256_file(real_path),
        })
    return out


def _write_json(path: Path, obj: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return _sha256_bytes(raw)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=8)
    args = ap.parse_args(argv)

    suite = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    pub_root = PKG_ROOT / "public"
    priv_root = PKG_ROOT / "private"
    pub_tasks_dir = pub_root / "tasks"
    pub_prompts_dir = pub_root / "prompts"
    priv_gt_dir = priv_root / "ground_truth"

    public_entries: list[dict[str, Any]] = []
    private_entries: list[dict[str, Any]] = []
    lookup_by_case_deg: dict[str, dict[str, str]] = {}
    case_num_map = _assign_blinded_case_numbers(suite["cases"])

    for c in suite["cases"]:
        sc = c["case_code"]
        cid = c["case_id"]
        city = c["city"]
        split = c["split"]
        role = c["role"]
        case_num = int(case_num_map[cid])
        blinded_case_id = f"Case_{case_num:02d}"
        cdir = WORKSPACE / "traffic_opt" / "cases" / cid
        bundle = load_case_bundle(sc, case_dir=cdir)
        cfg = bundle["config"]
        hs = bundle["heldout_summary"]
        ref_sha = _sha256_file(cdir / "reference_strategy.py")

        slot_order = _blinded_slot_order(cid)
        lookup_by_case_deg[cid] = {}

        for slot_idx, deg in enumerate(slot_order, 1):
            task_uid = f"{cid}__slot{slot_idx}"
            lookup_by_case_deg[cid][deg] = task_uid
            sv = "S0_comp" if (sc == "S2" and deg == "S0_comp") else None

            cal_p = CAL_CACHE_DIR / f"{cid}__{deg}.json"
            assert cal_p.is_file(), f"Missing calibration baseline cache: {cal_p} (run collect_cal_baselines.py first)"
            cal_agg = json.loads(cal_p.read_text(encoding="utf-8"))
            assert cal_agg.get("status") == "SIMULATED", f"Baseline not SIMULATED: {cal_p}"

            starter_p = cdir / "degradation_baselines" / f"{deg}.py"
            starter_code = starter_p.read_text(encoding="utf-8")

            brief = build_neutral_brief(
                sc,
                bundle,
                starting_variant=sv,
                city_override=city,
                blinded_case_id=blinded_case_id,
            )
            pub_inputs = _public_input_files(sc, cdir, starting_variant=sv)

            prompt_files: dict[str, dict[str, str]] = {}
            for cond in ALL_CONDITIONS:
                md_text, payload = build_initial_prompt(
                    case_code=sc,
                    condition=cond,
                    bundle=bundle,
                    baseline_agg=cal_agg,
                    starter_code=starter_code,
                    budget=args.budget,
                    starting_variant=sv,
                    city_override=city,
                    blinded_case_id=blinded_case_id,
                    case_number=case_num,
                )
                payload["task_uid"] = task_uid
                payload["city"] = city
                payload["split"] = split
                p_json = pub_prompts_dir / task_uid / f"{cond}.json"
                p_md = pub_prompts_dir / task_uid / f"{cond}.md"
                p_md.parent.mkdir(parents=True, exist_ok=True)
                md_bytes = (md_text + "\n").encode("utf-8")
                p_md.write_bytes(md_bytes)
                j_sha = _write_json(p_json, payload)
                prompt_files[cond] = {
                    "json": str(p_json.relative_to(pub_root)).replace("\\", "/"),
                    "json_sha256": j_sha,
                    "md": str(p_md.relative_to(pub_root)).replace("\\", "/"),
                    "md_sha256": _sha256_bytes(md_bytes),
                }

            # Blinded public task record (ZERO private keys, ZERO degradation category labels!)
            pub_task = {
                "schema_version": "openaction-traffic-public-task/1.0",
                "task_uid": task_uid,
                "case_number": case_num,
                "blinded_case_id": blinded_case_id,
                "case_code": sc,
                "case_id": cid,
                "city": city,
                "split": split,
                "budget": args.budget,
                "scenario_brief_E": brief,
                "public_inputs": pub_inputs,
                "starter_code": starter_code.strip(),
                "prompt_conditions": prompt_files,
            }
            t_path = pub_tasks_dir / f"{task_uid}.json"
            t_sha = _write_json(t_path, pub_task)
            public_entries.append({
                "task_uid": task_uid,
                "case_number": case_num,
                "blinded_case_id": blinded_case_id,
                "case_code": sc,
                "case_id": cid,
                "city": city,
                "split": split,
                "task_file": str(t_path.relative_to(pub_root)).replace("\\", "/"),
                "task_sha256": t_sha,
                "prompt_conditions": {k: v["json"] for k, v in prompt_files.items()},
            })

            # Strictly isolated private ground-truth scoring record
            deg_hs = hs["degradations"][deg]
            priv_gt = {
                "schema_version": "openaction-traffic-private-gt/1.0",
                "task_uid": task_uid,
                "case_number": case_num,
                "blinded_case_id": blinded_case_id,
                "case_code": sc,
                "case_id": cid,
                "role": role,
                "city": city,
                "split": split,
                "degradation_type": deg,
                "degradation_preset": deg_hs.get("preset"),
                "starting_variant": sv or "default",
                "case_dir_relative": f"traffic_opt/cases/{cid}",
                "starter_file_relative": f"traffic_opt/cases/{cid}/degradation_baselines/{deg}.py",
                "reference_strategy_relative": f"traffic_opt/cases/{cid}/reference_strategy.py",
                "reference_strategy_sha256": ref_sha,
                "seeds": cfg["seeds"],
                "thresholds": cfg["thresholds"],
                "s_star_heldout_j_global": float(hs["s_star_heldout"]["j_global"]),
                "s_star_heldout_safety": int(hs["s_star_heldout"].get("safety_total", 0)),
                "s0_heldout_j_global": float(deg_hs["heldout"]["j_global"]),
                "s0_heldout_score": float(deg_hs["heldout"]["score"]),
                "s0_heldout_pass": bool(deg_hs["heldout"]["pass"]),
                "s0_cal_j_global": float(cal_agg["j_global"]),
                "s0_cal_seeds": list(cal_agg["seeds"]),
            }
            gt_path = priv_gt_dir / f"{task_uid}.json"
            gt_sha = _write_json(gt_path, priv_gt)
            private_entries.append({
                "task_uid": task_uid,
                "case_number": case_num,
                "blinded_case_id": blinded_case_id,
                "case_code": sc,
                "case_id": cid,
                "city": city,
                "split": split,
                "degradation_type": deg,
                "starting_variant": sv or "default",
                "s0_heldout_score": priv_gt["s0_heldout_score"],
                "s_star_heldout_j_global": priv_gt["s_star_heldout_j_global"],
                "ground_truth_file": str(gt_path.relative_to(priv_root)).replace("\\", "/"),
                "ground_truth_sha256": gt_sha,
            })

    pub_manifest = {
        "schema_version": "openaction-traffic-public-manifest/1.0",
        "total_cases": len(suite["cases"]),
        "total_tasks": len(public_entries),
        "conditions": list(ALL_CONDITIONS),
        "total_prompt_packages": len(public_entries) * len(ALL_CONDITIONS),
        "case_id_blinding": "Per-case deterministic SHA-256 permutation to neutral Case_01..Case_90 in all LLM-facing titles and Scenario Brief E (zero scenario_id or strategy-keyword case names)",
        "degradation_blinding": "Per-case SHA-256 blinded slots (slot1, slot2, slot3); degradation labels stored strictly in private/",
        "answer_masking": "Zero S* reference solutions, zero validation/heldout seeds, zero performance labels, zero host paths",
        "city_split": suite["summary"]["city_split"],
        "tasks": public_entries,
    }
    priv_manifest = {
        "schema_version": "openaction-traffic-private-manifest/1.0",
        "total_cases": len(suite["cases"]),
        "total_tasks": len(private_entries),
        "conditions": list(ALL_CONDITIONS),
        "lookup_by_case_and_degradation": lookup_by_case_deg,
        "tasks": private_entries,
    }
    _write_json(pub_root / "public_manifest.json", pub_manifest)
    _write_json(priv_root / "private_manifest.json", priv_manifest)
    print(
        f"Packaged {len(public_entries)} public tasks ({len(public_entries) * len(ALL_CONDITIONS)} prompt packages) "
        f"and {len(private_entries)} private ground-truth records under {PKG_ROOT}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
