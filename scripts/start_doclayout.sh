#!/usr/bin/env bash
# Place this file at bookgraph-aux root (sibling of scripts/).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
if [[ -f .venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi
export DOCLAYOUT_DEVICE="${DOCLAYOUT_DEVICE:-0}"
export DOCLAYOUT_BATCH="${DOCLAYOUT_BATCH:-1}"
export DOCLAYOUT_PRELOAD="${DOCLAYOUT_PRELOAD:-1}"
exec python scripts/doclayout_server.py --host 0.0.0.0 --port "${PORT:-18900}"
