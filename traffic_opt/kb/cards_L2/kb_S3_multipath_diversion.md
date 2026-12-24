# Domain Playbook L2-S3 — Incident Multi-Path Parallel Corridor Diversion

- **Cross-City Transfer Scope**: Generalized from a multi-path incident corridor in `Ingolstadt_DE` (`train_kb`). Never reuse edge IDs, detour paths, diversion shares, or time windows across cities—always enumerate candidate paths and audit background loads directly from the target workspace.

## Part A — Engineering Principles & Workflow
When a temporary lane-blocking incident strikes an urban arterial, multiple alternative parallel corridors typically connect the upstream diversion decision point to the downstream rejoin point. Effective incident traffic management balances three physical considerations:
1. **Residual corridor capacity over raw geometric distance**: The shortest geometric detour is often a major arterial already carrying heavy background traffic; diverting mainline flow onto a congested corridor causes secondary gridlock and safety incidents. Selecting parallel detour path(s) with low background demand is essential.
2. **Upstream decision-point fidelity**: Route guidance takes effect at the designated upstream diversion point—vehicles must preserve their upstream path up to that decision point rather than teleporting onto alternate origins.
3. **Post-clearance restoration**: Diversion should operate only while the incident bottleneck is active; restoring mainline routing once the incident clears avoids unnecessary detour penalties for later vehicles.

**General Workflow**:
1. Build the directed edge-connectivity graph from junction connections and enumerate multiple simple paths between the upstream diversion approach and downstream rejoin segment avoiding the blocked edge.
2. Audit existing non-mainline background traffic volume, lane count, and speed limit on each candidate detour directly from the demand and network files to filter out congested decoys.
3. Deterministically divert a tunable share of mainline vehicles departing during the incident window onto the best low-load detour(s) while preserving upstream prefixes and all background trips, then sweep diversion fraction and stop time via calibration until incident-period delay, post-clearance recovery, and zero safety incidents all pass.

**Common Pitfalls**: Diverting onto the shortest geometric detour without inspecting background demand; bypassing the legal upstream diversion point; leaving diversion active past incident clearance and hurting post-clearance travel time.

## Part B — Sanitized Cross-City Workflow Walkthrough (`Ingolstadt_DE`)
- **Diagnosis**: During a temporary mainline lane closure in Ingolstadt, graph search surfaced several parallel routes connecting the upstream decision edge to the downstream rejoin edge. Counting non-mainline vehicles per detour edge immediately exposed a major parallel decoy arterial already running near saturation, whereas a slightly longer secondary parallel corridor carried light background flow.
- **Iterative Resolution**: Keeping every vehicle's exact upstream route through the decision edge untouched, the engineer routed a deterministic fraction of incident-window mainline vehicles onto the low-background parallel corridor and restored full mainline routing right around clearance. Two short calibration sweeps over the diversion share and cutoff time balanced mainline relief against secondary-corridor merge safety, achieving a clean zero-incident pass.
