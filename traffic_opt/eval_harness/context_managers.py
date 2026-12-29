# -*- coding: utf-8 -*-
"""Unified 5-mode Context Management Engine strictly aligned with
*Context Language Models* (Shao et al., 2026):

  1. full_context   : Unbounded append-only history (ReAct upper-bound / cost baseline)
  2. sliding_window : Fixed FIFO sliding window under `context_budget_tokens` (keeps Turn 0 + newest turns)
  3. compaction     : Harness-triggered rolling summarization at 75% of `context_budget_tokens` (Codex-style)
  4. offloading     : Tool-based external memory offloading into `<workspace>/.agent_memory/` with stub pointers
  5. clm            : Native CLM (Context-as-a-File `LIVE_CTX_MAIN.txt` with surgical model-initiated edits:
                      compact_turns / replace_turn / delete_turns / replace_text; ZERO custom ledger/pinning variants)

All 5 modes share one identical interface and report peak tokens, prefix reuse ratio,
suffix reuse ratio (CLM SCR proxy), compaction/offload/eviction counts, and edit telemetry.
"""
from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

from .clm_context import LiveContextFile, _common_prefix_len
from .llm_client import OpenAICompatClient, estimate_tokens

CANONICAL_CONTEXT_MODES = ("full_context", "sliding_window", "compaction", "offloading", "clm")
PSC_CONTEXT_MODES = ("clm_psc", "clm_psc_head")
CONTEXT_MODES = CANONICAL_CONTEXT_MODES + PSC_CONTEXT_MODES


def _common_suffix_len(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[len(a) - 1 - i] == b[len(b) - 1 - i]:
        i += 1
    return i


def _reuse_ratios(prev_text: str, curr_text: str) -> tuple[float, float]:
    if not prev_text:
        return 1.0, 1.0
    denom = max(1, len(prev_text))
    cp = _common_prefix_len(prev_text, curr_text)
    cs = _common_suffix_len(prev_text, curr_text)
    # Suffix reuse beyond overlapping prefix
    non_overlap_suffix = min(cs, max(0, len(prev_text) - cp))
    return round(cp / denom, 4), round((cp + non_overlap_suffix) / denom, 4)


def native_clm_system_addendum(budget_tokens: int) -> str:
    """Pure native CLM interface instructions (faithful to Shao et al., 2026; no custom ledger/pinning)."""
    return (
        f"\n\n### NATIVE CONTEXT-AS-A-FILE INTERFACE (CLM, Budget = {budget_tokens} est. tokens)\n"
        "Your entire working context is stored as an editable file `LIVE_CTX_MAIN.txt` partitioned into "
        "`[[CTX_TURN <id> role=...]] ... [[/CTX_TURN <id>]]` blocks. On any turn, you may optionally include "
        "a `context_edits` list in your tool call arguments (or call `edit_context`) to edit `LIVE_CTX_MAIN.txt` BEFORE the next turn is appended:\n"
        '  1. {"op": "compact_turns", "from_turn": 1, "to_turn": 3, "replacement": "..."} — replace a range of turns with your own text\n'
        '  2. {"op": "replace_turn", "turn": "2", "replacement": "..."} — rewrite a single turn block in place\n'
        '  3. {"op": "delete_turns", "from_turn": 1, "to_turn": 2} — delete obsolete turn blocks\n'
        '  4. {"op": "replace_text", "old": "...", "new": "..."} — surgical substring replacement\n'
        "You have full autonomy over whether, when, and how to edit `LIVE_CTX_MAIN.txt`. "
        "If `LIVE_CTX_MAIN.txt` exceeds the token budget, the runtime automatically evicts the oldest turns.\n"
    )


def clm_psc_system_addendum(budget_tokens: int) -> str:
    """CLM-PSC (CLM-Guided Persistent Structured Context + Harness-Anchored Calibration Ledger) instructions."""
    return (
        f"\n\n### PERSISTENT STRUCTURED CONTEXT INTERFACE (CLM-PSC, Budget = {budget_tokens} est. tokens)\n"
        "Your working context combines:\n"
        "  (A) Frozen Turn 0 task contract (+ retrieved domain playbook if provided),\n"
        "  (B) A PINNED, NEVER-EVICTED `[[PINNED_ENGINEERING_MEMORY]]` block that YOU maintain via `update_memory`,\n"
        "  (C) A PINNED, READ-ONLY `[[CALIBRATION_LEDGER]]` automatically updated by the harness after every `run_cal`, and\n"
        "  (D) An editable `LIVE_CTX_MAIN.txt` turn log (`[[CTX_TURN <id>]]`).\n"
        "On any turn, you may include a `context_edits` list in your tool call arguments (or call `edit_context`):\n"
        '  1. {"op": "update_memory", "verified_facts": ["exact edge/lane/TLS facts..."], '
        '"active_plan": "current hypothesis & next step", "ruled_out": ["dead ends..."]} '
        "— update your persistent engineering memory (never evicted; omit unchanged fields)\n"
        '  2. {"op": "compact_turns", "from_turn": 1, "to_turn": 3, "replacement": "..."} — fold verbose old turns\n'
        '  3. {"op": "replace_turn", "turn": "2", "replacement": "..."} — rewrite one turn in place\n'
        '  4. {"op": "delete_turns", "from_turn": 1, "to_turn": 2} — remove obsolete turns\n'
        '  5. {"op": "replace_text", "old": "...", "new": "..."} — surgical substring replacement\n'
        "Whenever `run_cal` passes (`SIMULATED`), the harness also archives your best verified calibration snapshot. "
        "You may call `restore_best_cal` at any time to roll back `submission/` "
        "to your best verified calibration run. Keep `verified_facts` ultra-brief and exact (IDs, lane counts, cycle) "
        "and ONLY call `update_memory` when you discover new verified facts or change plan (do not rewrite memory every step). "
        "To preserve API KV-cache prefix reuse and avoid losing active topology or debugging context, ONLY use "
        "`compact_turns`/`replace_turn`/`delete_turns` when working context exceeds ~85% (never compact, delete, "
        "or replace earlier turns below 80%).\n"
    )


class ContextManager:
    """Unified context manager supporting all 5 CLM-aligned strategies."""

    def __init__(
        self,
        mode: str,
        initial_prompt: str,
        workspace_dir: Path,
        context_budget_tokens: int = 16000,
        keep_recent: int = 2,
        compact_trigger_ratio: float = 0.75,
        offload_char_threshold: int = 1800,
        summarizer_client: OpenAICompatClient | None = None,
    ):
        if mode not in CONTEXT_MODES:
            raise ValueError(f"Unsupported context mode: {mode!r}; expected one of {CONTEXT_MODES}")
        self.mode = mode
        self.initial_prompt = initial_prompt
        self.workspace_dir = workspace_dir
        self.context_budget_tokens = int(context_budget_tokens)
        self.keep_recent = max(1, int(keep_recent))
        self.compact_trigger_ratio = float(compact_trigger_ratio)
        self.offload_char_threshold = int(offload_char_threshold)
        self.summarizer_client = summarizer_client

        # Standard turn store for full_context / sliding_window / compaction / offloading
        self._turns: list[dict[str, Any]] = []
        self._running_summary: str = ""
        self._summarized_up_to: int = 0

        # Native CLM engine (unfrozen Turn 0, no custom STATE slot) OR CLM-PSC (frozen Turn 0 + pinned memory/ledger)
        self._is_psc = mode in PSC_CONTEXT_MODES
        self._clm: LiveContextFile | None = (
            LiveContextFile(
                contract_text=initial_prompt,
                frozen_turn_0=self._is_psc,
                context_budget_tokens=self.context_budget_tokens,
                keep_recent_on_overflow=self.keep_recent,
            )
            if mode in ("clm",) + PSC_CONTEXT_MODES
            else None
        )

        # CLM-PSC structured persistent memory & harness-anchored calibration ledger
        self._psc_memory: dict[str, Any] = {
            "verified_facts": [],
            "active_plan": "",
            "ruled_out": [],
        }
        self._psc_cal_ledger: list[dict[str, Any]] = []
        self._psc_best_cal_id: int | None = None
        self.psc_memory_updates: int = 0
        self.psc_rollbacks: int = 0

        # Telemetry
        self._prev_rendered: str = ""
        self.prefix_reuse_ratios: list[float] = []
        self.suffix_reuse_ratios: list[float] = []
        self.est_token_history: list[int] = []
        self.compaction_calls: int = 0
        self.compaction_tokens_used: int = 0
        self.offloaded_files: list[str] = []
        self.evicted_turns: int = 0
        self.budget_exceeded_at_init: bool = estimate_tokens(initial_prompt) > self.context_budget_tokens

        if mode == "offloading":
            (self.workspace_dir / ".agent_memory").mkdir(parents=True, exist_ok=True)

    def _offload_text(self, step_num: int, label: str, text: str) -> str:
        mem_dir = self.workspace_dir / ".agent_memory"
        mem_dir.mkdir(parents=True, exist_ok=True)
        fname = f"step_{step_num:02d}_{label}.txt"
        fpath = mem_dir / fname
        fpath.write_text(text, encoding="utf-8")
        rel = f".agent_memory/{fname}"
        if rel not in self.offloaded_files:
            self.offloaded_files.append(rel)
        head = text[:600].replace("\n", " ").strip()
        tail = text[-300:].replace("\n", " ").strip() if len(text) > 900 else ""
        return (
            f"[OFFLOADED {len(text)} chars -> {rel} | use read_file('{rel}') ONLY if preview lacks exact IDs]\n"
            f"Preview head: {head}\n"
            + (f"Preview tail: {tail}" if tail else "")
        )

    def add_step(
        self,
        step_num: int,
        assistant_action: str,
        tool_output: str,
    ) -> None:
        """Append one completed tool-interaction step into the context manager."""
        block = (
            f"### Step {step_num} Action\n{assistant_action.strip()}\n\n"
            f"### Step {step_num} Tool Output\n{tool_output.strip()}"
        )

        if self.mode in ("clm",) + PSC_CONTEXT_MODES:
            assert self._clm is not None
            self._clm.append_trial(
                step_num,
                block,
                assistant_text=assistant_action.strip(),
                tool_output_text=tool_output.strip(),
            )
            reserved = estimate_tokens(self._render_psc_pinned_block()) if self._is_psc else 0
            self._clm.enforce_budget(step_num, extra_reserved_tokens=reserved)
            self.evicted_turns = self._clm.overflow_evictions
            return

        # Keep recent tool outputs intact in context; offloading happens lazily on older turns
        # inside `_enforce_non_clm_budget` so agents never hit an offload->read_file->re-offload loop.
        self._turns.append({
            "step": step_num,
            "assistant": assistant_action.strip(),
            "tool_output": tool_output.strip(),
            "offloaded": False,
        })
        self._enforce_non_clm_budget(step_num)

    def _render_psc_pinned_block(self) -> str:
        """Render compact, never-evicted Engineering Memory + Harness-Anchored Calibration Ledger."""
        lines = ["[[PINNED_ENGINEERING_MEMORY]]"]
        facts = self._psc_memory.get("verified_facts") or []
        plan = str(self._psc_memory.get("active_plan") or "").strip()
        ruled = self._psc_memory.get("ruled_out") or []
        if facts:
            lines.append("Facts: " + " | ".join(str(f)[:160] for f in facts[:12]))
        if plan:
            lines.append(f"Plan: {plan[:360]}")
        if ruled:
            lines.append("RuledOut: " + " | ".join(str(r)[:140] for r in ruled[:8]))
        if not (facts or plan or ruled):
            lines.append("(empty — optionally record exact verified edge/lane/TLS IDs via `update_memory`)")
        lines.append("[[/PINNED_ENGINEERING_MEMORY]]")

        lines.append("[[CALIBRATION_LEDGER (Read-Only)]]")
        if not self._psc_cal_ledger:
            lines.append("(no run_cal trials yet)")
        else:
            for row in self._psc_cal_ledger[-10:]:
                tag = " [BEST_VERIFIED_SNAPSHOT]" if row["cal_id"] == self._psc_best_cal_id else ""
                lines.append(f"  - cal#{row['cal_id']:02d}(s{row['step']:02d}) {row['files']} | {row['summary']}{tag}")
        lines.append("[[/CALIBRATION_LEDGER]]")
        return "\n".join(lines)

    def record_cal_trial(
        self,
        cal_id: int,
        step_num: int,
        files: list[str],
        vis_feedback: dict[str, Any],
        m_visible: bool,
        is_new_best: bool = False,
    ) -> None:
        """Deterministically append strictly visible calibration result to CLM-PSC ledger (zero leakage)."""
        if not self._is_psc:
            return
        status = str(vis_feedback.get("status", "UNKNOWN"))
        if status != "SIMULATED":
            err = str((vis_feedback.get("errors") or [vis_feedback.get("error") or status])[0])[:120]
            summary = f"{status} | err={err}"
        elif m_visible:
            jg = vis_feedback.get("j_global")
            tp = vis_feedback.get("thresholds_pass")
            sp = vis_feedback.get("safety_pass")
            m = vis_feedback.get("metrics") or {}
            m_str = " ".join(f"{k}={v}" for k, v in list(m.items())[:4])
            summary = f"SIMULATED | J_global={jg} pass={tp} safety_ok={sp} | {m_str}"
        else:
            # M=0 strict zero-leakage: ONLY raw sensor telemetry (never J_global / thresholds!)
            rs = vis_feedback.get("raw_sensor_telemetry") or {}
            arr = rs.get("network_arrived_vehicles")
            unf = rs.get("network_unfinished_vehicles")
            saf = rs.get("safety_event_counts") or {}
            saf_sum = sum(int(v) for v in saf.values()) if isinstance(saf, dict) else 0
            summary = f"SIMULATED | arrived={arr} unfinished={unf} safety_events={saf_sum}"
        self._psc_cal_ledger.append({
            "cal_id": cal_id,
            "step": step_num,
            "files": files or ["(baseline)"],
            "summary": summary,
        })
        if is_new_best:
            self._psc_best_cal_id = cal_id

    def apply_model_edits(self, edits: Any, step_num: int) -> list[dict[str, Any]]:
        """Apply CLM file edits (and `update_memory` in `clm_psc` mode)."""
        if self.mode not in ("clm",) + PSC_CONTEXT_MODES or self._clm is None:
            return []
        if not isinstance(edits, list):
            return []
        results: list[dict[str, Any]] = []
        native_only: list[dict[str, Any]] = []
        for e in edits:
            if not isinstance(e, dict):
                continue
            op = str(e.get("op", "")).strip().lower()
            if op in ("compact_turns", "replace_turn", "delete_turns", "replace_text"):
                native_only.append(e)
            elif op == "update_memory" and self._is_psc:
                updated_fields = []
                if "verified_facts" in e:
                    vf = e["verified_facts"]
                    if isinstance(vf, list):
                        self._psc_memory["verified_facts"] = [str(x).strip() for x in vf if str(x).strip()][:20]
                    elif isinstance(vf, str) and vf.strip():
                        self._psc_memory["verified_facts"] = [ln.strip("- ").strip() for ln in vf.splitlines() if ln.strip()][:20]
                    updated_fields.append("verified_facts")
                if "active_plan" in e:
                    self._psc_memory["active_plan"] = str(e["active_plan"]).strip()[:600]
                    updated_fields.append("active_plan")
                if "ruled_out" in e:
                    ro = e["ruled_out"]
                    if isinstance(ro, list):
                        self._psc_memory["ruled_out"] = [str(x).strip() for x in ro if str(x).strip()][:12]
                    elif isinstance(ro, str) and ro.strip():
                        self._psc_memory["ruled_out"] = [ln.strip("- ").strip() for ln in ro.splitlines() if ln.strip()][:12]
                    updated_fields.append("ruled_out")
                if updated_fields:
                    self.psc_memory_updates += 1
                    results.append({"op": "update_memory", "applied": True, "fields": updated_fields})
                else:
                    results.append({"op": "update_memory", "applied": False, "reason": "no valid memory fields"})
        if native_only:
            results.extend(self._clm.apply_edits(native_only, step_num))
        return results

    def _render_non_clm_body(self) -> str:
        parts = [self.initial_prompt]
        if self._running_summary:
            parts.append(
                f"=== COMPACTED HISTORY SUMMARY (Steps 1..{self._summarized_up_to}) ===\n"
                f"{self._running_summary}"
            )
        for tr in self._turns:
            parts.append(
                f"=== Step {tr['step']} ===\n"
                f"[Assistant Action]\n{tr['assistant']}\n\n"
                f"[Tool Output]\n{tr['tool_output']}"
            )
        return "\n\n".join(parts)

    def _summarize_chunk(self, chunk: list[dict[str, Any]]) -> str:
        chunk_txt = "\n\n".join(
            f"Step {tr['step']} Action: {tr['assistant'][:1200]}\nOutput: {tr['tool_output'][:1800]}"
            for tr in chunk
        )
        if self.summarizer_client is None:
            # Deterministic offline fallback (used in unit tests / dry-run)
            lines = [self._running_summary] if self._running_summary else []
            for tr in chunk:
                first_act = tr["assistant"].splitlines()[0][:140] if tr["assistant"] else ""
                first_out = tr["tool_output"].splitlines()[0][:140] if tr["tool_output"] else ""
                lines.append(f"- Step {tr['step']}: {first_act} => {first_out}")
            return "\n".join(lines)[-3200:]

        prompt = (
            "Compress the following agent engineering steps into a concise factual summary (<= 400 words). "
            "Preserve exact file paths, tested parameters, SUMO metrics/errors, and constraints discovered.\n\n"
            f"Previous summary:\n{self._running_summary or '(none)'}\n\n"
            f"New steps to merge:\n{chunk_txt}"
        )
        resp = self.summarizer_client.chat(
            messages=[
                {"role": "system", "content": "You are a concise, precise technical summarizer."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=1024,
            response_format_json=False,
        )
        self.compaction_tokens_used += int(resp.total_tokens)
        return resp.content.strip()

    def _enforce_non_clm_budget(self, step_num: int) -> None:
        if self.mode == "full_context":
            return

        if self.mode == "sliding_window":
            while len(self._turns) > self.keep_recent and estimate_tokens(self._render_non_clm_body()) > self.context_budget_tokens:
                self._turns.pop(0)
                self.evicted_turns += 1
            return

        if self.mode == "compaction":
            trigger = int(self.context_budget_tokens * self.compact_trigger_ratio)
            if len(self._turns) > self.keep_recent and estimate_tokens(self._render_non_clm_body()) > trigger:
                to_compact = self._turns[:-self.keep_recent]
                self._turns = self._turns[-self.keep_recent:]
                self._running_summary = self._summarize_chunk(to_compact)
                self._summarized_up_to = max(self._summarized_up_to, to_compact[-1]["step"])
                self.compaction_calls += 1
            return

        if self.mode == "offloading":
            # Keep the newest 3 turns intact; lazily offload older large tool outputs when approaching 75% budget
            keep_n = max(3, self.keep_recent)
            soft_trigger = int(self.context_budget_tokens * self.compact_trigger_ratio)
            if len(self._turns) > keep_n and estimate_tokens(self._render_non_clm_body()) > soft_trigger:
                for tr in self._turns[:-keep_n]:
                    if not tr.get("offloaded") and len(tr["tool_output"]) > self.offload_char_threshold:
                        tr["tool_output"] = self._offload_text(tr["step"], "output", tr["tool_output"])
                        tr["offloaded"] = True
                        if estimate_tokens(self._render_non_clm_body()) <= soft_trigger:
                            break
            # If still above hard 100% budget, offload remaining older full turns, then drop oldest stub pointers
            while len(self._turns) > keep_n and estimate_tokens(self._render_non_clm_body()) > self.context_budget_tokens:
                offloaded_any = False
                for tr in self._turns[:-keep_n]:
                    if not tr.get("offloaded"):
                        full_turn = f"[Action]\n{tr['assistant']}\n\n[Output]\n{tr['tool_output']}"
                        stub = self._offload_text(tr["step"], "fullturn", full_turn)
                        tr["assistant"] = f"(see offloaded step {tr['step']})"
                        tr["tool_output"] = stub
                        tr["offloaded"] = True
                        offloaded_any = True
                        break
                if not offloaded_any:
                    self._turns.pop(0)
                    self.evicted_turns += 1
            return

    def build_messages(
        self,
        system_prompt: str,
        current_step: int,
        max_steps: int,
    ) -> tuple[list[dict[str, str]], dict[str, Any]]:
        """Build OpenAI-compatible message list + context efficiency telemetry."""
        sys_txt = system_prompt
        if self.mode in ("clm",) + PSC_CONTEXT_MODES:
            assert self._clm is not None
            if self._is_psc:
                sys_txt = system_prompt + clm_psc_system_addendum(self.context_budget_tokens)
                pinned_blk = self._render_psc_pinned_block()
                reserved_tok = estimate_tokens(pinned_blk)
                self._clm.enforce_budget(max(0, current_step - 1), extra_reserved_tokens=reserved_tok)
                self.evicted_turns = self._clm.overflow_evictions
                t0_blk, rest_blk = self._clm.render_split_turn0()
                if self.mode == "clm_psc_head":
                    # Head-placed state ablation: volatile memory+ledger placed right after Turn 0,
                    # BEFORE live turns 1..t (invalidates downstream KV-cache prefix whenever state changes).
                    body_for_reuse = "\n\n".join(p for p in (t0_blk, pinned_blk, rest_blk) if p)
                else:
                    # Strict Immutable-to-Volatile layout for API Prefix Caching:
                    #   1. Frozen Turn 0 (100% immutable across all steps)
                    #   2. LIVE_CTX_MAIN.txt turns 1..t (append-only prefix between batch compactions)
                    #   3. Volatile tail: PINNED_ENGINEERING_MEMORY + CALIBRATION_LEDGER + step status
                    body_for_reuse = "\n\n".join(p for p in (t0_blk, rest_blk, pinned_blk) if p)
                est_tok = estimate_tokens(body_for_reuse)
                pct = (est_tok / max(1, self.context_budget_tokens)) * 100.0
                pressure = (
                    "CRITICAL — COMPACT NOW OR OLDEST TURNS WILL BE EVICTED"
                    if pct >= 92.0
                    else ("HIGH — CONSIDER BATCH-COMPACTING SUPERSEDED TRIALS" if pct >= 85.0 else "OK")
                )
                active_ids = [t.turn_id for t in self._clm.turns]
                dyn_footer = (
                    f"=== LIVE_CTX_MAIN.txt | Turn {current_step}/{max_steps} | "
                    f"Working Context: ~{est_tok}/{self.context_budget_tokens} tokens ({pct:.1f}%) [{pressure}] ===\n"
                    f"Active turn IDs: {active_ids}"
                )
                step_hint = (
                    f"Step {current_step}/{max_steps}: call your next workspace tool (`read_file`, `write_file`, "
                    "`edit_file`, `run_shell`, `run_cal`, `restore_best_cal`, or `submit`; "
                    "optionally pass `context_edits` to update memory or batch-compact turns)."
                )
                pref_r, suff_r = _reuse_ratios(self._prev_rendered, body_for_reuse)
                self._prev_rendered = body_for_reuse
                self.prefix_reuse_ratios.append(pref_r)
                self.suffix_reuse_ratios.append(suff_r)
                self.est_token_history.append(est_tok)
                if self.mode == "clm_psc_head":
                    full_user = "\n\n".join(p for p in (t0_blk, pinned_blk, rest_blk, f"{dyn_footer}\n\n{step_hint}") if p)
                    msgs = [
                        {"role": "system", "content": sys_txt},
                        {"role": "user", "content": full_user},
                    ]
                else:
                    # Emit immutable per-turn OpenAI messages so BOTH token-level KV caches (DeepSeek/Qwen)
                    # AND message-boundary KV caches (GLM) stay hot across turns, while keeping volatile
                    # pinned memory + read-only calibration ledger strictly in the trailing user message.
                    volatile_tail = f"{pinned_blk}\n\n{dyn_footer}\n\n{step_hint}"
                    msgs = [
                        {"role": "system", "content": sys_txt},
                        {"role": "user", "content": t0_blk},
                    ]
                    for tr_blk in self._clm.turns:
                        if tr_blk.turn_id == "0":
                            continue
                        if tr_blk.role == "trial" and tr_blk.assistant_text:
                            msgs.append({"role": "assistant", "content": tr_blk.assistant_text})
                            msgs.append({
                                "role": "user",
                                "content": (
                                    f"[[CTX_TURN {tr_blk.turn_id} role=trial]]\n"
                                    f"### Step {tr_blk.turn_id} Tool Output\n"
                                    f"{tr_blk.tool_output_text}\n"
                                    f"[[/CTX_TURN {tr_blk.turn_id}]]"
                                ),
                            })
                        else:
                            msgs.append({
                                "role": "user",
                                "content": f"[[CTX_TURN {tr_blk.turn_id} role={tr_blk.role}]]\n{tr_blk.content}\n[[/CTX_TURN {tr_blk.turn_id}]]",
                            })
                    msgs.append({"role": "user", "content": volatile_tail})
                meta = {
                    "mode": self.mode,
                    "est_tokens": est_tok,
                    "budget_tokens": self.context_budget_tokens,
                    "budget_pct": round(pct, 1),
                    "prefix_reuse_ratio": pref_r,
                    "suffix_reuse_ratio": suff_r,
                    "active_turn_ids": active_ids,
                    "clm_edits_applied": self._clm.num_edits_applied,
                    "psc_memory_updates": self.psc_memory_updates,
                    "evictions": self._clm.overflow_evictions,
                }
                return msgs, meta
            else:
                sys_txt = system_prompt + native_clm_system_addendum(self.context_budget_tokens)
                rendered, clm_meta = self._clm.render_for_prompt(current_step, max_steps)
                body_for_reuse = self._clm.render_body()
                est_tok = clm_meta["est_tokens"]
                step_hint = (
                    f"Step {current_step}/{max_steps}: call your next workspace tool or `submit` "
                    "(optionally pass `context_edits` to edit `LIVE_CTX_MAIN.txt`)."
                )
                pref_r, suff_r = _reuse_ratios(self._prev_rendered, body_for_reuse)
                self._prev_rendered = body_for_reuse
                self.prefix_reuse_ratios.append(pref_r)
                self.suffix_reuse_ratios.append(suff_r)
                self.est_token_history.append(est_tok)
                msgs = [
                    {"role": "system", "content": sys_txt},
                    {"role": "user", "content": f"{rendered}\n\n{step_hint}"},
                ]
                meta = {
                    "mode": self.mode,
                    "est_tokens": est_tok,
                    "budget_tokens": self.context_budget_tokens,
                    "budget_pct": round((est_tok / max(1, self.context_budget_tokens)) * 100.0, 1),
                    "prefix_reuse_ratio": pref_r,
                    "suffix_reuse_ratio": suff_r,
                    "active_turn_ids": clm_meta["active_turn_ids"],
                    "clm_edits_applied": self._clm.num_edits_applied,
                    "psc_memory_updates": 0,
                    "evictions": self._clm.overflow_evictions,
                }
                return msgs, meta

        body = self._render_non_clm_body()
        est_tok = estimate_tokens(body)
        pref_r, suff_r = _reuse_ratios(self._prev_rendered, body)
        self._prev_rendered = body
        self.prefix_reuse_ratios.append(pref_r)
        self.suffix_reuse_ratios.append(suff_r)
        self.est_token_history.append(est_tok)

        msgs = [{"role": "system", "content": sys_txt}]
        if self.mode == "full_context":
            msgs.append({"role": "user", "content": self.initial_prompt})
            for tr in self._turns:
                msgs.append({"role": "assistant", "content": tr["assistant"]})
                msgs.append({"role": "user", "content": f"### Step {tr['step']} Tool Output\n{tr['tool_output']}"})
            msgs.append({
                "role": "user",
                "content": f"Step {current_step}/{max_steps}: invoke your next workspace tool or `submit`.",
            })
        else:
            pct = round((est_tok / max(1, self.context_budget_tokens)) * 100.0, 1)
            msgs.append({
                "role": "user",
                "content": (
                    f"{body}\n\n"
                    f"=== Working Context ({self.mode}) | Step {current_step}/{max_steps} | "
                    f"~{est_tok}/{self.context_budget_tokens} tokens ({pct}%) ===\n"
                    f"Step {current_step}/{max_steps}: invoke your next workspace tool or `submit`."
                ),
            })

        meta = {
            "mode": self.mode,
            "est_tokens": est_tok,
            "budget_tokens": self.context_budget_tokens if self.mode != "full_context" else None,
            "budget_pct": round((est_tok / max(1, self.context_budget_tokens)) * 100.0, 1) if self.mode != "full_context" else None,
            "prefix_reuse_ratio": pref_r,
            "suffix_reuse_ratio": suff_r,
            "compactions": self.compaction_calls,
            "offloaded_files": len(self.offloaded_files),
            "evictions": self.evicted_turns,
        }
        return msgs, meta

    def get_metrics(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "context_mode": self.mode,
            "context_budget_tokens": self.context_budget_tokens if self.mode != "full_context" else None,
            "budget_exceeded_at_init": self.budget_exceeded_at_init,
            "peak_working_tokens": max(self.est_token_history) if self.est_token_history else 0,
            "mean_working_tokens": round(statistics.fmean(self.est_token_history), 1) if self.est_token_history else 0.0,
            "mean_prefix_reuse_ratio": round(statistics.fmean(self.prefix_reuse_ratios), 4) if self.prefix_reuse_ratios else 1.0,
            "mean_suffix_reuse_ratio": round(statistics.fmean(self.suffix_reuse_ratios), 4) if self.suffix_reuse_ratios else 1.0,
            "compaction_calls": self.compaction_calls,
            "compaction_tokens_used": self.compaction_tokens_used,
            "offloaded_files_count": len(self.offloaded_files),
            "evicted_turns": self.evicted_turns,
        }
        if self.mode in ("clm",) + PSC_CONTEXT_MODES and self._clm is not None:
            out["clm_edits_applied"] = self._clm.num_edits_applied
            out["clm_edits_rejected"] = self._clm.num_edits_rejected
            out["clm_edit_ops_histogram"] = dict(self._clm.edit_ops_histogram)
            out["clm_turn_0_modified_or_evicted"] = self._clm.turn_0_modified_or_evicted
        if self._is_psc:
            out["psc_memory_updates"] = self.psc_memory_updates
            out["psc_cal_ledger_entries"] = len(self._psc_cal_ledger)
            out["psc_best_cal_id"] = self._psc_best_cal_id
            out["psc_rollbacks"] = self.psc_rollbacks
        return out
