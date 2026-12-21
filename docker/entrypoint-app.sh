#!/usr/bin/env sh
set -eu

PROJECT_ROOT="${PROJECT_ROOT:-/app}"
RUST_API_ROOT="${RUST_API_ROOT:-/app/backend/rust_api}"
RUST_API_DATA_ROOT="${RUST_API_DATA_ROOT:-${RUST_API_DATA_DIR:-/data}}"
OUTPUT_ROOT="${OUTPUT_ROOT:-${RUST_API_OUTPUT_ROOT:-$RUST_API_DATA_ROOT/jobs}}"
TYPST_PACKAGE_CACHE_PATH="${TYPST_PACKAGE_CACHE_PATH:-$RUST_API_DATA_ROOT/typst-package-cache}"
RUST_API_PORT="${RUST_API_PORT:-41000}"
RETAIN_AI_HOST="${RETAIN_AI_HOST:-127.0.0.1}"
RETAIN_AI_PORT="${RETAIN_AI_PORT:-41100}"

export RUST_API_PROJECT_ROOT="${RUST_API_PROJECT_ROOT:-$PROJECT_ROOT}"
export RUST_API_ROOT="${RUST_API_ROOT:-$RUST_API_ROOT}"
export RUST_API_SCRIPTS_DIR="${RUST_API_SCRIPTS_DIR:-$PROJECT_ROOT/backend/scripts}"
export RUST_API_DATA_ROOT
export OUTPUT_ROOT
export RUST_API_OUTPUT_ROOT="$OUTPUT_ROOT"
export TYPST_PACKAGE_CACHE_PATH
export RUST_API_AI_SERVICE_BASE="${RUST_API_AI_SERVICE_BASE:-http://127.0.0.1:${RETAIN_AI_PORT}}"
if [ -d "${TYPST_PACKAGE_PATH:-}" ]; then
  export TYPST_PACKAGE_PATH
fi

mkdir -p \
  "$RUST_API_DATA_ROOT" \
  "$RUST_API_DATA_ROOT/uploads" \
  "$RUST_API_DATA_ROOT/downloads" \
  "$RUST_API_DATA_ROOT/db" \
  "$RUST_API_OUTPUT_ROOT" \
  "$TYPST_PACKAGE_CACHE_PATH"

for pkg in cmarker/0.1.8 mitex/0.2.6; do
  target="$TYPST_PACKAGE_CACHE_PATH/preview/$pkg"
  source="${TYPST_PACKAGE_PATH:-}/preview/$pkg"
  if [ ! -d "$target" ] && [ -d "$source" ]; then
    mkdir -p "$(dirname "$target")"
    cp -R "$source" "$target"
  fi
  if [ ! -d "$target" ]; then
    echo "ERROR: Typst package cache is missing preview/$pkg at $target." >&2
    echo "Set TYPST_PACKAGE_CACHE_PATH to a persistent cache containing preview/$pkg, or rebuild the image with bundled Typst packages." >&2
    exit 1
  fi
done

# Derive retainpdf-ai API keys from RUST_API_KEYS or mounted auth.local.json when not set explicitly.
if [ -z "${RETAIN_AI_API_KEYS:-}" ] || [ -z "${RETAIN_AI_RUST_API_KEY:-}" ]; then
  RESOLVED_KEYS="$(python3 - "$RUST_API_ROOT/auth.local.json" <<'PY'
import json, os, sys
from pathlib import Path

keys = [k.strip() for k in os.environ.get("RUST_API_KEYS", "").split(",") if k.strip()]
if not keys:
    auth_path = Path(sys.argv[1])
    if auth_path.is_file():
        try:
            payload = json.loads(auth_path.read_text(encoding="utf-8"))
            raw = payload.get("api_keys") if isinstance(payload, dict) else []
            if isinstance(raw, list):
                keys = [str(k).strip() for k in raw if str(k).strip()]
        except Exception:
            pass
print(",".join(keys))
PY
)"
  if [ -n "$RESOLVED_KEYS" ]; then
    RETAIN_AI_API_KEYS="${RETAIN_AI_API_KEYS:-$RESOLVED_KEYS}"
    FIRST_KEY="$(printf '%s' "$RESOLVED_KEYS" | cut -d',' -f1)"
    RETAIN_AI_RUST_API_KEY="${RETAIN_AI_RUST_API_KEY:-$FIRST_KEY}"
  fi
fi

AI_PID=""
RUST_PID=""

cleanup() {
  if [ -n "$RUST_PID" ]; then
    kill "$RUST_PID" 2>/dev/null || true
  fi
  if [ -n "$AI_PID" ]; then
    kill "$AI_PID" 2>/dev/null || true
  fi
}

trap cleanup INT TERM

if [ "${RETAIN_AI_ENABLED:-1}" != "0" ] \
  && [ -f "$PROJECT_ROOT/backend/ai_service/retainpdf_ai/__main__.py" ] \
  && [ -n "${RETAIN_AI_RUST_API_KEY:-}" ]; then
  RETAIN_AI_HOST="$RETAIN_AI_HOST" \
  RETAIN_AI_PORT="$RETAIN_AI_PORT" \
  RETAIN_AI_API_KEYS="${RETAIN_AI_API_KEYS:-$RETAIN_AI_RUST_API_KEY}" \
  RETAIN_AI_RUST_API_KEY="$RETAIN_AI_RUST_API_KEY" \
  RETAIN_AI_RUST_API_BASE="${RETAIN_AI_RUST_API_BASE:-http://127.0.0.1:${RUST_API_PORT}}" \
  RETAIN_AI_DATA_ROOT="${RETAIN_AI_DATA_ROOT:-$RUST_API_DATA_ROOT}" \
  PYTHONPATH="$PROJECT_ROOT/backend/ai_service${PYTHONPATH:+:$PYTHONPATH}" \
  "${PYTHON_BIN:-python3}" -m retainpdf_ai &
  AI_PID=$!
else
  echo "WARNING: retainpdf-ai skipped (missing RETAIN_AI_RUST_API_KEY or disabled); /api/v1/ai/ask will return 502." >&2
fi

/usr/local/bin/rust_api &
RUST_PID=$!

set +e
wait "$RUST_PID"
STATUS=$?
cleanup
if [ -n "$AI_PID" ]; then
  wait "$AI_PID" 2>/dev/null || true
fi
exit "$STATUS"
