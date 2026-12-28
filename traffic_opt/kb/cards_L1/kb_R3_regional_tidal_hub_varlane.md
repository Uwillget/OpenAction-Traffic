# Domain Playbook L1-R3 — Regional Multi-Approach Tidal Hub Exclusive Variable-Lane & Upstream Clearance Control

## Engineering Principle
At a multi-intersection tidal hub where several approaches converge onto a central protected-phase junction equipped with exclusive overhead-gantry variable turning lanes and turning ratios reverse sharply between regimes at unknown transition times:
1. **Exclusive Single-Class Variable-Lane Operation**: Each dual-connection reversible lane may permit only one turning class at any instant (never both simultaneously) to prevent lateral weaving conflicts.
2. **Active Upstream Feeder Clearance Before Reversal**: On long urban approaches carrying residual turning traffic, passively waiting for a variable lane to empty on its own can stall reversal indefinitely. When smoothed turning-demand sensors detect a regime shift, actively closing the variable lane to normal traffic at the upstream feeder all-red boundary (blocking new entries while letting vehicles already inside discharge through the central hub) achieves fast, zero-collision lane clearance prior to flipping lane permissions.
3. **Coordinated Hub & Feeder Signal Regime Switching**: Reversing lane permissions alone fails if protected left-turn and straight green splits stay fixed, and adjusting only the central hub fails if upstream feeder timing starves or floods the hub. Switching both the central 4-phase hub and its surrounding feeder signals together at all-red boundaries between regime-matched green splits keeps turning queues balanced across unpredictable shift windows.

## Common Field Pitfalls
- Relying on fixed clock timestamps calibrated to historical days to flip lane permissions and signal plans; unseen days shift reversal timing substantially.
- Passively waiting for variable lanes to empty without actively gating new entries, causing reversal to stall under residual turning demand.
- Flipping lane permissions while conflicting vehicles still occupy the lane or permitting both turning classes simultaneously, triggering emergency braking, teleports, or exclusivity rejection.
- Controlling only the central hub signal while leaving upstream feeder intersections uncoordinated.
