# Domain Playbook L2-S6 — Oversaturated Arterial Closed-Loop Occupancy Hysteresis Gating

- **Cross-City Transfer Scope**: Generalized from a two-junction arterial corridor in `Ingolstadt_DE` (`train_kb`). Never reuse junction/detector IDs, phase counts, split durations, or occupancy thresholds across cities—always derive signal phase mappings, detector IDs, and thresholds from the target workspace and calibration feedback.

## Part A — Engineering Principles & Workflow
On a multi-junction arterial corridor subject to a temporary downstream capacity drop whose onset and clearance times shift unpredictably across operating conditions, neither fixed-time gating schedules nor static permanent throttling work reliably: fixed timers mistime shifted bottlenecks, while permanent throttling unnecessarily starves arterial flow when downstream is clear.

Robust corridor control requires **closed-loop occupancy hysteresis gating**:
1. **Monitor real-time downstream spillback**: Read live occupancy from existing lane-area detectors positioned on the intermediate link between the controllable upstream intersection and the downstream bottleneck (never re-declare existing detectors).
2. **Apply a two-threshold hysteresis latch**: Activate upstream gating (metering arterial inflow and reallocating green time to the cross-street) when peak intermediate occupancy rises above an upper threshold; release gating back to normal arterial-priority timing only when occupancy drops below a strictly lower threshold so the controller does not chatter rapidly as queues dissipate.
3. **Switch safely at all-red boundaries**: Execute upstream signal program transitions exclusively during all-red clearance intervals while advancing the phase index in sequence so no phase is skipped or double-served.

**General Workflow**:
1. Inspect the upstream controllable signal's phase layout (distinguishing arterial vs. cross-street green phases, cycle length, and yellow/all-red clearance phases) and note the pre-existing intermediate-link detector IDs.
2. Author two complementary signal programs—a gating program that strongly meters upstream arterial inflow in favor of the cross-street, and a normal recovery program placed last in the signal file so the junction starts in normal mode.
3. Implement a lightweight sensor-driven hysteresis controller polling responsive peak detector occupancy (avoiding heavy smoothing that delays onset detection) and performing all-red phase-continuous program switching.
4. Calibrate both signal programs and the upper/lower occupancy thresholds through calibration runs so gating engages promptly during bottleneck spillback, releases cleanly after clearance without false free-flow triggers, and satisfies arterial, opposing, and cross-street guardrails with zero safety incidents.

**Common Pitfalls**: Hardcoding clock timestamps for gating onset or release (fails on shifted unseen seeds); omitting sequential phase advancement after switching programs (causes double-greening and cross-street starvation); over-smoothing raw detector occupancy; choosing an overly low trigger threshold that gates during normal free flow.

## Part B — Sanitized Cross-City Workflow Walkthrough (`Ingolstadt_DE`)
- **Diagnosis**: Along a two-junction Ingolstadt arterial, a transient downstream bottleneck repeatedly spilled queues back onto the intermediate link and gridlocked the upstream intersection; an open-loop timed gating plan failed immediately once bottleneck timing shifted across evaluation seeds.
- **Iterative Resolution**: Using only the pre-existing intermediate-link lane-area detectors, the engineer built a two-program signal plan (normal recovery program last, paired with a strong cross-street-priority gating program) driven by a raw peak-occupancy hysteresis latch switching strictly at all-red boundaries with sequential phase continuity. Calibration sweeps confirmed responsive gating engagement without chattering and tuned the normal vs. gating splits so cross-street, mainline, and opposing travel times all passed cleanly across shifted unseen seeds with zero safety events.
