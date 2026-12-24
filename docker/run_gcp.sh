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

  ./docker/run_gcp.sh eval <MODEL_NAME> [EP_WORKERS=12] [SIM_WORKERS=2] [TRACKS=all]
      Launch OpenAction-Traffic 1.0 benchmark (90 maps: 1,098 unique episodes for 'all', 1,008 for 'main',
      or 90 for 'synergy' [T2C Thinking x Context + T3B KB L1/L2/L3], auto-resumable) detached in background.
      Example:
        ./docker/run_gcp.sh eval DeepSeek-V4.1-Flash 12 2 all
        ./docker/run_gcp.sh eval qwen3.8-flash 12 2 all
        ./docker/run_gcp.sh eval glm-5.3-flash 12 2 all
        ./docker/run_gcp.sh eval gpt-6.2-sol 8 2 all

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
            "python traffic_opt/eval_harness/audit_zero_leakage.py && python traffic_opt/eval_harness/verify_workspace_harness.py && python traffic_opt/eval_harness/run_full_benchmark.py --dry-run --tracks all"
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
