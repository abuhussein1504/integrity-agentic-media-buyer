
#!/usr/bin/env bash
# Docker image and configuration security scanner.
# Requires: Docker CLI, a running Docker daemon, and Trivy.

set -Eeuo pipefail

IMAGE="${1:-integrity-agentic-media-buyer:local}"
SEVERITY="HIGH,CRITICAL"

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

command -v docker >/dev/null 2>&1 || fail "Docker CLI is not installed."
command -v trivy >/dev/null 2>&1 || fail "Trivy is not installed."

docker info >/dev/null 2>&1 || fail "Docker daemon is not available."

docker image inspect "$IMAGE" >/dev/null 2>&1 \
    || fail "Image '$IMAGE' does not exist. Build it first."

printf '\n==> Scanning Docker configuration files...\n'

trivy config \
    --severity "$SEVERITY" \
    --exit-code 1 \
    --no-progress \
    .

printf '\n==> Scanning Docker image: %s\n' "$IMAGE"

trivy image \
    --scanners vuln,secret \
    --severity "$SEVERITY" \
    --exit-code 1 \
    --ignore-unfixed \
    --no-progress \
    "$IMAGE"

printf '\nSecurity scans completed successfully.\n'
