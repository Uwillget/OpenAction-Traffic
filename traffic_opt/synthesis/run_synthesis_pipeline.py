# -*- coding: utf-8 -*-
"""Unified Multi-City Benchmark Synthesis Orchestrator for OpenAction-Traffic (S1-S6, v1.0.0).

Coordinates candidate site scheduling, disjoint 24-seed allocation, LLM-assisted parameter
proposals, deterministic SUMO synthesis under dimensionless J_global(S), and 8-gate read-only verification.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.synthesis.synthesis_common import (
    BATCH_WORK_ROOT,
    CASES_ROOT,
    CONFIGS_ROOT,
    allocate_disjoint_seeds,
    cleanup_dir,
    write_json,
)
from traffic_opt.synthesis.synthesize_corridor_cases import (
    synthesize_s1_case,
    synthesize_s2_case,
    synthesize_s3_case,
)
from traffic_opt.synthesis.synthesize_junction_cases import (
    synthesize_s4_case,
    synthesize_s5_case,
    synthesize_s6_case,
)
from traffic_opt.synthesis.verify_case import verify_case
from traffic_opt.eval_harness.llm_client import LLMConfig, OpenAICompatClient, extract_json_object

CAND_DIR = WORKSPACE / "traffic_opt" / "synthesis" / "candidates"
MANIFEST_PATH = WORKSPACE / "traffic_opt" / "synthesis" / "batch_manifest.json"
REJECTED_LOG = WORKSPACE / "traffic_opt" / "synthesis" / "rejected_cases.jsonl"

DEFAULT_BASE_URL = os.environ.get("EVAL_BASE_URL", "https://api.openai.com/v1")
DEFAULT_MODEL = "DeepSeek-V4.1-Flash"

# Existing 6 1.0 anchor cases (must never be duplicated)
EXISTING_ANCHORS: dict[str, dict[str, Any]] = {
    "S1": {"case_id": "bologna_pasubio_signal_010", "network_id": "bologna_pasubio", "nodes": {"232", "233"}},
    "S2": {"case_id": "roma_marconi_borrow_004", "network_id": "rome_eur", "edges": {"997114670#4", "23784996#2"}},
    "S3": {"case_id": "rome_eur_incident_mp01", "network_id": "rome_eur", "edges": {"203041010"}},
    "S4": {"case_id": "lingang_mec76_channel_002", "network_id": "lingang_shanghai", "nodes": {"MEC00076"}},
    "S5": {"case_id": "lingang_mec97_varlane_002", "network_id": "lingang_shanghai", "nodes": {"MEC00097"}},
    "S6": {"case_id": "lingang_mec01_gating_002", "network_id": "lingang_shanghai", "nodes": {"MEC00001", "MEC00011"}},
}

SCENARIO_SLUG = {
    "S1": "signal",
    "S2": "borrow",
    "S3": "incident",
    "S4": "channel",
    "S5": "varlane",
    "S6": "gating",
}

SYNTH_FN = {
    "S1": synthesize_s1_case,
    "S2": synthesize_s2_case,
    "S3": synthesize_s3_case,
    "S4": synthesize_s4_case,
    "S5": synthesize_s5_case,
    "S6": synthesize_s6_case,
}

SCENARIO_SPEC_GUIDE: dict[str, str] = {
    "S1": (
        "Scenario S1 (Coordinated Arterial Split & Offset): 2 adjacent signalized junctions (cycle=90s, 2 green phases summing to 80s). "
        "Baseline starting plan has intentionally mismatched splits (base_main_green_up/dn in [30..50]) and offset (base_offset_dn in [30..60]) "
        "against directional arterial + asymmetric cross-street demand so S0 fails while optimal split+offset S* passes with Score(S0) <= 0.75. "
        "Editable JSON spec keys: demand_scale (0.7..1.5), base_main_green_up (30..50), base_main_green_dn (30..50), base_offset_dn (30..60), "
        "direction_rates_vph: {sb_vph, nb_vph, cross_up_total_vph, cross_dn_total_vph}."
    ),
    "S2": (
        "Scenario S2 (Workzone Contraflow Lane Borrowing): workzone closes (wz_lanes-1) lanes leaving 1 open lane. "
        "Counter-peak demand: SB surges during [120,450) (sb_surge_vph ~2600-3100 to saturate 1 open lane), "
        "NB surges during [0,80) and [500,660) with low trough during [80,500) (nb_mid_vph ~450-650). "
        "CRITICAL PHYSICS: nb_surge_vph MUST be between (opp_lanes-1)*1850+400 and opp_lanes*1800 "
        "(e.g. 2L->2500, 3L->4300, 4L->6100, 5L->7900) so NB is free-flow when open but jams if borrowed all day! "
        "Must ensure S0 fails severely on SB, S* passes both SB & NB with zero safety, AND all-day borrow shortcut fails NB guardrail. "
        "Editable JSON spec keys: demand_scale (0.7..1.4), direction_rates_vph: {sb_surge_vph, sb_base_vph, nb_surge_vph, nb_mid_vph}."
    ),
    "S3": (
        "Scenario S3 (Incident Lane Blockage & Diversion): incident closes lane 0 and limits lane 1 to open_lane_speed (2.5-4.5 m/s) during [120,600), "
        "then clears at t=600. Cohort covers [120,960). Must ensure S0 fails, S* passes with zero safety, AND permanent diversion fails post_clear guardrail. "
        "CRITICAL PHYSICS: at open_lane_speed=3.0-3.5 m/s, 1 open lane carries ~850-1050 vph, while a 1-lane detour carries ~1100-1350 vph (2-lane detour ~2200 vph); "
        "set open_lane_speed=3.0-3.5, main_rate_vph ~1750-2150 (if detour_min_lanes==1) or ~2200-2600 (if detour_min_lanes>=2), and post_rate_vph ~1650-2050 so S0 jams severely (Score(S0)<=0.65) while 55%-75% diversion clears cleanly and permanent diversion jams the detour! "
        "Editable JSON spec keys: demand_scale (0.6..1.5), open_lane_speed (2.5..4.5), direction_rates_vph: {main_rate_vph, post_rate_vph}."
    ),
    "S4": (
        "Scenario S4 (Intersection Approach Re-Channelization + Protected 4-Phase Timing): heavy EW left-turn demand exceeds 1-left-lane capacity "
        "so timing-only (single_left) fails, while dual-left channelization + 4-phase splits passes with zero safety and Score(S0) <= 0.72. "
        "CRITICAL PHYSICS (per-approach rates, 110s cycle with 90s total green -> ~30% green per EW phase, ~15% per NS phase): "
        "After dual-left re-channelization, EW has 2 left lanes (~1000-1250 vph capacity) and 1-2 straight lanes (~450-650 vph for 3-4L, ~800 for 5L). "
        "Set demand_scale=0.75-0.85, ew_left_vph=1150-1350, ew_straight_vph=400-580 (NEVER >700!), ew_right_vph=140-200, "
        "ns_left_vph=240-360, ns_straight_vph=240-340, ns_right_vph=120-160. Do NOT multiply by total approach lanes! "
        "Editable JSON spec keys: demand_scale (0.55..1.2), direction_rates_vph: {ew_left_vph, ew_straight_vph, ew_right_vph, ns_left_vph, ns_straight_vph, ns_right_vph}."
    ),
    "S5": (
        "Scenario S5 (Tidal Variable Turning Lane): single continuous 3600s run. AM [0,1800) is NS-left dominant (custom1), PM [1800,3000) is NS-straight dominant (custom2). "
        "Static AM-only (S0) and static balanced plans must fail while dynamic variable-lane switching + 3-program clearance FSM passes with zero safety. "
        "Editable JSON spec keys: demand_scale (0.55..1.2), direction_rates_vph: {am_ns_left_vph, am_ns_straight_vph, pm_ns_left_vph, pm_ns_straight_vph, ns_right_vph, ew_left_vph, ew_straight_vph, ew_right_vph}."
    ),
    "S6": (
        "Scenario S6 (Oversaturated Arterial Transient Bottleneck + E2 Hysteresis Gating): downstream bottleneck [0,1200) (22/58) recovers at t=1200 to (48/32). "
        "Early phase has heavy SB surge + heavy EW cross at upstream junction; recovery phase [1200,2250) has strong NB+SB arterial flow. "
        "CRITICAL PHYSICS: scale flows to actual lane counts so static plans truly spill back or starve NB: "
        "sb_surge_vph ~ 580-720 * mid_lanes, sb_post_vph ~ 480-580 * mid_lanes, nb_surge_vph ~ 100-150 * rev_lanes, "
        "nb_post_vph ~ 580-720 * rev_lanes, ew_peak_total_vph ~ 650-800 * sum(cross_up_lanes), ew_post_total_vph ~ 160-220 * sum(cross_up_lanes). "
        "All static upstream plans must fail (either EW spillback or NB recovery) while dynamic E2 hysteresis gating passes with zero safety. "
        "Editable JSON spec keys: demand_scale (0.6..1.2), direction_rates_vph: {sb_surge_vph, sb_post_vph, nb_surge_vph, nb_post_vph, ew_peak_total_vph, ew_post_total_vph}."
    ),
}

SUBAGENT_SYSTEM_PROMPT = (
    "You are a traffic-engineering synthesis subagent (DeepSeek-V4.1-Flash) operating under the generate-sumo-cases 1.0.0 protocol. "
    "Your ONLY job is to inspect a real-world SUMO candidate site's geometry (and any calibration/validation failure diagnostics) "
    "and propose a physically sound JSON parameter specification so that the deterministic synthesizer produces a high-quality, "
    "zero-safety-event, anti-shortcut-verified benchmark case under dimensionless J_global(S).\n\n"
    "Rules:\n"
    "1. Return ONLY one valid JSON object with keys: decision ('propose' or 'reject_site'), reasoning (concise string), spec (dict).\n"
    "2. Keep all flow rates physically realistic for the site's passenger lane counts (~600-1700 vph/lane).\n"
    "3. If a previous round failed due to insufficient S0->S* gap or weak shortcut separation, adjust the relevant demand rate or scale decisively.\n"
    "4. If a previous round failed due to safety events or arrival_ratio < 0.99, reduce demand_scale by 8%-18% to keep S* strictly zero-safety.\n"
    "5. Choose 'reject_site' ONLY if the site's geometry is clearly incompatible after diagnostics."
)

_LOCK = threading.RLock()


def candidate_signature(case_code: str, cand: dict[str, Any]) -> str:
    city = cand["city"]
    if case_code in ("S1", "S6"):
        return f"{case_code}:{city}:{cand['j_up']}->{cand['j_dn']}"
    if case_code == "S2":
        return f"{case_code}:{city}:{cand['workzone_edge']}|{cand['opposing_edge']}"
    if case_code == "S3":
        return f"{case_code}:{city}:{cand['incident_edge']}"
    return f"{case_code}:{city}:{cand['junction_id']}"


def is_anchor_collision(case_code: str, cand: dict[str, Any]) -> bool:
    anc = EXISTING_ANCHORS.get(case_code) or {}
    if cand["network_id"] != anc.get("network_id"):
        return False
    if case_code in ("S4", "S5") and cand.get("junction_id") in anc.get("nodes", set()):
        return True
    if case_code in ("S1", "S6"):
        pair = {cand.get("j_up"), cand.get("j_dn")}
        if pair == anc.get("nodes", set()):
            return True
    if case_code == "S2":
        if cand.get("workzone_edge") in anc.get("edges", set()) or cand.get("opposing_edge") in anc.get("edges", set()):
            return True
    if case_code == "S3":
        if cand.get("incident_edge") in anc.get("edges", set()):
            return True
    return False


def interleave_by_city(cands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Round-robin candidates across cities so accepted instances maximize geographic diversity."""
    by_city: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in cands:
        by_city[c["city"]].append(c)
    # Prefer smaller-count cities first in round 1 so rare cities get early representation
    cities = sorted(by_city.keys(), key=lambda ct: (len(by_city[ct]), ct))
    out: list[dict[str, Any]] = []
    idx = 0
    while True:
        added = False
        for ct in cities:
            if idx < len(by_city[ct]):
                out.append(by_city[ct][idx])
                added = True
        if not added:
            break
        idx += 1
    return out


def _load_manifest() -> dict[str, Any]:
    if MANIFEST_PATH.is_file():
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return {
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "model": DEFAULT_MODEL,
        "anchors": {c: v["case_id"] for c, v in EXISTING_ANCHORS.items()},
        "accepted": {f"S{i}": [] for i in range(1, 7)},
        "attempted_signatures": [],
        "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def _save_manifest(manifest: dict[str, Any]) -> None:
    """Merge with on-disk manifest before atomic write so concurrent orchestrator processes never clobber each other."""
    if MANIFEST_PATH.is_file():
        try:
            disk = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            for sc in ("S1", "S2", "S3", "S4", "S5", "S6"):
                cur_rows = list(manifest.get("accepted", {}).get(sc, []))
                seen_ids = {r.get("case_id") for r in cur_rows}
                for r in disk.get("accepted", {}).get(sc, []):
                    if r.get("case_id") not in seen_ids:
                        cur_rows.append(r)
                        seen_ids.add(r.get("case_id"))
                manifest.setdefault("accepted", {})[sc] = cur_rows
            merged_sigs = list(disk.get("attempted_signatures", []))
            seen_sigs = set(merged_sigs)
            for s in manifest.get("attempted_signatures", []):
                if s not in seen_sigs:
                    merged_sigs.append(s)
                    seen_sigs.add(s)
            manifest["attempted_signatures"] = merged_sigs
            for tk in ("prompt_tokens", "completion_tokens", "total_tokens"):
                manifest.setdefault("token_usage", {})[tk] = max(
                    int(manifest.get("token_usage", {}).get(tk, 0)),
                    int(disk.get("token_usage", {}).get(tk, 0)),
                )
        except Exception:
            pass
    manifest["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    tmp_p = MANIFEST_PATH.with_name(f"{MANIFEST_PATH.name}.tmp.{os.getpid()}")
    write_json(tmp_p, manifest)
    tmp_p.replace(MANIFEST_PATH)


def _append_rejected(record: dict[str, Any]) -> None:
    REJECTED_LOG.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        with REJECTED_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _compact_candidate_for_llm(case_code: str, cand: dict[str, Any]) -> dict[str, Any]:
    if case_code in ("S1", "S6"):
        return {
            "network_id": cand["network_id"], "city": cand["city"],
            "j_up": cand["j_up"], "j_dn": cand["j_dn"],
            "mid_lanes": cand["mid_lanes"], "mid_length": cand["mid_length"],
            "rev_lanes": cand["rev_lanes"], "sb_in_len": cand["sb_in_len"], "nb_in_len": cand["nb_in_len"],
            "cross_up_lanes": [x["in_lanes"] for x in cand["cross_up"]],
            "cross_dn_lanes": [x["in_lanes"] for x in cand["cross_dn"]],
        }
    if case_code == "S2":
        return {
            "network_id": cand["network_id"], "city": cand["city"],
            "workzone_edge": cand["workzone_edge"], "wz_lanes": cand["wz_lanes"], "wz_length": cand["wz_length"],
            "opposing_edge": cand["opposing_edge"], "opp_lanes": cand["opp_lanes"], "opp_length": cand["opp_length"],
            "shared_nodes": cand["shared_nodes"],
        }
    if case_code == "S3":
        return {
            "network_id": cand["network_id"], "city": cand["city"],
            "incident_edge": cand["incident_edge"], "incident_lanes": cand["incident_lanes"], "incident_length": cand["incident_length"],
            "feeder_lanes": cand["feeder_lanes"], "feeder_length": cand["feeder_length"],
            "detour_hops": len(cand["detour_edges"]), "detour_length": cand["detour_length"], "detour_min_lanes": cand["detour_min_lanes"],
        }
    return {
        "network_id": cand["network_id"], "city": cand["city"],
        "junction_id": cand["junction_id"], "variant": cand.get("variant"),
        "main_lanes": cand["main_lanes"], "cross_lanes": cand["cross_lanes"],
        "left_recv_lanes": cand.get("left_recv_lanes"), "thru_recv_lanes": cand.get("thru_recv_lanes"),
        "min_pocket_len": cand.get("min_pocket_len"), "min_total_len": cand.get("min_total_len"),
    }


def _sanitize_case_slug(s: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_")[:24]


def run_single_candidate(
    case_code: str,
    cand: dict[str, Any],
    slot_idx: int,
    client: OpenAICompatClient,
    max_rounds: int,
    sim_workers: int,
) -> dict[str, Any]:
    sig = candidate_signature(case_code, cand)
    net_slug = _sanitize_case_slug(cand["network_id"])
    case_id = f"{net_slug}_{SCENARIO_SLUG[case_code]}_b{slot_idx:03d}"
    case_dir = CASES_ROOT / case_id
    work_dir = BATCH_WORK_ROOT / case_id
    seeds = allocate_disjoint_seeds(case_code, slot_idx)
    tokens = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    messages: list[dict[str, str]] = [
        {"role": "system", "content": SUBAGENT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Target Scenario: {case_code}\n"
                f"Case ID: {case_id}\n"
                f"Guide: {SCENARIO_SPEC_GUIDE[case_code]}\n\n"
                f"Candidate Site Geometry:\n{json.dumps(_compact_candidate_for_llm(case_code, cand), ensure_ascii=False, indent=2)}\n\n"
                "Propose your Round 1 parameter `spec` JSON (or 'reject_site' if geometry is unsuitable)."
            ),
        },
    ]

    synth_fn = SYNTH_FN[case_code]
    history: list[dict[str, Any]] = []

    for rnd in range(1, max_rounds + 1):
        try:
            resp = client.chat(messages, temperature=0.2, max_tokens=2048, response_format_json=True)
            tokens["prompt_tokens"] += resp.prompt_tokens
            tokens["completion_tokens"] += resp.completion_tokens
            tokens["total_tokens"] += resp.total_tokens
            obj = extract_json_object(resp.content, preferred_keys=("spec", "decision")) or {}
        except Exception as exc:
            history.append({"round": rnd, "llm_error": str(exc)})
            obj = {"decision": "propose", "reasoning": "fallback default spec after LLM error", "spec": {}}

        decision = str(obj.get("decision", "propose")).strip().lower()
        spec = obj.get("spec") if isinstance(obj.get("spec"), dict) else {}
        reasoning = str(obj.get("reasoning", ""))[:400]
        messages.append({"role": "assistant", "content": json.dumps({"decision": decision, "reasoning": reasoning, "spec": spec}, ensure_ascii=False)})

        if decision == "reject_site":
            cleanup_dir(case_dir)
            cleanup_dir(work_dir)
            return {"accepted": False, "case_id": case_id, "signature": sig, "reason": f"Subagent rejected site R{rnd}: {reasoning}", "tokens": tokens, "history": history}

        # Clean case_dir before synthesis attempt
        cleanup_dir(case_dir)
        round_work_dir = BATCH_WORK_ROOT / f"{case_id}_r{rnd}"
        cleanup_dir(round_work_dir)
        try:
            s_res = synth_fn(copy_dict(cand), spec, case_id, seeds, case_dir, round_work_dir, max_workers=sim_workers)
        except Exception as exc:
            s_res = {"stage": "exception", "ok": False, "reason": str(exc)}
        cleanup_dir(round_work_dir)

        history.append({"round": rnd, "spec": spec, "synth_stage": s_res.get("stage"), "ok": s_res.get("ok"), "reason": s_res.get("reason")})

        if not s_res.get("ok"):
            if rnd < max_rounds and s_res.get("stage") not in ("geometry", "split_borrow_net", "exception"):
                fb = {
                    "round": rnd,
                    "stage": s_res.get("stage"),
                    "reason": s_res.get("reason"),
                    "cal_val_diagnostics": s_res.get("cal_diag"),
                }
                reason_txt = str(s_res.get("reason") or "")
                hint = ""
                if "Score(S0_val)" in reason_txt and "val_gate" in reason_txt:
                    hint = (
                        "\nHint: the degradation gap from S0 is too small. Increase demand_scale by 15-30% and/or "
                        "increase the primary main-direction flow rates by 20-35% (for S3 also lower open_lane_speed toward 2.8-3.2); "
                        "do NOT reduce demand further. Keep the reference S* passing on calibration."
                    )
                elif s_res.get("stage") == "search":
                    hint = (
                        "\nHint: the search over internal strategy parameters found no zero-safety passing candidate at this demand. "
                        "Reduce demand_scale by 10-18% (or reduce the dominant flow rates proportionally) and return the adjusted spec."
                    )
                elif "shortcut_separation" in str(s_res.get("stage") or ""):
                    hint = (
                        "\nHint: static/shortcut plan is too competitive. Rebalance the temporal demand phases or increase the "
                        "dominant directional surge rate slightly while keeping demand_scale safe."
                    )
                messages.append({
                    "role": "user",
                    "content": (
                        f"Round {rnd} synthesis did NOT pass cal/val gates:\n"
                        f"{json.dumps(fb, ensure_ascii=False, indent=2)[:3500]}\n\n"
                        "Diagnose the issue and return an adjusted JSON spec for the next round (or 'reject_site' if hopeless)."
                        + hint
                    ),
                })
                continue
            cleanup_dir(case_dir)
            cleanup_dir(work_dir)
            return {"accepted": False, "case_id": case_id, "signature": sig, "reason": f"Synth failed at {s_res.get('stage')}: {s_res.get('reason')}", "tokens": tokens, "history": history}

        # Synthesis succeeded -> Run Read-Only Master Verifier (all 8 hard gates)
        try:
            v_rep = verify_case(
                case_code, case_dir,
                strict_batch=True,
                run_worker_smoke=True,
                smoke_work_root=BATCH_WORK_ROOT / "verifier_smoke",
            )
        except Exception as exc:
            cleanup_dir(case_dir)
            cleanup_dir(work_dir)
            return {"accepted": False, "case_id": case_id, "signature": sig, "reason": f"Verifier exception: {exc}", "tokens": tokens, "history": history}
        cleanup_dir(BATCH_WORK_ROOT / "verifier_smoke" / case_id)
        if v_rep["accepted"]:
            write_json(case_dir / "acceptance_report.json", v_rep)
            # Copy frozen_config.json to traffic_opt/configs/<case_id>.json
            shutil.copy2(case_dir / "frozen_config.json", CONFIGS_ROOT / f"{case_id}.json")
            write_json(BATCH_WORK_ROOT / "tuning_traces" / f"{cid}_trace.json", {"model": client.config.model, "signature": sig, "tokens": tokens, "history": history})
            return {
                "accepted": True,
                "case_code": case_code,
                "case_id": case_id,
                "city": cand["city"],
                "network_id": cand["network_id"],
                "signature": sig,
                "rounds_used": rnd,
                "s0_hold_score": s_res.get("s0_hold_score"),
                "tokens": tokens,
            }

        failed_gates = {gk: gv.get("errors") for gk, gv in v_rep["gates"].items() if not gv["pass"]}
        history[-1]["verifier_failed_gates"] = failed_gates
        # Never feed heldout failure back into tuning on the same seeds -> reject cleanly
        cleanup_dir(case_dir)
        cleanup_dir(work_dir)
        return {
            "accepted": False,
            "case_id": case_id,
            "signature": sig,
            "reason": f"Master Verifier rejected: {failed_gates}",
            "tokens": tokens,
            "history": history,
        }

    cleanup_dir(case_dir)
    cleanup_dir(work_dir)
    return {"accepted": False, "case_id": case_id, "signature": sig, "reason": "Exhausted max_rounds", "tokens": tokens, "history": history}


def copy_dict(d: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(d))


def produce_scenario(
    case_code: str,
    target_new: int,
    api_key: str,
    base_url: str,
    model: str,
    max_rounds: int,
    sim_workers: int,
    manifest: dict[str, Any],
    dry_plan: bool = False,
    slice_index: int = 0,
    slice_count: int = 1,
) -> list[dict[str, Any]]:
    cand_data = json.loads((CAND_DIR / f"{case_code}_candidates.json").read_text(encoding="utf-8"))
    raw_cands = [c for c in cand_data["candidates"] if not is_anchor_collision(case_code, c)]
    if case_code == "S3":
        raw_cands = [c for c in raw_cands if int(c.get("incident_lanes", 0)) == 2]
    ordered = interleave_by_city(raw_cands)

    already_acc = list(manifest["accepted"].get(case_code, []))
    tried_sigs = set(manifest.get("attempted_signatures", []))
    acc_sigs = {x["signature"] for x in already_acc}

    # Also track used core nodes/edges in accepted cases to guarantee non-overlapping sites within city
    used_sigs = tried_sigs | acc_sigs
    pending: list[dict[str, Any]] = []
    seen_pending: set[str] = set()
    for c in ordered:
        sig = candidate_signature(case_code, c)
        if sig in used_sigs or sig in seen_pending:
            continue
        seen_pending.add(sig)
        pending.append(c)
    if slice_count > 1:
        pending = [c for i, c in enumerate(pending) if i % slice_count == slice_index]

    if dry_plan:
        print(f"[{case_code}] accepted={len(already_acc)}/{target_new} | available_candidates={len(pending)}", flush=True)
        for i, c in enumerate(pending[: min(10, len(pending))], 1):
            print(f"    #{i:02d} {c['city']:20s} | {candidate_signature(case_code, c)}", flush=True)
        return already_acc

    client = OpenAICompatClient(LLMConfig(
        model=model,
        base_url=base_url,
        api_key=api_key,
        temperature=0.2,
        max_tokens=2048,
        timeout_seconds=90,
        max_retries=4,
        extra_body={"enable_thinking": False},
    ))

    next_slot = max([int(re.search(r"_b(\d+)$", x["case_id"]).group(1)) for x in already_acc if re.search(r"_b(\d+)$", x["case_id"])], default=0) + 1
    # Also avoid reusing slot indices from rejected attempts
    next_slot = max(next_slot, len(tried_sigs) + 1)
    if slice_count > 1:
        next_slot += int(slice_index) * 1000

    for cand in pending:
        if len(manifest["accepted"][case_code]) >= target_new:
            break
        sig = candidate_signature(case_code, cand)
        slot = next_slot
        next_slot += 1
        print(f"\n[{case_code}] Trying slot b{slot:03d} | {cand['city']} | {sig}", flush=True)
        res = run_single_candidate(case_code, cand, slot, client, max_rounds=max_rounds, sim_workers=sim_workers)

        with _LOCK:
            manifest["attempted_signatures"].append(sig)
            for tk in ("prompt_tokens", "completion_tokens", "total_tokens"):
                manifest["token_usage"][tk] = manifest["token_usage"].get(tk, 0) + res.get("tokens", {}).get(tk, 0)
            if res["accepted"]:
                manifest["accepted"][case_code].append({
                    "case_id": res["case_id"],
                    "city": res["city"],
                    "network_id": res["network_id"],
                    "signature": sig,
                    "rounds_used": res["rounds_used"],
                    "s0_hold_score": res["s0_hold_score"],
                    "accepted_at": dt.datetime.now().isoformat(timespec="seconds"),
                })
                print(
                    f"  [ACCEPT] {res['case_id']} ({res['city']}) | R={res['rounds_used']} "
                    f"| Score(S0_hold)={res['s0_hold_score']:.4f} | total {case_code}={len(manifest['accepted'][case_code])}/{target_new}",
                    flush=True,
                )
            else:
                print(f"  [REJECT] {res['case_id']} ({cand['city']}) | {res['reason']}", flush=True)
                _append_rejected({
                    "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
                    "case_code": case_code,
                    "case_id": res["case_id"],
                    "city": cand["city"],
                    "signature": sig,
                    "reason": res["reason"],
                    "history": res.get("history"),
                })
            _save_manifest(manifest)

    return manifest["accepted"][case_code]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="+", default=["S1", "S2", "S3", "S4", "S5", "S6"])
    ap.add_argument("--target-new", type=int, default=1, help="Target number of NEW accepted instances per scenario (1 for pilot, 9 for full 60-case benchmark).")
    ap.add_argument("--max-rounds", type=int, default=3)
    ap.add_argument("--case-workers", type=int, default=2, help="Parallel scenarios")
    ap.add_argument("--sim-workers", type=int, default=2, help="Parallel SUMO seeds per scenario")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ap.add_argument("--api-key", default=os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("EVAL_API_KEY") or "")
    ap.add_argument("--dry-plan", action="store_true")
    args = ap.parse_args()

    if (not args.dry_plan) and (not args.api_key):
        raise SystemExit("Missing API key: pass --api-key or set DEEPSEEK_API_KEY / EVAL_API_KEY.")

    manifest = _load_manifest()
    if args.dry_plan or args.case_workers <= 1:
        for c in args.cases:
            produce_scenario(c, args.target_new, args.api_key, args.base_url, args.model, args.max_rounds, args.sim_workers, manifest, dry_plan=args.dry_plan)
    else:
        with ThreadPoolExecutor(max_workers=min(args.case_workers, len(args.cases))) as ex:
            futs = {
                ex.submit(
                    produce_scenario, c, args.target_new, args.api_key, args.base_url,
                    args.model, args.max_rounds, args.sim_workers, manifest, False,
                ): c
                for c in args.cases
            }
            for fut in as_completed(futs):
                c = futs[fut]
                try:
                    fut.result()
                except Exception as exc:
                    print(f"[ERROR] Scenario {c} crashed: {exc}", flush=True)

    if not args.dry_plan:
        print("\n=== BATCH SUMMARY ===", flush=True)
        for c in args.cases:
            rows = manifest["accepted"].get(c, [])
            cities = defaultdict(int)
            for r in rows:
                cities[r["city"]] += 1
            print(f"  {c}: {len(rows)}/{args.target_new} accepted | cities={dict(sorted(cities.items()))}", flush=True)
        print(f"  Total LLM tokens ({args.model}): {manifest['token_usage']['total_tokens']:,}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
