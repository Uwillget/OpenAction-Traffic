# Domain Playbook L1-S1 — Multi-Intersection Arterial Signal Split & Offset Coordination

## Engineering Principle
Along a signalized urban corridor with closely spaced junctions and asymmetric mainline vs. cross-street demand, uncoordinated splits and offsets trap platoons at red lights, trigger inter-junction queue spillback, and waste green time on lightly loaded side streets. Jointly optimizing two coupled levers solves the bottleneck without physical road edits:
1. **Per-intersection green splits**: Shift green time from under-saturated cross-street phases to saturated arterial phases while preserving each junction's fixed cycle length, phase sequence, minimum green bounds, and mandatory yellow/all-red clearance intervals.
2. **Inter-junction offsets**: Align the start of mainline green waves across successive intersections to match link free-flow travel times (`distance / speed`), allowing platoons released upstream to clear downstream junctions without stopping.

## General Optimization Workflow
1. **Diagnose demand vs. signal capacity**: Map each controlled signal's green phases to arterial vs. side-street movements using the network's junction connections, and compare directional vehicle volumes to identify overloaded vs. slack phases.
2. **Co-optimize splits and offsets iteratively**: Avoid optimizing splits in isolation—when intersections are closely spaced, offsets strongly govern corridor throughput. Use coarse-to-fine sweeps (or coordinate search) over split adjustments and offsets, evaluating both corridor travel time and arrival completion.
3. **Validate early and check global constraints**: Test candidate signal plans through the calibration evaluator well before your step budget runs out, verifying zero safety incidents and ensuring side-street queues do not cause unfinished trips or emergency braking.

## Common Engineering Pitfalls
- Altering yellow or all-red durations, cycle lengths, or signal state strings breaks signal safety and engineering constraints.
- Over-starving minor approaches lowers overall network arrival completion and induces spillback or emergency braking.
- Remember SUMO's signal-file precedence: when multiple logic definitions exist for a junction, the last one defined becomes active at simulation start.
