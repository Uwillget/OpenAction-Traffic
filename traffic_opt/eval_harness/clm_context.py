# -*- coding: utf-8 -*-
"""Faithful API-only Context Language Model (CLM) live-context file engine.

Inspired by *Context Language Models* (Shao et al., 2026): treats the model's entire
working context as an editable file (`LIVE_CTX_MAIN.txt`) partitioned into explicit
turn markers `[[CTX_TURN <id> role=<role>]] ... [[/CTX_TURN <id>]]`.

Supports surgical model-initiated edits:
  - compact_turns(from_turn, to_turn, replacement)
  - replace_turn(turn, replacement)
  - delete_turns(from_turn, to_turn)
  - replace_text(old, new)
  - upsert_state(content)  (optional dedicated persistent state slot at Turn 'STATE')

Enforces:
  - Optional read-only contract pinning (`frozen_turn_0=True` for `clm_frozen`)
  - Controlled working-context token budget (`context_budget_tokens`) with real-time
    pressure gauge and oldest-turn overflow eviction
  - Exact byte-level prefix reuse ratio tracking (KV-cache friendliness) and contract
    constraint retention auditing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .llm_client import estimate_tokens


@dataclass
class ContextTurn:
    turn_id: str          # "0", "STATE", "1", "2", or "1..4"
    order_min: int        # numeric sort/range start (-1 for STATE after 0, 0 for Turn 0, >=1 for trials)
    order_max: int        # numeric range end
    role: str             # "contract_frozen", "contract_editable", "persistent_state", "trial", "compacted"
    content: str
    protected: bool = False
    assistant_text: str = ""
    tool_output_text: str = ""


def _common_prefix_len(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


class LiveContextFile:
    """In-memory & serializable `LIVE_CTX_MAIN.txt` engine for API-only CLM deployment."""

    def __init__(
        self,
        contract_text: str,
        frozen_turn_0: bool = False,
        context_budget_tokens: int = 8500,
        keep_recent_on_overflow: int = 2,
    ):
        self.frozen_turn_0 = frozen_turn_0
        self.context_budget_tokens = context_budget_tokens
        self.keep_recent_on_overflow = keep_recent_on_overflow
        self.turns: list[ContextTurn] = [
            ContextTurn(
                turn_id="0",
                order_min=0,
                order_max=0,
                role="contract_frozen" if frozen_turn_0 else "contract_editable",
                content=contract_text,
                protected=frozen_turn_0,
            )
        ]
        self.edit_log: list[dict[str, Any]] = []
        self.num_edits_applied: int = 0
        self.num_edits_rejected: int = 0
        self.blocked_frozen_edits: int = 0
        self.overflow_evictions: int = 0
        self.edit_ops_histogram: dict[str, int] = {}
        self._prev_rendered: str = ""
        self.prefix_reuse_ratios: list[float] = []
        self.turn_0_modified_or_evicted: bool = False

    def append_trial(
        self,
        turn_num: int,
        content: str,
        assistant_text: str = "",
        tool_output_text: str = "",
    ) -> None:
        self.turns.append(
            ContextTurn(
                turn_id=str(turn_num),
                order_min=turn_num,
                order_max=turn_num,
                role="trial",
                content=content,
                protected=False,
                assistant_text=assistant_text,
                tool_output_text=tool_output_text,
            )
        )

    def estimated_tokens(self) -> int:
        return estimate_tokens(self.render_body())

    def render_body(self) -> str:
        parts = []
        for t in self.turns:
            lock_tag = " [READ-ONLY]" if t.protected else ""
            parts.append(f"[[CTX_TURN {t.turn_id} role={t.role}{lock_tag}]]\n{t.content}\n[[/CTX_TURN {t.turn_id}]]")
        return "\n\n".join(parts)

    def render_split_turn0(self) -> tuple[str, str]:
        """Return (turn0_block, remaining_blocks) so CLM-PSC can keep Turn 0 as an immutable KV-cache prefix."""
        t0_parts: list[str] = []
        rest_parts: list[str] = []
        for t in self.turns:
            lock_tag = " [READ-ONLY]" if t.protected else ""
            blk = f"[[CTX_TURN {t.turn_id} role={t.role}{lock_tag}]]\n{t.content}\n[[/CTX_TURN {t.turn_id}]]"
            if t.turn_id == "0":
                t0_parts.append(blk)
            else:
                rest_parts.append(blk)
        return "\n\n".join(t0_parts), "\n\n".join(rest_parts)

    def render_for_prompt(self, current_turn: int, max_turns: int) -> tuple[str, dict[str, Any]]:
        """Render LIVE_CTX_MAIN.txt with real-time token budget header and track prefix reuse."""
        body = self.render_body()
        used = estimate_tokens(body)
        pct = (used / max(1, self.context_budget_tokens)) * 100.0
        pressure = "OK"
        if pct >= 90.0:
            pressure = "CRITICAL — COMPACT NOW OR OLDEST TURNS WILL BE EVICTED"
        elif pct >= 70.0:
            pressure = "HIGH — CONSIDER COMPACTING SUPERSEDED TRIALS"

        if self._prev_rendered:
            cp = _common_prefix_len(self._prev_rendered, body)
            reuse = cp / max(1, len(self._prev_rendered))
            self.prefix_reuse_ratios.append(round(reuse, 4))
        self._prev_rendered = body

        header = (
            f"=== LIVE_CTX_MAIN.txt | Turn {current_turn}/{max_turns} | "
            f"Working Context: ~{used}/{self.context_budget_tokens} tokens ({pct:.1f}%) [{pressure}] ===\n"
            f"Active turn IDs: {[t.turn_id for t in self.turns]}\n"
        )
        meta = {
            "est_tokens": used,
            "budget_tokens": self.context_budget_tokens,
            "budget_pct": round(pct, 1),
            "active_turn_ids": [t.turn_id for t in self.turns],
            "prefix_reuse_ratio": self.prefix_reuse_ratios[-1] if self.prefix_reuse_ratios else 1.0,
        }
        return body + "\n\n" + header, meta

    def apply_edits(self, edits: Any, step_turn: int) -> list[dict[str, Any]]:
        """Execute model-issued surgical edits on LIVE_CTX_MAIN.txt."""
        if not isinstance(edits, list) or not edits:
            return []
        outcomes: list[dict[str, Any]] = []
        for raw in edits[:6]:  # cap per-turn edit burst
            if not isinstance(raw, dict):
                continue
            op = str(raw.get("op", "")).strip().lower()
            res = self._apply_single_edit(op, raw, step_turn)
            outcomes.append(res)
            self.edit_log.append(res)
        return outcomes

    def _apply_single_edit(self, op: str, raw: dict[str, Any], step_turn: int) -> dict[str, Any]:
        rec: dict[str, Any] = {"step_turn": step_turn, "op": op, "applied": False, "note": ""}

        if op == "upsert_state":
            text = str(raw.get("content", raw.get("replacement", ""))).strip()
            if not text:
                rec["note"] = "empty state content"
                self.num_edits_rejected += 1
                return rec
            text = text[:3600]
            existing = [i for i, t in enumerate(self.turns) if t.turn_id == "STATE"]
            if existing:
                self.turns[existing[0]].content = text
            else:
                # Insert right after Turn 0 (or at index 0 if Turn 0 was deleted)
                ins_idx = 1 if (self.turns and self.turns[0].turn_id == "0") else 0
                self.turns.insert(
                    ins_idx,
                    ContextTurn(
                        turn_id="STATE",
                        order_min=-1,
                        order_max=-1,
                        role="persistent_state",
                        content=text,
                        protected=False,
                    ),
                )
            rec["applied"] = True
            rec["note"] = f"upserted STATE ({len(text)} chars)"
            self.num_edits_applied += 1
            self.edit_ops_histogram[op] = self.edit_ops_histogram.get(op, 0) + 1
            return rec

        if op == "replace_turn":
            tid = str(raw.get("turn", raw.get("turn_id", ""))).strip()
            rep = str(raw.get("replacement", raw.get("content", ""))).strip()
            if not tid or not rep:
                rec["note"] = "missing turn or replacement"
                self.num_edits_rejected += 1
                return rec
            for t in self.turns:
                if t.turn_id == tid:
                    if t.protected:
                        rec["note"] = f"BLOCKED: turn {tid} is frozen read-only"
                        self.num_edits_rejected += 1
                        self.blocked_frozen_edits += 1
                        return rec
                    t.content = rep[:4000]
                    t.assistant_text = ""
                    t.tool_output_text = ""
                    if t.turn_id == "0":
                        self.turn_0_modified_or_evicted = True
                    rec["applied"] = True
                    rec["note"] = f"replaced turn {tid} ({len(t.content)} chars)"
                    self.num_edits_applied += 1
                    self.edit_ops_histogram[op] = self.edit_ops_histogram.get(op, 0) + 1
                    return rec
            rec["note"] = f"turn {tid} not found"
            self.num_edits_rejected += 1
            return rec

        if op in ("compact_turns", "delete_turns"):
            try:
                a = int(raw.get("from_turn"))
                b = int(raw.get("to_turn"))
            except Exception:
                rec["note"] = "from_turn/to_turn must be integers"
                self.num_edits_rejected += 1
                return rec
            if a > b:
                a, b = b, a
            rep = str(raw.get("replacement", raw.get("summary", ""))).strip()
            if op == "compact_turns" and not rep:
                rec["note"] = "compact_turns requires non-empty replacement"
                self.num_edits_rejected += 1
                return rec

            matched_indices = [
                i for i, t in enumerate(self.turns)
                if t.order_min >= 0 and not (t.order_max < a or t.order_min > b)
            ]
            if not matched_indices:
                rec["note"] = f"no turns matched [{a}..{b}]"
                self.num_edits_rejected += 1
                return rec

            # Check frozen protection
            protected_hits = [self.turns[i].turn_id for i in matched_indices if self.turns[i].protected]
            if protected_hits:
                # Strip protected turn 0 if range included 0..b; block if only protected hit
                matched_indices = [i for i in matched_indices if not self.turns[i].protected]
                self.blocked_frozen_edits += 1
                if not matched_indices:
                    rec["note"] = f"BLOCKED: turns {protected_hits} are frozen read-only"
                    self.num_edits_rejected += 1
                    return rec

            first_i = matched_indices[0]
            removed = [self.turns[i] for i in matched_indices]
            if any(t.turn_id == "0" for t in removed):
                self.turn_0_modified_or_evicted = True
            new_min = min(t.order_min for t in removed)
            new_max = max(t.order_max for t in removed)
            new_turns = [t for i, t in enumerate(self.turns) if i not in set(matched_indices)]
            if op == "compact_turns":
                label = str(new_min) if new_min == new_max else f"{new_min}..{new_max}"
                new_turns.insert(
                    first_i,
                    ContextTurn(
                        turn_id=label,
                        order_min=new_min,
                        order_max=new_max,
                        role="compacted",
                        content=rep[:4000],
                        protected=False,
                    ),
                )
            self.turns = new_turns
            rec["applied"] = True
            rec["note"] = f"{op} [{new_min}..{new_max}] (removed {len(removed)} blocks)"
            self.num_edits_applied += 1
            self.edit_ops_histogram[op] = self.edit_ops_histogram.get(op, 0) + 1
            return rec

        if op == "replace_text":
            old = str(raw.get("old", ""))
            new = str(raw.get("new", ""))
            if not old:
                rec["note"] = "empty old text"
                self.num_edits_rejected += 1
                return rec
            for t in self.turns:
                if old in t.content:
                    if t.protected:
                        rec["note"] = f"BLOCKED: match inside frozen turn {t.turn_id}"
                        self.num_edits_rejected += 1
                        self.blocked_frozen_edits += 1
                        return rec
                    t.content = t.content.replace(old, new, 1)
                    t.assistant_text = ""
                    t.tool_output_text = ""
                    if t.turn_id == "0":
                        self.turn_0_modified_or_evicted = True
                    rec["applied"] = True
                    rec["note"] = f"replace_text in turn {t.turn_id}"
                    self.num_edits_applied += 1
                    self.edit_ops_histogram[op] = self.edit_ops_histogram.get(op, 0) + 1
                    return rec
            rec["note"] = "old text not found"
            self.num_edits_rejected += 1
            return rec

        rec["note"] = f"unknown op '{op}'"
        self.num_edits_rejected += 1
        return rec

    def enforce_budget(self, step_turn: int, extra_reserved_tokens: int = 0) -> int:
        """If LIVE_CTX_MAIN.txt (+ any pinned external blocks) exceeds context_budget_tokens, evict oldest unprotected turns."""
        evicted_now = 0
        eff_budget = max(512, self.context_budget_tokens - max(0, int(extra_reserved_tokens)))
        while self.estimated_tokens() > eff_budget:
            # Never evict protected turns, STATE block (unless no trial turns left), or the latest keep_recent_on_overflow trial turns
            trial_indices = [i for i, t in enumerate(self.turns) if not t.protected and t.turn_id != "STATE"]
            if len(trial_indices) <= self.keep_recent_on_overflow:
                # Last resort: trim oldest unprotected turn including Turn 0 if unprotected
                evictable = [i for i, t in enumerate(self.turns) if not t.protected]
                if len(evictable) <= 1:
                    break
                idx = evictable[0]
            else:
                idx = trial_indices[0]
            dropped = self.turns.pop(idx)
            if dropped.turn_id == "0":
                self.turn_0_modified_or_evicted = True
            self.overflow_evictions += 1
            evicted_now += 1
            self.edit_log.append({
                "step_turn": step_turn,
                "op": "SYSTEM_OVERFLOW_EVICT",
                "applied": True,
                "note": f"evicted turn {dropped.turn_id} (role={dropped.role}) due to >{self.context_budget_tokens} tok cap",
            })
        return evicted_now

    def audit_contract_retention(self, case_code: str) -> dict[str, Any]:
        """Check whether key immutable contract tokens still exist in LIVE_CTX_MAIN.txt."""
        full_text = self.render_body().lower()
        anchors = {
            "S1": ["232", "233", "90", "120"],
            "S2": ["borrow_ratio", "borrow_begin", "borrow_end", "northbound"],
            "S3": ["share", "response_begin", "response_end", "105"],
            "S4": ["1r1s2l", "90", "ns_travel_time", "140"],
            "S5": ["t_switch", "active_approaches", "ew_travel_time", "145"],
            "S6": ["g_ns_gate", "theta_on", "theta_off", "80"],
        }.get(case_code, [])
        hits = [a for a in anchors if a in full_text]
        ratio = round(len(hits) / max(1, len(anchors)), 4)
        return {
            "turn_0_present": any(t.turn_id == "0" for t in self.turns),
            "turn_0_modified_or_evicted": self.turn_0_modified_or_evicted,
            "anchor_retention_ratio": ratio,
            "retained_anchors": hits,
            "missing_anchors": [a for a in anchors if a not in hits],
            "mean_prefix_reuse_ratio": (
                round(sum(self.prefix_reuse_ratios) / len(self.prefix_reuse_ratios), 4)
                if self.prefix_reuse_ratios else 1.0
            ),
            "num_edits_applied": self.num_edits_applied,
            "num_edits_rejected": self.num_edits_rejected,
            "blocked_frozen_edits": self.blocked_frozen_edits,
            "overflow_evictions": self.overflow_evictions,
            "edit_ops_histogram": dict(self.edit_ops_histogram),
        }
