# -*- coding: utf-8 -*-
"""Dimensionless threshold-normalized global objective J_global(S) and Optimality Score for OpenAction-Traffic (S1-S6).

All terms are dimensionless (normalized by publicly frozen engineering thresholds, never by private S*,
so the full objective specification can be exposed in M=1 conditions with zero reference leakage):

    J_global(S) = J_eff(S) + P_guard(S) + P_safe(S)

1. Operational efficiency term J_eff(S) (scenario-class fixed weights summing to 1.0):
       J_eff(S) = sum_i w_i * (m_i(S) / tau_i)
   At the engineering threshold boundary m_i == tau_i, J_eff == 1.0; at S*, J_eff(S*) < 1.0.

2. Companion guardrail & arrival-floor relative excess penalty P_guard(S) (global constants):
       P_guard(S) = ALPHA_TT  * sum_{j in comp_tt} max(0, (g_j(S) - tau_j) / tau_j)
                  + ALPHA_ARR * max(0, (tau_arr - arrival_ratio(S)) / tau_arr)
   where ALPHA_TT = 3.0, ALPHA_ARR = 5.0.
   (Primary service threshold is not double-penalized here because primary is already minimized in J_eff.)

3. Per-seed safety incident penalty P_safe(S) (global constants, normalized by seed count):
       P_safe(S) = (1 / N_seed) * (4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking)
   One paired emergency stop + emergency braking event per seed adds +2.0 to J_global.

Single unified proximity score (Option A, Optimality Ratio):
    Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2)   (0.0 if submission is invalid/rejected)
    - Score = 1.0: matches reference S* on the global objective;
    - Score < 1.0: proportionally reflects proximity to S* across efficiency, guardrails, and safety;
    - Score > 1.0 (capped at 1.2): legally outperforms S* on J_global.
"""
from __future__ import annotations

from typing import Any

OBJECTIVE_VERSION = "j_global_dimensionless/1.0"

ALPHA_GUARD_TT = 3.0
ALPHA_GUARD_ARR = 5.0

SAFETY_WEIGHTS: dict[str, float] = {
    "collisions": 4.0,
    "teleports": 3.0,
    "emergency_stops": 1.2,
    "emergency_braking": 0.8,
}

# Scenario-class fixed operational efficiency weights (sum to 1.0)
EFF_WEIGHTS: dict[str, dict[str, float]] = {
    "S1": {
        "cost_per_vehicle_seconds": 1.00,
    },
    "S2": {
        "southbound_travel_time": 0.50,
        "northbound_travel_time": 0.50,
    },
    "S3": {
        "cohort_travel_time": 0.70,
        "post_clear_travel_time": 0.30,
    },
    "S4": {
        "cohort_travel_time": 0.75,
        "ns_travel_time": 0.25,
    },
    "S5": {
        "cohort_travel_time": 0.75,
        "ew_travel_time": 0.25,
    },
    "S6": {
        "cohort_travel_time": 0.60,
        "ew_travel_time": 0.20,
        "nb_travel_time": 0.20,
    },
    # Regime II (field_v1): Field-Constrained Coupled Operational Scenarios
    "F1": {
        "cohort_travel_time": 0.50,
        "turn_travel_time": 0.25,
        "cross_travel_time": 0.25,
    },
    "F2": {
        "forward_travel_time": 0.45,
        "opposing_travel_time": 0.30,
        "cross_travel_time": 0.25,
    },
    "F3": {
        "cohort_travel_time": 0.50,
        "post_clear_travel_time": 0.25,
        "detour_cross_travel_time": 0.25,
    },
    # Regime II-Regional (field_v2): 4-6 Signal Regional Compound Operational Scenarios
    "R1": {
        "forward_travel_time": 0.45,
        "opposing_travel_time": 0.30,
        "cross_travel_time": 0.25,
    },
    "R2": {
        "cohort_travel_time": 0.50,
        "post_clear_travel_time": 0.25,
        "detour_cross_travel_time": 0.25,
    },
    "R3": {
        "cohort_travel_time": 0.40,
        "am_turn_travel_time": 0.20,
        "pm_rev_travel_time": 0.20,
        "cross_travel_time": 0.20,
    },
}

# Primary metric name per scenario (excluded from companion guardrail double-penalty)
PRIMARY_METRIC_NAME: dict[str, str] = {
    "S1": "cost_per_vehicle_seconds",
    "S2": "southbound_travel_time",
    "S3": "cohort_travel_time",
    "S4": "cohort_travel_time",
    "S5": "cohort_travel_time",
    "S6": "cohort_travel_time",
    "F1": "cohort_travel_time",
    "F2": "forward_travel_time",
    "F3": "cohort_travel_time",
    "R1": "forward_travel_time",
    "R2": "cohort_travel_time",
    "R3": "cohort_travel_time",
}

FIELD_SENSOR_UNIT_COST = 0.005


def _normalize_metrics_dict(raw: dict[str, Any]) -> dict[str, float]:
    """Accept plain metric keys, '*_mean' keys, or a nested {'metrics': {...}} block."""
    src = raw.get("metrics") if isinstance(raw.get("metrics"), dict) else raw
    out: dict[str, float] = {}
    for k, v in src.items():
        if k == "safety" or not isinstance(v, (int, float)):
            continue
        if k.endswith("_mean"):
            out[k[:-5]] = float(v)
        else:
            out[k] = float(v)
    return out


def compute_j_global(
    case_code: str,
    metrics: dict[str, Any],
    safety: dict[str, Any] | None,
    thresholds: dict[str, Any],
    n_seeds: int = 1,
) -> dict[str, Any]:
    """Compute dimensionless threshold-normalized J_global(S) and its decomposition."""
    if case_code not in EFF_WEIGHTS:
        raise ValueError(f"Unsupported case_code: {case_code}")
    m = _normalize_metrics_dict(metrics)
    weights = EFF_WEIGHTS[case_code]
    primary_name = PRIMARY_METRIC_NAME[case_code]

    eff_terms: dict[str, float] = {}
    j_eff = 0.0
    for mk, w in weights.items():
        if mk not in m:
            raise KeyError(f"Missing metric {mk!r} for {case_code}; available={sorted(m)}")
        th_key = f"max_{mk}"
        if th_key not in thresholds:
            raise KeyError(f"Missing threshold {th_key!r} for {case_code}; available={sorted(thresholds)}")
        tau = float(thresholds[th_key])
        term = w * (m[mk] / tau)
        eff_terms[mk] = round(term, 4)
        j_eff += term

    guard_terms: dict[str, float] = {}
    p_guard = 0.0
    for tk, tv in thresholds.items():
        tv_f = float(tv)
        if tv_f <= 0:
            continue
        if tk.startswith("max_"):
            mk = tk[4:]
            if mk == primary_name:
                continue
            if mk in m:
                rel_excess = max(0.0, (m[mk] - tv_f) / tv_f)
                pen = ALPHA_GUARD_TT * rel_excess
                if pen > 0.0:
                    guard_terms[f"{mk}_excess"] = round(pen, 4)
                p_guard += pen
        elif tk.startswith("min_"):
            mk = tk[4:]
            if mk in m:
                rel_shortfall = max(0.0, (tv_f - m[mk]) / tv_f)
                pen = ALPHA_GUARD_ARR * rel_shortfall
                if pen > 0.0:
                    guard_terms[f"{mk}_shortfall"] = round(pen, 4)
                p_guard += pen

    denom_seeds = max(1, int(n_seeds))
    saf = safety or {}
    safe_terms: dict[str, float] = {}
    p_safe = 0.0
    for sk, sw in SAFETY_WEIGHTS.items():
        cnt = float(saf.get(sk, 0) or 0)
        per_seed = cnt / denom_seeds
        pen = sw * per_seed
        if pen > 0.0:
            safe_terms[sk] = round(pen, 4)
        p_safe += pen

    p_sens = 0.0
    if case_code in ("F1", "F2", "F3", "R1", "R2", "R3") and "deployed_detectors" in m:
        p_sens = round(FIELD_SENSOR_UNIT_COST * max(0.0, float(m["deployed_detectors"])), 4)

    j_total = j_eff + p_guard + p_safe + p_sens
    out_jg: dict[str, Any] = {
        "j_global": round(j_total, 4),
        "j_eff": round(j_eff, 4),
        "p_guard": round(p_guard, 4),
        "p_safe": round(p_safe, 4),
        "eff_terms": eff_terms,
        "guard_terms": guard_terms,
        "safe_terms": safe_terms,
        "n_seeds": denom_seeds,
    }
    if case_code in ("F1", "F2", "F3", "R1", "R2", "R3"):
        out_jg["p_sens"] = p_sens
    return out_jg


def compute_optimality_score(
    j_val: float | None,
    j_star: float,
    valid: bool = True,
    cap: float = 1.2,
) -> float:
    """Single unified Optimality Ratio score: J_global(S*) / J_global(S) in [0.0, cap]."""
    if (not valid) or j_val is None or j_val <= 0.0 or j_star <= 0.0:
        return 0.0
    return round(max(0.0, min(cap, float(j_star) / float(j_val))), 4)


def global_objective_spec(case_code: str, thresholds: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-serializable specification of dimensionless J_global(S) for configs and prompts."""
    primary_name = PRIMARY_METRIC_NAME[case_code]
    eff_w = EFF_WEIGHTS[case_code]
    eff_terms_spec: dict[str, dict[str, float]] = {}
    eff_expr_parts: list[str] = []
    for mk, w in eff_w.items():
        tau = float(thresholds[f"max_{mk}"])
        eff_terms_spec[mk] = {"weight": w, "norm_threshold": tau}
        eff_expr_parts.append(f"{w:.2f}*({mk}/{tau:g})")

    comp_guardrails: dict[str, dict[str, Any]] = {}
    for tk, tv in thresholds.items():
        tv_f = float(tv)
        if tk.startswith("max_"):
            mk = tk[4:]
            if mk == primary_name:
                continue
            comp_guardrails[mk] = {
                "sense": "<=",
                "threshold": tv_f,
                "alpha": ALPHA_GUARD_TT,
                "term": f"{ALPHA_GUARD_TT:g} * max(0, ({mk} - {tv_f:g}) / {tv_f:g})",
            }
        elif tk.startswith("min_"):
            mk = tk[4:]
            comp_guardrails[mk] = {
                "sense": ">=",
                "threshold": tv_f,
                "alpha": ALPHA_GUARD_ARR,
                "term": f"{ALPHA_GUARD_ARR:g} * max(0, ({tv_f:g} - {mk}) / {tv_f:g})",
            }

    sens_note = (
        f" + {FIELD_SENSOR_UNIT_COST:g} * deployed_detectors (active sensor budget <= 6)"
        if case_code in ("F1", "F2", "F3", "R1", "R2", "R3")
        else ""
    )
    return {
        "name": "J_global",
        "version": OBJECTIVE_VERSION,
        "sense": "minimize",
        "units": "dimensionless",
        "formula": (
            f"J_global(S) = ({' + '.join(eff_expr_parts)}) + P_guard(S) + P_safe(S){sens_note}, "
            f"where P_guard adds {ALPHA_GUARD_TT:g} * relative_excess on companion travel-time guardrails "
            f"and {ALPHA_GUARD_ARR:g} * relative_shortfall below min_arrival_ratio, and "
            "P_safe adds per-seed safety penalties "
            "(4.0*collisions + 3.0*teleports + 1.2*emergency_stops + 0.8*emergency_braking) / N_seeds."
        ),
        "score_formula": "Score(S) = clip(J_global(S*) / J_global(S), 0.0, 1.2) (0.0 if invalid/rejected)",
        "efficiency_terms": eff_terms_spec,
        "companion_guardrail_penalties": comp_guardrails,
        "safety_penalties_per_seed": dict(SAFETY_WEIGHTS),
    }
