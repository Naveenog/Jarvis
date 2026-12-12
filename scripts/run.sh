#!/usr/bin/env bash
# Run the built UI + backend on http://127.0.0.1:8765, plus the desktop overlay.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STARTED_OVERLAY=0
BACKEND=""

cleanup() {
    trap - EXIT INT TERM
    if [[ -n "$BACKEND" ]]; then
        kill "$BACKEND" 2>/dev/null || true
    fi
    if [[ "$STARTED_OVERLAY" == "1" ]]; then
        "$ROOT/scripts/overlay.sh" stop >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT INT TERM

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

if ! "$ROOT/scripts/overlay.sh" status >/dev/null 2>&1; then
    if "$ROOT/scripts/overlay.sh" start; then
        STARTED_OVERLAY=1
    else
        echo "warning: desktop overlay unavailable; continuing with the web UI" >&2
    fi
fi

cd "$ROOT/backend"
"$ROOT/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8765 &
BACKEND=$!
wait "$BACKEND"
