# Domain Playbook L2-S2 — Work-Zone Static Contraflow Lane Borrowing

- **Cross-City Transfer Scope**: Generalized from an arterial work-zone corridor in `Ingolstadt_DE` (`train_kb`). Never reuse edge IDs, coordinates, or split shares across cities—always derive lane geometry, taper connections, and directional split fractions from the target workspace.

## Part A — Engineering Principles & Workflow
When a roadwork zone closes lanes on one carriageway of a multi-lane arterial while the opposing carriageway retains spare multi-lane capacity, reopening closed lanes or widening the street is physically illegal. Standard traffic engineering solves the bottleneck via **static contraflow lane borrowing**:
- Vacate one innermost lane of the opposing carriageway and reassign that exact lane footprint to a dedicated contraflow lane serving the congested work-zone direction.
- Total bidirectional open lanes across the work-zone cross-section remain strictly conserved, and the borrowed lane's speed limit must not exceed the corridor's original speed limit.

**General Workflow**:
1. Export the road network via `netconvert` into plain node, edge, and connection XML files with coordinate normalization disabled so coordinates stay exact.
2. Reduce the opposing carriageway's lane count by one (centering its remaining outer lanes cleanly), and construct the contraflow edge strictly along the reversed polyline of the vacated innermost opposing lane with smooth curved entry and exit tapers (leaving non-interface lanes smooth).
3. Author disjoint, zero-crossing connections: connect the upstream innermost approach lane into the contraflow edge, assign the surviving work-zone lane strictly to outer downstream exit lanes and the contraflow edge strictly to the innermost exit lane, and clamp opposing connections to the remaining opposing lanes.
4. Recompile via `netconvert` (ignoring unknown OSM edge-type warnings if needed), deterministically route a tunable fraction of work-zone vehicles across the contraflow edge during the active work-zone window with fixed vehicle IDs/departs/ODs, and calibrate early to confirm legality, zero safety incidents, and balanced bidirectional travel times.

**Common Pitfalls**: Restoring removed work-zone lanes; placing the contraflow geometry outside the vacated opposing lane's physical footprint (tripping lateral capacity audits); connecting both the surviving lane and contraflow edge to the same exit lane (causing merge braking/collisions); hand-editing compiled internal junction XML instead of recompiling via `netconvert`.

## Part B — Sanitized Cross-City Workflow Walkthrough (`Ingolstadt_DE`)
- **Diagnosis**: On a multi-lane Ingolstadt avenue reduced to one southbound lane by roadwork, southbound travel time exploded while the multi-lane northbound carriageway remained lightly loaded.
- **Iterative Resolution**: The engineer first exported plain XMLs with `netconvert`, confirmed the exact surviving work-zone segment and parallel opposing carriageway, and built a one-lane contraflow edge lying strictly inside the vacated innermost northbound lane with smooth cubic entry/exit tapers and non-crossing downstream merge connections. Calling calibration immediately verified zero capacity violations and zero merge teleports. With legal geometry locked in, a brief sweep of the contraflow traffic share and active diversion window balanced southbound relief against northbound capacity, converging to a clean zero-incident pass across all unseen seeds.
