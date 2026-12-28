#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${ROOT_DIR}/docker/docker-compose.yml"
mkdir -p "${ROOT_DIR}/gcp_runs" "${ROOT_DIR}/gcp_results" "${ROOT_DIR}/gcp_logs"

if docker compose version >/dev/null 2>&1; then
    DC=(docker compose -f "${COMPOSE_FILE}")
else
    DC=(docker-compose -f "${COMPOSE_FILE}")
fi

usage() {
    cat <<'EOF'
OpenAction-Traffic Docker Evaluation Launcher (1.0)

Usage:
  ./docker/run_gcp.sh build
      Build the openaction-traffic:sumo1.29 image (Eclipse SUMO 1.29.0 + Python 3.12).

  ./docker/run_gcp.sh verify
      Run full 11/11 zero-leakage audit + 7/7 workspace harness verification + dry-run schedule inside Linux Docker.

  ./docker/run_gcp.sh verify-regional
      Run 8/8 Regime III (regional_v2: 18 real-city 4-6 TLS field-constrained compound cases) verification suite.

  ./docker/run_gcp.sh eval <MODEL_NAME> [EP_WORKERS=12] [SIM_WORKERS=2] [TRACKS=all]
      Launch OpenAction-Traffic 1.0 (v1_frozen, 90 maps) benchmark detached in background.

  ./docker/run_gcp.sh eval-regional <MODEL_NAME> [EP_WORKERS=8] [SIM_WORKERS=2] [TRACKS=regional_min] [BASE_EFFORT=none]
      Launch Regime III (regional_v2, 15 unseen regional compound maps) detached in background.
      Recommended TRACKS presets:
        - regional_c11      (15 episodes: C11 full_context No-KB)
        - regional_frontier (30 episodes: C11 full_context + CLM-PSC+KB-L2)
        - regional_min      (45 episodes: C11 full + C00 full + CLM-PSC+KB-L2)
        - regional_2x2      (90 episodes: C11/C00 full + 2x2 CLM/PSC x KB-L2)
        - all               (228 unique episodes across all tracks)
      Example:
        ./docker/run_gcp.sh eval-regional gpt-6.3-astra 4 2 regional_frontier low
        ./docker/run_gcp.sh eval-regional DeepSeek-V4.1-Flash 10 2 regional_min none
        ./docker/run_gcp.sh eval-regional qwen3.8-flash 10 2 regional_min none
        ./docker/run_gcp.sh eval-regional glm-5.3-flash 10 2 regional_min low

  ./docker/run_gcp.sh status
      Show running evaluation containers and latest summary progress.

  ./docker/run_gcp.sh export [OUT_TAR_GZ]
      Pack gcp_runs (summaries/tables/traces, excluding bulky temporary SUMO folders) + gcp_results into an archive.
EOF
}

cmd="${1:-help}"
shift || true

case "${cmd}" in
    build)
        UID_VAL="$(id -u)"; GID_VAL="$(id -g)"
        if [ "${UID_VAL}" -eq 0 ]; then UID_VAL=1000; GID_VAL=1000; fi
        RUNNER_UID="${UID_VAL}" RUNNER_GID="${GID_VAL}" "${DC[@]}" build
        ;;
    verify)
        "${DC[@]}" run --rm openaction-eval bash -lc \
            "python traffic_opt/eval_harness/audit_zero_leakage.py && python traffic_opt/eval_harness/verify_workspace_harness.py && python traffic_opt/eval_harness/verify_regional_regime.py && python traffic_opt/eval_harness/run_full_benchmark.py --dry-run --tracks all"
        ;;
    verify-regional)
        "${DC[@]}" run --rm openaction-eval bash -lc \
            "python traffic_opt/eval_harness/verify_regional_regime.py && python traffic_opt/eval_harness/run_full_benchmark.py --suite regional_v2 --tracks regional_min --dry-run"
        ;;
    eval-regional)
        MODEL="${1:?Missing MODEL_NAME (e.g. gpt-6.3-astra or DeepSeek-V4.1-Flash)}"
        EP_W="${2:-${EPISODE_WORKERS:-8}}"
        SIM_W="${3:-${SIM_WORKERS:-2}}"
        TRACKS="${4:-regional_min}"
        BASE_EFF="${5:-none}"
        SLUG="$(echo "${MODEL}" | tr -c 'a-zA-Z0-9._-' '_' | tr '[:upper:]' '[:lower:]')"
        CNAME="oa_reg_${SLUG}"
        echo "Launching detached regional_v2 evaluation '${CNAME}' (model=${MODEL}, workers=${EP_W}x${SIM_W}, tracks=${TRACKS}, base_effort=${BASE_EFF})..."
        "${DC[@]}" run -d --name "${CNAME}" openaction-eval \
            python traffic_opt/eval_harness/run_full_benchmark.py \
                --suite regional_v2 \
                --model "${MODEL}" \
                --base-effort "${BASE_EFF}" \
                --tracks "${TRACKS}" \
                --max-steps 30 \
                --checkpoint-steps 10,20 \
                --context-budget 16000 \
                --synergy-budget 32000 \
                --kb-tier L2 \
                --max-tokens 16384 \
                --thinking-max-tokens 65536 \
                --episode-workers "${EP_W}" \
                --sim-workers "${SIM_W}"
        echo "Started! Follow logs with: docker logs -f ${CNAME}"
        ;;
    eval)
        MODEL="${1:?Missing MODEL_NAME (e.g. DeepSeek-V4.1-Flash)}"
        EP_W="${2:-${EPISODE_WORKERS:-12}}"
        SIM_W="${3:-${SIM_WORKERS:-2}}"
        TRACKS="${4:-all}"
        SLUG="$(echo "${MODEL}" | tr -c 'a-zA-Z0-9._-' '_' | tr '[:upper:]' '[:lower:]')"
        CNAME="oa_${SLUG}"
        echo "Launching detached evaluation '${CNAME}' (model=${MODEL}, workers=${EP_W}x${SIM_W}, tracks=${TRACKS})..."
        "${DC[@]}" run -d --name "${CNAME}" openaction-eval \
            python traffic_opt/eval_harness/run_full_benchmark.py \
                --model "${MODEL}" \
                --tracks "${TRACKS}" \
                --max-steps 30 \
                --checkpoint-steps 10,20 \
                --context-budget 16000 \
                --synergy-budget 32000 \
                --kb-tier L2 \
                --max-tokens 16384 \
                --thinking-max-tokens 65536 \
                --episode-workers "${EP_W}" \
                --sim-workers "${SIM_W}"
        echo "Started! Follow logs with: docker logs -f ${CNAME}"
        ;;
    status)
        docker ps -a --filter "name=oa_" --format "table {{.Names}}\t{{.Status}}\t{{.RunningFor}}"
        echo ""
        echo "=== Latest run summaries under gcp_runs/ ==="
        find "${ROOT_DIR}/gcp_runs" -maxdepth 2 -name "*summary*.md" -print -exec head -n 25 {} \; 2>/dev/null || true
        ;;
    export)
        OUT="${1:-${ROOT_DIR}/openaction_gcp_results_$(date +%Y%m%d_%H%M).tar.gz}"
        tar -czf "${OUT}" -C "${ROOT_DIR}" \
            --exclude="*/workspace" \
            --exclude="*/judge_cal_runs" \
            --exclude="*/judge_heldout_*" \
            --exclude="*/checkpoints" \
            --exclude="*/best_cal_snapshot" \
            gcp_runs gcp_results
        ls -lh "${OUT}"
        ;;
    *)
        usage
        ;;
esac
