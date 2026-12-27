# Integrity Agentic Media Buyer: application image.
# One image, two commands: the bot (default CMD) and the one-shot migration (`alembic upgrade head`).

# Base image: exact Python patch version AND the multi-arch (amd64 + arm64) index digest, verified
# on Docker Hub on 2026-12-14. Refresh both together (see PHASE2_DOCKER.md, "Updating pins").
ARG PYTHON_VERSION=3.12.16
ARG PYTHON_DIGEST=sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# ---- builder: install the locked, runtime-only dependencies ---------------------------------
FROM python:${PYTHON_VERSION}-slim-bookworm@${PYTHON_DIGEST} AS builder
# Third-party bytecode is deliberately not precompiled: measured +131 MB (238 -> 369 MB) to save
# about 3 s of start-up time (7 s -> 4 s), not worth it for a long-running bot.
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
# uv is a build tool only. It is installed from a hash-locked requirements file: pip rejects any
# file whose sha256 is not listed, and installs wheels only, with no dependencies.
COPY docker/uv-requirements.txt /tmp/uv-requirements.txt
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: --no-deps \
        -r /tmp/uv-requirements.txt
WORKDIR /build
# Only the dependency manifests are copied first, so this layer is rebuilt only when they change.
COPY pyproject.toml uv.lock ./
# --frozen: use uv.lock exactly (it also verifies the locked file hashes), never re-resolve.
# --no-dev: no test/lint tools in the image. --no-build: wheels only, so the build fails instead
# of silently compiling from source.
# uv's own concurrency lock file (created world-writable at the venv root) is removed: not needed.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-build --no-install-project \
 && rm -f /opt/venv/.lock

# ---- runtime: no compiler, no uv, no pip, non-root ------------------------------------------
FROM python:${PYTHON_VERSION}-slim-bookworm@${PYTHON_DIGEST} AS runtime
ARG PYTHON_VERSION
ARG PYTHON_DIGEST
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONFAULTHANDLER=1 \
    PYTHONPATH=/app \
    PATH="/opt/venv/bin:${PATH}" \
    HOME=/tmp
# The application never installs anything at runtime, so the base image's pip is removed
# (the dependencies live in /opt/venv, which has no pip).
RUN python -m pip uninstall -y --root-user-action=ignore pip \
 && groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid 10001 --no-create-home \
            --home-dir /nonexistent --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
# Runtime assets are resolved relative to the repo root (see PHASE1_AUDIT.md section 1),
# so the directory layout is preserved. The list is explicit on purpose: not just app/.
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY config ./config
COPY personas ./personas
COPY skills ./skills
COPY templates ./templates
COPY knowledge ./knowledge
COPY scripts ./scripts
# Code is owned by root and not writable by the app user. The app's own (small) bytecode is
# compiled now; at runtime nothing is written, which keeps a read-only root filesystem workable.
RUN python -m compileall -q app migrations scripts \
 && chmod -R a+rX,go-w /app

USER 10001:10001
LABEL org.opencontainers.image.title="integrity-agentic-media-buyer" \
      org.opencontainers.image.source="https://github.com/abuhussein1504/integrity-agentic-media-buyer" \
      org.opencontainers.image.base.name="docker.io/library/python:${PYTHON_VERSION}-slim-bookworm" \
      org.opencontainers.image.base.digest="${PYTHON_DIGEST}"
# No EXPOSE: the bot uses outbound long polling only.
# No HEALTHCHECK: there is no HTTP surface, and a database ping would not prove that Telegram
# polling is alive. Liveness is the process itself plus the restart policy; see PHASE2_DOCKER.md.
# No secrets in ARG/ENV: all configuration is injected at run time (Compose / orchestrator).
STOPSIGNAL SIGTERM
# The real entry point, exec form: Python is PID 1 (or the init's child) and receives SIGTERM.
CMD ["python", "-m", "app.main"]
