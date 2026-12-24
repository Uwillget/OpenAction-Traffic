# Domain Playbook L2-S1 — Multi-Intersection Arterial Signal Split & Offset Coordination

- **Cross-City Transfer Scope**: Generalized from a multi-junction arterial in `Ingolstadt_DE` (`train_kb`). Never reuse junction IDs, phase indices, or numeric timings across cities—always measure local directional flows and inter-junction link travel times from the target workspace.

## Part A — Engineering Principles & Workflow
Along a signalized urban corridor with closely spaced junctions and asymmetric mainline vs. cross-street demand, uncoordinated splits and offsets trap platoons at red lights, trigger inter-junction queue spillback, and waste green time on lightly loaded side streets. Jointly optimizing two coupled levers solves the bottleneck without physical road edits:
1. **Per-intersection green splits**: Shift green time from under-saturated cross-street phases to saturated arterial phases while preserving each junction's fixed cycle length, phase sequence, minimum green bounds, and mandatory yellow/all-red clearance intervals.
2. **Inter-junction offsets**: Align the start of mainline green waves across successive intersections to match link free-flow travel times (`distance / speed`), allowing platoons released upstream to clear downstream junctions without stopping.

**General Workflow**:
1. Map each controlled signal's green phases to arterial vs. side-street movements using junction connections, and compare directional vehicle volumes to identify overloaded vs. slack phases.
2. Run coarse-to-fine local sweeps jointly over split deltas and offsets rather than tuning splits alone, monitoring both arrival completion and zero safety incidents.
3. Validate the leading candidate early through calibration and refine offsets/splits around the best basin until every metric passes safely.

**Common Pitfalls**: Altering yellow/all-red durations or phase state strings; starving cross streets until arrival completion drops or emergency braking appears; forgetting SUMO applies the last `<tlLogic>` entry at simulation start.

## Part B — Sanitized Cross-City Workflow Walkthrough (`Ingolstadt_DE`)
- **Diagnosis**: On a two-junction arterial corridor in Ingolstadt, baseline calibration showed severe mainline stops and unfinished vehicles despite moderate side-street traffic. Inspecting the demand and connection tables revealed that the downstream junction's arterial phase was under-allocated relative to its cross-street phase, and both signals started with identical zero offset, causing platoons released upstream to arrive right at downstream red.
- **Iterative Resolution**: Rather than editing splits manually one guess at a time, the engineer wrote a small local coordinate-search script that held cycle and clearance intervals fixed, swept split reallocations together with downstream offsets on a coarse grid, and confirmed the best basin via calibration. Shifting green time toward the saturated downstream arterial phase while offsetting the downstream signal to match inter-junction travel time eliminated platoon stops, restored full arrival completion, and passed all unseen seeds with zero safety incidents.
