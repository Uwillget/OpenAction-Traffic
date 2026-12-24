# Domain Playbook L1-S5 — Tidal Reversible / Variable-Lane Transition & Clearance State Machine

## Engineering Principle
At an intersection where directional turning demand reverses across the day (for example, heavy left-turn peak followed by heavy through peak) and selected approach lanes are configured as reversible/variable lanes with multiple turning connections, signal timing alone cannot clear both peaks. However, flipping a reversible lane's allowed movement and signal phase abruptly in a single step traps already-queued vehicles of the prior movement, causing head-of-line blocking, teleports, or collisions.

Standard traffic control resolves this with a **three-state clearance state machine** combining dynamic lane-permission control and multi-program signal switching:
1. **Initial Peak State**: The variable lane permits only the initial peak vehicle/movement class under an initial-peak signal program serving that movement.
2. **Transitional Clearance State**: Once demand reverses, immediately restrict the variable lane's allowed vehicle class to the new peak movement so no additional old-movement vehicles enter the lane. At the next **all-red** phase boundary, switch the traffic signal to a transitional clearance program that serves both movements safely so residual old-movement vehicles already on the lane can flush out.
3. **Reversed Peak State**: Once zero old-movement vehicles remain on any variable lane, switch at the next **all-red** boundary into the reversed-peak signal program (disabling the old movement on the variable lane and enabling the new one) for the remainder of the horizon.

## General Optimization Workflow
1. **Inspect existing topology and tidal demand**: Programmatically identify which approach lanes already possess multiple turning connections under the controllable signal (do not rebuild road geometry if those connections already exist), inspect which vehicle classes correspond to the before/after movements, and determine when directional demand flips.
2. **Construct matched multi-program signal logic**: Build all three signal programs directly from the network's signal link table, keeping the required cycle, phase structure, and clearance intervals. Ensure the initial-peak program is placed last in the signal file so it starts active at simulation time zero, and verify that whenever a link's green state changes, its immediately following yellow phase is updated consistently.
3. **Implement safe closed-loop switching**: Trigger lane-permission updates at the transition time, perform all signal program changes strictly at all-red boundaries, and advance the phase index explicitly after switching programs so the signal continues smoothly in sequence rather than resetting to phase zero.
4. **Calibrate transition timing and all movement-group splits**: Use calibration diagnostics to balance green splits across both the tidal arterial movements and the orthogonal cross-street movements—shifting green toward whichever movement group lags or breaches guardrails—until all efficiency, guardrail, arrival, and zero-safety checks pass.

## Common Engineering Pitfalls
- Allowing both conflicting vehicle classes on a reversible lane simultaneously causes head-of-line blocking and safety teleports.
- Changing signal programs without updating lane permissions (or vice versa) leaves the reversible lane underutilized or blocked.
- Switching signal programs without advancing the phase index resets SUMO to phase zero, starving movements or triggering emergency stops.
- Updating a green phase state without updating the following yellow phase drops links directly from green to red, causing repeated emergency braking.
