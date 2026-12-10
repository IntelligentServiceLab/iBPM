#!/usr/bin/env bash
set -euo pipefail
# No install, download, index build or inference in the default check command.
code_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
env_file="${FLOWSEEK_ENV_FILE:-.env.light}"
service="${1:-check}"
cd "$code_root"
exec "${FLOWSEEK_PYTHON:-python}" -u -m scripts.serve_configured --env-file "$env_file" --service "$service"
