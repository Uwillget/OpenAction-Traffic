# Domain Playbook L1-R2 — Regional Urban Grid Blind Multi-Site Incident Localization & Co-Control

## Engineering Principle
Across a signalized parallel-corridor urban grid with locked road geometry where an unscheduled lane-blocking crash occurs at an unknown main-arterial block and unknown time window:
1. **Site-Specific Upstream Crash Localization**: Deploying lane-area detectors on the upstream portion of each incident-prone block—away from downstream signal stop-bar queues—distinguishes true sustained crash slowdowns from routine red-light stops and immediately detects post-clearance speed recovery without false re-triggers.
2. **Bounded Hysteresis & Clean Clearance Reset**: Speed-drop integrators must be bounded and reset to zero immediately once free-flow speed recovers after incident clearance; unbounded integrators keep diversion and incident signal plans stuck on for minutes after clearance, inflating post-clear travel times.
3. **Feedback-Throttled Dual-Gantry Diversion Coupled with Grid Signals**: Diverting traffic only at the gantry immediately upstream of the localized crash block—while throttling diversion whenever parallel detour detectors approach saturation—prevents Wardrop detour spillback. Simultaneously switching all main and parallel-detour signals at all-red boundaries to site-matched detour-boost plans (and back to normal plans upon clearance) protects both detour flow and cross-streets.

## Common Field Pitfalls
- Hardcoding crash block or onset/clearance windows observed on calibration days; unseen operational days shift both crash location and timing completely.
- Diverting permanently or overly aggressively without detour occupancy feedback, collapsing the parallel corridor and cross-streets.
- Actuating roadside diversion without co-adapting parallel-detour and re-entry junction green splits, causing detour re-entry gridlock.
- Failing to bound and reset slowdown counters after clearance, causing post-clearance plan oscillation.
