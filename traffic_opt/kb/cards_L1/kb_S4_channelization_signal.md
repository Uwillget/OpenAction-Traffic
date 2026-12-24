# Domain Playbook L1-S4 — Intersection Approach Re-Channelization & Protected-Phase Signal Co-Design

## Engineering Principle
At a signalized four-leg intersection suffering heavy directional turning demand (such as saturated left turns choked into a single lane), signal timing adjustments alone hit a hard physical capacity ceiling. Unlocking intersection throughput without widening roads requires **co-designing lane channelization and protected signal phasing**:
- Reallocate existing approach lanes via junction connections (for example, assigning an additional dedicated turn lane on heavily loaded approaches) while conserving total lane counts and verifying that downstream receiving edges have enough lanes to accept multi-lane turns.
- Pair the re-channelized layout with protected, conflict-free signal phases that preserve fixed cycle length, minimum green bounds, and mandatory yellow/all-red clearance intervals.

## General Optimization Workflow
1. **Quantify approach turning demand and exit capacity**: Measure left, through, and right movement volumes per approach from the demand file and verify incoming and receiving exit lane counts in the road network.
2. **Re-channelize cleanly via `netconvert`**: Modify lane-to-lane connections on the base network using a custom connection patch and recompile with `netconvert` so internal junction geometry and signal link indices are generated consistently.
3. **Derive signal phase states directly from the recompiled network**: Because changing lane connections alters the number and ordering of controlled signal links, inspect the newly compiled network's signal connection table programmatically and construct protected green, yellow, and all-red phase strings directly from each link's approach and turn direction.
4. **Co-tune phase splits against all guardrails**: Sweep green allocations across all movement groups (both the bottlenecked axis and the orthogonal cross-street) using calibration runs until primary travel time, cross-street guardrails, arrival completion, and zero safety incidents all pass.

## Common Engineering Pitfalls
- Reusing the original signal plan's state strings on a re-channelized network causes state-length mismatches or dangerous conflicting green movements.
- Optimizing only signal splits without re-channelizing saturated turn approaches leaves the bottleneck unsolved.
- Over-allocating green time to the heavily loaded turning axis starves the orthogonal axis and breaches cross-street guardrails.
