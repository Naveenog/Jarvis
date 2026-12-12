#!/usr/bin/env bash
# Run the backend and the Vite dev server together.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ "${JARVIS_SKIP_MIC_GAIN:-0}" != "1" ]]; then
    for attempt in 1 2 3; do
        if "$ROOT/.venv/bin/python" "$ROOT/scripts/mic-gain.py"; then
            break
        fi
        if [[ "$attempt" == "3" ]]; then
            echo "warning: could not set a safe microphone gain" >&2
        else
            sleep 1
        fi
    done
fi

cd "$ROOT/backend"
"$ROOT/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8765 --reload &
BACKEND=$!

cd "$ROOT/ui"
pnpm dev &
FRONTEND=$!

cleanup() {
  kill "$BACKEND" "$FRONTEND" 2>/dev/null || true
}
trap cleanup INT TERM EXIT
wait
