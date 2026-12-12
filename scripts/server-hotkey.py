#!/usr/bin/env python3
"""Global Copilot + Right Alt + Right Shift server-activation shortcut.

This listener lives outside the Jarvis backend so it can start the backend when
the backend is not running. It reads /dev/input directly (the user must be in
the ``input`` group) and launches ``scripts/start-server.sh`` when all three
keys are held in any order.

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
KEY_RIGHTALT = 100
KEY_F23 = 193          # Copilot key on this keyboard (XKB keycode 201)
KEY_ASSISTANT = 0x247  # alternate Copilot code exposed by some firmware
COPILOT_CODES = {KEY_F23, KEY_ASSISTANT}

EVENT = struct.Struct("llHHi")
EVENT_SIZE = EVENT.size
# Ignore duplicate chords when a keyboard exposes the same key on more than
# one event device, and avoid rapid retriggers while the chord is held.
DEBOUNCE = 1.0

ROOT = Path(__file__).resolve().parents[1]
START_SCRIPT = ROOT / "scripts" / "start-server.sh"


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


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    fds = open_devices()
    if not fds:
        log.error("no readable /dev/input/event* devices; is the user in the input group?")
        return 1

    log.info("listening for Copilot + Right Alt + Right Shift on %d input devices", len(fds))

    right_shift = False
    right_alt = False
    copilot = False
    fired = False
    last_fire = 0.0

    def maybe_activate() -> None:
        nonlocal fired, last_fire
        if fired or not (right_shift and right_alt and copilot):
            return
        fired = True
        now = time.monotonic()
        if now - last_fire < DEBOUNCE:
            return
        last_fire = now
        log.info("activation chord pressed; starting Jarvis server")
        try:
            subprocess.Popen(
                [str(START_SCRIPT)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            log.exception("could not launch %s", START_SCRIPT)

    try:
        while True:
            try:
                ready, _, _ = select.select(fds, [], [], 0.5)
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
                    elif code in COPILOT_CODES:
                        copilot = down
                    else:
                        continue

                    if down:
                        maybe_activate()
                    elif not (right_shift and right_alt and copilot):
                        # Allow the next deliberate chord once a key is released.
                        fired = False
    except KeyboardInterrupt:
        pass
    finally:
        close_devices(fds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
