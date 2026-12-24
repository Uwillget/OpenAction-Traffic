# Domain Playbook L1-S6 — Oversaturated Arterial Closed-Loop Occupancy Hysteresis Gating

## Engineering Principle
On a multi-junction arterial corridor subject to a temporary downstream capacity drop whose onset and clearance times shift unpredictably across operating conditions, neither fixed-time gating schedules nor static permanent throttling work reliably: fixed timers mistime shifted bottlenecks, while permanent throttling unnecessarily starves arterial flow when downstream is clear.

Robust corridor control requires **closed-loop occupancy hysteresis gating**:
1. **Monitor real-time downstream spillback**: Read occupancy from existing lane-area detectors positioned on the intermediate link between the controllable upstream intersection and the downstream bottleneck (avoid re-declaring existing detectors).
2. **Apply a two-threshold hysteresis latch**: Activate upstream gating (metering arterial inflow and reallocating green time to the cross-street) when peak intermediate occupancy exceeds an upper threshold; release gating back to normal arterial-priority timing only when occupancy drops below a strictly lower threshold so the controller does not chatter rapidly as queues dissipate.
3. **Switch safely at all-red boundaries**: Execute upstream signal program transitions exclusively during all-red clearance intervals while advancing the phase index in sequence so no phase is skipped or double-served.

## General Optimization Workflow
1. **Analyze corridor geometry, signal phases, and sensors**: Inspect the upstream controllable signal's phase layout (identifying arterial vs. cross-street green phases, cycle, and yellow/all-red intervals) and note the pre-existing intermediate-link detector IDs.
2. **Design two complementary signal programs**: Create a gating program that meters upstream arterial inflow while giving generous green to cross-street demand, and a normal recovery program that restores arterial priority once downstream clears. Place the normal program last in the signal file so the intersection begins in normal operation before any bottleneck starts.
3. **Implement sensor-driven hysteresis switching**: Poll live detector occupancy each step (preferring responsive peak occupancy over sluggish heavy smoothing so gating responds promptly to sudden queue spillback), maintain a two-threshold state latch, and perform all-red phase-continuous program switching.
4. **Calibrate splits and thresholds**: Tune both signal programs and upper/lower occupancy thresholds via calibration runs, checking that gating triggers reliably during queue buildup without false-triggering during free-flow periods, and confirming balanced travel times across arterial, opposing, and cross-street movements with zero safety incidents.

## Common Engineering Pitfalls
- Hardcoding clock timestamps for gating onset or release fails catastrophically whenever bottleneck timing shifts across unseen evaluation seeds.
- Switching signal programs without advancing the phase index resets SUMO to phase zero, double-serving one axis and starving the cross-street.
- Heavy exponential smoothing on occupancy delays detection of bottleneck onset and causes premature release during active spillback.
- Setting the activation threshold too low causes spurious gating during normal free-flow conditions, harming arterial recovery.
