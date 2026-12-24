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

# Runtime system utilities + C/X11/OpenGL shared libraries required by Linux `eclipse-sumo==1.29.0` wheel
RUN apt-get update && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        curl \
        libatomic1 \
        libexpat1 \
        libfontconfig1 \
        libfreetype6 \
        libgl1 \
        libglib2.0-0 \
        libglu1-mesa \
        libgomp1 \
        libice6 \
        libsm6 \
        libx11-6 \
        libxcursor1 \
        libxext6 \
        libxfixes3 \
        libxft2 \
        libxi6 \
        libxinerama1 \
        libxrandr2 \
        libxrender1 \
        procps \
        tini \
    && rm -rf /var/lib/apt/lists/*

# Install exact Eclipse SUMO 1.29.0 + traci + sumolib, repair auditwheel hash mismatch in sumo_data/.libs, and run ldconfig
RUN pip install --upgrade pip && \
    pip install \
        "eclipse-sumo==${SUMO_VERSION}" \
        "traci==${SUMO_VERSION}" \
        "sumolib==${SUMO_VERSION}" && \
    python -c "import os, pathlib, site, subprocess, sumo; \
p = pathlib.Path(sumo.SUMO_HOME).resolve(); assert p.is_dir(), p; os.symlink(str(p), '/opt/sumo'); \
sp = [pathlib.Path(x) for x in site.getsitepackages()]; \
lib_dirs = sorted({d.resolve() for s in sp for pat in ('*.libs', '*/.libs') for d in s.glob(pat) if d.is_dir()}); \
strip_h = lambda n: (n.partition('.')[0].rsplit('-', 1)[0] + '.' + n.partition('.')[2]) if ('.' in n and '-' in n.partition('.')[0] and len(n.partition('.')[0].rsplit('-', 1)[1]) == 8 and all(c in '0123456789abcdef' for c in n.partition('.')[0].rsplit('-', 1)[1])) else n; \
canon = {strip_h(f.name): f for d in lib_dirs for f in d.iterdir() if f.is_file() and '.so' in f.name}; \
[os.symlink(canon[strip_h(m)].name, canon[strip_h(m)].parent / m) for _ in range(2) for b in sorted((p / 'bin').iterdir()) if b.is_file() for ln in subprocess.run(['ldd', str(b)], capture_output=True, text=True).stdout.splitlines() if 'not found' in ln for m in [ln.strip().split()[0]] if strip_h(m) in canon and not (canon[strip_h(m)].parent / m).exists()]; \
pathlib.Path('/etc/ld.so.conf.d/eclipse_sumo.conf').write_text(chr(10).join(str(d) for d in lib_dirs) + chr(10)) if lib_dirs else None; \
print('Registered SUMO shared-lib dirs:', [str(d) for d in lib_dirs])" && \
    ldconfig

ENV SUMO_HOME=/opt/sumo \
    PROJ_LIB=/opt/sumo/data/proj \
    PROJ_DATA=/opt/sumo/data/proj \
    LD_LIBRARY_PATH="/usr/local/lib/python3.12/site-packages/sumo_data/.libs" \
    PATH="/opt/sumo/bin:/usr/local/bin:${PATH}" \
    PYTHONPATH="/app:/opt/sumo/tools"

# Fail-fast build-time check (no pipe masking exit codes!): verify raw ELF binaries load all .so dependencies cleanly
RUN /opt/sumo/bin/sumo --version && \
    /opt/sumo/bin/netconvert --version && \
    /opt/sumo/bin/duarouter --version && \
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

ENTRYPOINT ["/usr/bin/tini", "-s", "--"]
CMD ["python", "traffic_opt/eval_harness/verify_workspace_harness.py"]
