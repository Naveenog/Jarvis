#!/usr/bin/env bash
# Start/stop the small Jarvis desktop overlay (separate Quickshell instance).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$ROOT/overlay"
RUNTIME="${XDG_RUNTIME_DIR:-/tmp}"
LOG="$RUNTIME/jarvis-overlay.log"
STATE="$RUNTIME/jarvis-overlay.json"

# Match only the exact Quickshell overlay command line, so helper commands that
# merely mention the config path are never mistaken for the overlay.
PATTERN="^([^ ]*/)?qs .* -p $CONFIG$"

is_running() {
    pgrep -f -- "$PATTERN" >/dev/null 2>&1
}

# The overlay is a Wayland layer-shell client. When this script is invoked from
# a systemd user service the session's QT_QPA_PLATFORM is often not imported,
# and Qt falls back to xcb on a stale DISPLAY. Force Wayland unless the caller
# already chose a platform.
if [[ -z "${QT_QPA_PLATFORM:-}" ]]; then
    export QT_QPA_PLATFORM=wayland
fi

case "${1:-start}" in
    start)
        if is_running; then
            echo "Jarvis overlay is already running."
            exit 0
        fi
        mkdir -p "$RUNTIME"
        if [[ ! -f "$STATE" ]]; then
            printf '{"state":"idle","level":0.0,"role":"","text":"","updated":0}\n' >"$STATE"
        fi
        : >"$LOG"
        if ! qs -n -d --log-times -p "$CONFIG" >>"$LOG" 2>&1; then
            echo "Could not start the Jarvis overlay:" >&2
            tail -n 20 "$LOG" >&2 || true
            exit 1
        fi
        sleep 0.5
        if is_running; then
            echo "Jarvis overlay started."
        else
            echo "Jarvis overlay exited during startup:" >&2
            tail -n 30 "$LOG" >&2 || true
            exit 1
        fi
        ;;
    stop)
        if is_running; then
            pkill -f -- "$PATTERN" || true
            echo "Jarvis overlay stopped."
        else
            echo "Jarvis overlay is not running."
        fi
        ;;
    restart)
        "$0" stop
        sleep 0.2
        "$0" start
        ;;
    status)
        if is_running; then
            echo "Jarvis overlay is running."
            pgrep -af -- "$PATTERN"
        else
            echo "Jarvis overlay is not running."
            exit 1
        fi
        ;;
    *)
        echo "Usage: $0 {start|stop|restart|status}" >&2
        exit 2
        ;;
esac
