# OpenAction-Traffic (1.0)

**A Real-City Open-Action Benchmark for Iterative Operational Traffic Control Optimization with LLM Agents**

English | [简体中文说明 (README_ZH.md)](README_ZH.md) | [Linux / GCP Docker Guide](docker/README_GCP.md)

---

## 1. Overview

**OpenAction-Traffic** evaluates whether Large Language Model (LLM) agents can iteratively diagnose, design, validate, and refine operational control strategies in closed-loop networked traffic systems simulated in **Eclipse SUMO 1.29.0**.

Unlike closed-parameter tuning wrappers or static single-turn Q&A tasks, every episode places the evaluated agent inside an **isolated Unix/Windows workspace** with:
- Read-only real-city network, signal, and vehicle demand files (`inputs/`, SHA-256 tamper-checked);
- Direct access to Python, native `sumo`, `netconvert`, custom passive roadside detectors (`submission/extra.add.xml`), and an online TraCI controller interface (`submission/controller.py` via `SafeTraCIProxy`);
- A locked exogenous-event calibration runner (`run_cal`) on 2 calibration seeds;
- An **independent black-box anti-cheat judge** (`workspace_judge.py`) that enforces bidirectional cross-section capacity conservation, fixed origin-destination demand, exogenous incident/bottleneck isolation, and final evaluation across **8 unseen held-out random seeds**.

### Key Benchmark Statistics
- **90 canonical real-city road networks** across **17 cities** in Europe, North America, and East Asia (`18` `train_kb` cases in 2 cities; `72` zero-overlap unseen `test_eval` cases across 15 cities)
- **6 operational control families (`S1`–`S6`)**, 15 networks per family
- **3 controlled starting degradations per network** (`S0_comp` component absence, `S0_dom` wrong discrete domain/path, `S0_param` miscalibrated parameters) = **270 blinded tasks** (`slot1`–`slot3`)
- **90 neutral public task IDs** (`Case_01`–`Case_90`, SHA-256 permuted with zero strategy-keyword leakage in titles or scenario briefs)
- **2,160 globally disjoint simulation seeds** (`8` calibration + `8` validation + `8` held-out per network; zero seed collisions benchmark-wide)

### Tier 2 — `OpenAction-Regional` (`regional_v2`, Field-Constrained Regional Compound Suite)
- **18 real-city 4-to-6 signal regional compound networks** across **11 OSM cities on 3 continents** (`3` `train_kb` cases in `Luxembourg_LU`; `15` strictly unseen `test_eval` cases across 10 cities; `0` city overlap and `0` intra-city interior-junction overlap) spanning **R1** (5-TLS work-zone contraflow + adaptive corridor), **R2** (2×3 6-TLS blind multi-site incident grid, locked road geometry), and **R3** (4-TLS 3-approach tidal hub with exclusive reversible lanes + active upstream clearance)
- **Real-world operational constraints**: unified **36-credit simulation budget** (raw un-metered `sumo` blocked; offline `netconvert` 0 credits), active hardware sensor cap ($K \le 6$ E1/E2 detectors, `<edgeData>` / `tripinfo` / omniscient TraCI blocked), roadside VMS actuation (`routes.rou.xml` forbidden), and 2 noisy historical calibration days vs. 8 unseen non-stationary held-out operational days
- **One-command verification & run**: `./docker/run_gcp.sh verify-regional` and `python traffic_opt/eval_harness/run_full_benchmark.py --suite regional_v2 --tracks regional_min` (presets: `regional_c11`=15, `regional_frontier`=30, `regional_min`=45, `regional_2x2`=90, `all`=228 unique episodes; see [Collaborator & Agent Guide](docs/COLLABORATOR_EVAL_GUIDE_ZH.md))

---

## 2. Six Operational Control Families (`S1`–`S6`)

| Code | Operational Problem | Primary Submission Artifacts | Physical Red Lines & Anti-Shortcut Design | Cases |
| :--- | :--- | :--- | :--- | :---: |
| **S1** | Multi-Intersection Arterial Signal Coordination | `submission/tll.xml` | Fixed cycle & minimum greens; coupled green-split and platoon-offset interior optimum | 15 |
| **S2** | Work-Zone Contraflow Lane Borrowing | `submission/network.net.xml`, `submission/routes.rou.xml` | Post-workzone bidirectional cross-section lane budget conserved; opposing-flow travel-time guardrail defeats all-day borrowing | 15 |
| **S3** | Incident Blockage & Multi-Path Corridor Diversion | `submission/routes.rou.xml` (or online rerouting) | Upstream approach prefix preserved; heterogeneous background loads on parallel streets + post-clearance guardrail defeat permanent or decoy detours | 15 |
| **S4** | Intersection Approach Re-Channelization & Protected Signal Co-Design | `submission/network.net.xml`, `submission/tll.xml` | Fixed approach lane count, monotonic `Right -> Through -> Left` lateral order, receiving-lane capacity check; pure signal retiming without channelization fails | 15 |
| **S5** | Tidal Variable-Lane Transition & Clearance State Machine | `submission/tll.xml`, `submission/controller.py` | Exclusive overhead-gantry permission (`custom1` OR `custom2`, never simultaneous), all-red phase switching, 4D cross-street guardrails defeat static/signal-only shortcuts | 15 |
| **S6** | Oversaturated Arterial Spillback & Closed-Loop Hysteresis Gating | `submission/tll.xml`, `submission/controller.py` | Exogenous downstream bottleneck with stochastically shifted onset/recovery windows on held-out seeds; open-loop fixed timers and static splits fail | 15 |

---

## 3. Evaluation Tracks & Unified Protocol

All tracks evaluate submissions under the dimensionless threshold-normalized global cost $J_{\text{global}}(S) = J_{\text{eff}}(S) + P_{\text{guard}}(S) + P_{\text{safe}}(S)$ and the clipped **Optimality Ratio**:

$$\text{Score}(S) = \text{clip}\!\left(\frac{J_{\text{global}}(S^*)}{J_{\text{global}}(S)},\; 0.0,\; 1.2\right)$$

(`0.0` if invalid or rejected by anti-cheat checks), alongside **Normalized Recovery (`Rec%`)**, binary engineering **Pass Rate** (all thresholds satisfied + zero collisions/teleports/emergency stops/emergency braking across 8 held-out seeds), and **Gain per Dollar (`Gain+/$`)**.

| Track | Diagnostic Question | Scope & Conditions | Logical Cells |
| :--- | :--- | :--- | :---: |
| **T1** | Contract & Prior Visibility (`2x2` Masking) | 90 maps × `{C11, C10, C01, C00}`, `full_context`, `S0_comp`, `T=30` | 360 |
| **T1B** | Starting Degradation Sensitivity | 18 stratified unseen maps × `{S0_comp, S0_dom, S0_param}`, `C11` | 54 |
| **T2** | Long-Horizon Context Management (`16k` budget) | 90 maps × `{full_context, sliding_window, compaction, offloading, clm}`, `C11` | 450 |
| **T2B** | Blind-Condition Context Robustness | 18 stratified unseen maps × `{full_context, clm, clm_psc}`, `C00`, `16k` | 54 |
| **T3** | Cross-City Knowledge Injection × Structured Context | 72 unseen `test_eval` maps × `{clm, clm_psc}` × `{No-KB, Cross-City KB-L2}`, `C11` | 288 |
| **T2C** | Reasoning Effort × Structured Context Synergy | 18 stratified unseen maps × `{eff=none, eff=medium}` × `{full_context, clm_psc@32k}` | 72 |
| **T3B** | Knowledge Abstraction Ladder (`L1` / `L2` / `L3`) | 18 stratified unseen maps × `{No-KB, KB-L1, KB-L2, KB-L3}`, `clm_psc@16k` | 72 |
| **Total** | **Full Suite (`--tracks all`, auto-deduplicated)** | **252 shared cells reused automatically across tracks** | **1,350 (`1,098` unique)** |

Every episode runs once with `--max-steps 30 --checkpoint-steps 10,20`, producing `@10`, `@20`, and `@30` step-budget learning curves from a single run.

---

## 4. Repository Layout

```text
.
├── Dockerfile                              # Reproducible Linux image (Python 3.12 + Eclipse SUMO 1.29.0)
├── requirements.txt                        # Python + official eclipse-sumo==1.29.0 wheel dependencies
├── docker/
│   ├── .env.example                        # Template for EVAL_BASE_URL, EVAL_API_KEY, and worker counts
│   ├── docker-compose.yml                  # Container service with non-root UID 1000 & PID/SHM guards
│   ├── run_gcp.sh                          # One-command build / verify / detached eval / status / export CLI
│   ├── package_gcp_bundle.py               # Release bundler with automated pre-release hygiene gate
│   └── README_GCP.md                       # Detailed Linux / Google Cloud VM deployment guide
└── traffic_opt/
    ├── eval_harness/                       # Core workspace harness, black-box judge, and orchestrators
    │   ├── run_full_benchmark.py           # Deduplicating full-benchmark runner (T1..T3B, auto-resumable)
    │   ├── workspace_harness.py            # Isolated agent workspace loop, tools, and single-run CLI
    │   ├── workspace_judge.py              # Black-box anti-cheat verifier, SafeTraCIProxy, held-out scorer
    │   ├── context_managers.py             # 5 canonical CLM modes + CLM-PSC ledger/memory/rollback
    │   ├── clm_context.py                  # Context-as-a-File (LIVE_CTX_MAIN.txt) surgical block editor
    │   ├── prompt_builder.py               # Zero-leakage C11/C10/C01/C00 prompt & Case_01..90 builder
    │   ├── global_objective.py             # Dimensionless J_global(S) & Optimality Score implementation
    │   ├── submission_validator.py         # Bidirectional cross-section capacity, route, and signal validators
    │   ├── sumo_worker.py                  # Single-seed SUMO/TraCI simulator & raw telemetry extractor
    │   ├── audit_zero_leakage.py           # 11-gate programmatic zero-leakage & metadata hygiene audit
    │   ├── verify_workspace_harness.py     # Zero-API-cost 7-suite unit & adversarial anti-cheat test runner
    │   └── compute_paper_stats.py          # Paired Wilcoxon, 10k-bootstrap CI, & sensitivity analyzer
    ├── kb/                                 # City-disjoint cross-city domain knowledge base (Ingolstadt/Luxembourg)
    │   ├── kb_index.json                   # Structural physical signatures & lexical profiles
    │   ├── retriever.py                    # Public-brief-only cross-city retriever (strictly excludes target city)
    │   ├── cards_L1/                       # Tier L1: pure domain principles & pitfalls (zero code)
    │   ├── cards_L2/                       # Tier L2: principles + prose diagnostic workflow (default)
    │   └── cards/                          # Tier L3: principles + cross-city executable code template
    ├── synthesis/                          # Standardized 1.0.0 multi-city case synthesis & 8-gate verifier
    │   ├── run_synthesis_pipeline.py       # Multi-city candidate scheduler & synthesis orchestrator
    │   ├── verify_case.py                  # Read-only 8-gate (G1-G8) case acceptance verifier
    │   └── ...                             # Corridor, junction, contraflow Hermite, and multipath synthesizers
    ├── cases/                              # 90 canonical real-city SUMO cases (configs, baselines, artifacts)
    └── work/benchmark_export/
        ├── benchmark_suite_manifest.json   # 90-case suite manifest & city-level train_kb / test_eval split
        └── benchmark_package/              # Packaged 270 blinded public tasks, 1,350 prompts, & private GT keys
```

---

## 5. Quickstart & Verification

### Option A: Docker Container (Recommended — Exact Reproducibility)

Requires Docker and Docker Compose on Linux (x86_64), WSL2, or macOS.

```bash
# 1. Configure your OpenAI-compatible API endpoint and key
cp docker/.env.example docker/.env
# Edit docker/.env and set EVAL_BASE_URL and EVAL_API_KEY

# 2. Build the container image (Python 3.12 + Eclipse SUMO 1.29.0)
./docker/run_gcp.sh build

# 3. Run the 11/11 zero-leakage audit + 7/7 harness/anti-cheat verification suite (zero API cost)
./docker/run_gcp.sh verify
```

### Option B: Local Native Python (Python 3.10–3.12)

```bash
# 1. Install official Eclipse SUMO 1.29.0 wheels (no third-party HTTP SDKs required)
pip install -r requirements.txt

# 2. Run programmatic zero-leakage & metadata hygiene audit (expects 11/11 ALL PASS)
python traffic_opt/eval_harness/audit_zero_leakage.py

# 3. Run 7-suite workspace harness & adversarial anti-cheat verification (expects 7/7 ALL PASS)
python traffic_opt/eval_harness/verify_workspace_harness.py

# 4. Dry-run the full benchmark schedule (expects 1,350 logical -> 1,098 unique episodes)
python traffic_opt/eval_harness/run_full_benchmark.py --model gpt-4.1 --tracks all --dry-run
```

---

## 6. Running Model Evaluations

OpenAction-Traffic works with **any OpenAI Chat Completions-compatible endpoint** (`EVAL_BASE_URL` + `EVAL_API_KEY`). All runs are **idempotent and auto-resumable**: re-running the same command automatically skips completed cells and refreshes `tables_summary.md` and `tables_summary.json`.

### 6.1 Full Benchmark via Docker (Detached Background Mode)

```bash
# Run all tracks (1,098 unique episodes; 12 concurrent episode workers x 2 SUMO seed workers)
./docker/run_gcp.sh eval <MODEL_NAME> 12 2 all

# Or run only the 1,008-episode core matrix (T1 + T1B + T2 + T2B + T3):
./docker/run_gcp.sh eval <MODEL_NAME> 12 2 main

# Or run only the 90-episode synergy & KB-tier ablations (T2C + T3B):
./docker/run_gcp.sh eval <MODEL_NAME> 8 2 synergy

# Check live progress across running containers
./docker/run_gcp.sh status

# Package lightweight evaluation summaries & step logs (excluding temporary SUMO folders)
./docker/run_gcp.sh export
```

### 6.2 Direct Python CLI (Full Suite, Smoke Test, or Custom Subsets)

```bash
export EVAL_BASE_URL="https://api.openai.com/v1"
export EVAL_API_KEY="sk-..."

# 1. Quick 6-episode cross-scenario smoke test (~2-3 minutes) before launching a full run
python traffic_opt/eval_harness/run_full_benchmark.py \
    --model <MODEL_NAME> \
    --tracks main \
    --sanity-limit 6 \
    --episode-workers 6 \
    --sim-workers 2

# 2. Full 1,098-episode benchmark with custom per-1M-token pricing (for Gain+/$ accounting)
python traffic_opt/eval_harness/run_full_benchmark.py \
    --model <MODEL_NAME> \
    --tracks all \
    --max-steps 30 \
    --checkpoint-steps 10,20 \
    --context-budget 16000 \
    --synergy-budget 32000 \
    --kb-tier L2 \
    --price-in 0.30 \
    --price-out 1.20 \
    --episode-workers 12 \
    --sim-workers 2
```

### 6.3 Custom Single-Case or Method Prototyping (`workspace_harness.py`)

To evaluate a custom prompting method, context budget, or specific subset of cases/masks:

```bash
python traffic_opt/eval_harness/workspace_harness.py \
    --model <MODEL_NAME> \
    --scenarios S2,S5,S6 \
    --anchors-only \
    --conditions C11,C00 \
    --context-modes full_context,clm_psc \
    --context-budget 16000 \
    --max-steps 30 \
    --checkpoint-steps 10,20 \
    --kb-mode retrieve \
    --episode-workers 4 \
    --sim-workers 2 \
    --run-name custom_anchor_probe
```

### 6.4 Output Artifacts & Statistical Analysis

Each benchmark run writes under `traffic_opt/work/workspace_eval_runs/<run_name>/` (or `./gcp_runs/<run_name>/` in Docker):
- `tables_summary.md` / `tables_summary.json`: live-updated aggregated tables across `T1`, `T1B`, `T2`, `T2B`, `T2C`, `T3`, and `T3B` (`Score`, `Rec%`, `Pass%`, `Safe0%`, `@10/@20/@30`, `Cache%`, `Cost ($)`, `Gain+/$`).
- `cells/<S*>/<case_id>/<deg>/<cond>/<ctx_mode>/<kb>/<cfg>/rep_01/`:
  - `episode_summary.json`: final 8-seed held-out evaluation, step-checkpoint scores, token/cache usage, and CLM/CLM-PSC telemetry;
  - `steps/step_01.json` .. `step_30.json`: full per-step reasoning, tool action, and tool observation trace.

To compute paired Wilcoxon signed-rank tests, 10,000-resample paired bootstrap 95% confidence intervals, equal-weight city-macro averages, and $\pm 50\%$ $J_{\text{global}}$ weight-sensitivity audits:

```bash
python traffic_opt/eval_harness/compute_paper_stats.py \
    --run-dir traffic_opt/work/workspace_eval_runs/<run_name> \
    --out-dir traffic_opt/results/<model_slug>_stats
```

---

## 7. Agent Workspace Interface & Physical Red Lines

Inside each episode workspace (`<ep_dir>/workspace/`), the agent interacts via six tools (`read_file`, `write_file`, `edit_file`, `run_shell`, `run_cal`, `submit`) and places its solution artifacts in `submission/`:
- `submission/network.net.xml` *(optional)* — reconfigured lane connections or cross-section contraflow geometry compiled via `netconvert`;
- `submission/tll.xml` *(optional)* — signal timing plans (fixed cycle & minimum greens enforced; last `<tlLogic>` active at `t=0`);
- `submission/routes.rou.xml` *(optional)* — internal route assignments preserving the exact vehicle set, departure timestamps, vehicle types, and origin-destination pairs;
- `submission/extra.add.xml` *(optional)* — passive SUMO detectors/outputs **only** (`e1Detector`, `e2Detector`, `e3Detector`, `inductionLoop`, `laneAreaDetector`, `multiEntryExitDetector`, `detEntry`, `detExit`, `edgeData`, `laneData`); outputs are written to `cal_out/` alongside `tripinfo_s*.xml` and `statistics_s*.xml`;
- `submission/controller.py` *(optional)* — `class Controller` (`__init__(self, traci)` + `step(self, t)`) executed inside an AST-restricted sandbox via `SafeTraCIProxy`, permitting full TraCI read queries (`get*`) and legal control actions (`trafficlight.setProgram`/`setPhase` at all-red boundaries, `lane.setAllowed`/`setDisallowed` on non-protected lanes, `vehicle.setRoute`/`updateBestLanes`/`changeLane`) while blocking vehicle deletion, speed-limit inflation, or exogenous event tampering.

---

## 8. Verifying or Synthesizing Cases (`traffic_opt/synthesis/`)

Every canonical case satisfies all 8 hard acceptance gates (`G1` provenance & artifacts, `G2` 24 disjoint seeds, `G3` $S^*$ 24-seed threshold pass & zero safety incidents, `G4` local interior near-optimality $\le 2\%$, `G5` $S_0$ failure & degradation gap, `G6` anti-shortcut falsification, `G7` `sumo_worker` end-to-end execution, `G8` zero-leakage & metadata hygiene):

```bash
# Re-verify any canonical or newly synthesized case end-to-end (G1-G8)
python traffic_opt/synthesis/verify_case.py \
    --case S4 \
    --case-dir traffic_opt/cases/lingang_mec76_channel_002
```
