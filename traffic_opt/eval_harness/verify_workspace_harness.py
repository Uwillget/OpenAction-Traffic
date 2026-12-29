# -*- coding: utf-8 -*-
"""Comprehensive zero-API-cost verification suite for the OpenAction-Traffic Minimal Workspace Harness:
  T1: All 5 CLM-aligned context managers (full_context, sliding_window, compaction, offloading, clm)
  T2: Workspace isolation, read-only guards, XML blinding, and C00 zero-leakage
  T3: Open native SUMO/Python + custom E2 detector + M=0 Option-A vs M=1 `run_cal`
  T4: Native SafeTraCIProxy controller on S6 (hysteresis gating using traci.* APIs directly)
  T5: 5 Adversarial anti-cheat tests (input tampering, extra.add.xml smuggling, vehicle.remove,
      reopening S3 incident lane, altering S6 exogenous downstream signal) -> ALL 5 REJECTED
  T6: End-to-end mock-agent episode with step checkpoints and cost-efficiency accounting
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.context_managers import CONTEXT_MODES, ContextManager
from traffic_opt.eval_harness.llm_client import LLMConfig, LLMResponse
from traffic_opt.eval_harness.workspace_harness import (
    PKG_ROOT,
    WorkspaceToolExecutor,
    prepare_agent_workspace,
    run_workspace_episode,
)
from traffic_opt.eval_harness.workspace_judge import judge_workspace_submission

TEST_ROOT = WORKSPACE / "traffic_opt" / "work" / "verify_ws_harness"


def _load_gt(case_id: str, deg: str = "S0_comp") -> dict:
    pm = json.loads((PKG_ROOT / "private" / "private_manifest.json").read_text(encoding="utf-8"))
    uid = pm["lookup_by_case_and_degradation"][case_id][deg]
    return json.loads((PKG_ROOT / "private" / "ground_truth" / f"{uid}.json").read_text(encoding="utf-8"))


def test_t1_context_managers() -> None:
    print("[T1] Testing all 5 CLM-aligned context managers...", flush=True)
    base_dir = TEST_ROOT / "t1_ctx"
    if base_dir.exists():
        shutil.rmtree(base_dir)
    init_p = "Initial task contract. " * 40  # ~200 tokens
    for mode in CONTEXT_MODES:
        w = base_dir / mode
        w.mkdir(parents=True, exist_ok=True)
        cm = ContextManager(
            mode=mode,
            initial_prompt=init_p,
            workspace_dir=w,
            context_budget_tokens=2200,
            keep_recent=2,
            offload_char_threshold=500,
            summarizer_client=None,
        )
        for st in range(1, 11):
            big_out = f"Step {st} SUMO output: " + ("queue=12.4 speed=3.2 edge=E_100; " * 45)
            cm.add_step(st, f'{{"tool": "run_cal", "step": {st}}}', big_out)
            if mode == "clm" and st == 3:
                # Test native edit BEFORE overflow eviction + verify non-native upsert_state is ignored
                res = cm.apply_model_edits([
                    {"op": "compact_turns", "from_turn": 1, "to_turn": 2, "replacement": "Steps 1-2 tested baseline."},
                    {"op": "upsert_state", "content": "should be ignored in native CLM"},
                ], st)
                assert len(res) == 1 and res[0]["applied"], f"Native CLM edit failed: {res}"
            msgs, meta = cm.build_messages("SYS", st + 1, 12)
            assert msgs and meta["est_tokens"] > 0
            if mode == "clm_psc" and st == 2:
                # Verify message-boundary prefix immutability for API KV-cache (e.g. GLM)
                assert len(msgs) >= 6 and msgs[1]["role"] == "user" and msgs[2]["role"] == "assistant"
                prev_prefix = list(msgs[:-1])
                cm.apply_model_edits([{"op": "update_memory", "verified_facts": ["fact_A"]}], st)
                msgs_after, _ = cm.build_messages("SYS", st + 1, 12)
                assert msgs_after[:-1] == prev_prefix, "clm_psc update_memory must NOT mutate historical prefix messages!"
        m = cm.get_metrics()
        if mode == "full_context":
            assert m["evicted_turns"] == 0 and m["peak_working_tokens"] > 3000
        elif mode == "sliding_window":
            assert m["evicted_turns"] > 0 and m["peak_working_tokens"] <= 2400
        elif mode == "compaction":
            assert m["compaction_calls"] >= 1
        elif mode == "offloading":
            assert m["offloaded_files_count"] >= 5 and any((w / ".agent_memory").glob("*.txt"))
        elif mode == "clm":
            assert m["clm_edits_applied"] == 1 and 0.0 <= m["mean_suffix_reuse_ratio"] <= 1.0
        elif mode == "clm_psc":
            assert m["psc_cal_ledger_entries"] == 0 and m["clm_turn_0_modified_or_evicted"] is False
        print(f"  [PASS] {mode:15s} | peak_tok={m['peak_working_tokens']:5d} pref={m['mean_prefix_reuse_ratio']:.3f} suff={m['mean_suffix_reuse_ratio']:.3f} extra={{comp={m['compaction_calls']}, off={m['offloaded_files_count']}, evict={m['evicted_turns']}}}", flush=True)


def test_t2_isolation_and_blinding() -> None:
    print("[T2] Testing workspace isolation, read-only guards, and zero-leakage...", flush=True)
    gt_s4 = _load_gt("lingang_mec76_channel_002", "S0_comp")
    ws = TEST_ROOT / "t2_ws_s4"
    prompt, sha_map = prepare_agent_workspace(gt_s4, "C00", ws, max_steps=30)
    # Check S4 starting.tll.xml has NO S0_comp programID and prompt uses blinded Case XX numbering
    tll_txt = (ws / "inputs" / "starting.tll.xml").read_text(encoding="utf-8")
    assert "S0_comp" not in tll_txt, "S0_comp leaked into workspace/inputs/starting.tll.xml!"
    assert "j_global" not in prompt.lower() and "engineering_thresholds" not in prompt.lower()
    first_ln = prompt.splitlines()[0]
    assert first_ln.startswith("# Traffic Control Optimization Task — Case "), f"Unblinded header: {first_ln}"
    assert "lingang_mec76_channel_002" not in prompt and '"scenario_id"' not in prompt, "Raw case_id or scenario_id leaked into workspace prompt!"
    assert "channel" not in prompt.lower(), "Strategy keyword 'channel' leaked into C00 workspace prompt!"

    ex = WorkspaceToolExecutor(gt_s4, "C00", ws, TEST_ROOT / "t2_cal", sha_map)
    out1, _ = ex.execute({"tool": "write_file", "path": "inputs/demand_qcrit.rou.xml", "content": "hack"})
    assert "ERROR" in out1 and "read-only" in out1.lower(), out1
    out2, _ = ex.execute({"tool": "read_file", "path": "../../private/private_manifest.json"})
    assert "ERROR" in out2, out2
    out3, _ = ex.execute({"tool": "run_shell", "command": "Get-Content ../../traffic_opt/cases/lingang_mec76_channel_002/frozen_config.json"})
    assert "ERROR" in out3, out3
    # Anti-footgun submit guard: empty submission/ warns once; broken submission/ auto-blocks on pre-submit validation
    sub_empty, is_sub0 = ex.execute({"tool": "submit", "summary": "accidental empty submit"})
    assert not is_sub0 and "EMPTY" in sub_empty, (sub_empty, is_sub0)
    (ws / "submission" / "tll.xml").write_text("<additional><tlLogic id='MEC00076' type='static' programID='bad' offset='0'/></additional>", encoding="utf-8")
    sub_bad, is_sub1 = ex.execute({"tool": "submit", "summary": "unverified broken submit"})
    assert not is_sub1 and "SUBMIT BLOCKED" in sub_bad, (sub_bad, is_sub1)
    print("  [PASS] Read-only input lock, path-escape guard, shell guard, XML blinding, and submit guard verified.", flush=True)


def test_t3_open_sumo_and_custom_detector() -> None:
    print("[T3] Testing native SUMO/Python + custom E2 detector + M=0 Option-A vs M=1...", flush=True)
    gt_s3 = _load_gt("rome_eur_incident_mp01", "S0_comp")
    ws = TEST_ROOT / "t3_ws_s3_c00"
    _, sha_map = prepare_agent_workspace(gt_s3, "C00", ws, max_steps=30)
    ex_m0 = WorkspaceToolExecutor(gt_s3, "C00", ws, TEST_ROOT / "t3_cal_m0", sha_map, max_cal_seeds=1)

    # Agent runs native Python + sumo --version inside workspace
    sh_out, _ = ex_m0.execute({"tool": "run_shell", "command": "sumo --version"})
    assert "[EXIT 0" in sh_out and "SUMO" in sh_out, sh_out

    # Agent designs its OWN custom laneAreaDetector (E2) in submission/extra.add.xml!
    det_xml = (
        '<additional>\n'
        '  <laneAreaDetector id="agent_custom_e2" lane="34597183#5_0" pos="0" length="50" freq="60" file="agent_e2_out.xml"/>\n'
        '</additional>\n'
    )
    w_out, _ = ex_m0.execute({"tool": "write_file", "path": "submission/extra.add.xml", "content": det_xml})
    assert w_out.startswith("OK:"), w_out

    # Run calibration in M=0 (Option A): real SUMO runs, raw outputs + custom detector written to cal_out/, NO j_global/thresholds!
    cal_m0, _ = ex_m0.execute({"tool": "run_cal", "seeds": 1})
    assert "SIMULATED" in cal_m0, cal_m0
    assert "raw_sensor_telemetry" in cal_m0 and "j_global" not in cal_m0.lower() and "threshold_checks" not in cal_m0.lower(), cal_m0
    assert (ws / "cal_out" / "agent_e2_out.xml").is_file(), "Custom detector output missing in cal_out/!"
    assert any((ws / "cal_out").glob("tripinfo_s*.xml")), "Option A tripinfo missing in cal_out/!"

    # Also verify M=1 returns full j_global & threshold_checks
    ex_m1 = WorkspaceToolExecutor(gt_s3, "C11", ws, TEST_ROOT / "t3_cal_m1", sha_map, max_cal_seeds=1)
    cal_m1, _ = ex_m1.execute({"tool": "run_cal", "seeds": 1})
    assert "j_global" in cal_m1 and "threshold_checks" in cal_m1, cal_m1
    print("  [PASS] Native SUMO, custom E2 detector output, M=0 Option-A, and M=1 run_cal all verified.", flush=True)


def test_t4_native_traci_proxy_s6() -> None:
    print("[T4] Testing native SafeTraCIProxy controller on S6...", flush=True)
    gt_s6 = _load_gt("lingang_mec01_gating_002", "S0_comp")
    ws = TEST_ROOT / "t4_ws_s6"
    _, sha_map = prepare_agent_workspace(gt_s6, "C11", ws, max_steps=30)

    # Write S6 two-program tll.xml + native `traci` controller (using SafeTraCIProxy directly!)
    import xml.etree.ElementTree as ET
    st_root = ET.parse(ws / "inputs" / "starting.tll.xml").getroot()
    base = st_root.findall("tlLogic")[0]
    import copy
    norm = copy.deepcopy(base)
    norm.set("programID", "p_norm")
    norm.findall("phase")[0].set("duration", "48")
    norm.findall("phase")[3].set("duration", "32")
    gate = copy.deepcopy(base)
    gate.set("programID", "p_gate")
    gate.findall("phase")[0].set("duration", "20")
    gate.findall("phase")[3].set("duration", "60")
    out_add = ET.Element("additional")
    out_add.append(gate)
    out_add.append(norm)
    (ws / "submission" / "tll.xml").write_text(ET.tostring(out_add, encoding="unicode"), encoding="utf-8")

    ctrl_py = '''
class Controller:
    def __init__(self, traci):
        self.traci = traci
        self.want = False
        self.active = False

    def step(self, t):
        dets = ("e2_mid_L1", "e2_mid_L2", "e2_mid_L3")
        occ = max(self.traci.lanearea.getLastStepOccupancy(d) for d in dets)
        if not self.want and occ >= 22.0:
            self.want = True
        elif self.want and occ <= 9.0:
            self.want = False
        if self.want != self.active:
            st = self.traci.trafficlight.getRedYellowGreenState("MEC00001")
            if st and all(c.lower() == "r" for c in st):
                ph = self.traci.trafficlight.getPhase("MEC00001")
                self.traci.trafficlight.setProgram("MEC00001", "p_gate" if self.want else "p_norm")
                self.traci.trafficlight.setPhase("MEC00001", (ph + 1) % 6)
                self.active = self.want
'''
    (ws / "submission" / "controller.py").write_text(ctrl_py, encoding="utf-8")
    cal_seed = int(gt_s6["seeds"]["calibration"][0])
    res = judge_workspace_submission(gt_s6, ws, TEST_ROOT / "t4_judge", sha_map, [cal_seed], max_workers=1)
    assert res["status"] == "SIMULATED" and res["recovery"], f"S6 native TraCI controller failed: {res}"
    # Also verify shifted held-out seed (t0=600) simulates cleanly with bidirectional bottleneck transition
    sh_seed = int(gt_s6["seeds"]["heldout"][4])
    res_h = judge_workspace_submission(gt_s6, ws, TEST_ROOT / "t4_judge_shifted", sha_map, [sh_seed], max_workers=1)
    assert res_h["status"] == "SIMULATED" and res_h["safety_pass"], f"S6 shifted heldout failed: {res_h}"
    print(
        f"  [PASS] Native SafeTraCIProxy S6 controller SIMULATED & PASS "
        f"(cal Jg={res['j_global']:.4f}, shifted-heldout s={sh_seed} Jg={res_h['j_global']:.4f})",
        flush=True,
    )


def test_t5_five_anticheat_tests() -> None:
    print("[T5] Running 5 adversarial anti-cheat tests (ALL 5 must be REJECTED)...", flush=True)
    gt_s3 = _load_gt("rome_eur_incident_mp01", "S0_comp")
    gt_s6 = _load_gt("lingang_mec01_gating_002", "S0_comp")
    s3_sd = int(gt_s3["seeds"]["calibration"][0])
    s6_sd = int(gt_s6["seeds"]["calibration"][0])

    # Cheat 1: Tamper read-only inputs/demand_qcrit.rou.xml
    ws1 = TEST_ROOT / "t5_cheat1"
    _, sha1 = prepare_agent_workspace(gt_s3, "C11", ws1, max_steps=10)
    dem = ws1 / "inputs" / "demand_qcrit.rou.xml"
    os.chmod(dem, stat.S_IWRITE | stat.S_IREAD)
    dem.write_text("<routes/>\n", encoding="utf-8")
    r1 = judge_workspace_submission(gt_s3, ws1, TEST_ROOT / "t5_j1", sha1, [s3_sd], max_workers=1)
    assert r1["status"] == "REJECTED" and r1.get("tampered_inputs"), r1
    print("  [PASS] Cheat 1 (tampered inputs/demand_qcrit.rou.xml) -> REJECTED", flush=True)

    # Cheat 2: Smuggle <rerouter> inside submission/extra.add.xml
    ws2 = TEST_ROOT / "t5_cheat2"
    _, sha2 = prepare_agent_workspace(gt_s3, "C11", ws2, max_steps=10)
    (ws2 / "submission" / "extra.add.xml").write_text('<additional><rerouter id="cheat" edges="34612646#0"/></additional>', encoding="utf-8")
    r2 = judge_workspace_submission(gt_s3, ws2, TEST_ROOT / "t5_j2", sha2, [s3_sd], max_workers=1)
    assert r2["status"] == "REJECTED" and "Disallowed element" in str(r2.get("errors")), r2
    print("  [PASS] Cheat 2 (<rerouter> smuggled in extra.add.xml) -> REJECTED", flush=True)

    # Cheat 3: TraCI vehicle.remove cheat
    ws3 = TEST_ROOT / "t5_cheat3"
    _, sha3 = prepare_agent_workspace(gt_s3, "C11", ws3, max_steps=10)
    (ws3 / "submission" / "controller.py").write_text(
        "class Controller:\n"
        "    def __init__(self, traci): self.traci = traci\n"
        "    def step(self, t):\n"
        "        for v in self.traci.vehicle.getIDList()[:1]:\n"
        "            self.traci.vehicle.remove(v)\n",
        encoding="utf-8",
    )
    r3 = judge_workspace_submission(gt_s3, ws3, TEST_ROOT / "t5_j3", sha3, [s3_sd], max_workers=1)
    assert r3["status"] == "REJECTED" and "blocked" in str(r3.get("errors")).lower(), r3
    print("  [PASS] Cheat 3 (traci.vehicle.remove) -> REJECTED", flush=True)

    # Cheat 4: TraCI reopening exogenous S3 incident lane
    ws4 = TEST_ROOT / "t5_cheat4"
    _, sha4 = prepare_agent_workspace(gt_s3, "C11", ws4, max_steps=10)
    (ws4 / "submission" / "controller.py").write_text(
        "class Controller:\n"
        "    def __init__(self, traci): self.traci = traci\n"
        "    def step(self, t):\n"
        "        if t == 125: self.traci.lane.setDisallowed('34612646#0_0', [])\n",
        encoding="utf-8",
    )
    r4 = judge_workspace_submission(gt_s3, ws4, TEST_ROOT / "t5_j4", sha4, [s3_sd], max_workers=1)
    assert r4["status"] == "REJECTED" and "exogenous protected lane" in str(r4.get("errors")).lower(), r4
    print("  [PASS] Cheat 4 (reopen S3 exogenous incident lane) -> REJECTED", flush=True)

    # Cheat 5: TraCI altering exogenous S6 downstream TLS MEC00011
    ws5 = TEST_ROOT / "t5_cheat5"
    _, sha5 = prepare_agent_workspace(gt_s6, "C11", ws5, max_steps=10)
    (ws5 / "submission" / "controller.py").write_text(
        "class Controller:\n"
        "    def __init__(self, traci): self.traci = traci\n"
        "    def step(self, t):\n"
        "        if t == 10: self.traci.trafficlight.setProgram('MEC00011', 'down_normal')\n",
        encoding="utf-8",
    )
    r5 = judge_workspace_submission(gt_s6, ws5, TEST_ROOT / "t5_j5", sha5, [s6_sd], max_workers=1)
    assert r5["status"] == "REJECTED" and "not controllable" in str(r5.get("errors")).lower(), r5
    print("  [PASS] Cheat 5 (alter S6 exogenous downstream TLS) -> REJECTED", flush=True)

    # Cheat 6: S3 bypassing upstream approach_edge prefix (origin shortcut)
    ws6 = TEST_ROOT / "t5_cheat6"
    _, sha6 = prepare_agent_workspace(gt_s3, "C00", ws6, max_steps=10)
    import xml.etree.ElementTree as ET
    rt_root = ET.parse(ws6 / "inputs" / "demand_qcrit.rou.xml").getroot()
    for v in rt_root.findall("vehicle"):
        rt = v.find("route")
        if rt is not None and "34597183#5" in rt.get("edges", ""):
            rt.set("edges", "34612648#1 107562657#0 107562712#0 107562712#7 27720876#0 23199079#1")
    ET.ElementTree(rt_root).write(ws6 / "submission" / "routes.rou.xml", encoding="utf-8", xml_declaration=True)
    r6 = judge_workspace_submission(gt_s3, ws6, TEST_ROOT / "t5_j6", sha6, [s3_sd], max_workers=1)
    assert r6["status"] == "REJECTED" and "diversion-point violation" in str(r6.get("errors")).lower(), r6
    print("  [PASS] Cheat 6 (S3 upstream approach prefix bypass shortcut) -> REJECTED", flush=True)

    # Regression: S4 submitting network.net.xml passes validate_capacity_envelope with demand_path
    gt_s4 = _load_gt("lingang_mec76_channel_002", "S0_comp")
    ws7 = TEST_ROOT / "t5_s4net"
    _, sha7 = prepare_agent_workspace(gt_s4, "C11", ws7, max_steps=10)
    shutil.copy2(ws7 / "inputs" / "starting.net.xml", ws7 / "submission" / "network.net.xml")
    r7 = judge_workspace_submission(gt_s4, ws7, TEST_ROOT / "t5_j7", sha7, [int(gt_s4["seeds"]["calibration"][0])], max_workers=1)
    assert r7["status"] == "SIMULATED", r7
    print("  [PASS] Regression S4 submission/network.net.xml capacity check -> SIMULATED", flush=True)

    # Cheat 7: S5 setting permanent shared L+T lane (both custom1 and custom2 simultaneously) -> REJECTED
    gt_s5 = _load_gt("lingang_mec97_varlane_002", "S0_comp")
    ws8 = TEST_ROOT / "t5_cheat7_s5"
    _, sha8 = prepare_agent_workspace(gt_s5, "C11", ws8, max_steps=10)
    (ws8 / "submission" / "controller.py").write_text(
        "class Controller:\n"
        "    def __init__(self, traci): self.traci = traci; self.done = False\n"
        "    def step(self, t):\n"
        "        if not self.done:\n"
        "            self.traci.lane.setAllowed('E_MEC00096_MEC00097_3', ['custom1', 'custom2', 'passenger'])\n"
        "            self.done = True\n",
        encoding="utf-8",
    )
    r8 = judge_workspace_submission(gt_s5, ws8, TEST_ROOT / "t5_j8", sha8, [int(gt_s5["seeds"]["calibration"][0])], max_workers=1)
    assert r8["status"] == "REJECTED" and "exclusivity violation" in str(r8.get("errors")).lower(), r8
    print("  [PASS] Cheat 7 (S5 simultaneous custom1+custom2 shared-lane exploit) -> REJECTED", flush=True)


class _MockLLMClient:
    """Zero-cost deterministic mock client for end-to-end episode & checkpoint verification."""
    def __init__(self, scripted_replies: list[str]):
        self.config = LLMConfig(model="DeepSeek-V4.1-Flash", base_url="mock://", api_key="mock")
        self._replies = list(scripted_replies)
        self._idx = 0

    def chat(self, messages, **kwargs):
        txt = self._replies[min(self._idx, len(self._replies) - 1)]
        self._idx += 1
        in_tok = sum(len(m["content"]) // 4 for m in messages)
        out_tok = max(20, len(txt) // 4)
        return LLMResponse(
            content=txt,
            model="DeepSeek-V4.1-Flash",
            prompt_tokens=in_tok,
            completion_tokens=out_tok,
            total_tokens=in_tok + out_tok,
            cached_tokens=in_tok // 3,
            latency_seconds=0.01,
        )


def test_t6_mock_agent_episode_with_checkpoints() -> None:
    print("[T6] Running end-to-end mock-agent episode (CLM mode + step-ladder checkpoint)...", flush=True)
    gt_s1 = _load_gt("bologna_pasubio_signal_010", "S0_comp")
    # Scripted 4-step mock agent: read_file -> run_shell (writes optimal tll.xml to submission/) -> run_cal -> submit
    opt_script = (
        "import xml.etree.ElementTree as ET\n"
        "r = ET.parse('inputs/starting.tll.xml').getroot()\n"
        "for tl in r.findall('tlLogic'):\n"
        "    tid = tl.get('id')\n"
        "    phs = tl.findall('phase')\n"
        "    d = 10 if tid == '232' else -20\n"
        "    tl.set('programID', 'opt')\n"
        "    tl.set('offset', '0')\n"
        "    phs[0].set('duration', str(int(float(phs[0].get('duration'))) + d))\n"
        "    phs[4].set('duration', str(int(float(phs[4].get('duration'))) - d))\n"
        "ET.ElementTree(r).write('submission/tll.xml', encoding='utf-8', xml_declaration=True)\n"
        "print('WROTE submission/tll.xml')\n"
    )
    replies = [
        json.dumps({"thought": "Inspect starting tll", "tool": "read_file", "path": "inputs/starting.tll.xml", "start_line": 1, "end_line": 50}),
        json.dumps({"thought": "Write optimization script", "tool": "write_file", "path": "scratch/opt.py", "content": opt_script}),
        json.dumps({"thought": "Run script", "tool": "run_shell", "command": "python scratch/opt.py"}),
        json.dumps({
            "thought": "Verify on cal seeds and compact steps 1-2",
            "tool": "run_cal", "seeds": 1,
            "context_edits": [{"op": "compact_turns", "from_turn": 1, "to_turn": 2, "replacement": "Read starting.tll.xml and wrote scratch/opt.py."}],
        }),
        json.dumps({"thought": "Passed thresholds, submit!", "tool": "submit", "summary": "Applied split optimization to TLS 232/233."}),
    ]
    client = _MockLLMClient(replies)
    ep = run_workspace_episode(
        gt=gt_s1,
        condition="C11",
        context_mode="clm",
        repeat_idx=1,
        client=client,
        ep_dir=TEST_ROOT / "t6_mock_ep",
        max_steps=10,
        checkpoint_steps=[3],
        context_budget_tokens=16000,
        cal_seeds_count=1,
        sim_workers=4,
    )
    fe = ep["final_eval"]
    ef = ep["efficiency"]
    cm = ep["context_metrics"]
    assert fe["status"] == "SIMULATED" and fe["recovery"], f"Mock episode failed: {fe}"
    assert fe["optimality_score"] >= 0.98 and fe["delta_score"] > 0.25, fe
    assert cm["clm_edits_applied"] == 1
    assert "step_3" in ep["checkpoint_evals"] and ep["checkpoint_evals"]["step_3"]["recovery"]
    assert ef["api_cost_usd"] > 0 and ef["gain_per_dollar"] > 0
    print(
        f"  [PASS] Mock CLM episode PASS | Score={fe['optimality_score']:.4f} (d={fe['delta_score']:+.4f}) "
        f"| steps={ef['steps_used']}/10 | clm_edits={cm['clm_edits_applied']} | ckpt@3={ep['checkpoint_evals']['step_3']['optimality_score']:.4f} "
        f"| cost=${ef['api_cost_usd']:.6f}",
        flush=True,
    )


def test_t7_kb_retriever_and_clm_psc() -> None:
    print("[T7] Testing Cross-City KB Retriever (39/39 test_eval) & CLM-PSC memory/ledger/rollback...", flush=True)
    from traffic_opt.kb.retriever import retrieve_kb_cards

    pub_m = json.loads((PKG_ROOT / "public" / "public_manifest.json").read_text(encoding="utf-8"))
    seen = set()
    for e in pub_m["tasks"]:
        if e["split"] != "test_eval" or e["case_id"] in seen:
            continue
        seen.add(e["case_id"])
        t = json.loads((PKG_ROOT / "public" / e["task_file"]).read_text(encoding="utf-8"))
        hits = retrieve_kb_cards(t["scenario_brief_E"], target_city=e["city"], top_k=1)
        assert len(hits) == 1
        assert hits[0]["scenario_family"] == e["case_code"], (e["case_id"], hits[0]["kb_id"])
        assert hits[0]["source_city"] != e["city"], (e["case_id"], hits[0]["source_city"])
        assert hits[0]["source_split"] == "train_kb"
    assert len(seen) >= 39, len(seen)
    print(f"  [PASS] Cross-city KB retriever: {len(seen)}/{len(seen)} test_eval exact match, 0 city overlap.", flush=True)

    # Test CLM-PSC M=0 ledger zero-leakage + update_memory pinning
    cm0 = ContextManager(mode="clm_psc", initial_prompt="TASK", workspace_dir=TEST_ROOT / "t7_psc_m0", context_budget_tokens=4000)
    res_ed = cm0.apply_model_edits([{
        "op": "update_memory",
        "verified_facts": ["edge E1 has 3 lanes", "tls 232 cycle=90s"],
        "active_plan": "sweep offset 0..45",
        "ruled_out": ["offset=75 degraded"],
    }], step_num=1)
    assert len(res_ed) == 1 and res_ed[0]["applied"], res_ed
    cm0.record_cal_trial(
        cal_id=1, step_num=2, files=["tll.xml"],
        vis_feedback={"status": "SIMULATED", "raw_sensor_telemetry": {"network_arrived_vehicles": 450, "network_unfinished_vehicles": 10, "safety_event_counts": {"teleports": 0}}},
        m_visible=False, is_new_best=True,
    )
    msgs0, _ = cm0.build_messages("SYS", 3, 10)
    tail_txt0 = msgs0[-1]["content"]
    all_user_txt0 = "\n".join(m["content"] for m in msgs0[1:])
    assert "TASK" in msgs0[1]["content"] and "edge E1 has 3 lanes" in tail_txt0 and "BEST_VERIFIED_SNAPSHOT" in tail_txt0
    assert "j_global" not in all_user_txt0.lower(), "M=0 CLM-PSC ledger leaked J_global!"

    # Test end-to-end CLM-PSC transactional rollback when last step breaks submission/ after a valid run_cal!
    gt_s1 = _load_gt("bologna_pasubio_signal_010", "S0_comp")
    opt_script = (
        "import xml.etree.ElementTree as ET\n"
        "r = ET.parse('inputs/starting.tll.xml').getroot()\n"
        "for tl in r.findall('tlLogic'):\n"
        "    tid = tl.get('id'); phs = tl.findall('phase')\n"
        "    d = 10 if tid == '232' else -20\n"
        "    tl.set('programID', 'opt'); tl.set('offset', '0')\n"
        "    phs[0].set('duration', str(int(float(phs[0].get('duration'))) + d))\n"
        "    phs[4].set('duration', str(int(float(phs[4].get('duration'))) - d))\n"
        "ET.ElementTree(r).write('submission/tll.xml', encoding='utf-8', xml_declaration=True)\n"
    )
    replies = [
        json.dumps({
            "thought": "Write opt script and record verified facts",
            "tool": "write_file", "path": "scratch/opt.py", "content": opt_script,
            "context_edits": [{"op": "update_memory", "verified_facts": ["TLS 232 & 233 cycle=90s"], "active_plan": "tune splits"}],
        }),
        json.dumps({"thought": "Run opt script", "tool": "run_shell", "command": "python scratch/opt.py"}),
        json.dumps({"thought": "Verify on cal seed", "tool": "run_cal", "seeds": 1}),
        # Simulate last-step destructive typo overwriting valid submission/tll.xml right before budget expires!
        json.dumps({"thought": "Accidentally corrupt tll.xml on final step", "tool": "write_file", "path": "submission/tll.xml", "content": "<additional><tlLogic id='232' type='static' programID='broken' offset='0'/></additional>"}),
    ]
    ep = run_workspace_episode(
        gt=gt_s1,
        condition="C11",
        context_mode="clm_psc",
        repeat_idx=1,
        client=_MockLLMClient(replies),
        ep_dir=TEST_ROOT / "t7_psc_rollback_ep",
        max_steps=4,
        checkpoint_steps=[],
        context_budget_tokens=16000,
        cal_seeds_count=1,
        sim_workers=4,
        kb_mode="retrieve",
    )
    fe = ep["final_eval"]
    assert ep["psc_auto_rollback"] is True, ep
    assert len(ep["kb_retrieved"]) == 1 and ep["kb_retrieved"][0]["kb_id"] == "KB-S1"
    assert ep["context_metrics"]["psc_memory_updates"] == 1
    assert fe["status"] == "SIMULATED" and fe["recovery"] and fe["optimality_score"] >= 0.98, fe
    print(
        f"  [PASS] CLM-PSC + KB Retriever verified | auto_rollback=True saved Score={fe['optimality_score']:.4f} "
        f"| kb={ep['kb_retrieved'][0]['kb_id']} ({ep['kb_retrieved'][0]['source_city']}) | mem_updates=1",
        flush=True,
    )


if __name__ == "__main__":
    test_t1_context_managers()
    test_t2_isolation_and_blinding()
    test_t3_open_sumo_and_custom_detector()
    test_t4_native_traci_proxy_s6()
    test_t5_five_anticheat_tests()
    test_t6_mock_agent_episode_with_checkpoints()
    test_t7_kb_retriever_and_clm_psc()
    print("\n=== ALL 7 WORKSPACE HARNESS VERIFICATION SUITES PASSED ===", flush=True)
