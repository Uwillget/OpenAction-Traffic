# Domain Playbook L2-S5 — Tidal Reversible / Variable-Lane Transition & Clearance State Machine

- **Cross-City Transfer Scope**: Generalized from a tidal variable-lane intersection in `Ingolstadt_DE` (`train_kb`). Never reuse edge/lane/signal IDs, vehicle-class names, switch timestamps, or green splits across cities—always discover variable lanes, directional demand timing, and movement splits directly from the target workspace.

## Part A — Engineering Principles & Workflow
At an intersection where directional turning demand reverses across the day and selected approach lanes are configured as reversible/variable lanes with multiple turning connections, signal timing alone cannot clear both peaks. However, flipping a reversible lane's allowed movement and signal phase abruptly in one step traps already-queued vehicles of the prior movement, causing head-of-line blocking, teleports, or collisions.

Standard traffic control resolves this with a **three-state clearance state machine** combining dynamic lane-permission control and multi-program signal switching:
1. **Initial Peak State**: The variable lane permits only the initial peak movement class under an initial-peak signal program serving that movement.
2. **Transitional Clearance State**: Once demand reverses, immediately restrict the variable lane's allowed class to the new peak movement so no additional old-movement vehicles enter. At the next **all-red** phase boundary, switch the signal to a transitional clearance program serving both movements safely so residual old-movement vehicles already on the lane can flush out.
3. **Reversed Peak State**: Once zero old-movement vehicles remain on any variable lane, switch at the next **all-red** boundary into the reversed-peak signal program (disabling the old movement on the variable lane and enabling the new one) for the remainder of the horizon.

**General Workflow**:
1. Programmatically discover which approach lanes already possess multiple turning connections under the controllable signal (avoid modifying network geometry if those connections already exist), inspect which vehicle classes correspond to the early vs. late directional peaks, and identify when demand flips.
2. Generate all three matched signal programs directly from the network's signal link table, placing the initial-peak program last in the signal file so it starts active at time zero, and updating every yellow phase consistently whenever its preceding green phase changes.
3. Implement closed-loop switching that updates lane permissions at the flip time, executes all signal program transitions strictly at all-red boundaries, and advances the phase index sequentially immediately after each program switch so no phase is skipped or reset to phase zero.
4. Calibrate transition timing and all movement-group splits via closed-loop diagnostics—shifting green toward whichever arterial peak or orthogonal cross-street movement lags or breaches guardrails—until efficiency, cross-street guardrails, arrival completion, and zero safety incidents all pass.

**Common Pitfalls**: Allowing both conflicting vehicle classes on a reversible lane simultaneously; switching signal programs without updating lane permissions (or vice versa); calling program switch without advancing the phase index; changing a green phase without updating its immediately following yellow phase.

## Part B — Sanitized Cross-City Workflow Walkthrough (`Ingolstadt_DE`)
- **Diagnosis**: At an Ingolstadt arterial intersection with reversible center lanes, demand inspection showed an early left-turn surge giving way mid-horizon to a heavy through surge, while the baseline plan left the reversible lanes locked in initial-peak mode throughout.
- **Iterative Resolution**: Keeping the existing road network untouched, the engineer programmatically located the reversible lanes from the signal connection table, generated three matched signal programs (initial peak last, plus clearance and reversed-peak programs with synchronized yellow phases), and wrote a compact closed-loop controller enforcing the three-state all-red clearance sequence. Early calibration verified zero teleports and zero braking during the transition, after which iterative bisection of the arterial vs. cross-street green splits resolved cross-street delay and brought both tidal peaks cleanly under all targets.
