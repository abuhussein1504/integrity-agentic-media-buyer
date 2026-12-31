
#!/usr/bin/env bash
# Local and CI security scans. Nothing is installed, fixed or suppressed.
#
# Usage:  ./scripts/security_scan.sh [all|secrets|deps|config]    (default: all)
# Needs:  uv 0.11.32 + `uv sync --frozen --group dev`  (deps)
#         gitleaks 8.30.1, full git history            (secrets)
#         trivy 0.76.2                                 (config)
# Exit:   0 clean, 1 findings or scanner error, 2 usage, 3 missing requirement
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

mode="${1:-all}"
case "$mode" in
  all) scans=(secrets deps config) ;;
  secrets | deps | config) scans=("$mode") ;;
  *)
    echo "Usage: $0 [all|secrets|deps|config]" >&2
    exit 2
    ;;
esac

missing=0
need() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "ERROR: required tool '$1' is not installed. $2" >&2
    missing=1
  fi
}

# Check every requirement before scanning, so nothing is silently left out.
for scan in "${scans[@]}"; do
  case "$scan" in
    secrets)
      need git "Install Git."
      need gitleaks "Get v8.30.1: https://github.com/gitleaks/gitleaks/releases"
      ;;
    deps)
      need uv "Get v0.11.32: https://docs.astral.sh/uv/getting-started/installation/"
      if command -v uv >/dev/null 2>&1 &&
        ! uv run --frozen --no-sync pip-audit --version >/dev/null 2>&1; then
        echo "ERROR: pip-audit is not in the project environment. Run: uv sync --frozen --group dev" >&2
        missing=1
      fi
      ;;
    config)
      need trivy "Get v0.76.2 and verify its checksum: https://github.com/aquasecurity/trivy/releases"
      need python3 "Install Python 3."
      ;;
  esac
done
((missing == 0)) || exit 3

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

scan_secrets() {
  local shallow
  shallow="$(git rev-parse --is-shallow-repository)" || return 1
  if [[ "$shallow" != "false" ]]; then
    echo "ERROR: shallow clone. Run: git fetch --unshallow" >&2
    return 1
  fi
  gitleaks git --redact --no-banner --verbose .
}

scan_deps() {
  uv export --frozen --all-groups --no-emit-project --format requirements-txt \
    --quiet --output-file "$tmp/requirements.txt" || return 1
  uv run --frozen --no-sync pip-audit --strict --require-hashes --disable-pip \
    --desc on -r "$tmp/requirements.txt"
}

scan_config() {
  local status=0
  trivy config --severity HIGH,CRITICAL --exit-code 10 --skip-dirs .venv \
    --format json --output "$tmp/config.json" . || status=$?
  [[ "$status" == 0 || "$status" == 10 ]] || return 1

  python3 - "$tmp/config.json" <<'PY' || return 1
import json
import sys

with open(sys.argv[1], encoding="utf-8") as f:
    results = json.load(f).get("Results") or []

if not any(r.get("Target", "").endswith("Dockerfile") for r in results):
    sys.exit("ERROR: Dockerfile was not scanned (see the Trivy log above).")
PY

  trivy convert --scanners misconfig --format table "$tmp/config.json" || return 1
  [[ "$status" == 0 ]]
}

failed=()
for scan in "${scans[@]}"; do
  printf '\n===== %s scan =====\n' "$scan"
  if ! "scan_$scan"; then
    failed+=("$scan")
  fi
done

if ((${#failed[@]})); then
  printf '\nFAILED scans: %s\n' "${failed[*]}" >&2
  exit 1
fi

printf '\nAll requested scans passed: %s\n' "${scans[*]}"
