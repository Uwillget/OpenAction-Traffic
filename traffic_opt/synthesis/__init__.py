# -*- coding: utf-8 -*-
"""OpenAction-Traffic Standardized Benchmark Synthesis & Verification Suite (v1.0.0)."""
from __future__ import annotations

SYNTHESIS_VERSION = "1.0.0"
TEMPLATE_VERSION = "1.0.0"
OBJECTIVE_VERSION = "j_global_dimensionless/1.0"

SCENARIO_TEMPLATES: dict[str, dict[str, str]] = {
    "S1": {"template_id": "coordinated_arterial_fixed_time_split_offset", "slug": "signal", "anchor": "bologna_pasubio_signal_010"},
    "S2": {"template_id": "workzone_lane_occupation", "slug": "borrow", "anchor": "roma_marconi_borrow_004"},
    "S3": {"template_id": "incident_diversion_signal_plan", "slug": "incident", "anchor": "rome_eur_incident_mp01"},
    "S4": {"template_id": "intersection_channelization_signal_plan", "slug": "channel", "anchor": "lingang_mec76_channel_002"},
    "S5": {"template_id": "tidal_variable_lane_signal_plan", "slug": "varlane", "anchor": "lingang_mec97_varlane_002"},
    "S6": {"template_id": "oversaturated_arterial_queue_management", "slug": "gating", "anchor": "lingang_mec01_gating_002"},
}
