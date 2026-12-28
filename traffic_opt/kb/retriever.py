# -*- coding: utf-8 -*-
"""Zero-Leakage Cross-City Knowledge Base Retriever for OpenAction-Traffic (Track 3).

Retrieves Top-k dual-layer Case-Grounded Playbook cards strictly from `train_kb`
(`Ingolstadt_DE` / `Luxembourg_LU`) using ONLY the public scenario brief `E`
(structural physical signature + lexical TF-IDF overlap) — NEVER inspecting private
ground truth or `scenario_id` cheat labels — and strictly rejecting any card whose
`source_city` matches the target task's city.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

KB_ROOT = Path(__file__).resolve().parent
INDEX_PATH = KB_ROOT / "kb_index.json"
FIELD_INDEX_PATH = KB_ROOT / "kb_index_field.json"
REGIONAL_INDEX_PATH = KB_ROOT / "kb_index_regional.json"


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9][a-z0-9_.-]*", text.lower())


def _extract_public_signature(brief_e: dict[str, Any]) -> dict[str, bool]:
    """Infer physical problem structure strictly from public Scenario Brief E (ignoring scenario_id)."""
    pub_inputs = set(brief_e.get("public_inputs") or [])
    ctrl_tls = list(brief_e.get("controllable_signals") or [])
    dets = list(brief_e.get("detectors") or [])
    fec = brief_e.get("fixed_engineering_conditions") or {}
    phys_txt = (
        str(brief_e.get("physical_conditions") or "")
        + " "
        + json.dumps(fec, ensure_ascii=False)
    ).lower()

    sig = {
        "has_controllable_tls": len(ctrl_tls) > 0,
        "multi_tls": len(ctrl_tls) >= 2,
        "has_detectors": len(dets) > 0 or ("lane-area detector" in phys_txt),
        "has_base_network": "base_network.net.xml" in pub_inputs,
        "has_exogenous_signal": bool(fec.get("exogenous_signal")) or ("exogenous and not controllable" in phys_txt),
        "has_workzone_or_incident": any(
            k in phys_txt for k in ("work zone", "work-zone", "workzone", "incident", "lane-blocking")
        ),
        "has_variable_lanes": any(
            k in phys_txt for k in ("custom1", "custom2", "variable", "reversible", "lane permissions")
        ),
    }
    if str(brief_e.get("regime", "")).strip().lower() == "field_v1":
        sig["has_vms_gantry"] = len(brief_e.get("authorized_vms_gantry_edges") or []) > 0
        if len(ctrl_tls) >= 4:
            sig["has_variable_lanes"] = sig["has_variable_lanes"] or len(brief_e.get("authorized_dynamic_lanes") or []) > 0
            sig["geometry_locked"] = "modifying submission/network.net.xml is forbidden" in phys_txt
    return sig


def _brief_query_text(brief_e: dict[str, Any]) -> str:
    """Build leakage-free query text from public Scenario Brief E (explicitly stripping scenario_id/case_id/location)."""
    clean = {
        k: v
        for k, v in brief_e.items()
        if k not in ("scenario_id", "case_id", "location")
    }
    return json.dumps(clean, ensure_ascii=False)


KB_TIER_DIRS: dict[str, str] = {
    "L1": "cards_L1",
    "L2": "cards_L2",
    "L3": "cards",
}


def retrieve_kb_cards(
    brief_e: dict[str, Any],
    target_city: str | None = None,
    top_k: int = 1,
    index_path: Path | None = None,
    kb_tier: str = "L3",
) -> list[dict[str, Any]]:
    """Retrieve Top-k cross-city KB cards strictly from `train_kb` based on public Scenario Brief E.

    `kb_tier`:
      - "L1": Pure engineering principles & pitfalls (zero code, zero benchmark-specific symbols)
      - "L2": L1 principles + sanitized prose cross-city workflow exemplar (zero code blocks)
      - "L3": Legacy code-template exemplar cards (`cards/`)

    Raises RuntimeError if no city-disjoint card exists.
    """
    if kb_tier not in KB_TIER_DIRS:
        raise ValueError(f"Unsupported kb_tier={kb_tier!r}; expected one of {tuple(KB_TIER_DIRS)}")
    if index_path is None:
        is_field = str(brief_e.get("regime", "")).strip().lower() == "field_v1"
        is_regional = is_field and len(brief_e.get("controllable_signals") or []) >= 4
        if is_regional and REGIONAL_INDEX_PATH.is_file():
            index_path = REGIONAL_INDEX_PATH
        elif is_field and FIELD_INDEX_PATH.is_file():
            index_path = FIELD_INDEX_PATH
        else:
            index_path = INDEX_PATH
    idx = json.loads(index_path.read_text(encoding="utf-8"))
    cards = list(idx.get("cards") or [])
    if target_city:
        norm_tgt = target_city.strip().lower()
        cards = [c for c in cards if str(c.get("source_city", "")).strip().lower() != norm_tgt]
    if not cards:
        raise RuntimeError(f"No cross-city KB cards available excluding target_city={target_city!r}")

    q_sig = _extract_public_signature(brief_e)
    q_tokens = Counter(_tokenize(_brief_query_text(brief_e)))

    # Build lightweight IDF across KB card keyword profiles
    doc_tokens: list[Counter[str]] = []
    df: Counter[str] = Counter()
    for c in cards:
        toks = _tokenize(" ".join(c.get("keywords") or []) + " " + str(c.get("title") or ""))
        cnt = Counter(toks)
        doc_tokens.append(cnt)
        for t in cnt:
            df[t] += 1
    n_docs = len(cards)

    scored: list[tuple[float, dict[str, Any]]] = []
    for c, d_cnt in zip(cards, doc_tokens):
        c_sig = c.get("structural_signature") or {}
        # 1. Structural signature agreement (exact match across 7 binary physical dimensions)
        sig_matches = sum(1 for k, v in q_sig.items() if bool(c_sig.get(k, False)) == bool(v))
        sig_score = sig_matches / max(1, len(q_sig))

        # 2. TF-IDF lexical cosine similarity between public E text and card profile
        dot = 0.0
        q_norm = 0.0
        d_norm = 0.0
        for t, qf in q_tokens.items():
            idf = math.log((n_docs + 1.0) / (df.get(t, 0) + 1.0)) + 1.0
            qw = (1.0 + math.log(qf)) * idf
            q_norm += qw * qw
            if t in d_cnt:
                dw = (1.0 + math.log(d_cnt[t])) * idf
                dot += qw * dw
        for t, df_c in d_cnt.items():
            idf = math.log((n_docs + 1.0) / (df.get(t, 0) + 1.0)) + 1.0
            dw = (1.0 + math.log(df_c)) * idf
            d_norm += dw * dw
        lex_score = dot / max(1e-9, math.sqrt(q_norm) * math.sqrt(d_norm))

        total_score = 0.65 * sig_score + 0.35 * lex_score
        tier_dir = KB_TIER_DIRS[kb_tier]
        card_fname = Path(c["card_file"]).name
        card_path = index_path.parent / tier_dir / card_fname
        scored.append((
            total_score,
            {
                "kb_id": c["kb_id"],
                "kb_tier": kb_tier,
                "scenario_family": c["scenario_family"],
                "title": c["title"],
                "source_city": c["source_city"],
                "source_case_id": c["source_case_id"],
                "source_split": c["source_split"],
                "card_path": str(card_path),
                "score": round(total_score, 4),
                "sig_score": round(sig_score, 4),
                "lex_score": round(lex_score, 4),
                "content": card_path.read_text(encoding="utf-8"),
            },
        ))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[: max(1, int(top_k))]]
