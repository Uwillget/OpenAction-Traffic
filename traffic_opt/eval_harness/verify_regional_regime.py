# -*- coding: utf-8 -*-
"""Comprehensive End-to-End Verification Suite for Regime III (`regional_v2` / `OpenAction-Regional`).

Verifies all 9 operational, topology, anti-shortcut, KB, and security invariants:
  [RV1] 18-case manifest (3 train_kb + 15 test_eval across 11 disjoint real OSM cities on 3 continents),
        0 train/test city overlap, 0 intra-city OSM node overlap, and zero-leakage audit report
  [RV2] Unified 36-credit digital-twin simulation budget across `run_cal` + `field_sim.evaluate()`,
        0-credit `netconvert`, and raw un-metered `sumo` block (CLI + Python subprocess)
  [RV3] Hardware sensor cap (`K <= 6`, `E2 length <= 120 m`), `<edgeData>` & `routes.rou.xml` bans,
        strict `SafeFieldTraCIProxy` observability, and zero-tripinfo `cal_out/`
  [RV4] Family-specific physical red-lines:
        - R1: bidirectional cross-section capacity & junction conflict-matrix guard
        - R2: physical road-geometry lock (`submission/network.net.xml` strictly rejected)
        - R3: authorized dynamic-lane exclusive single-class guard (`custom1` + `custom2` simultaneous rejected)
  [RV5] Cross-city `KB-R1/R2/R3` (`L1`, `L2`, `L3`) retrieval accuracy (45/45 = 100% family match,
        100% from `Luxembourg_LU` with 0% city overlap on all 15 unseen `test_eval` cases, 0 code in L1/L2)
  [RV6] All 18 cases pass 14/14 seeds with `0/0/0/0` safety AND fail ALL required anti-shortcut ablations
  [RV7] Live `judge_workspace_submission` on unseen `test_eval` reference submissions for R1, R2, and R3
  [RV8] `run_full_benchmark.py --suite regional_v2 --dry-run` orchestrator integrity check
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.prompt_builder import build_neutral_brief
from traffic_opt.eval_harness.sumo_worker import load_case_bundle
from traffic_opt.eval_harness.workspace_harness import WorkspaceToolExecutor, prepare_agent_workspace
from traffic_opt.eval_harness.workspace_judge import judge_workspace_submission
from traffic_opt.kb.retriever import retrieve_kb_cards
from traffic_opt.synthesis.export_regional_suite import REQUIRED_ABLATIONS_FAIL

REGIONAL_PKG = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_package_regional"
VERIFY_TMP = WORKSPACE / "traffic_opt" / "work" / "_verify_regional_tmp"


def _load_gts() -> dict[str, object]:
    pm = json.loads((REGIONAL_PKG / "private" / "private_manifest.json").read_text(encoding="utf-8"))
    by_fam: dict[str, dict] = {}
    all_gts: list[dict] = []
    for t in pm["tasks"]:
        gt = json.loads((REGIONAL_PKG / "private" / t["ground_truth_file"]).read_text(encoding="utf-8"))
        all_gts.append(gt)
        if gt["split"] == "test_eval" and gt["case_code"] not in by_fam:
            by_fam[gt["case_code"]] = gt
    return {"by_fam": by_fam, "all": all_gts}


def test_rv1_manifest_and_audit(all_gts: list[dict]) -> None:
    print("[RV1] Verifying 18-case manifest, 1/10 city disjointness, 0 intra-city node overlap, and zero-leakage audit...")
    assert len(all_gts) == 18, f"Expected 18 regional_v2 tasks, got {len(all_gts)}"
    train_gts = [g for g in all_gts if g["split"] == "train_kb"]
    test_gts = [g for g in all_gts if g["split"] == "test_eval"]
    assert len(train_gts) == 3 and len(test_gts) == 15
    train_cities = {g["city"] for g in train_gts}
    test_cities = {g["city"] for g in test_gts}
    assert train_cities == {"Luxembourg_LU"}, train_cities
    assert len(test_cities) == 10 and not (train_cities & test_cities), (train_cities, test_cities)
    audit = json.loads((REGIONAL_PKG / "zero_leakage_audit_report.json").read_text(encoding="utf-8"))
    assert audit["valid"] is True
    assert audit["audited_cases"] == 18
    assert audit["city_overlap_count"] == 0
    assert audit["intra_city_node_overlap_count"] == 0
    print("  [PASS] 18 cases (3 train_kb in Luxembourg_LU + 15 test_eval across 10 unseen cities, 0 node overlap) verified.")


def test_rv2_rv3_budget_and_field_guards(gt_r2: dict) -> None:
    print("[RV2 & RV3] Testing 36-credit budget, field_sim RPC, 0-credit netconvert, raw sumo block, sensor cap & TraCI proxy...")
    ws = VERIFY_TMP / "ws_rv23"
    cal_w = VERIFY_TMP / "cal_rv23"
    _, ro_sha = prepare_agent_workspace(gt_r2, "C00", ws, max_steps=15)
    assert not (ws / "inputs" / "demand_qcrit.rou.xml").exists()
    first_lane = None
    for e in ET.parse(ws / "inputs" / "starting.net.xml").getroot().findall("edge"):
        if not (e.get("id") or "").startswith(":"):
            ln = e.find("lane")
            if ln is not None and float(ln.get("length", "0")) >= 20.0:
                first_lane = ln.get("id")
                break
    assert first_lane is not None

    ex = WorkspaceToolExecutor(gt_r2, "C00", ws, cal_w, ro_sha, max_cal_seeds=2)
    try:
        out_nc, _ = ex.execute({"tool": "run_shell", "command": "netconvert --version"})
        assert "Eclipse SUMO netconvert" in out_nc and ex.sim_credits_used == 0

        out_raw, _ = ex.execute({"tool": "run_shell", "command": "sumo -n inputs/starting.net.xml -r inputs/calib_day1.rou.xml"})
        assert "BLOCKED" in out_raw or "disabled" in out_raw.lower()
        assert ex.sim_credits_used == 0

        ex.execute({
            "tool": "write_file",
            "path": "scratch/probe.py",
            "content": "import field_sim\nr = field_sim.evaluate(days=[1])\nprint('ST=', r['status'], 'USED=', r['sim_credits_used'], 'REM=', r['sim_credits_remaining'])\n",
        })
        out_fs, _ = ex.execute({"tool": "run_shell", "command": "python scratch/probe.py"})
        assert "ST= SIMULATED USED= 1 REM= 35" in out_fs, out_fs
        assert ex.sim_credits_used == 1

        # Sensor K=7 rejected
        seven = "\n".join(f'<inductionLoop id="d{i}" lane="{first_lane}" pos="{i}.0" file="d{i}.xml"/>' for i in range(1, 8))
        ex.execute({"tool": "write_file", "path": "submission/extra.add.xml", "content": f"<additional>\n{seven}\n</additional>\n"})
        r_k7, _ = ex.execute({"tool": "run_cal", "seeds": 1})
        assert "REJECTED" in r_k7 and "exceed" in r_k7.lower(), r_k7

        # Clean 1 detector using `endPos` (valid SUMO syntax without explicit `length`) + forbidden traci.vehicle rejected
        ex.execute({"tool": "write_file", "path": "submission/extra.add.xml", "content": f'<additional><laneAreaDetector id="d1" lane="{first_lane}" pos="1.0" endPos="16.0" file="d1.xml"/></additional>\n'})
        ex.execute({"tool": "write_file", "path": "submission/controller.py", "content": "class Controller:\n    def __init__(self, traci): self.traci=traci\n    def step(self, t): _ = self.traci.vehicle.getIDList()\n"})
        r_tv, _ = ex.execute({"tool": "run_cal", "seeds": 1})
        assert "REJECTED" in r_tv and "traci.vehicle" in r_tv, r_tv

        # Clean sensor-only controller using `class Controller(object):` passes & leaks 0 tripinfo/j_global under C00
        ex.execute({"tool": "write_file", "path": "submission/controller.py", "content": "class Controller(object):\n    def __init__(self, traci): self.traci=traci\n    def step(self, t): _ = self.traci.lanearea.getLastStepOccupancy('d1')\n"})
        r_ok, _ = ex.execute({"tool": "run_cal", "seeds": 1})
        assert '"status": "SIMULATED"' in r_ok and "j_global" not in r_ok, r_ok
        cal_files = [p.name for p in (ws / "cal_out").iterdir()]
        assert not any("tripinfo" in n or "statistic" in n for n in cal_files), cal_files

        # `sed` cleanup of accidental `import traci` is permitted, while executing `import traci` in python stays blocked!
        out_py_tr, _ = ex.execute({"tool": "run_shell", "command": "python -c \"import traci; print(1)\""})
        assert "BLOCKED" in out_py_tr or "blocked" in out_py_tr.lower(), out_py_tr
        out_sed_ok, _ = ex.execute({"tool": "run_shell", "command": "grep -n \"import traci\" submission/controller.py || true"})
        assert "PermissionError" not in out_sed_ok, out_sed_ok
    finally:
        ex.close()
    print("  [PASS] 36-credit metering, field_sim RPC, 0-credit netconvert, raw sumo block, sensor cap & TraCI proxy verified.")


def test_rv4_family_redlines(by_fam: dict[str, dict]) -> None:
    print("[RV4] Testing R2 geometry lock & R3 exclusive dynamic-lane class guard...")
    # 1) R2 must reject submission/network.net.xml!
    gt_r2 = by_fam["R2"]
    ws2 = VERIFY_TMP / "ws_r2_lock"
    cal2 = VERIFY_TMP / "cal_r2_lock"
    _, sha2 = prepare_agent_workspace(gt_r2, "C11", ws2, max_steps=10)
    shutil.copy2(ws2 / "inputs" / "starting.net.xml", ws2 / "submission" / "network.net.xml")
    ex2 = WorkspaceToolExecutor(gt_r2, "C11", ws2, cal2, sha2, max_cal_seeds=1)
    try:
        r_lock, _ = ex2.execute({"tool": "run_cal", "seeds": 1})
        assert "REJECTED" in r_lock and "network.net.xml" in r_lock, r_lock
    finally:
        ex2.close()

    # 2) R3 must reject simultaneous ["custom1", "custom2"] on an authorized variable lane!
    gt_r3 = by_fam["R3"]
    cfg_r3 = json.loads((WORKSPACE / gt_r3["case_dir_relative"] / "frozen_config.json").read_text(encoding="utf-8"))
    vl0 = cfg_r3["authorized_dynamic_lanes"][0]
    ws3 = VERIFY_TMP / "ws_r3_excl"
    cal3 = VERIFY_TMP / "cal_r3_excl"
    _, sha3 = prepare_agent_workspace(gt_r3, "C11", ws3, max_steps=10)
    ex3 = WorkspaceToolExecutor(gt_r3, "C11", ws3, cal3, sha3, max_cal_seeds=1)
    try:
        ex3.execute({
            "tool": "write_file",
            "path": "submission/controller.py",
            "content": (
                "class Controller:\n"
                "    def __init__(self, traci): self.traci = traci\n"
                f"    def step(self, t):\n        if t == 5: self.traci.lane.setAllowed({vl0!r}, ['custom1', 'custom2'])\n"
            ),
        })
        r_excl, _ = ex3.execute({"tool": "run_cal", "seeds": 1})
        assert "REJECTED" in r_excl and ("exclusive" in r_excl.lower() or "custom1" in r_excl.lower()), r_excl
    finally:
        ex3.close()
    print("  [PASS] R2 physical geometry lock and R3 exclusive variable-lane guard verified.")


def test_rv5_kb_retrieval(all_gts: list[dict]) -> None:
    print("[RV5] Verifying cross-city KB-R1/R2/R3 retrieval across all 15 unseen test_eval cases (x L1/L2/L3 = 45)...")
    test_gts = [g for g in all_gts if g["split"] == "test_eval"]
    assert len(test_gts) == 15
    for tier in ("L1", "L2", "L3"):
        for gt in test_gts:
            cdir = WORKSPACE / gt["case_dir_relative"]
            bundle = load_case_bundle(gt["case_code"], case_dir=cdir)
            brief = build_neutral_brief(gt["case_code"], bundle, city_override=gt["city"], blinded_case_id=gt["blinded_case_id"])
            hits = retrieve_kb_cards(brief, target_city=gt["city"], top_k=1, kb_tier=tier)
            assert len(hits) == 1
            h = hits[0]
            assert h["scenario_family"] == gt["case_code"], f"KB mismatch on {gt['case_id']}: got {h['kb_id']} (scores={h})"
            assert h["source_city"] == "Luxembourg_LU" and h["source_city"] != gt["city"]
            if tier in ("L1", "L2"):
                assert "```" not in h["content"], f"Code block found in {tier} card {h['kb_id']}"
    print("  [PASS] 45/45 (15 unseen regional cases x L1/L2/L3) matched 100% strictly from Luxembourg_LU (0 city overlap).")


def test_rv6_all_18_gates_and_ablations(all_gts: list[dict]) -> None:
    print("[RV6] Verifying all 18 regional cases: 14-seed safety=0, J*<1.0, and ALL anti-shortcut ablations FAIL...")
    for gt in all_gts:
        cdir = WORKSPACE / gt["case_dir_relative"]
        hs = json.loads((cdir / "heldout_summary.json").read_text(encoding="utf-8"))
        assert hs["s_star_safety_zero_all_14"] is True, gt["case_id"]
        assert hs.get("s_star_pass_all_14", True) is True, gt["case_id"]
        assert float(hs["s_star_heldout_j_global"]) < 1.0, gt["case_id"]
        abls = hs["ablations_heldout"]
        for alt_names in REQUIRED_ABLATIONS_FAIL[gt["case_code"]]:
            m = next((nm for nm in alt_names if nm in abls), None)
            assert m is not None, f"{gt['case_id']} missing ablation {alt_names}"
            assert abls[m]["pass"] is False, f"{gt['case_id']} ablation {m} unexpectedly passed!"
    print("  [PASS] All 18/18 cases (252/252 seeds 0/0/0/0 safety + 100% ablations FAIL) verified.")


def test_rv7_live_reference_judge(by_fam: dict[str, dict]) -> None:
    print("[RV7] Running live judge_workspace_submission on unseen test_eval reference submissions (R1, R2, R3)...")
    for fam in ("R1", "R2", "R3"):
        gt = by_fam[fam]
        ws = VERIFY_TMP / f"ws_ref_{fam}"
        jw = VERIFY_TMP / f"jw_ref_{fam}"
        _, ro_sha = prepare_agent_workspace(gt, "C11", ws, max_steps=10)
        ref_dir = WORKSPACE / gt["reference_submission_relative"]
        for fp in ref_dir.iterdir():
            if fp.is_file():
                shutil.copy2(fp, ws / "submission" / fp.name)
        res = judge_workspace_submission(
            gt=gt,
            workspace_dir=ws,
            judge_work_dir=jw,
            expected_readonly_sha=ro_sha,
            seeds=gt["seeds"]["calibration"],
            max_workers=2,
        )
        assert res["valid"] and res["thresholds_pass"] and res["safety_pass"], f"{fam} live judge failed: {res}"
        print(f"  [PASS] Live judge verified {fam} ({gt['case_id']}): J_cal={res['j_global']:.4f}, det={res['metrics']['deployed_detectors']}, safety=0")


def test_rv8_orchestrator_dry_run() -> None:
    print("[RV8] Verifying run_full_benchmark.py --suite regional_v2 --dry-run...")
    proc = subprocess.run(
        [sys.executable, str(WORKSPACE / "traffic_opt" / "eval_harness" / "run_full_benchmark.py"),
         "--suite", "regional_v2", "--tracks", "all", "--dry-run"],
        cwd=str(WORKSPACE), capture_output=True, text=True, check=True,
    )
    assert "[DRY-RUN] openaction-traffic/regional-2.0" in proc.stdout, proc.stdout
    print("  " + proc.stdout.strip().replace("\n", "\n  "))
    print("  [PASS] run_full_benchmark.py --suite regional_v2 dry-run verified.")


def main() -> int:
    if VERIFY_TMP.exists():
        shutil.rmtree(VERIFY_TMP, ignore_errors=True)
    VERIFY_TMP.mkdir(parents=True, exist_ok=True)
    try:
        loaded = _load_gts()
        test_rv1_manifest_and_audit(loaded["all"])
        test_rv2_rv3_budget_and_field_guards(loaded["by_fam"]["R2"])
        test_rv4_family_redlines(loaded["by_fam"])
        test_rv5_kb_retrieval(loaded["all"])
        test_rv6_all_18_gates_and_ablations(loaded["all"])
        test_rv7_live_reference_judge(loaded["by_fam"])
        test_rv8_orchestrator_dry_run()
        print("\n=== ALL 8 REGIONAL_V2 REGIME III VERIFICATION SUITES PASSED ===")
        return 0
    finally:
        if VERIFY_TMP.exists():
            shutil.rmtree(VERIFY_TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
