#!/usr/bin/env bash
# Stop Jarvis (backend + overlay) from the external stop chord.
#
# The hotkey listener itself is deliberately left running: it owns both the
# start and stop chords, so stopping it here would make the start chord
# unusable. The backend and overlay are separate user services; stopping the
# backend service also reaps its child processes (media players, TTS) through
# the service cgroup.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME="${XDG_RUNTIME_DIR:-/tmp}"
LOG="$RUNTIME/jarvis-server.log"
LOCK="$RUNTIME/jarvis-server-start.lock"
BACKEND_UNIT="jarvis-backend.service"
OVERLAY_UNIT="jarvis-overlay.service"
# Match a manually started backend too. The service cgroup handles the normal
# case; this is a fallback for `scripts/run.sh`. Anchor on the executable so a
# shell command that merely mentions the pattern is never killed.
BACKEND_PATTERN='^([^ ]*/)?(python[^ ]* ([^ ]*uvicorn|-m uvicorn)|uvicorn) app\.main:app --host 127\.0\.0\.1 --port 8765( |$)'
MPV_PATTERN="^([^ ]*/)?mpv .*--input-ipc-server=$RUNTIME/jarvis-mpv.sock( |\$)"

have_systemd() {
    command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1
}

notify() {
    if command -v notify-send >/dev/null 2>&1; then
        notify-send -a Jarvis "Jarvis" "$1" >/dev/null 2>&1 || true
    fi
}

is_running() {
    if have_systemd && systemctl --user is-active --quiet "$BACKEND_UNIT"; then
        return 0
    fi
    if "$ROOT/scripts/overlay.sh" status >/dev/null 2>&1; then
        return 0
    fi
    if pgrep -f -- "$BACKEND_PATTERN" >/dev/null 2>&1; then
        return 0
    fi
    pgrep -f -- "$MPV_PATTERN" >/dev/null 2>&1
}

mkdir -p "$RUNTIME"

# Share the starter's lock so a stop requested by the four-key chord waits for
# an in-flight start; the first three keys also satisfy the start chord, so the
# two scripts must not race each other.
exec 9>"$LOCK"
if ! flock -w 30 9; then
    echo "Timed out waiting for the Jarvis starter to finish." >&2
    notify "Could not stop Jarvis: the server is still starting."
    exit 1
fi

was_running=false
if is_running; then
    was_running=true
fi

{
    echo
    echo "=== $(date -Is) stopping Jarvis ==="
} >>"$LOG"

# Stop the overlay first so it does not linger on a stale state while the
# backend is going down.
if have_systemd; then
    systemctl --user stop "$OVERLAY_UNIT" >/dev/null 2>&1 || true
    systemctl --user stop "$BACKEND_UNIT" >/dev/null 2>&1 || true
fi

# Catch a manually started overlay/backend. The service cgroup already reaps
# children, but a run.sh backend can leave mpv behind.
"$ROOT/scripts/overlay.sh" stop >/dev/null 2>&1 || true
if pgrep -f -- "$BACKEND_PATTERN" >/dev/null 2>&1; then
    pkill -f -- "$BACKEND_PATTERN" >/dev/null 2>&1 || true
fi
if pgrep -f -- "$MPV_PATTERN" >/dev/null 2>&1; then
    pkill -f -- "$MPV_PATTERN" >/dev/null 2>&1 || true
fi

# systemctl stop is synchronous, but pkill only sends a signal.
for _ in $(seq 1 20); do
    if ! is_running; then
        break
    fi
    sleep 0.1
done

if is_running; then
    echo "Jarvis did not stop cleanly; see $LOG" >&2
    notify "Jarvis did not stop cleanly; see $LOG"
    exit 1
fi

if [[ "$was_running" == "true" ]]; then
    notify "Jarvis stopped."
fi
exit 0
