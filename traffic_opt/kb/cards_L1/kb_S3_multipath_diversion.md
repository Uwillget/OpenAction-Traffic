# Domain Playbook L1-S3 — Incident Multi-Path Parallel Corridor Diversion

## Engineering Principle
When a temporary lane-blocking incident strikes an urban arterial, multiple alternative parallel corridors typically connect the upstream diversion decision point to the downstream rejoin point. Effective incident traffic management balances three physical considerations:
1. **Residual corridor capacity over raw geometric distance**: The shortest geometric detour is often a major arterial already carrying heavy background traffic; diverting mainline flow onto a congested corridor causes secondary gridlock and safety incidents. Selecting parallel detour path(s) with low background demand is essential.
2. **Upstream decision-point fidelity**: Route guidance takes effect at the designated upstream diversion point—vehicles must preserve their upstream path up to that decision point rather than teleporting onto alternate origins.
3. **Post-clearance restoration**: Diversion should operate only while the incident bottleneck is active; restoring mainline routing once the incident clears avoids unnecessary detour penalties for later vehicles.

## General Optimization Workflow
1. **Map all legal parallel detours**: Build the directed edge-connectivity graph from the road network's junction connections and enumerate multiple simple paths between the upstream diversion approach and downstream rejoin segment avoiding the blocked edge.
2. **Audit background load per candidate path**: Quantify existing non-mainline traffic volume, lane count, and speed limit on each candidate detour directly from the demand and network files to separate high-capacity residual paths from congested decoys.
3. **Calibrate split ratio and diversion window**: Deterministically divert a tunable share of mainline vehicles departing during the incident window onto the best low-load detour(s) (keeping all background vehicles, vehicle IDs, departure times, and OD pairs unchanged), and sweep the diversion fraction and stop time through calibration to minimize both incident-period delay and post-clearance recovery delay with zero safety incidents.

## Common Engineering Pitfalls
- Picking the geometrically shortest detour without checking background traffic load frequently triggers severe congestion on the detour corridor.
- Altering vehicle routes upstream of the legal diversion decision point violates physical VMS routing rules.
- Leaving diversion active after the incident clears degrades post-clearance travel times and can breach secondary guardrails.
