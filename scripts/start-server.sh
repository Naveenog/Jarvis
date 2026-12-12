#!/usr/bin/env bash
# Start Jarvis (backend + overlay) if it is not already healthy.
#
# This is called by the external Copilot + Right Alt + Right Shift hotkey
# listener.  Backend and overlay are separate systemd user services so that
# restarting the hotkey listener cannot kill Jarvis, and so the overlay can be
# restarted without interrupting the backend.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME="${XDG_RUNTIME_DIR:-/tmp}"
LOG="$RUNTIME/jarvis-server.log"
OVERLAY_LOG="$RUNTIME/jarvis-overlay.log"
LOCK="$RUNTIME/jarvis-server-start.lock"
HEALTH="http://127.0.0.1:8765/api/health"
BACKEND_UNIT="jarvis-backend.service"
OVERLAY_UNIT="jarvis-overlay.service"

is_healthy() {
    curl -fsS --max-time 1 "$HEALTH" >/dev/null 2>&1
}

overlay_running() {
    "$ROOT/scripts/overlay.sh" status >/dev/null 2>&1
}

have_systemd() {
    command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1
}

notify() {
    if command -v notify-send >/dev/null 2>&1; then
        notify-send -a Jarvis "Jarvis" "$1" >/dev/null 2>&1 || true
    fi
}

ensure_overlay() {
    if overlay_running; then
        return 0
    fi
    if have_systemd; then
        systemctl --user start "$OVERLAY_UNIT" >/dev/null 2>&1 || true
    else
        "$ROOT/scripts/overlay.sh" start >/dev/null 2>&1 || true
    fi
    for _ in $(seq 1 24); do
        if overlay_running; then
            return 0
        fi
        sleep 0.25
    done
    return 1
}

start_backend() {
    if ! have_systemd; then
        notify "Jarvis backend service is unavailable; see $LOG"
        exit 1
    fi
    if systemctl --user is-active --quiet "$BACKEND_UNIT"; then
        # A failing-but-active service may need a clean restart.
        if ! is_healthy; then
            systemctl --user restart "$BACKEND_UNIT" >/dev/null 2>&1 || true
        fi
    elif ! systemctl --user start "$BACKEND_UNIT" >/dev/null 2>&1; then
        notify "Could not start the Jarvis backend; see $LOG"
        exit 1
    fi
}

mkdir -p "$RUNTIME"

# Only one launcher at a time; a second key press while the server is starting
# should be a no-op instead of racing another systemctl job.
exec 9>"$LOCK"
if ! flock -n 9; then
    exit 0
fi

{
    echo
    echo "=== $(date -Is) activating Jarvis ==="
} >>"$LOG"

if ! is_healthy; then
    start_backend
    started=true
else
    started=false
fi

if ! overlay_running; then
    started=true
fi

if ! ensure_overlay; then
    notify "Jarvis backend is running, but the desktop overlay failed. See $OVERLAY_LOG"
    echo "Jarvis backend is running, but the desktop overlay failed to start." >&2
    tail -n 20 "$OVERLAY_LOG" >&2 || true
    exit 1
fi

for _ in $(seq 1 60); do
    if is_healthy; then
        if [[ "$started" == "true" ]]; then
            notify "Jarvis is ready."
        fi
        exit 0
    fi
    sleep 0.5
done

notify "Jarvis did not start; see $LOG"
tail -n 20 "$LOG" >&2 || true
exit 1
