# OpenAction-Traffic Reproducible Evaluation Container (Linux x86_64, Python 3.12 + Eclipse SUMO 1.29.0)
# Exact physics parity across platforms via official PyPI `eclipse-sumo==1.29.0` wheel.
FROM python:3.12-slim-bookworm

ARG SUMO_VERSION=1.29.0
ARG RUNNER_UID=1000
ARG RUNNER_GID=1000

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1

# Minimal runtime system utilities (bash, procps for process inspection, libgomp1 for SUMO/Eigen, ca-certificates for HTTPS API)
RUN apt-get update && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        curl \
        libgomp1 \
        procps \
        tini \
    && rm -rf /var/lib/apt/lists/*

# Install exact Eclipse SUMO 1.29.0 + traci + sumolib for 100% physics & RNG parity across environments
RUN pip install --upgrade pip && \
    pip install \
        "eclipse-sumo==${SUMO_VERSION}" \
        "traci==${SUMO_VERSION}" \
        "sumolib==${SUMO_VERSION}" && \
    python -c "import os, sumo; p = sumo.SUMO_HOME; assert os.path.isdir(p), p; os.symlink(p, '/opt/sumo')"

ENV SUMO_HOME=/opt/sumo \
    PATH="/opt/sumo/bin:/usr/local/bin:${PATH}" \
    PYTHONPATH="/app:/opt/sumo/tools"

# Fail-fast build-time check: exact SUMO 1.29.0 binaries + traci import
RUN sumo --version | head -n 2 && \
    netconvert --version | head -n 2 && \
    python -c "import traci, sumolib, sumo; print('SUMO_HOME =', sumo.SUMO_HOME)"

# Non-root user matching host UID/GID so mounted gcp_runs/ is writable and Linux kernel enforces 0400 read-only inputs
RUN (getent group "${RUNNER_GID}" >/dev/null || groupadd -g "${RUNNER_GID}" runner) && \
    (id -u "${RUNNER_UID}" >/dev/null 2>&1 || useradd -m -u "${RUNNER_UID}" -g "${RUNNER_GID}" -s /bin/bash runner) && \
    chown -R "${RUNNER_UID}:${RUNNER_GID}" /opt/sumo || true

WORKDIR /app

# Copy benchmark cases & exported public/private package first (high Docker layer-cache hit rate when code changes)
COPY --chown=${RUNNER_UID}:${RUNNER_GID} traffic_opt/cases /app/traffic_opt/cases
COPY --chown=${RUNNER_UID}:${RUNNER_GID} traffic_opt/work/benchmark_export /app/traffic_opt/work/benchmark_export

# Copy evaluation harness, standardized synthesis suite, and cross-city knowledge base
COPY --chown=${RUNNER_UID}:${RUNNER_GID} traffic_opt/synthesis /app/traffic_opt/synthesis
COPY --chown=${RUNNER_UID}:${RUNNER_GID} traffic_opt/kb /app/traffic_opt/kb
COPY --chown=${RUNNER_UID}:${RUNNER_GID} traffic_opt/eval_harness /app/traffic_opt/eval_harness

# Create persistent mount targets for evaluation outputs and archived results
RUN mkdir -p /app/traffic_opt/work/workspace_eval_runs /app/traffic_opt/results && \
    chown -R "${RUNNER_UID}:${RUNNER_GID}" /app/traffic_opt/work/workspace_eval_runs /app/traffic_opt/results

USER ${RUNNER_UID}:${RUNNER_GID}

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "traffic_opt/eval_harness/verify_workspace_harness.py"]
