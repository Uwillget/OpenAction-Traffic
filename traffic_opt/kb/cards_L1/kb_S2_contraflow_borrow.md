# Domain Playbook L1-S2 — Work-Zone Static Contraflow Lane Borrowing

## Engineering Principle
When a roadwork zone closes lanes on one carriageway of a multi-lane arterial while the opposing carriageway retains spare multi-lane capacity, reopening closed lanes or widening the street is physically illegal. Standard traffic engineering solves the bottleneck via **static contraflow lane borrowing**:
- Vacate one innermost lane of the opposing carriageway and reassign that exact lane footprint to a dedicated contraflow lane serving the congested work-zone direction.
- Total bidirectional open lanes across the work-zone cross-section remain strictly conserved (the opposing carriageway loses one lane while the contraflow path gains one).
- Never raise the speed limit of the borrowed lane above the corridor's original speed limit.

## General Optimization Workflow
1. **Reconstruct geometry cleanly via `netconvert` plain-XML workflow**: Export the road network into editable plain node, edge, and connection XML files while disabling coordinate normalization so geographic positions stay exact.
2. **Keep non-interface lanes smooth and stay inside the original road footprint**: Reduce the opposing carriageway's lane count by one (centering its remaining outer lanes cleanly), and construct the contraflow edge strictly along the reversed geometry of the vacated innermost opposing lane, joined to the upstream diverge and downstream return by smooth curved tapers rather than sharp kinks.
3. **Design disjoint, zero-crossing connections**: At the upstream diverge, connect the innermost approach lane into the contraflow edge while preserving normal flow into the surviving work-zone lane. At the downstream merge, assign the surviving work-zone lane strictly to outer exit lanes and the contraflow edge strictly to the innermost exit lane so merging streams never cross paths. Clamp opposing carriageway connections so none reference the vacated lane index.
4. **Recompile, balance traffic split, and calibrate early**: Recompile the modified plain XMLs with `netconvert` into a clean network, deterministically route a balanced fraction of work-zone vehicles onto the contraflow edge during the active work-zone window while keeping all vehicle IDs, departures, and OD pairs fixed, and calibrate both the split share and active window so neither direction gridlocks and safety incidents stay at zero.

## Common Engineering Pitfalls
- Attempting to restore removed work-zone lanes or placing the borrowed edge outside the vacated opposing lane's physical footprint violates bidirectional cross-section capacity conservation.
- Connecting both the surviving work-zone lane and the contraflow edge into the same downstream exit lane causes merge conflicts, emergency braking, or collisions.
- Hand-editing compiled internal junction XML instead of recompiling via `netconvert` usually produces broken geometry or simulator crashes.
