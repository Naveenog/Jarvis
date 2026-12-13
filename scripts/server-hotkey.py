#!/usr/bin/env python3
"""Global Copilot + Right Alt + Right Shift start/stop shortcuts.

This listener lives outside the Jarvis backend so it can start the backend when
the backend is not running, and stop it when it is. It reads /dev/input directly
(the user must be in the ``input`` group) and launches ``scripts/start-server.sh``
when the three-key chord is held, or ``scripts/stop-server.sh`` when Left Alt is
added to it.

The start chord is a subset of the stop chord, so the start action is held for a
short grace period. Adding Left Alt during that window cancels the start and
stops Jarvis instead.

Kept separate from app/hotkeys.py on purpose: that listener is part of the
backend, so it cannot handle a shortcut whose job is to start the backend.
"""

from __future__ import annotations

import logging
import os
import select
import struct
import subprocess
import time
from pathlib import Path

log = logging.getLogger("jarvis.server_hotkey")

EV_KEY = 1
KEY_RIGHTSHIFT = 54
KEY_LEFTALT = 56
KEY_RIGHTALT = 100
KEY_F23 = 193          # Copilot key on this keyboard (XKB keycode 201)
KEY_ASSISTANT = 0x247  # alternate Copilot code exposed by some firmware
COPILOT_CODES = {KEY_F23, KEY_ASSISTANT}

EVENT = struct.Struct("llHHi")
EVENT_SIZE = EVENT.size
# Ignore duplicate chords when a keyboard exposes the same key on more than
# one event device, and avoid rapid retriggers while the chord is held.
DEBOUNCE = 1.0
# The start chord is a prefix of the stop chord. Give Left Alt a moment to
# arrive so a stop request cannot start the server first.
START_GRACE = 0.2

ROOT = Path(__file__).resolve().parents[1]
START_SCRIPT = ROOT / "scripts" / "start-server.sh"
STOP_SCRIPT = ROOT / "scripts" / "stop-server.sh"


def open_devices() -> list[int]:
    fds: list[int] = []
    for path in sorted(Path("/dev/input").glob("event*")):
        try:
            fds.append(os.open(path, os.O_RDONLY | os.O_NONBLOCK))
        except OSError:
            continue
    return fds


def close_devices(fds: list[int]) -> None:
    for fd in fds:
        try:
            os.close(fd)
        except OSError:
            pass


def launch(script: Path) -> None:
    try:
        subprocess.Popen(
            [str(script)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        log.exception("could not launch %s", script)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    fds = open_devices()
    if not fds:
        log.error("no readable /dev/input/event* devices; is the user in the input group?")
        return 1

    log.info(
        "listening for Copilot + Right Alt + Right Shift to start and "
        "Copilot + Right Alt + Right Shift + Left Alt to stop on %d input devices",
        len(fds),
    )

    right_shift = False
    right_alt = False
    left_alt = False
    copilot = False
    start_fired = False
    stop_fired = False
    last_start = 0.0
    last_stop = 0.0
    pending_start: float | None = None

    def three_keys_held() -> bool:
        return right_shift and right_alt and copilot

    def stop_keys_held() -> bool:
        return three_keys_held() and left_alt

    def schedule_start() -> None:
        nonlocal pending_start
        if start_fired or pending_start is not None:
            return
        if not three_keys_held() or left_alt:
            return
        pending_start = time.monotonic() + START_GRACE

    def fire_pending_start() -> None:
        nonlocal pending_start, start_fired, last_start
        if pending_start is None or time.monotonic() < pending_start:
            return
        pending_start = None
        if start_fired:
            return
        start_fired = True
        now = time.monotonic()
        if now - last_start < DEBOUNCE:
            return
        last_start = now
        log.info("start chord pressed; starting Jarvis server")
        launch(START_SCRIPT)

    def maybe_stop() -> None:
        nonlocal stop_fired, last_stop, pending_start
        if stop_fired or not stop_keys_held():
            return
        stop_fired = True
        # The stop chord begins with the start chord. Cancel a start that has
        # not fired yet.
        pending_start = None
        now = time.monotonic()
        if now - last_stop < DEBOUNCE:
            return
        last_stop = now
        log.info("stop chord pressed; stopping Jarvis server")
        launch(STOP_SCRIPT)

    try:
        while True:
            timeout = 0.5
            if pending_start is not None:
                timeout = max(0.0, min(timeout, pending_start - time.monotonic()))
            try:
                ready, _, _ = select.select(fds, [], [], timeout)
            except (OSError, ValueError):
                break
            for fd in ready:
                try:
                    data = os.read(fd, EVENT_SIZE * 64)
                except BlockingIOError:
                    continue
                except OSError:
                    continue
                for offset in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
                    _sec, _usec, kind, code, value = EVENT.unpack_from(data, offset)
                    if kind != EV_KEY or value == 2:
                        continue
                    down = value == 1

                    if code == KEY_RIGHTSHIFT:
                        right_shift = down
                    elif code == KEY_RIGHTALT:
                        right_alt = down
                    elif code == KEY_LEFTALT:
                        left_alt = down
                    elif code in COPILOT_CODES:
                        copilot = down
                    else:
                        continue

                    if down:
                        maybe_stop()
                        schedule_start()
                    else:
                        if not three_keys_held():
                            # Allow the next deliberate start once a key is
                            # released. A pending start still fires after the
                            # grace period, so a quick tap works.
                            start_fired = False
                        if not stop_keys_held():
                            stop_fired = False
            fire_pending_start()
    except KeyboardInterrupt:
        pass
    finally:
        close_devices(fds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
