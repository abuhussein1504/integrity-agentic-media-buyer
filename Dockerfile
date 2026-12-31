
ARG PYTHON_VERSION=3.12.16
ARG PYTHON_DIGEST=sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

FROM python:${PYTHON_VERSION}-slim-bookworm@${PYTHON_DIGEST} AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

COPY docker/uv-requirements.txt /tmp/uv-requirements.txt

RUN pip install --no-cache-dir --require-hashes --only-binary=:all: --no-deps \
        -r /tmp/uv-requirements.txt

WORKDIR /build

COPY pyproject.toml uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-build --no-install-project \
    && rm -f /opt/venv/.lock


FROM python:${PYTHON_VERSION}-slim-bookworm@${PYTHON_DIGEST} AS runtime

ARG PYTHON_VERSION
ARG PYTHON_DIGEST

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONFAULTHANDLER=1 \
    PYTHONPATH=/app \
    PATH="/opt/venv/bin:${PATH}" \
    HOME=/tmp

RUN python -m pip uninstall -y --root-user-action=ignore pip \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin app

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY config ./config
COPY personas ./personas
COPY skills ./skills
COPY templates ./templates
COPY knowledge ./knowledge
COPY scripts ./scripts

RUN python -m compileall -q app migrations scripts \
    && chmod -R a+rX,go-w /app

USER 10001:10001

LABEL org.opencontainers.image.title="integrity-agentic-media-buyer" \
      org.opencontainers.image.source="https://github.com/abuhussein1504/integrity-agentic-media-buyer" \
      org.opencontainers.image.base.name="docker.io/library/python:${PYTHON_VERSION}-slim-bookworm" \
      org.opencontainers.image.base.digest="${PYTHON_DIGEST}"

STOPSIGNAL SIGTERM

CMD ["python", "-m", "app.main"]
