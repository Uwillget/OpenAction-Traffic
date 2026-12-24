# Domain Playbook L2-S4 — Intersection Approach Re-Channelization & Protected-Phase Signal Co-Design

- **Cross-City Transfer Scope**: Generalized from a congested four-leg intersection in `Ingolstadt_DE` (`train_kb`). Never reuse edge IDs, lane allocations, or phase durations across cities—always measure approach turning counts, lane counts, and signal link indices from the target workspace.

## Part A — Engineering Principles & Workflow
At a signalized four-leg intersection suffering heavy directional turning demand (such as saturated left turns choked into a single lane), signal timing adjustments alone hit a hard physical capacity ceiling. Unlocking intersection throughput without widening roads requires **co-designing lane channelization and protected signal phasing**:
- Reallocate existing approach lanes via junction connections (for example, assigning an additional dedicated turn lane on heavily loaded approaches) while conserving total lane counts and verifying that downstream receiving edges have enough lanes to accept multi-lane turns.
- Pair the re-channelized layout with protected, conflict-free signal phases that preserve fixed cycle length, minimum green bounds, and mandatory yellow/all-red clearance intervals.

**General Workflow**:
1. Measure left, through, and right turning volumes per approach from the demand file and verify incoming and receiving exit lane counts on the base network.
2. Author a clean connection patch reassigning approach lanes on the saturated axis and recompile the network with `netconvert` so internal junction geometry and signal link indices stay consistent.
3. Programmatically inspect the recompiled network's controlled signal connections and generate protected green, yellow, and all-red signal state strings directly from each link's approach and turn direction (never reusing stale state strings from the unedited network).
4. Co-tune phase splits across both the re-channelized axis and the orthogonal cross-street via calibration until primary efficiency, cross-street guardrails, arrival completion, and zero safety incidents all pass.

**Common Pitfalls**: Reusing the original signal plan's state length on a re-channelized network; optimizing signals alone without adding turn-lane capacity; over-allocating green to the heavy turning axis and starving the orthogonal cross-street.

## Part B — Sanitized Cross-City Workflow Walkthrough (`Ingolstadt_DE`)
- **Diagnosis**: At a four-leg Ingolstadt intersection, turning-movement counts showed severe directional left-turn queues backing up on multi-lane approaches that only dedicated one lane to left turns while downstream receiving streets had multiple lanes available. Baseline signal timing alone could not discharge the left-turn queue without gridlocking the cross-street.
- **Iterative Resolution**: The engineer patched the approach connections on the base network to reallocate one additional existing lane to dedicated protected left turns (combining through and right movements on the outer lane so total lanes stayed conserved), recompiled with `netconvert`, and generated matched protected signal states directly from the newly compiled signal link table. Early calibration verified structural legality and zero conflicts, and a brief split sweep balanced the left-turn phase against the orthogonal axis guardrail for a zero-incident pass.
