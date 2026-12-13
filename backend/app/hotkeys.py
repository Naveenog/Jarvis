from __future__ import annotations

import asyncio
import logging
import os
import select
import struct
import threading
import time
from pathlib import Path
from typing import Awaitable, Callable

log = logging.getLogger("jarvis.hotkeys")

# Linux input constants. Reading evdev directly lets us tell the two Shift keys
# apart, which Hyprland's modifier matching cannot do.
EV_KEY = 1
KEY_RIGHTSHIFT = 54
KEY_RIGHTALT = 100
KEY_H = 35             # H, the overlay show/hide chord
KEY_F23 = 193          # the Copilot key on this keyboard (XKB keycode 201)
KEY_ASSISTANT = 0x247  # some keyboards/firmware expose the Copilot key as this
COPILOT_CODES = {KEY_F23, KEY_ASSISTANT}

# struct input_event on 64-bit Linux: timeval (two longs) + type + code + value.
EVENT = struct.Struct("llHHi")
EVENT_SIZE = EVENT.size
# Ignore duplicate combo events from keyboards that expose the same key on
# more than one event device.
COMBO_DEBOUNCE = 0.25


class HotkeyState:
    """Pure modifier/key state for the Copilot shortcuts.

    Copilot alone starts push-to-talk. Copilot + Right Shift toggles continuous
    conversation. Copilot + H toggles the desktop overlay. Right Alt is reserved
    for the external server start/stop chords (Copilot + Right Alt + Right
    Shift, plus Left Alt to stop), so while Right Alt is held the backend stays
    inert and cancels any PTT capture started by Copilot.
    """

    def __init__(self) -> None:
        self.right_shift = False
        self.right_alt = False
        self.copilot_down = False
        self.combo_used = False
        self.ptt_active = False
        # Set when Right Alt is pressed while Copilot is held. The activation
        # chord can arrive as Right Alt down/up before Right Shift is seen; keep
        # suppressing the continuous toggle until Copilot is released.
        self.activation_armed = False

    def feed(self, code: int, value: int) -> list[str]:
        """Return actions for one evdev key event.

        Values are 1 (press), 0 (release), and 2 (autorepeat, ignored).
        Actions are ``ptt_start``, ``ptt_stop``, ``ptt_cancel``, ``toggle``, and
        ``overlay_toggle``.
        """
        if value == 2:
            return []

        down = value == 1

        if code == KEY_RIGHTSHIFT:
            self.right_shift = down
            if down and self.copilot_down and (self.right_alt or self.activation_armed):
                # Part of the server start/stop chords. Do not toggle
                # continuous conversation or leave a PTT capture running.
                self.combo_used = True
                if self.ptt_active:
                    self.ptt_active = False
                    return ["ptt_cancel"]
                return []
            if down and self.copilot_down and not self.combo_used:
                self.combo_used = True
                actions: list[str] = []
                if self.ptt_active:
                    self.ptt_active = False
                    actions.append("ptt_cancel")
                actions.append("toggle")
                return actions
            return []

        if code == KEY_RIGHTALT:
            self.right_alt = down
            if down and self.copilot_down:
                # The start/stop chords use Right Alt; drop the PTT capture and
                # remember that this Copilot press belongs to a chord.
                self.activation_armed = True
                if self.ptt_active:
                    self.ptt_active = False
                    return ["ptt_cancel"]
            return []

        if code == KEY_H:
            if (
                down
                and self.copilot_down
                and not self.combo_used
                and not (self.right_alt or self.activation_armed)
            ):
                # H while Copilot is held hides/unhides the popup. Treat it like
                # the continuous chord: cancel the PTT capture so the key press
                # never reaches speech-to-text.
                self.combo_used = True
                actions = []
                if self.ptt_active:
                    self.ptt_active = False
                    actions.append("ptt_cancel")
                actions.append("overlay_toggle")
                return actions
            return []

        if code not in COPILOT_CODES:
            return []

        if down:
            if self.copilot_down:
                return []
            self.copilot_down = True
            self.combo_used = False
            self.activation_armed = self.right_alt
            if self.right_shift and self.right_alt:
                # Activation chord; the external hotkey daemon handles it.
                self.combo_used = True
                return []
            if self.right_shift:
                self.combo_used = True
                return ["toggle"]
            self.ptt_active = True
            return ["ptt_start"]

        if not self.copilot_down:
            return []
        self.copilot_down = False
        self.activation_armed = False
        if self.combo_used:
            self.combo_used = False
            self.ptt_active = False
            return []
        if self.ptt_active:
            self.ptt_active = False
            return ["ptt_stop"]
        return []


class Hotkeys:
    """Global Copilot-key listener for push-to-talk and continuous mode.

    Copilot alone: push-to-talk (press starts, release stops).
    Copilot + Right Shift: toggle continuous conversation.
    Copilot + H: show or hide the desktop overlay.

    The combo works in either order: Right Shift then Copilot, or Copilot then
    Right Shift. If a push-to-talk capture was already started by the Copilot
    press, it is cancelled without transcribing before the mode flips.
    Right Alt is reserved for the external server start/stop chords
    (Copilot + Right Alt + Right Shift, plus Left Alt to stop); it keeps the
    backend inert.

    It opens the input devices directly, so it only works when the user can read
    ``/dev/input/event*`` (usually the ``input`` group). Any failure is non-fatal
    and the rest of Jarvis keeps working.
    """

    def __init__(
        self,
        *,
        on_ptt_start: Callable[[], Awaitable[None]],
        on_ptt_stop: Callable[[], Awaitable[None]],
        on_ptt_cancel: Callable[[], Awaitable[None]],
        on_continuous_toggle: Callable[[], Awaitable[None]],
        on_overlay_toggle: Callable[[], Awaitable[None]],
    ) -> None:
        self.on_ptt_start = on_ptt_start
        self.on_ptt_stop = on_ptt_stop
        self.on_ptt_cancel = on_ptt_cancel
        self.on_continuous_toggle = on_continuous_toggle
        self.on_overlay_toggle = on_overlay_toggle
        self.loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._fds: list[int] = []
        self.error: str | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, loop: asyncio.AbstractEventLoop) -> bool:
        if self.running:
            return True
        self.loop = loop
        devices = self._open_devices()
        if not devices:
            self.error = "No readable /dev/input/event* devices"
            return False
        self._fds = devices
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-hotkeys", daemon=True)
        self._thread.start()
        self.error = None
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
        for fd in self._fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self._fds = []

    def _open_devices(self) -> list[int]:
        fds: list[int] = []
        for path in sorted(Path("/dev/input").glob("event*")):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            fds.append(fd)
        return fds

    def _emit(self, callback: Callable[[], Awaitable[None]]) -> None:
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(callback(), self.loop)

    def _run(self) -> None:
        state = HotkeyState()
        last_combo = 0.0

        def toggle_if_due() -> None:
            nonlocal last_combo
            now = time.monotonic()
            if now - last_combo < COMBO_DEBOUNCE:
                return
            last_combo = now
            log.info("Copilot + Right Shift pressed; toggling continuous")
            self._emit(self.on_continuous_toggle)

        while not self._stop.is_set():
            try:
                ready, _, _ = select.select(self._fds, [], [], 0.5)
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
                    if kind != EV_KEY:
                        continue
                    actions = state.feed(code, value)
                    if code == KEY_RIGHTSHIFT and value != 2:
                        log.debug("right shift %s", state.right_shift)
                    elif code == KEY_RIGHTALT and value != 2:
                        log.debug("right alt %s", state.right_alt)
                    for action in actions:
                        if action == "ptt_start":
                            log.info("Copilot pressed; push-to-talk")
                            self._emit(self.on_ptt_start)
                        elif action == "ptt_stop":
                            log.info("Copilot released; ending push-to-talk")
                            self._emit(self.on_ptt_stop)
                        elif action == "ptt_cancel":
                            log.info("Cancelling push-to-talk for a hotkey chord")
                            self._emit(self.on_ptt_cancel)
                        elif action == "toggle":
                            toggle_if_due()
                        elif action == "overlay_toggle":
                            log.info("Copilot + H pressed; toggling overlay")
                            self._emit(self.on_overlay_toggle)


hotkeys: Hotkeys | None = None
