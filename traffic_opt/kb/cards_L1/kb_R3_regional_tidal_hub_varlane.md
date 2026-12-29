# Domain Playbook L1-R3 — Regional Multi-Approach Tidal Hub Exclusive Variable-Lane & Upstream Clearance Control

## Engineering Principle
At a multi-intersection tidal hub where three approaches converge onto a central protected-phase junction equipped with exclusive overhead-gantry variable turning lanes and directional demand shifts sharply from an initial turning-heavy regime to a reversed straight-dominant regime at an unknown transition time:
1. **Exclusive Single-Class Variable-Lane Operation**: Each dual-connection reversible lane may permit at most one turning vehicle class at any instant (never both simultaneously) to eliminate lateral weaving conflicts.
2. **Active Sensor Allocation for Both Regime Detection and Legal Clearance Verification**: Because live vehicle counts on uninstrumented lanes are unavailable under field observability, half of the sparse lane-area detector budget must instrument the reversible lanes themselves to verify zero occupancy legally before reversal, while the remaining detectors monitor dedicated turning and straight lanes to detect the unannounced regime shift over a full signal cycle window.
3. **Active Upstream Feeder Clearance Before Reversal**: On long urban approaches carrying continuous residual turning demand, passively waiting for a variable lane to drain stalls reversal indefinitely. Once smoothed straight-vs-left detector pressure confirms the regime shift, actively closing each variable lane to all traffic at its upstream feeder's all-red boundary (halting new entries while allowing vehicles already inside to discharge through the hub), holding for at least one cycle until all variable-lane detectors confirm zero vehicles, and then flipping permissions at the central hub's all-red boundary guarantees fast, zero-collision transition.
4. **Coordinated Hub & Feeder Signal Regime Switching**: Reversing lane permissions alone fails if protected left-turn and straight green splits remain frozen, and retiming only the central hub fails if surrounding feeder signals remain out of sync. Switching both the central 4-phase hub and its three feeder signals at all-red boundaries keeps corridor queues balanced across unpredictable shift windows.

## Common Field Pitfalls
- Hardcoding fixed clock timestamps calibrated to historical days to flip lane permissions and signal plans; unseen operational days shift reversal timing substantially.
- Inverting the initial vs. reversed vehicle classes without first checking historical route `vType` definitions and initial lane permissions.
- Attempting to read live vehicle counts directly from uninstrumented lanes instead of placing lane-area detectors on the variable lanes.
- Passively waiting for variable lanes to empty without actively gating new entries at upstream feeder all-red phases, causing reversal to stall under residual turning traffic.
- Controlling only the central hub signal while leaving the three upstream feeder intersections uncoordinated.
