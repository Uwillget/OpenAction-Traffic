# Domain Playbook L1-R1 — Regional Multi-Signal Work-Zone Contraflow & Adaptive Corridor Coordination

## Engineering Principle
Along a multi-intersection bidirectional arterial where a mid-corridor work zone compresses forward flow to one surviving lane while operational days alternate in unknown order between heavy bidirectional arterial peaks and cross-street surges:
1. **Mid-Block Bidirectional Capacity-Conserving Contraflow**: Signal timing alone cannot push a multi-lane arterial peak through a single-lane work zone. Borrowing one inner lane from the parallel opposing carriageway across mid-block median crossovers restores two-lane forward throughput while conserving total bidirectional cross-section lanes and avoiding junction-internal conflict deadlocks.
2. **Upstream Roadside VMS Balancing**: Because per-vehicle route files cannot be edited offline, an authorized upstream roadside Variable Message Sign must divert roughly half of forward corridor drivers onto the contraflow lane so both open lanes share the peak load evenly.
3. **Closed-Loop Multi-Junction Split & Progression Switching**: Borrowing an opposing lane narrows opposing discharge across the corridor, while unannounced cross-street surges break any static compromise split. Deploying sparse arterial and cross-street lane-area detectors enables all corridor signals to switch synchronously at all-red boundaries between an arterial-progression plan and a cross-street-flush plan using smoothed occupancy hysteresis.

## Common Field Pitfalls
- Trying to solve a single-lane work-zone bottleneck purely with green splits without constructing a capacity-conserving contraflow bypass.
- Attaching a contraflow lane directly into an existing signalized junction instead of using mid-block crossovers, causing opposing yield deadlocks or conflict-matrix violations.
- Adding a bypass lane without removing one lane from the parallel opposing section, violating bidirectional cross-section conservation.
- Leaving all corridor intersections on a static arterial-heavy or compromise split, which either collapses cross-streets during surges or chokes the arterial peak on reversed-order days.
