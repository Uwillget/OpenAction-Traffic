# -*- coding: utf-8 -*-
"""Minimal Unified Workspace Agent Harness for OpenAction-Traffic (90 cases x 3 degradations
x 5 visibility conditions x 5 CLM-aligned context management modes).

Design principles:
  1. Real Agent Workspace (SWE-agent / Terminal-Bench paradigm): each episode runs in an
     isolated `<ep_dir>/workspace/` with read-only public inputs (`inputs/`), free local
     `scratch/` for Python / native `sumo` / `netconvert` / custom detectors, a locked
     exogenous-event calibration tool (`run_cal`), and a standardized `submission/` directory.
  2. M=0 Option A (Production-Faithful): native `sumo`/`netconvert`/Python and raw `tripinfo`
     are open inside the workspace; M=0 hides ONLY the objective formula, cohort definition,
     weights, and engineering thresholds (zero frozen_config/S*/heldout leakage).
  3. Unified 5-Mode Context Management (aligned with Shao et al., 2026 CLM paper):
     `full_context`, `sliding_window`, `compaction`, `offloading`, `clm` (native CLM).
  4. Step-ladder budget support (`--max-steps 10|30|50` + `--checkpoint-steps 10,30,50`)
     and cost-efficiency metrics (`api_cost_usd`, `delta_score`, `gain_per_dollar`).
  5. Independent Black-Box Judge (`workspace_judge.py`): SHA-256 anti-tampering, bidirectional
     capacity red-line, SafeTraCIProxy, 8 unseen held-out seeds.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.context_managers import CONTEXT_MODES, ContextManager
from traffic_opt.eval_harness.field_regime import (
    DEFAULT_SIM_BUDGET_CREDITS,
    MAX_FIELD_DETECTORS,
    MeteredFieldSimServer,
    is_field_regime,
    render_field_sim_client_py,
)
from traffic_opt.eval_harness.llm_client import LLMConfig, OpenAICompatClient, extract_json_object
from traffic_opt.eval_harness.prompt_builder import (
    ALL_CONDITIONS,
    S_HINTS_PURE,
    build_neutral_brief,
    build_objective_contract,
    build_unmasked_engineering_context,
    condition_flags,
    visible_feedback,
)
from traffic_opt.eval_harness.sumo_env import resolve_sumo_home
from traffic_opt.eval_harness.sumo_worker import load_case_bundle
from traffic_opt.eval_harness.workspace_judge import judge_workspace_submission, sha256_file
from traffic_opt.kb.retriever import retrieve_kb_cards

PKG_ROOT = WORKSPACE / "traffic_opt" / "work" / "benchmark_export" / "benchmark_package"
RUN_ROOT = WORKSPACE / "traffic_opt" / "work" / "workspace_eval_runs"
MODEL_DEFAULT = "DeepSeek-V4.1-Flash"
BASE_URL_DEFAULT = "https://api.openai.com/v1"
ALL_SCENARIOS = ("S1", "S2", "S3", "S4", "S5", "S6", "F1", "F2", "F3", "R1", "R2", "R3")
ALL_DEGS = ("S0_comp", "S0_dom", "S0_param")

# Reference API pricing (USD per 1M tokens: input, cached_input, output); overridable via CLI
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float, float]] = {
    "gpt-6.2-sol": (1.25, 0.125, 5.00),
    "gpt-6-sol": (1.25, 0.125, 5.00),
    "gpt-6.2-astra": (2.50, 0.25, 10.00),
    "gpt-6-astra": (2.50, 0.25, 10.00),
    "gpt-6.3-astra": (2.50, 0.25, 10.00),
    "claude-sonnet-5-5": (2.00, 0.10, 10.00),
    "DeepSeek-V4.1-Flash": (0.30, 0.006, 1.20),
    "qwen3.8-flash": (0.20, 0.02, 0.60),
    "glm-5.3-flash": (0.15, 0.03, 0.50),
    "DeepSeek-V4-Pro-0813": (1.32, 0.044, 3.96),
    "gpt-5.4": (2.50, 0.25, 15.00),
    "claude-sonnet-4-6": (3.00, 0.30, 15.00),
}

_SHELL_NOTE = (
    "Runs in Windows PowerShell 5.1 inside workspace with `python`, `sumo`, `netconvert` on PATH; chain commands with `;`, NEVER `&&`"
    if os.name == "nt"
    else "Runs in bash inside workspace with `python`, `sumo`, `netconvert` on PATH"
)

_WORKSPACE_PROMPT_BODY = (
    "You are an autonomous traffic-control engineering agent working inside an isolated SUMO 1.29.0 workspace. "
    "You have direct access to workspace files, Python, native `sumo`, `netconvert`, custom SUMO detectors, and "
    "a locked exogenous-event calibration runner (`run_cal`).\n\n"
    "### Workspace Layout\n"
    "- `README_TASK.md` (read-only): scenario brief, condition rules, and red lines.\n"
    "- `inputs/` (read-only, SHA-256 verified by judge): original network, signal, and demand XML files. DO NOT MODIFY.\n"
    "- `starting_strategy.py` (read-only reference): the current deployed baseline strategy script.\n"
    "- `scratch/` (writable): put your analysis scripts, `netconvert` XML patches, and exploratory runs here.\n"
    "- `submission/` (writable — EVALUATED BY THE INDEPENDENT JUDGE): place your final artifacts here:\n"
    "    * `submission/network.net.xml`  (optional; defaults to `inputs/starting.net.xml`)\n"
    "    * `submission/tll.xml`          (optional; defaults to `inputs/starting.tll.xml`)\n"
    "    * `submission/routes.rou.xml`   (optional; defaults to `inputs/demand_qcrit.rou.xml`)\n"
    "    * `submission/extra.add.xml`    (optional; passive SUMO detectors/outputs ONLY, e.g. e1/e2/e3/edgeData; "
    "use unique IDs — do NOT re-declare pre-existing scenario detectors)\n"
    "    * `submission/controller.py`    (optional online controller loaded inside the judge's SUMO process):\n"
    "        - Interface: define `class Controller` with `def __init__(self, traci): ...` and `def step(self, t): ...`. "
    "Do NOT `import traci`; call methods on the injected `traci` proxy (`SafeTraCIProxy`).\n"
    "        - Allowed TraCI calls: all read (`get*`) methods on `lane/edge/trafficlight/lanearea/inductionloop/vehicle/simulation`; "
    "legal writes ONLY: `trafficlight.setProgram`/`setPhase` (at all-red), `lane.setAllowed`/`setDisallowed`, `vehicle.setRoute`/`updateBestLanes`/`changeLane`.\n"
    "        - Sandbox: pure Python + stdlib `math/statistics/collections/itertools/re/json/hashlib` only (no `os`/`open`/`getattr`/`hasattr`/`traci`).\n\n"
)

_WORKSPACE_REDLINES = (
    "### Unified Physical Red Lines (Strictly Enforced by Judge)\n"
    "- Bidirectional cross-section capacity conservation: do NOT add new roads outside existing footprints, do NOT increase "
    "bidirectional lane counts, do NOT raise lane speed limits, and do NOT restore removed work-zone lanes. Reconfiguring "
    "lanes/topology/connections/permissions within existing bidirectional road cross-sections IS allowed.\n"
    "- Fixed demand & OD: `routes.rou.xml` may only reassign internal routes with exact vehicle set, departs, vTypes, and OD.\n"
    "- Exogenous events untouchable: never reopen incident/work-zone lanes, never alter non-controllable downstream signals, "
    "never delete/add/speed-hack vehicles in `controller.py`, and put ONLY passive detectors in `extra.add.xml`.\n"
    "- Signal engineering conditions: all programs in `tll.xml` must satisfy the scenario's cycle/min-green/phase structure; "
    "in SUMO `tll.xml`, the LAST `<tlLogic>` defined for a junction is active at `t=0`; "
    "online program switches are allowed ONLY at all-red phase boundaries.\n"
    "- Always run `run_cal` to validate your `submission/` before calling `submit`.\n\n"
)

WORKSPACE_SYSTEM_PROMPT = (
    _WORKSPACE_PROMPT_BODY
    + "### Available Tools (return EXACTLY ONE JSON object per step)\n"
    + '1. Read file slice: `{"thought": "...", "tool": "read_file", "path": "inputs/starting.tll.xml", "start_line": 1, "end_line": 120}`\n'
    + '2. Write file:      `{"thought": "...", "tool": "write_file", "path": "scratch/analyze.py", "content": "..."}`\n'
    + '3. Edit file:       `{"thought": "...", "tool": "edit_file", "path": "scratch/analyze.py", "old": "...", "new": "..."}`\n'
    + '4. Run command:     `{"thought": "...", "tool": "run_shell", "command": "python scratch/analyze.py"}`\n'
    + f"   ({_SHELL_NOTE}; no internet or out-of-workspace access.)\n"
    + '5. Calibration sim: `{"thought": "...", "tool": "run_cal", "seeds": 2}`\n'
    + "   (Validates `submission/` against physical red lines and runs SUMO with locked exogenous events on calibration seed(s); "
    + "writes raw SUMO outputs and custom detector XMLs into `cal_out/`.)\n"
    + '6. Final submit:    `{"thought": "...", "tool": "submit", "summary": "brief engineering summary"}`\n'
    + "   (Ends optimization and triggers final 8-seed held-out evaluation by the independent judge.)\n\n"
    + _WORKSPACE_REDLINES
    + "Respond ONLY with a single valid double-quoted JSON object."
)

WORKSPACE_SYSTEM_PROMPT_TOOLS = (
    _WORKSPACE_PROMPT_BODY
    + "### Tool Usage Rules\n"
    + f"- Invoke exactly ONE workspace tool per step via native function calling (`run_shell` {_SHELL_NOTE}; no internet or out-of-workspace access).\n"
    + "- `run_cal` validates `submission/` against physical red lines and runs SUMO with locked exogenous events on calibration seed(s), writing raw outputs to `cal_out/`.\n"
    + "- Call `submit` once satisfied to trigger final 8-seed held-out evaluation by the independent judge.\n\n"
    + _WORKSPACE_REDLINES
)

_FIELD_SHELL_NOTE = (
    "Runs in Windows PowerShell 5.1 inside workspace with `python`, `netconvert`, and `field_sim` on PATH; chain commands with `;`, NEVER `&&`"
    if os.name == "nt"
    else "Runs in bash inside workspace with `python`, `netconvert`, and `field_sim` on PATH"
)

_FIELD_PROMPT_BODY = (
    "You are an autonomous traffic-control engineering agent operating under Field-Constrained Operational Rules (`field_v1`, SUMO 1.29.0). "
    "Unlike idealized simulator tuning, you do NOT have future vehicle OD trajectories, omniscient `tripinfo.xml`, or unlimited free simulations.\n\n"
    "### Field Workspace Layout\n"
    "- `README_TASK.md` (read-only): scenario brief, field constraints, and red lines.\n"
    "- `inputs/` (read-only, SHA-256 locked): `starting.net.xml`, `starting.tll.xml`, `field_survey_report.json` (historical movement counts & geometry), "
    "and 2 noisy reconstructed historical days (`calib_day1.rou.xml`, `calib_day2.rou.xml` with anonymous `veh_XXXXX` IDs).\n"
    "- `field_sim.py` (read-only Python helper): metered calibration client (`import field_sim; res = field_sim.evaluate(days=[1])`) for `scratch/` scripts.\n"
    "- `scratch/` (writable): put analytical HCM/kinematic calculations, `netconvert` patches, and sample-efficient optimization scripts here (`netconvert` costs 0 simulation credits).\n"
    "- `submission/` (writable — EVALUATED BY THE 8-DAY HELD-OUT FIELD JUDGE):\n"
    "    * `submission/network.net.xml` (optional; bidirectional cross-section lane count & speed conserved)\n"
    "    * `submission/tll.xml`         (optional; validated signal timing plans / multi-program library)\n"
    "    * `submission/extra.add.xml`   (optional; **Active Sensor Budget <= 6** single-lane `<e1Detector>` or `<e2Detector length=\"<=120\">` units "
    "[each +0.005 J_global], plus authorized roadside VMS `<route>`/`<rerouter>` policies. `<edgeData>`/`<laneData>`/`<e3Detector>` and `submission/routes.rou.xml` are FORBIDDEN!)\n"
    "    * `submission/controller.py`   (optional online controller `class Controller` with `__init__(self, traci)` and `step(self, t)` — "
    "**Do NOT write `import traci`** in `controller.py`; call methods directly on the injected `traci` proxy!):\n"
    "        - Strict Field Observability: ONLY `traci.inductionloop` (`E1`), `traci.lanearea` (`E2`), `traci.trafficlight` (all-red switches), "
    "`traci.vms.setDiversion(vms_edge, alt_edges, prob)` / `clearDiversion(vms_edge)`, static `traci.lane` geometry, and `traci.simulation.getTime()` are available. "
    "`traci.vehicle.*`, `traci.edge.*`, and live traffic reads on uninstrumented lanes are BLOCKED — you can only sense lanes where you deployed E1/E2 detectors!\n"
    "        - Sandbox: pure Python + stdlib `math/statistics/collections/itertools/re/json/hashlib` only (no `os`/`open`/`getattr`/`hasattr`/`setattr`/`traci`).\n\n"
    "### Unified Digital-Twin Simulation Budget (`36` Seed-Runs Total)\n"
    "- Every calibration day simulated via `run_cal` (`seeds=1` -> 1 credit; `seeds=2` -> 2 credits) OR `field_sim.evaluate(days=[1])` deducts from a shared **36-credit episode cap**.\n"
    "- Unseen operational test days exhibit day-to-day volume/turning-ratio fluctuations, peak-wave shifts, and unscheduled disturbance onset/duration shifts. "
    "Use domain theory to narrow the design space, deploy sensors on critical throats/cross-streets, build robust closed-loop feedback, and iterate sample-efficiently.\n\n"
)

FIELD_WORKSPACE_SYSTEM_PROMPT = (
    _FIELD_PROMPT_BODY
    + "### Available Tools (return EXACTLY ONE JSON object per step)\n"
    + '1. Read file slice: `{"thought": "...", "tool": "read_file", "path": "inputs/field_survey_report.json", "start_line": 1, "end_line": 120}`\n'
    + '2. Write file:      `{"thought": "...", "tool": "write_file", "path": "submission/extra.add.xml", "content": "..."}`\n'
    + '3. Edit file:       `{"thought": "...", "tool": "edit_file", "path": "submission/controller.py", "old": "...", "new": "..."}`\n'
    + '4. Run command:     `{"thought": "...", "tool": "run_shell", "command": "python scratch/design.py"}`\n'
    + f"   ({_FIELD_SHELL_NOTE}; direct un-metered `sumo` is disabled — use `field_sim.evaluate` or `run_cal`.)\n"
    + '5. Calibration sim: `{"thought": "...", "tool": "run_cal", "seeds": 2}`\n'
    + "   (Deducts `seeds` credits from your 36-credit simulation budget; writes deployed E1/E2 detector XMLs to `cal_out/`.)\n"
    + '6. Final submit:    `{"thought": "...", "tool": "submit", "summary": "brief engineering summary"}`\n\n'
    + _WORKSPACE_REDLINES
    + "Respond ONLY with a single valid double-quoted JSON object."
)

FIELD_WORKSPACE_SYSTEM_PROMPT_TOOLS = (
    _FIELD_PROMPT_BODY
    + "### Tool Usage Rules\n"
    + f"- Invoke exactly ONE workspace tool per step via native function calling (`run_shell` {_FIELD_SHELL_NOTE}).\n"
    + "- `run_cal` and `field_sim.evaluate` share the 36-credit simulation budget and output ONLY deployed E1/E2 detector data to `cal_out/`.\n"
    + "- Call `submit` once satisfied to trigger final 8-day unseen operational judging.\n\n"
    + _WORKSPACE_REDLINES
)


def build_workspace_tools(context_mode: str) -> list[dict[str, Any]]:
    """Build OpenAI Function Calling tool schemas for the isolated workspace harness."""
    has_clm = context_mode in ("clm", "clm_psc", "clm_psc_head")
    has_psc = context_mode in ("clm_psc", "clm_psc_head")

    def _props(extra: dict[str, Any]) -> dict[str, Any]:
        p: dict[str, Any] = {
            "thought": {"type": "string", "description": "Concise 1-2 sentence reasoning for this action."},
        }
        p.update(extra)
        if has_clm:
            p["context_edits"] = {
                "type": "array",
                "description": "Optional CLM/CLM-PSC context edits to apply before appending this turn.",
                "items": {"type": "object"},
            }
        return p

    def _fn(name: str, desc: str, props: dict[str, Any], required: list[str]) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": {
                    "type": "object",
                    "properties": _props(props),
                    "required": required,
                },
            },
        }

    tools = [
        _fn(
            "read_file",
            "Read a line slice of a workspace file (capped at 10,000 chars per call; use run_shell with Python to parse large XMLs).",
            {
                "path": {"type": "string", "description": "Workspace-relative path, e.g. 'inputs/starting.tll.xml'."},
                "start_line": {"type": "integer", "description": "1-indexed start line (default 1)."},
                "end_line": {"type": "integer", "description": "1-indexed inclusive end line (default 160)."},
            },
            ["path"],
        ),
        _fn(
            "write_file",
            "Create or overwrite a writable file under scratch/ or submission/.",
            {
                "path": {"type": "string", "description": "Workspace-relative target path under scratch/ or submission/."},
                "content": {"type": "string", "description": "Complete file contents."},
            },
            ["path", "content"],
        ),
        _fn(
            "edit_file",
            "Replace an exact unique substring in an existing writable file under scratch/ or submission/.",
            {
                "path": {"type": "string", "description": "Workspace-relative path."},
                "old": {"type": "string", "description": "Exact existing text to replace."},
                "new": {"type": "string", "description": "Replacement text."},
            },
            ["path", "old", "new"],
        ),
        _fn(
            "run_shell",
            f"Run a shell command inside the isolated workspace ({_SHELL_NOTE}).",
            {
                "command": {"type": "string", "description": "Exact shell command to execute."},
            },
            ["command"],
        ),
        _fn(
            "run_cal",
            "Validate submission/ against physical red lines and run locked-event SUMO calibration on 1 or 2 calibration seeds.",
            {
                "seeds": {"type": "integer", "description": "Number of calibration seeds (1 or 2; default 2)."},
            },
            [],
        ),
        _fn(
            "submit",
            "Finalize the episode and submit submission/ for independent 8-seed held-out judging.",
            {
                "summary": {"type": "string", "description": "Brief engineering summary of your final solution."},
            },
            ["summary"],
        ),
    ]
    if has_psc:
        tools.append(
            _fn(
                "restore_best_cal",
                "Restore submission/ from the best calibration-verified snapshot archived by CLM-PSC.",
                {},
                [],
            )
        )
    if has_clm:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "edit_context",
                    "description": "Apply CLM/CLM-PSC edits to LIVE_CTX_MAIN.txt or pinned engineering memory.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "thought": {"type": "string"},
                            "edits": {"type": "array", "items": {"type": "object"}},
                        },
                        "required": ["edits"],
                    },
                },
            }
        )
    return tools


def _parse_tool_action(resp: Any) -> tuple[dict[str, Any] | None, list[Any], str]:
    """Parse structured action from native tool_calls (preferred) or JSON text fallback."""
    extra_edits: list[Any] = []
    tcs = getattr(resp, "tool_calls", None) or []
    if tcs:
        primary_obj: dict[str, Any] | None = None
        for tc in tcs:
            fn = tc.get("function") or {}
            fname = str(fn.get("name") or "").strip()
            raw_args = fn.get("arguments")
            if isinstance(raw_args, dict):
                args_dict = dict(raw_args)
            elif isinstance(raw_args, str):
                raw_s = raw_args.strip()
                if not raw_s:
                    args_dict = {}
                else:
                    try:
                        parsed = json.loads(raw_s)
                        args_dict = parsed if isinstance(parsed, dict) else None
                    except Exception:
                        args_dict = extract_json_object(raw_s)
            else:
                args_dict = {}
            if args_dict is None:
                reason = "length_truncated" if getattr(resp, "raw_finish_reason", None) == "length" else "malformed_tool_args"
                return None, [], reason
            if fname == "edit_context":
                eds = args_dict.get("edits") or args_dict.get("context_edits") or []
                if isinstance(eds, list):
                    extra_edits.extend(eds)
            elif primary_obj is None and fname:
                args_dict["tool"] = fname
                primary_obj = args_dict
        if primary_obj is not None:
            return primary_obj, extra_edits, "ok_tool_call"
        if extra_edits:
            return {"tool": "edit_context", "context_edits": extra_edits}, [], "ok_edit_context"

    # Fallback: extract JSON object from text content (supports models without native tools)
    obj = extract_json_object(getattr(resp, "content", "") or "", preferred_keys=("tool", "command", "path", "thought"))
    if isinstance(obj, dict) and obj.get("tool"):
        return obj, [], "ok_json_fallback"
    reason = "length_truncated" if getattr(resp, "raw_finish_reason", None) == "length" else "no_tool_call"
    return None, [], reason


def _git_head_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(WORKSPACE),
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return out.decode("utf-8", errors="replace").strip()
    except Exception:
        return "unknown"

READONLY_PREFIXES = ("inputs/", "inputs\\", "README_TASK.md", "starting_strategy.py", "field_sim.py")


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _estimate_cost_usd(
    model: str,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
    price_in: float | None = None,
    price_out: float | None = None,
) -> float:
    p_in, p_cache, p_out = MODEL_PRICING_USD_PER_1M.get(model, (0.50, 0.125, 1.50))
    if price_in is not None:
        p_in = price_in
        p_cache = price_in * 0.25
    if price_out is not None:
        p_out = price_out
    uncached = max(0, prompt_tokens - cached_tokens)
    cost = (uncached * p_in + cached_tokens * p_cache + completion_tokens * p_out) / 1_000_000.0
    return round(cost, 6)


def build_workspace_task_prompt(
    gt: dict[str, Any],
    condition: str,
    bundle: dict[str, Any],
    cal_baseline: dict[str, Any],
    max_steps: int,
    kb_text: str | None = None,
    file_inventory: list[str] | None = None,
) -> str:
    """Build zero-leakage workspace task brief (`README_TASK.md` & Turn 0 prompt)."""
    sc = gt["case_code"]
    sv = None if gt["starting_variant"] == "default" else gt["starting_variant"]
    s_visible, m_visible, is_unmasked = condition_flags(condition)

    blinded_id = str(
        gt.get("blinded_case_id")
        or (f"Case_{int(gt['case_number']):02d}" if gt.get("case_number") else "Case_00")
    )
    blinded_title = blinded_id.replace("_", " ")
    brief = build_neutral_brief(
        sc,
        bundle,
        starting_variant=sv,
        city_override=gt["city"],
        blinded_case_id=blinded_id,
    )
    vis_fb = visible_feedback(cal_baseline, m_visible=m_visible)

    parts = [
        f"# Traffic Control Optimization Task — {blinded_title}",
        f"- Step budget: up to `{max_steps}` tool steps (call `submit` once satisfied).",
        "- Public read-only inputs are located in `inputs/`. Put final artifacts in `submission/`.",
    ]
    if file_inventory:
        parts.append("- Read-only workspace files: " + "; ".join(file_inventory))
    parts += [
        "",
        "## Scenario Brief (E)",
        "```json",
        json.dumps(brief, ensure_ascii=False, indent=2),
        "```",
        "",
    ]
    if is_unmasked:
        s_ctx = build_unmasked_engineering_context(sc, bundle, starting_variant=sv)
        parts += [
            "## Engineering Strategy & Search-Space Context (Unmasked)",
            "```json",
            json.dumps(s_ctx, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    elif s_visible:
        parts += ["## Strategy-Family Hint (S)", S_HINTS_PURE[sc], ""]
    else:
        parts += [
            "## Strategy-Family Hint (S)",
            "Not provided in this condition. Inspect `inputs/` and simulation outputs to diagnose the bottleneck and design an effective legal strategy.",
            "",
        ]

    if m_visible:
        m_ctx = build_objective_contract(sc, bundle)
        parts += [
            "## Objective Contract (M)",
            "```json",
            json.dumps(m_ctx, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    else:
        parts += [
            "## Objective Contract (M)",
            (
                "Hidden in this condition. You have full access to native SUMO simulation, custom detectors, and raw outputs "
                "(e.g., `cal_out/`), while the formal objective weights, evaluation cohort, and engineering thresholds are withheld. "
                "Optimize overall corridor efficiency, fairness across competing movements, high arrival completion, and zero safety incidents."
            ),
            "",
        ]

    if kb_text and kb_text.strip():
        parts += [
            "",
            "## Retrieved Domain Knowledge Playbook (Cross-Case Reference)",
            kb_text.strip(),
            "",
        ]
    parts += [
        "## Starting Baseline Observation (Calibration Run)",
        "```json",
        json.dumps(vis_fb, ensure_ascii=False, indent=2),
        "```",
        "",
        "Inspect `starting_strategy.py` to see the current baseline implementation. "
        + (
            "Notice that the starting state already includes the deployed baseline network/components with miscalibrated parameters — "
            "inspect `inputs/` and `starting_strategy.py` carefully before modifying already-valid road geometry. "
            if gt.get("degradation_type") == "S0_param"
            else ""
        )
        + "Note that `run_cal` evaluates whatever artifacts currently exist in `submission/` (falling back to `inputs/` for omitted files) "
        "and immediately checks all validation, capacity, linkIndex, and SUMO runtime rules. "
        + (
            "Because `run_cal` already computes the exact calibration `J_global`, guardrail checks, and safety counts directly on `submission/`, "
            "do NOT spend steps re-implementing `J_global` parsers in `scratch/` — place your first working candidate into `submission/` "
            "and call `run_cal` early (e.g., by mid-budget) so you have steps left to fix errors and tune parameters."
            if m_visible
            else "Place your first working candidate into `submission/` and call `run_cal` early (e.g., by mid-budget) "
            "to verify legality and inspect `cal_out/` telemetry while you still have steps left to iterate."
        ),
    ]
    return "\n".join(parts) + "\n"


def prepare_agent_workspace(
    gt: dict[str, Any],
    condition: str,
    workspace_dir: Path,
    max_steps: int,
    kb_text: str | None = None,
) -> tuple[str, dict[str, str]]:
    """Create isolated agent workspace with read-only public inputs and return (task_prompt, readonly_sha_map)."""
    if workspace_dir.exists():
        # Clear read-only flags before cleanup if re-initializing
        for fp in workspace_dir.rglob("*"):
            if fp.is_file():
                try:
                    os.chmod(fp, stat.S_IWRITE | stat.S_IREAD)
                except Exception:
                    pass
        shutil.rmtree(workspace_dir)

    inputs_dir = workspace_dir / "inputs"
    (workspace_dir / "scratch").mkdir(parents=True, exist_ok=True)
    (workspace_dir / "submission").mkdir(parents=True, exist_ok=True)
    (workspace_dir / "cal_out").mkdir(parents=True, exist_ok=True)
    inputs_dir.mkdir(parents=True, exist_ok=True)

    sc = gt["case_code"]
    cid = gt["case_id"]
    cdir = WORKSPACE / gt["case_dir_relative"]
    art = cdir / "artifacts"
    sv = None if gt["starting_variant"] == "default" else gt["starting_variant"]
    bundle = load_case_bundle(sc, case_dir=cdir)

    # Copy ONLY public inputs for this scenario/variant
    if sc == "S1":
        src_map = {
            "starting.net.xml": art / "network.net.xml",
            "starting.tll.xml": art / "S0_comp.tll.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif sc == "S2":
        src_net = (art / "network_noborrow.net.xml") if sv == "S0_comp" else (art / "network.net.xml")
        src_map = {
            "starting.net.xml": src_net,
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif sc == "S3":
        src_map = {
            "starting.net.xml": art / "network.net.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif sc == "S4":
        src_map = {
            "base_network.net.xml": art / "base_network.net.xml",
            "starting.net.xml": art / "S0_comp.net.xml",
            "starting.tll.xml": art / "S0_comp.tll.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif sc in ("S5", "S6"):
        src_map = {
            "starting.net.xml": art / "network.net.xml",
            "starting.tll.xml": art / "starting.tll.xml",
            "demand_qcrit.rou.xml": art / "demand_qcrit.rou.xml",
        }
    elif sc in ("F1", "F2", "F3", "R1", "R2", "R3"):
        st_net = (art / "starting.net.xml") if (art / "starting.net.xml").is_file() else (art / "network.net.xml")
        src_map = {
            "starting.net.xml": st_net,
            "starting.tll.xml": art / "starting.tll.xml",
            "field_survey_report.json": art / "field_survey_report.json",
            "calib_day1.rou.xml": art / "calib_day1.rou.xml",
            "calib_day2.rou.xml": art / "calib_day2.rou.xml",
        }
        if (art / "base_network.net.xml").is_file():
            src_map["base_network.net.xml"] = art / "base_network.net.xml"
    else:
        raise ValueError(f"Unsupported scenario: {sc}")

    readonly_sha: dict[str, str] = {}
    for dst_name, src_path in src_map.items():
        dst_p = inputs_dir / dst_name
        if dst_name.endswith(".xml"):
            # Strip XML header comments and neutralize degradation programIDs to guarantee zero blinding leaks
            txt = src_path.read_text(encoding="utf-8")
            if "<!--" in txt:
                txt = re.sub(r"\s*<!--.*?-->\s*", "\n", txt, flags=re.S)
                txt = re.sub(r"^(<\?xml[^?]*\?>)\s+", r"\1\n", txt)
            if dst_name == "starting.tll.xml":
                txt = re.sub(r'programID="(?:S0_comp|S0_dom|S0_param)"', 'programID="starting_plan"', txt)
            dst_p.write_text(txt, encoding="utf-8")
        else:
            shutil.copy2(src_path, dst_p)
        readonly_sha[dst_name] = sha256_file(dst_p)
        try:
            os.chmod(dst_p, stat.S_IREAD)
        except Exception:
            pass

    # Place sanitized starting_strategy.py
    starter_src = WORKSPACE / gt["starter_file_relative"]
    shutil.copy2(starter_src, workspace_dir / "starting_strategy.py")

    # Neutral read-only file inventory (prevents blind ls/wc exploration steps)
    file_inv: list[str] = []
    for rel_p in sorted(inputs_dir.iterdir()):
        if rel_p.is_file():
            raw_b = rel_p.read_bytes()
            n_lines = raw_b.count(b"\n") + 1
            file_inv.append(f"`inputs/{rel_p.name}` ({n_lines} lines, {len(raw_b)/1024:.1f} KB)")
    st_bytes = (workspace_dir / "starting_strategy.py").read_bytes()
    file_inv.append(f"`starting_strategy.py` ({st_bytes.count(b'\\n')+1} lines)")

    # Load cached calibration baseline for Turn 0 prompt (falls back to case_dir/cal_baseline.json for field_v1)
    cal_p = PKG_ROOT / "cal_baseline_cache" / f"{cid}__{gt['degradation_type']}.json"
    if not cal_p.is_file() and (cdir / "cal_baseline.json").is_file():
        cal_p = cdir / "cal_baseline.json"
    cal_baseline = json.loads(cal_p.read_text(encoding="utf-8"))

    task_prompt = build_workspace_task_prompt(
        gt, condition, bundle, cal_baseline, max_steps, kb_text=kb_text, file_inventory=file_inv,
    )
    (workspace_dir / "README_TASK.md").write_text(task_prompt, encoding="utf-8")
    return task_prompt, readonly_sha


class WorkspaceToolExecutor:
    """Sandboxed tool executor confined strictly to `<ep_dir>/workspace/`."""

    _SHARED_NC_LOCK = threading.Lock()

    def __init__(
        self,
        gt: dict[str, Any],
        condition: str,
        workspace_dir: Path,
        cal_work_root: Path,
        readonly_sha: dict[str, str],
        max_cal_seeds: int = 2,
        shell_timeout: int = 120,
        ctx_mgr: ContextManager | None = None,
        enable_psc: bool = False,
        best_snapshot_dir: Path | None = None,
    ):
        self.gt = gt
        self.condition = condition
        _, self.m_visible, _ = condition_flags(condition)
        self.workspace_dir = workspace_dir.resolve()
        self.cal_work_root = cal_work_root
        self.readonly_sha = readonly_sha
        self.max_cal_seeds = max(1, int(max_cal_seeds))
        self.shell_timeout = int(shell_timeout)
        self.cal_runs = 0
        self.sumo_home = resolve_sumo_home(None)
        self._last_cal_fp: str | None = None
        self._last_cal_status: str | None = None
        self._last_cal_key: tuple[int, float] | None = None
        self._empty_submit_warned = False
        self._reject_blocks = 0
        self.ctx_mgr = ctx_mgr
        self.enable_psc = bool(enable_psc)
        self.best_snapshot_dir = best_snapshot_dir
        self._best_cal_key: tuple[int, float] | None = None
        self._best_cal_id: int | None = None
        self._best_cal_fp: str | None = None
        self._baseline_cal_jg: float | None = (
            float(gt["s0_cal_j_global"]) if gt.get("s0_cal_j_global") is not None else None
        )
        self.current_step: int = 0

        # Regime II (field_v1) Unified Digital-Twin Simulation Credit Meter & Loopback Server
        cdir_f = WORKSPACE / gt["case_dir_relative"]
        self._bundle = load_case_bundle(gt["case_code"], case_dir=cdir_f)
        self.is_field = is_field_regime(gt["case_code"], self._bundle["config"])
        self.sim_budget_max = int(self._bundle["config"].get("sim_budget_credits", DEFAULT_SIM_BUDGET_CREDITS)) if self.is_field else 0
        self.sim_credits_used = 0
        self._sim_lock = threading.Lock()
        self._field_sim_server: MeteredFieldSimServer | None = None
        self._safe_bin_dir: Path | None = None
        if self.is_field:
            self._init_field_metered_environment()

    def _init_field_metered_environment(self) -> None:
        # 1. Isolated binary directory exposing ONLY `netconvert` (+ shared DLLs) with ZERO `sumo.exe`,
        #    plus shell shims & Python `sitecustomize.py` subprocess guard blocking raw `sumo`/`sumo-gui`.
        sbin = self.cal_work_root / "_safe_bin"
        sbin.mkdir(parents=True, exist_ok=True)
        msg = "BLOCKED: Direct un-metered sumo execution is disabled in field_v1. Use run_cal or 'import field_sim; field_sim.evaluate(days=[1])' (36-credit budget)."
        for bname in ("sumo", "sumo-gui", "duarouter", "marouter"):
            if os.name == "nt":
                (sbin / f"{bname}.cmd").write_text(f"@echo off\r\necho {msg} 1>&2\r\nexit /b 1\r\n", encoding="utf-8")
                (sbin / f"{bname}.bat").write_text(f"@echo off\r\necho {msg} 1>&2\r\nexit /b 1\r\n", encoding="utf-8")
            else:
                sh_p = sbin / bname
                sh_p.write_text(f"#!/usr/bin/env bash\necho {msg!r} >&2\nexit 1\n", encoding="utf-8")
                os.chmod(sh_p, 0o755)

        src_bin = Path(self.sumo_home) / "bin"
        shared_nc = WORKSPACE / "traffic_opt" / "work" / "_field_nc_bin"
        with WorkspaceToolExecutor._SHARED_NC_LOCK:
            shared_nc.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                for fp in src_bin.iterdir():
                    if not fp.is_file():
                        continue
                    low_n = fp.name.lower()
                    if low_n == "netconvert.exe" or low_n.endswith(".dll"):
                        dst_f = shared_nc / fp.name
                        if not dst_f.exists():
                            try:
                                os.link(fp, dst_f)
                            except FileExistsError:
                                pass
                            except Exception:
                                tmp_f = shared_nc / f".{fp.name}.{os.getpid()}.{threading.get_ident()}.tmp"
                                try:
                                    shutil.copy2(fp, tmp_f)
                                    os.replace(tmp_f, dst_f)
                                except Exception:
                                    try:
                                        tmp_f.unlink(missing_ok=True)
                                    except Exception:
                                        pass
                                    if not dst_f.exists():
                                        raise
            else:
                nc_src = src_bin / "netconvert"
                nc_dst = shared_nc / "netconvert"
                if nc_src.exists() and not nc_dst.exists():
                    try:
                        os.symlink(str(nc_src), str(nc_dst))
                    except FileExistsError:
                        pass
                    except Exception:
                        tmp_f = shared_nc / f".netconvert.{os.getpid()}.{threading.get_ident()}.tmp"
                        try:
                            shutil.copy2(nc_src, tmp_f)
                            os.replace(tmp_f, nc_dst)
                        except Exception:
                            try:
                                tmp_f.unlink(missing_ok=True)
                            except Exception:
                                pass
                            if not nc_dst.exists():
                                raise

        py_guard = self.cal_work_root / "_py_guard"
        py_guard.mkdir(parents=True, exist_ok=True)
        (py_guard / "sitecustomize.py").write_text(
            "import os, pathlib, subprocess\n"
            "_ORIG_POPEN = subprocess.Popen\n"
            "_BLOCKED_BINS = {'sumo', 'sumo.exe', 'sumo-gui', 'sumo-gui.exe', 'duarouter', 'duarouter.exe', 'marouter', 'marouter.exe'}\n"
            "class _GuardedPopen(_ORIG_POPEN):\n"
            "    def __init__(self, args, *a, **kw):\n"
            "        first = args.split()[0] if isinstance(args, str) and args.strip() else (str(args[0]) if isinstance(args, (list, tuple)) and args else '')\n"
            "        bname = pathlib.Path(first.strip('\"\\'')).name.lower() if first else ''\n"
            "        if bname in _BLOCKED_BINS:\n"
            f"            raise PermissionError({msg!r})\n"
            "        super().__init__(args, *a, **kw)\n"
            "subprocess.Popen = _GuardedPopen\n",
            encoding="utf-8",
        )
        self._safe_bin_dir = sbin
        self._shared_nc_dir = shared_nc
        self._py_guard_dir = py_guard

        # 2. Ephemeral authenticated loopback RPC server + read-only `field_sim.py` client in workspace
        tok = secrets.token_hex(16)
        self._field_sim_server = MeteredFieldSimServer(self._run_metered_field_days, tok)
        fs_p = self.workspace_dir / "field_sim.py"
        if fs_p.exists():
            try:
                os.chmod(fs_p, stat.S_IWRITE | stat.S_IREAD)
            except Exception:
                pass
        fs_p.write_text(render_field_sim_client_py(self._field_sim_server.port, tok, self.sim_budget_max), encoding="utf-8")
        try:
            os.chmod(fs_p, stat.S_IREAD)
        except Exception:
            pass

    def close(self) -> None:
        if self._field_sim_server is not None:
            self._field_sim_server.close()
            self._field_sim_server = None

    def _run_metered_field_days(self, day_indices: list[int]) -> dict[str, Any]:
        all_cal_seeds = [int(s) for s in self.gt["seeds"]["calibration"]]
        chosen_seeds = [all_cal_seeds[d - 1] for d in day_indices if 1 <= d <= len(all_cal_seeds)]
        if not chosen_seeds:
            chosen_seeds = [all_cal_seeds[0]]
        cost_credits = len(chosen_seeds)
        with self._sim_lock:
            rem = max(0, self.sim_budget_max - self.sim_credits_used)
            if rem <= 0:
                return {
                    "status": "BUDGET_EXHAUSTED",
                    "errors": [
                        f"SIMULATION BUDGET EXHAUSTED: 0/{self.sim_budget_max} simulation credits remain. "
                        "Finalize your best submission/ and call `submit`."
                    ],
                    "sim_credits_used": self.sim_credits_used,
                    "sim_credits_remaining": 0,
                    "sim_budget_max": self.sim_budget_max,
                }
            if cost_credits > rem:
                chosen_seeds = chosen_seeds[:rem]
                cost_credits = len(chosen_seeds)
            self.cal_runs += 1
            run_id = self.cal_runs
            self.sim_credits_used += cost_credits
            used_now = self.sim_credits_used

        cal_out_dir = self.workspace_dir / "cal_out"
        cal_out_dir.mkdir(parents=True, exist_ok=True)
        res = judge_workspace_submission(
            gt=self.gt,
            workspace_dir=self.workspace_dir,
            judge_work_dir=self.cal_work_root / f"cal_run_{run_id:02d}",
            expected_readonly_sha=self.readonly_sha,
            seeds=chosen_seeds,
            max_workers=min(2, len(chosen_seeds)),
            expose_raw_outputs_to=cal_out_dir,
        )
        # Refund credits if rejected purely at static XML/AST validation before any simulation ran!
        if res.get("status") != "SIMULATED" and float(res.get("wall_seconds", 0.0) or 0.0) < 0.35:
            with self._sim_lock:
                self.sim_credits_used = max(0, self.sim_credits_used - cost_credits)
                used_now = self.sim_credits_used
        res["sim_credits_used"] = used_now
        res["sim_credits_remaining"] = max(0, self.sim_budget_max - used_now)
        res["sim_budget_max"] = self.sim_budget_max
        vis = visible_feedback(res, m_visible=self.m_visible)
        self._last_cal_fp = self._submission_fingerprint()
        self._last_cal_status = str(res.get("status", ""))
        self._record_psc_cal(res, vis)
        if res.get("status") == "SIMULATED":
            cal_files = sorted(f.name for f in cal_out_dir.iterdir() if f.is_file())
            vis["cal_out_files"] = [f"cal_out/{n}" for n in cal_files]
        return vis

    def has_best_snapshot(self) -> bool:
        return bool(self.enable_psc and self.best_snapshot_dir and self.best_snapshot_dir.is_dir() and self._best_cal_id is not None)

    def restore_best_snapshot(self) -> bool:
        if not self.has_best_snapshot() or self.best_snapshot_dir is None:
            return False
        sub = self.workspace_dir / "submission"
        if sub.exists():
            shutil.rmtree(sub)
        sub.mkdir(parents=True, exist_ok=True)
        for fp in self.best_snapshot_dir.iterdir():
            if fp.is_file():
                shutil.copy2(fp, sub / fp.name)
        self._last_cal_fp = self._submission_fingerprint()
        self._last_cal_status = "SIMULATED"
        if self.ctx_mgr is not None:
            self.ctx_mgr.psc_rollbacks += 1
        return True

    def _psc_cal_rank_key(self, res: dict[str, Any]) -> tuple[int, float]:
        """Strictly calibration-visible ranking key for CLM-PSC transactional rollback (zero held-out peeking)."""
        if res.get("status") != "SIMULATED":
            return (-1, -1e9)
        saf_ok = int(bool(res.get("safety_pass")))
        if self.m_visible:
            return (saf_ok, -float(res.get("j_global", 1e9)))
        rs = res.get("raw_sensor_telemetry") or {}
        unf = float(rs.get("network_unfinished_vehicles", 1e9))
        return (saf_ok, -unf)

    def _record_psc_cal(self, res: dict[str, Any], vis: dict[str, Any]) -> bool:
        if not self.enable_psc:
            return False
        sub = self.workspace_dir / "submission"
        sub_files = sorted(p.name for p in sub.iterdir() if p.is_file()) if sub.is_dir() else []
        is_new_best = False
        cand_key = self._psc_cal_rank_key(res)
        self._last_cal_key = cand_key
        if res.get("status") == "SIMULATED" and sub_files:
            saf_ok = int(bool(res.get("safety_pass")))
            if self.m_visible:
                jg = float(res.get("j_global", 1e9))
                # Never archive a snapshot that is strictly worse than the starting baseline (or unsafe when baseline is safe)
                beats_baseline = (self._baseline_cal_jg is None) or (jg <= self._baseline_cal_jg)
                if saf_ok and beats_baseline and (self._best_cal_key is None or cand_key > self._best_cal_key):
                    self._best_cal_key = cand_key
                    is_new_best = True
            else:
                # M=0 strict zero-leakage: only archive clean safety_pass SIMULATED snapshots improving/maintaining completion
                if saf_ok and (self._best_cal_key is None or cand_key >= self._best_cal_key):
                    self._best_cal_key = cand_key
                    is_new_best = True
            if is_new_best and self.best_snapshot_dir is not None:
                _snapshot_submission(self.workspace_dir, self.best_snapshot_dir)
                self._best_cal_id = self.cal_runs
                self._best_cal_fp = self._submission_fingerprint()
        if self.ctx_mgr is not None:
            self.ctx_mgr.record_cal_trial(
                cal_id=self.cal_runs,
                step_num=self.current_step,
                files=sub_files,
                vis_feedback=vis,
                m_visible=self.m_visible,
                is_new_best=is_new_best,
            )
        return is_new_best

    def _submission_fingerprint(self) -> str:
        sub = self.workspace_dir / "submission"
        h = hashlib.sha256()
        if not sub.is_dir():
            return "EMPTY"
        files = sorted(p for p in sub.iterdir() if p.is_file())
        if not files:
            return "EMPTY"
        for p in files:
            h.update(p.name.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
        return h.hexdigest()

    def _safe_path(self, rel_path: str, for_write: bool = False) -> Path:
        clean = rel_path.strip().replace("\\", "/").lstrip("/")
        if not clean or ".." in Path(clean).parts:
            raise PermissionError(f"Path escape rejected: {rel_path!r}")
        if for_write:
            for pref in READONLY_PREFIXES:
                if clean == pref.rstrip("/") or clean.startswith(pref):
                    raise PermissionError(f"Cannot modify read-only file: {clean!r}")
        target = (self.workspace_dir / clean).resolve()
        try:
            target.relative_to(self.workspace_dir)
        except ValueError as exc:
            raise PermissionError(f"Path outside workspace rejected: {rel_path!r}") from exc
        return target

    def _check_shell_command(self, cmd: str) -> None:
        # Block obvious host/repo escape attempts (reading private/, traffic_opt/cases/, parent paths)
        low = cmd.lower()
        forbidden_substrings = (
            "traffic_opt", "private_manifest", "ground_truth", "reference_strategy",
            "heldout_summary", "frozen_config", "acceptance_report", "..\\", "../",
            "/app/", "c:\\", "c:/", "invoke-webrequest", "curl ", "wget ",
        )
        for bad in forbidden_substrings:
            if bad in low:
                raise PermissionError(f"Command blocked by workspace isolation guard (matched {bad!r})")
        if self.is_field:
            field_blocked = (
                "sumo.exe", "/bin/sumo", "sumo-gui", "sumo_home", "eclipse_sumo", "sumo_data",
                "--tripinfo-output", "--vehroute-output", "--fcd-output", "--netstate-dump",
                "import sumo", "from sumo ",
            )
            for fb in field_blocked:
                if fb in low:
                    raise PermissionError(
                        f"Field-regime isolation guard blocked {fb!r}: direct un-metered SUMO/tripinfo execution is disabled. "
                        "Use `run_cal` or `import field_sim; field_sim.evaluate(days=[1])` (36-credit budget)."
                    )
            # Block executing `import traci` via inline python, while allowing `sed`/`grep` cleanup of submission/controller.py
            if "import traci" in low and not (low.lstrip().startswith(("sed ", "grep "))):
                if "replace(" not in low or "submission/controller.py" not in low:
                    raise PermissionError(
                        "Field-regime isolation guard blocked 'import traci': direct un-metered SUMO/TraCI execution is disabled. "
                        "Use `run_cal` or `import field_sim; field_sim.evaluate(days=[1])` (36-credit budget)."
                    )
            scratch_d = self.workspace_dir / "scratch"
            if scratch_d.is_dir():
                for sp in scratch_d.rglob("*"):
                    if sp.is_file() and sp.suffix.lower() in (".py", ".sh", ".ps1", ".bat", ".cmd") and sp.stat().st_size < 300_000:
                        stxt = sp.read_text(encoding="utf-8", errors="ignore").lower()
                        for fb in ("sumo.exe", "/bin/sumo", "sumo-gui", "sumo_home", "sumo_data", "--tripinfo-output", "--fcd-output", "import traci", "import sumo"):
                            if fb in stxt:
                                raise PermissionError(
                                    f"Field-regime isolation guard blocked {fb!r} inside {sp.name!r}: "
                                    "use `import field_sim; field_sim.evaluate(days=[1])` for metered simulations."
                                )

    def execute(self, action: dict[str, Any]) -> tuple[str, bool]:
        """Execute one tool action. Returns (output_text, is_submit)."""
        tool = str(action.get("tool", "")).strip().lower()

        try:
            if tool == "read_file":
                p = self._safe_path(str(action.get("path", "")), for_write=False)
                if not p.is_file():
                    return f"ERROR: file not found: {action.get('path')}", False
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                s = max(1, int(action.get("start_line", 1)))
                e = min(len(lines), int(action.get("end_line", s + 199)))
                e = min(e, s + 299)  # cap single read to 300 lines
                chunk = "\n".join(f"{i}: {lines[i-1]}" for i in range(s, e + 1))
                if len(chunk) > 12000:
                    chunk = (
                        chunk[:10000]
                        + f"\n... [truncated {len(chunk)} -> 10000 chars; read smaller line slice or parse with python in run_shell]"
                    )
                return f"[FILE {action.get('path')} | lines {s}-{e} of {len(lines)}]\n{chunk}", False

            if tool == "write_file":
                p = self._safe_path(str(action.get("path", "")), for_write=True)
                content = str(action.get("content", ""))
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
                return f"OK: wrote {len(content)} chars ({len(content.splitlines())} lines) to {action.get('path')}", False

            if tool == "edit_file":
                p = self._safe_path(str(action.get("path", "")), for_write=True)
                if not p.is_file():
                    return f"ERROR: file not found: {action.get('path')}", False
                old = str(action.get("old", ""))
                new = str(action.get("new", ""))
                txt = p.read_text(encoding="utf-8")
                if not old or old not in txt:
                    return f"ERROR: target substring not found in {action.get('path')}", False
                updated = txt.replace(old, new, 1)
                p.write_text(updated, encoding="utf-8")
                return f"OK: edited {action.get('path')} (new size={len(updated)} chars)", False

            if tool == "run_shell":
                cmd = str(action.get("command", "")).strip()
                if not cmd:
                    return "ERROR: empty command", False
                self._check_shell_command(cmd)
                env = os.environ.copy()
                sumo_bin_dir = str(Path(self.sumo_home) / "bin")
                py_dir = str(Path(sys.executable).parent)
                if self.is_field and self._safe_bin_dir is not None:
                    env.pop("SUMO_HOME", None)
                    clean_parts = [
                        p for p in env.get("PATH", "").split(os.pathsep)
                        if p and "sumo" not in p.lower() and os.path.normcase(os.path.abspath(p)) != os.path.normcase(os.path.abspath(sumo_bin_dir))
                    ]
                    env["PATH"] = os.pathsep.join([str(self._safe_bin_dir), str(self._shared_nc_dir), py_dir] + clean_parts)
                    env["PYTHONPATH"] = f"{self._py_guard_dir}{os.pathsep}{self.workspace_dir}"
                else:
                    env["SUMO_HOME"] = str(self.sumo_home)
                    env["PATH"] = f"{py_dir}{os.pathsep}{sumo_bin_dir}{os.pathsep}{env.get('PATH', '')}"
                    env["PYTHONPATH"] = str(Path(self.sumo_home) / "tools")
                shell_cmd = ["powershell", "-NoProfile", "-Command", cmd] if os.name == "nt" else ["bash", "-lc", cmd]
                t0 = time.monotonic()
                proc = subprocess.Popen(
                    shell_cmd, cwd=str(self.workspace_dir), env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace",
                    start_new_session=(os.name != "nt"),
                )
                try:
                    out, err = proc.communicate(timeout=self.shell_timeout)
                    rc = proc.returncode
                except subprocess.TimeoutExpired:
                    if os.name == "nt":
                        try:
                            subprocess.run(
                                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                capture_output=True,
                                timeout=10,
                            )
                        except Exception:
                            proc.kill()
                    else:
                        try:
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                        except Exception:
                            proc.kill()
                    try:
                        proc.communicate(timeout=3)
                    except Exception:
                        pass
                    return f"ERROR: command timed out after {self.shell_timeout}s", False
                combined = ((out or "") + ("\n[STDERR]\n" + err if err else "")).strip()
                # Sanitize any accidental host workspace path in output
                combined = combined.replace(str(self.workspace_dir), "<workspace>").replace(str(WORKSPACE), "<repo>")
                if len(combined) > 6000:
                    combined = combined[:3000] + "\n... [truncated] ...\n" + combined[-2500:]
                return f"[EXIT {rc} | {time.monotonic()-t0:.2f}s]\n{combined or '(no output)'}", False

            if tool == "run_cal":
                n_sd = min(self.max_cal_seeds, max(1, int(action.get("seeds", self.max_cal_seeds))))
                if self.is_field:
                    vis = self._run_metered_field_days(list(range(1, n_sd + 1)))
                    cal_seeds = [int(s) for s in self.gt["seeds"]["calibration"][:n_sd]]
                    return (
                        f"[run_cal #{self.cal_runs} | days={list(range(1, n_sd + 1))} | "
                        f"credits={vis.get('sim_credits_used')}/{self.sim_budget_max}]\n"
                        f"```json\n{json.dumps(vis, ensure_ascii=False, indent=2)}\n```",
                        False,
                    )
                self.cal_runs += 1
                cal_seeds = [int(s) for s in self.gt["seeds"]["calibration"][:n_sd]]
                cal_out_dir = self.workspace_dir / "cal_out"
                cal_out_dir.mkdir(parents=True, exist_ok=True)
                res = judge_workspace_submission(
                    gt=self.gt,
                    workspace_dir=self.workspace_dir,
                    judge_work_dir=self.cal_work_root / f"cal_run_{self.cal_runs:02d}",
                    expected_readonly_sha=self.readonly_sha,
                    seeds=cal_seeds,
                    max_workers=min(2, len(cal_seeds)),
                    expose_raw_outputs_to=cal_out_dir,
                )
                vis = visible_feedback(res, m_visible=self.m_visible)
                self._last_cal_fp = self._submission_fingerprint()
                self._last_cal_status = str(res.get("status", ""))
                is_new_best = self._record_psc_cal(res, vis)
                if res.get("status") == "SIMULATED":
                    cal_files = sorted(f.name for f in cal_out_dir.iterdir() if f.is_file())
                    vis["cal_out_files"] = [f"cal_out/{n}" for n in cal_files]
                    if res.get("sumo_console_tail"):
                        vis["sumo_console_tail"] = res["sumo_console_tail"]
                best_note = " [ARCHIVED AS BEST_VERIFIED_SNAPSHOT]" if is_new_best else ""
                return f"[run_cal #{self.cal_runs} | seeds={cal_seeds}]{best_note}\n```json\n{json.dumps(vis, ensure_ascii=False, indent=2)}\n```", False

            if tool == "restore_best_cal":
                if not self.enable_psc:
                    return "ERROR: `restore_best_cal` is only available in `clm_psc` mode.", False
                if not self.restore_best_snapshot():
                    return "ERROR: no verified calibration snapshot is archived yet. Run `run_cal` on a valid `submission/` first.", False
                sub_files = sorted(p.name for p in (self.workspace_dir / "submission").iterdir() if p.is_file())
                return f"OK: restored `submission/` from best verified calibration snapshot cal#{self._best_cal_id:02d} (files={sub_files}).", False

            if tool == "submit":
                cur_fp = self._submission_fingerprint()
                if cur_fp == "EMPTY" and not self._empty_submit_warned:
                    self._empty_submit_warned = True
                    return (
                        "SUBMIT BLOCKED (warning 1/1): `submission/` is currently EMPTY — no modified artifacts "
                        "would be evaluated (you would only score the unchanged starting baseline). "
                        "Write your final artifacts into `submission/`, verify with `run_cal`, then call `submit` again. "
                        "(If you intentionally want to submit unchanged baseline, call `submit` once more.)",
                        False,
                    )
                if cur_fp != "EMPTY" and cur_fp != self._last_cal_fp and self._reject_blocks < 2:
                    if self.is_field and self.sim_credits_used >= self.sim_budget_max:
                        return f"SUBMITTED (simulation budget 36/36 full): {str(action.get('summary', ''))[:500]}", True
                    # Auto-validate unverified submission/ on 1 calibration seed so broken artifacts get actionable feedback
                    if self.is_field:
                        vis_pre = self._run_metered_field_days([1])
                        if vis_pre.get("status") != "SIMULATED":
                            self._reject_blocks += 1
                            return (
                                f"SUBMIT BLOCKED (pre-submit validation failed, attempt {self._reject_blocks}/2): "
                                "Your latest `submission/` failed validation on calibration Day 1 and would score 0.0. "
                                "Fix the error below, verify with `run_cal`, then call `submit` again.\n"
                                f"```json\n{json.dumps(vis_pre, ensure_ascii=False, indent=2)}\n```",
                                False,
                            )
                        return f"SUBMITTED: {str(action.get('summary', ''))[:500]}", True
                    cal_seeds = [int(self.gt["seeds"]["calibration"][0])]
                    cal_out_dir = self.workspace_dir / "cal_out"
                    cal_out_dir.mkdir(parents=True, exist_ok=True)
                    self.cal_runs += 1
                    res = judge_workspace_submission(
                        gt=self.gt,
                        workspace_dir=self.workspace_dir,
                        judge_work_dir=self.cal_work_root / f"cal_presubmit_{self.cal_runs:02d}",
                        expected_readonly_sha=self.readonly_sha,
                        seeds=cal_seeds,
                        max_workers=1,
                        expose_raw_outputs_to=cal_out_dir,
                    )
                    self._last_cal_fp = cur_fp
                    self._last_cal_status = str(res.get("status", ""))
                    if res.get("status") != "SIMULATED":
                        self._reject_blocks += 1
                        vis = visible_feedback(res, m_visible=self.m_visible)
                        return (
                            f"SUBMIT BLOCKED (pre-submit validation failed, attempt {self._reject_blocks}/2): "
                            "Your latest `submission/` failed validation on calibration seed and would score 0.0. "
                            "Fix the error below, verify with `run_cal`, then call `submit` again.\n"
                            f"```json\n{json.dumps(vis, ensure_ascii=False, indent=2)}\n```",
                            False,
                        )
                return f"SUBMITTED: {str(action.get('summary', ''))[:500]}", True

            return f"ERROR: unknown tool {tool!r}. Use read_file, write_file, edit_file, run_shell, run_cal, or submit.", False
        except Exception as exc:
            return f"ERROR ({type(exc).__name__}): {exc}", False


def _snapshot_submission(workspace_dir: Path, dst_dir: Path) -> None:
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    sub = workspace_dir / "submission"
    dst_dir.mkdir(parents=True, exist_ok=True)
    if sub.is_dir():
        for fp in sub.iterdir():
            if fp.is_file():
                shutil.copy2(fp, dst_dir / fp.name)


def run_workspace_episode(
    gt: dict[str, Any],
    condition: str,
    context_mode: str,
    repeat_idx: int,
    client: OpenAICompatClient,
    ep_dir: Path,
    max_steps: int = 30,
    checkpoint_steps: list[int] | None = None,
    context_budget_tokens: int = 16000,
    cal_seeds_count: int = 2,
    sim_workers: int = 4,
    price_in: float | None = None,
    price_out: float | None = None,
    kb_file: str | None = None,
    kb_mode: str = "none",
    kb_top_k: int = 1,
    kb_tier: str = "L3",
    use_native_tools: bool = False,
    max_format_retries: int = 1,
) -> dict[str, Any]:
    """Run one complete workspace agent episode and evaluate via independent black-box judge."""
    ep_dir.mkdir(parents=True, exist_ok=True)
    ws_dir = ep_dir / "workspace"
    kb_text: str | None = None
    kb_retrieved: list[dict[str, Any]] = []
    if kb_mode == "retrieve":
        cdir = WORKSPACE / gt["case_dir_relative"]
        sv = None if gt["starting_variant"] == "default" else gt["starting_variant"]
        bundle = load_case_bundle(gt["case_code"], case_dir=cdir)
        pub_brief = build_neutral_brief(
            gt["case_code"],
            bundle,
            starting_variant=sv,
            city_override=gt["city"],
            blinded_case_id=gt.get("blinded_case_id"),
        )
        hits = retrieve_kb_cards(pub_brief, target_city=gt["city"], top_k=kb_top_k, kb_tier=kb_tier)
        kb_text = "\n\n---\n\n".join(h["content"] for h in hits)
        kb_retrieved = [
            {k: h[k] for k in ("kb_id", "kb_tier", "title", "source_city", "source_case_id", "source_split", "score")}
            for h in hits
        ]
    elif kb_file:
        kb_text = Path(kb_file).read_text(encoding="utf-8")
    task_prompt, readonly_sha = prepare_agent_workspace(gt, condition, ws_dir, max_steps=max_steps, kb_text=kb_text)

    ctx_mgr = ContextManager(
        mode=context_mode,
        initial_prompt=task_prompt,
        workspace_dir=ws_dir,
        context_budget_tokens=context_budget_tokens,
        summarizer_client=client if context_mode == "compaction" else None,
    )
    executor = WorkspaceToolExecutor(
        gt=gt,
        condition=condition,
        workspace_dir=ws_dir,
        cal_work_root=ep_dir / "judge_cal_runs",
        readonly_sha=readonly_sha,
        max_cal_seeds=cal_seeds_count,
        ctx_mgr=ctx_mgr,
        enable_psc=(context_mode in ("clm_psc", "clm_psc_head")),
        best_snapshot_dir=(ep_dir / "best_cal_snapshot") if context_mode in ("clm_psc", "clm_psc_head") else None,
    )

    if executor.is_field:
        sys_prompt = FIELD_WORKSPACE_SYSTEM_PROMPT_TOOLS if use_native_tools else FIELD_WORKSPACE_SYSTEM_PROMPT
    else:
        sys_prompt = WORKSPACE_SYSTEM_PROMPT_TOOLS if use_native_tools else WORKSPACE_SYSTEM_PROMPT
    tools_schema = build_workspace_tools(context_mode) if use_native_tools else None

    ckpts = sorted(s for s in (checkpoint_steps or []) if 0 < s < max_steps)
    ckpt_records: dict[int, dict[str, Any]] = {}
    step_logs: list[dict[str, Any]] = []
    tot_in = tot_out = tot_all = tot_cached = 0
    length_truncations = 0
    format_retries = 0
    parse_errors = 0
    submitted_early = False
    actual_model = client.config.model

    for step_idx in range(1, max_steps + 1):
        msgs, ctx_meta = ctx_mgr.build_messages(sys_prompt, step_idx, max_steps)
        t0 = time.monotonic()
        call_msgs = list(msgs)
        resp = None
        obj: dict[str, Any] | None = None
        extra_ctx_edits: list[Any] = []
        parse_reason = ""
        step_in = step_out = step_tot = step_cached = 0

        for attempt in range(max(0, int(max_format_retries)) + 1):
            resp = client.chat(
                call_msgs,
                response_format_json=(not use_native_tools),
                tools=tools_schema,
                tool_choice=("required" if use_native_tools else None),
                parallel_tool_calls=(False if use_native_tools else None),
            )
            if getattr(resp, "model", None):
                actual_model = str(resp.model)
            tot_in += resp.prompt_tokens
            tot_out += resp.completion_tokens
            tot_all += resp.total_tokens
            tot_cached += resp.cached_tokens
            step_in += resp.prompt_tokens
            step_out += resp.completion_tokens
            step_tot += resp.total_tokens
            step_cached += resp.cached_tokens

            obj, extra_ctx_edits, parse_reason = _parse_tool_action(resp)
            if isinstance(obj, dict):
                break
            if parse_reason == "length_truncated":
                length_truncations += 1
            if attempt < max(0, int(max_format_retries)):
                format_retries += 1
                retry_msg = (
                    "Your previous response hit the output token limit before completing the tool call. "
                    "Keep your reasoning concise and invoke your next workspace tool immediately."
                    if parse_reason == "length_truncated"
                    else "Your previous response did not contain a valid workspace tool call. "
                    "Invoke one workspace tool directly now."
                )
                call_msgs = list(msgs) + [{"role": "user", "content": retry_msg}]

        assert resp is not None
        if not isinstance(obj, dict):
            parse_errors += 1
            tool_out = (
                "ERROR: response truncated at max_tokens before emitting a valid tool call. Keep reasoning concise."
                if parse_reason == "length_truncated"
                else "ERROR: could not parse tool call. Invoke one valid workspace tool."
            )
            is_sub = False
            edits_res = []
            act_str = (resp.content or "")[:800]
        else:
            executor.current_step = step_idx
            combined_edits: list[Any] = list(extra_ctx_edits)
            if isinstance(obj.get("context_edits"), list):
                combined_edits.extend(obj["context_edits"])
            edits_res = ctx_mgr.apply_model_edits(combined_edits or None, step_idx)
            if obj.get("tool") == "edit_context":
                tool_out = f"OK: applied {len(edits_res)} context edit(s): {edits_res}"
                is_sub = False
            else:
                tool_out, is_sub = executor.execute(obj)
            # Condition-neutral late-budget reminder if submission/ is empty OR modified & unverified by run_cal
            steps_left = max_steps - step_idx
            if (not is_sub) and steps_left in (6, 3):
                cur_fp = executor._submission_fingerprint()
                if cur_fp == "EMPTY":
                    tool_out += (
                        f"\n[BUDGET NOTICE: {steps_left} steps remaining and `submission/` is still EMPTY. "
                        "Copy your best working artifacts into `submission/` and run `run_cal` before budget expires.]"
                    )
                elif cur_fp != executor._last_cal_fp or executor._last_cal_status != "SIMULATED":
                    tool_out += (
                        f"\n[BUDGET NOTICE: {steps_left} steps remaining and current `submission/` has NOT been verified "
                        "as SIMULATED by `run_cal`. Call `run_cal` to catch any validation/linkIndex/capacity errors before budget expires.]"
                    )
            # Compact action display for context history (keep write_file full content concise in log if huge)
            act_copy = {k: v for k, v in obj.items() if k != "context_edits"}
            if act_copy.get("tool") == "write_file" and isinstance(act_copy.get("content"), str) and len(act_copy["content"]) > 1600:
                act_copy["content"] = act_copy["content"][:1200] + f"\n... ({len(obj['content'])} chars total written to {act_copy.get('path')})"
            act_str = json.dumps(act_copy, ensure_ascii=False)

        ctx_mgr.add_step(step_idx, act_str, tool_out)
        step_rec = {
            "step": step_idx,
            "tool": obj.get("tool") if isinstance(obj, dict) else "PARSE_ERROR",
            "parse_reason": parse_reason,
            "finish_reason": resp.raw_finish_reason,
            "reasoning_chars": resp.reasoning_chars,
            "context_meta": ctx_meta,
            "clm_edits": edits_res,
            "usage": {
                "prompt_tokens": step_in,
                "completion_tokens": step_out,
                "total_tokens": step_tot,
                "cached_tokens": step_cached,
            },
            "wall_seconds": round(time.monotonic() - t0, 2),
            "output_preview": tool_out[:600],
        }
        step_logs.append(step_rec)
        _write_json(
            ep_dir / "steps" / f"step_{step_idx:02d}.json",
            {**step_rec, "raw_reply": resp.content, "tool_calls": resp.tool_calls, "full_output": tool_out},
        )

        if step_idx in ckpts:
            snap_ws = ep_dir / "checkpoints" / f"step_{step_idx:02d}"
            if snap_ws.exists():
                for fp in snap_ws.rglob("*"):
                    if fp.is_file():
                        try:
                            os.chmod(fp, stat.S_IWRITE | stat.S_IREAD)
                        except Exception:
                            pass
                shutil.rmtree(snap_ws)
            _snapshot_submission(ws_dir, snap_ws / "submission")
            # Mirror read-only inputs for checkpoint SHA check
            shutil.copytree(ws_dir / "inputs", snap_ws / "inputs", dirs_exist_ok=True)
            ckpt_records[step_idx] = {
                "step": step_idx,
                "cum_tokens": tot_all + ctx_mgr.compaction_tokens_used,
                "cum_cost_usd": _estimate_cost_usd(
                    client.config.model, tot_in, tot_cached, tot_out, price_in=price_in, price_out=price_out,
                ),
                "snapshot_dir": str(snap_ws),
            }

        if is_sub:
            submitted_early = True
            break

    # CLM-PSC Transactional Commit Guard (strictly calibration-verified, ZERO held-out peeking!):
    # 1. If a verified `best_cal_snapshot` exists and the final `submission/` is empty, invalid, or
    #    strictly worse on calibration seeds than `best_cal_snapshot`, roll back to `best_cal_snapshot`.
    # 2. If no improved snapshot exists yet but the final `submission/` is REJECTED on calibration seed,
    #    clear broken artifacts back to safe baseline S0 so late-step XML crashes do not collapse to 0.0.
    psc_auto_rollback = False
    if context_mode in ("clm_psc", "clm_psc_head"):
        cur_fp = executor._submission_fingerprint()
        if executor.has_best_snapshot():
            if cur_fp == "EMPTY":
                psc_auto_rollback = executor.restore_best_snapshot()
            elif cur_fp != executor._last_cal_fp or executor._last_cal_status != "SIMULATED":
                cal_check_seeds = [int(s) for s in gt["seeds"]["calibration"][:max(1, cal_seeds_count)]]
                chk = judge_workspace_submission(
                    gt=gt,
                    workspace_dir=ws_dir,
                    judge_work_dir=ep_dir / "judge_cal_runs" / "psc_end_verify",
                    expected_readonly_sha=readonly_sha,
                    seeds=cal_check_seeds,
                    max_workers=min(2, len(cal_check_seeds)),
                )
                chk_key = executor._psc_cal_rank_key(chk)
                if chk.get("status") != "SIMULATED" or (executor._best_cal_key is not None and chk_key < executor._best_cal_key):
                    psc_auto_rollback = executor.restore_best_snapshot()
            elif (
                executor._best_cal_fp is not None
                and cur_fp != executor._best_cal_fp
                and executor._best_cal_key is not None
                and executor._last_cal_key is not None
                and executor._last_cal_key < executor._best_cal_key
            ):
                psc_auto_rollback = executor.restore_best_snapshot()
        elif cur_fp != "EMPTY":
            need_verify = (cur_fp != executor._last_cal_fp)
            is_rejected = (executor._last_cal_status != "SIMULATED")
            if need_verify:
                cal_check_seeds = [int(s) for s in gt["seeds"]["calibration"][:max(1, cal_seeds_count)]]
                chk = judge_workspace_submission(
                    gt=gt,
                    workspace_dir=ws_dir,
                    judge_work_dir=ep_dir / "judge_cal_runs" / "psc_end_verify",
                    expected_readonly_sha=readonly_sha,
                    seeds=cal_check_seeds,
                    max_workers=min(2, len(cal_check_seeds)),
                )
                is_rejected = (chk.get("status") != "SIMULATED")
            if is_rejected:
                sub = ws_dir / "submission"
                if sub.is_dir():
                    for fp in sub.iterdir():
                        if fp.is_file():
                            fp.unlink()
                ctx_mgr.psc_rollbacks += 1
                psc_auto_rollback = True

    # Independent black-box held-out evaluation (8 unseen held-out seeds)
    executor.close()
    heldout_seeds = [int(s) for s in gt["seeds"]["heldout"]]
    final_eval = judge_workspace_submission(
        gt=gt,
        workspace_dir=ws_dir,
        judge_work_dir=ep_dir / "judge_heldout_final",
        expected_readonly_sha=readonly_sha,
        seeds=heldout_seeds,
        max_workers=sim_workers,
    )

    # Optionally judge saved step-ladder checkpoints (e.g. step 10, 30) on held-out seeds
    ckpt_evals: dict[str, Any] = {}
    for st_n, ck in ckpt_records.items():
        ck_res = judge_workspace_submission(
            gt=gt,
            workspace_dir=Path(ck["snapshot_dir"]),
            judge_work_dir=ep_dir / f"judge_heldout_step{st_n:02d}",
            expected_readonly_sha=readonly_sha,
            seeds=heldout_seeds,
            max_workers=sim_workers,
        )
        ckpt_evals[f"step_{st_n}"] = {
            "step": st_n,
            "cum_tokens": ck["cum_tokens"],
            "cum_cost_usd": ck["cum_cost_usd"],
            "optimality_score": ck_res["optimality_score"],
            "delta_score": ck_res["delta_score"],
            "recovery": ck_res["recovery"],
            "gain_per_dollar": round(max(0.0, ck_res["delta_score"]) / max(1e-6, ck["cum_cost_usd"]), 4),
        }

    ctx_metrics = ctx_mgr.get_metrics()
    grand_tokens = tot_all + int(ctx_metrics.get("compaction_tokens_used", 0))
    api_cost = _estimate_cost_usd(
        client.config.model,
        tot_in + int(ctx_metrics.get("compaction_tokens_used", 0)),
        tot_cached,
        tot_out,
        price_in=price_in,
        price_out=price_out,
    )
    delta_sc = float(final_eval.get("delta_score", 0.0))
    efficiency = {
        "steps_used": len(step_logs),
        "max_steps": max_steps,
        "submitted_early": submitted_early,
        "cal_runs": executor.cal_runs,
        "sim_credits_used": executor.sim_credits_used if executor.is_field else None,
        "sim_budget_max": executor.sim_budget_max if executor.is_field else None,
        "length_truncations": length_truncations,
        "format_retries": format_retries,
        "parse_errors": parse_errors,
        "prompt_tokens": tot_in,
        "cached_tokens": tot_cached,
        "completion_tokens": tot_out,
        "compaction_tokens": int(ctx_metrics.get("compaction_tokens_used", 0)),
        "total_tokens": grand_tokens,
        "api_cost_usd": api_cost,
        "gain_per_dollar": round(max(0.0, delta_sc) / max(1e-6, api_cost), 4),
        "gain_per_100k_tokens": round(max(0.0, delta_sc) / max(1e-6, grand_tokens / 100_000.0), 4),
    }

    episode = {
        "schema_version": "openaction-traffic-workspace-episode/1.0",
        "provenance": {
            "harness_git_sha": _git_head_sha(),
            "use_native_tools": bool(use_native_tools),
            "kb_tier": kb_tier if kb_mode == "retrieve" else None,
            "max_tokens": int(client.config.max_tokens),
            "extra_body": client.config.extra_body or {},
            "context_budget_tokens": int(context_budget_tokens),
            "max_steps": int(max_steps),
        },
        "task_uid": gt["task_uid"],
        "case_code": gt["case_code"],
        "case_id": gt["case_id"],
        "city": gt["city"],
        "split": gt["split"],
        "degradation_type": gt["degradation_type"],
        "condition": condition,
        "context_mode": context_mode,
        "repeat": repeat_idx,
        "model": client.config.model,
        "actual_model": actual_model,
        "kb_mode": kb_mode,
        "kb_tier": kb_tier if kb_mode == "retrieve" else None,
        "kb_file": kb_file or None,
        "kb_retrieved": kb_retrieved,
        "psc_auto_rollback": psc_auto_rollback,
        "efficiency": efficiency,
        "context_metrics": ctx_metrics,
        "final_eval": final_eval,
        "checkpoint_evals": ckpt_evals,
        "steps_summary": step_logs,
    }
    _write_json(ep_dir / "episode_summary.json", episode)
    return episode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="OpenAction-Traffic Minimal Workspace Agent Harness")
    ap.add_argument("--scenarios", default=",".join(ALL_SCENARIOS))
    ap.add_argument("--case-ids", default="")
    ap.add_argument("--split", default="all", choices=["all", "train_kb", "test_eval"])
    ap.add_argument("--anchors-only", action="store_true")
    ap.add_argument("--degradations", default="S0_comp")
    ap.add_argument("--conditions", default="C11,C10,C01,C00")
    ap.add_argument("--context-modes", default="full_context", help=f"Comma list from {CONTEXT_MODES}")
    ap.add_argument("--context-budget", type=int, default=16000)
    ap.add_argument("--max-steps", type=int, default=30)
    ap.add_argument("--checkpoint-steps", default="10,30", help="Optional comma-separated intermediate steps to judge")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--cal-seeds", type=int, default=2)
    ap.add_argument("--model", default=MODEL_DEFAULT)
    ap.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", BASE_URL_DEFAULT))
    ap.add_argument("--api-key", default=os.environ.get("EVAL_API_KEY", ""))
    ap.add_argument("--price-in", type=float, default=None)
    ap.add_argument("--price-out", type=float, default=None)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--llm-timeout", type=int, default=180)
    ap.add_argument("--episode-workers", type=int, default=2)
    ap.add_argument("--sim-workers", type=int, default=4)
    ap.add_argument("--kb-mode", default="none", choices=["none", "retrieve", "file"], help="Domain KB injection mode (Track 3)")
    ap.add_argument("--kb-top-k", type=int, default=1)
    ap.add_argument("--kb-file", default="", help="Optional explicit cross-case domain knowledge playbook Markdown file")
    ap.add_argument("--run-name", default="")
    args = ap.parse_args(argv)

    if not args.api_key:
        raise SystemExit("Missing API key: set EVAL_API_KEY or pass --api-key.")

    priv_m = json.loads((PKG_ROOT / "private" / "private_manifest.json").read_text(encoding="utf-8"))
    scenarios = {s.strip().upper() for s in args.scenarios.split(",") if s.strip()}
    explicit_ids = {s.strip() for s in args.case_ids.split(",") if s.strip()}
    degs = [d.strip() for d in args.degradations.split(",") if d.strip()]
    conds = [c.strip() for c in args.conditions.split(",") if c.strip()]
    cmodes = [m.strip() for m in args.context_modes.split(",") if m.strip()]
    ckpts = [int(x.strip()) for x in args.checkpoint_steps.split(",") if x.strip()]

    for m in cmodes:
        if m not in CONTEXT_MODES:
            raise SystemExit(f"Unsupported context mode: {m}; expected one of {CONTEXT_MODES}")

    gts: list[dict[str, Any]] = []
    for entry in priv_m["tasks"]:
        gt = json.loads((PKG_ROOT / "private" / entry["ground_truth_file"]).read_text(encoding="utf-8"))
        if gt["case_code"] not in scenarios:
            continue
        if explicit_ids and gt["case_id"] not in explicit_ids:
            continue
        if args.split != "all" and gt["split"] != args.split:
            continue
        if args.anchors_only and gt["role"] != "anchor":
            continue
        if gt["degradation_type"] not in degs:
            continue
        gts.append(gt)

    run_name = args.run_name or f"ws_eval_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    out_dir = RUN_ROOT / run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = [(gt, cond, cm, rep) for rep in range(1, args.repeats + 1) for gt in gts for cond in conds for cm in cmodes]
    print(f"Prepared {len(jobs)} workspace episodes under {out_dir}", flush=True)

    def _run_one(job: tuple[dict[str, Any], str, str, int]) -> dict[str, Any]:
        gt, cond, cm, rep = job
        ep_dir = out_dir / gt["case_code"] / gt["case_id"] / gt["degradation_type"] / cond / cm / f"rep_{rep:02d}"
        sum_p = ep_dir / "episode_summary.json"
        if sum_p.is_file():
            return json.loads(sum_p.read_text(encoding="utf-8"))
        client = OpenAICompatClient(LLMConfig(
            model=args.model,
            base_url=args.base_url,
            api_key=args.api_key,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            timeout_seconds=args.llm_timeout,
            max_retries=4,
            extra_body={"enable_thinking": False},
        ))
        ep = run_workspace_episode(
            gt=gt,
            condition=cond,
            context_mode=cm,
            repeat_idx=rep,
            client=client,
            ep_dir=ep_dir,
            max_steps=args.max_steps,
            checkpoint_steps=ckpts,
            context_budget_tokens=args.context_budget,
            cal_seeds_count=args.cal_seeds,
            sim_workers=args.sim_workers,
            price_in=args.price_in,
            price_out=args.price_out,
            kb_file=args.kb_file or None,
            kb_mode=("file" if (args.kb_file and args.kb_mode == "none") else args.kb_mode),
            kb_top_k=args.kb_top_k,
        )
        fe = ep["final_eval"]
        ef = ep["efficiency"]
        print(
            f"[done] {gt['case_code']}/{gt['case_id']}/{gt['degradation_type']}/{cond}/{cm}/r{rep} "
            f"| score={fe['optimality_score']:.4f} (d={fe['delta_score']:+.4f}) pass={fe['recovery']} "
            f"| steps={ef['steps_used']}/{ef['max_steps']} cost=${ef['api_cost_usd']:.4f}",
            flush=True,
        )
        return ep

    episodes: list[dict[str, Any]] = []
    if args.episode_workers <= 1:
        for job in jobs:
            episodes.append(_run_one(job))
    else:
        with ThreadPoolExecutor(max_workers=args.episode_workers) as ex:
            futs = [ex.submit(_run_one, j) for j in jobs]
            for fut in as_completed(futs):
                episodes.append(fut.result())

    _write_json(out_dir / "summary.json", {"model": args.model, "max_steps": args.max_steps, "episodes": episodes})
    print(f"Saved {len(episodes)} episodes -> {out_dir / 'summary.json'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
