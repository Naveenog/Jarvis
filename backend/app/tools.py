from __future__ import annotations

import asyncio
import csv
import json
import os
import random
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import datetime
from difflib import unified_diff
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote, quote_plus

from .access import access, display_path
from .db import db, expand_track_entries
from .documents import plan_named_document, save_document
from .overlay import overlay

HOME = Path.home()
BLOCKED_COMMAND = re.compile(
    r"(^|\s)(sudo|su|mkfs|fdisk|parted|shutdown|reboot|poweroff|halt|passwd)(\s|$)"
    r"|rm\s+-[a-z]*r[a-z]*f?\s+/(\s|$)"
    r"|rm\s+-[a-z]*f[a-z]*r?\s+/(\s|$)"
    r"|dd\s+if=|>\s*/dev/sd|chmod\s+-R\s+777\s+/"
    r"|(curl|wget)[^|]*\|\s*(ba)?sh",
    re.IGNORECASE,
)
APP_ALIASES = {
    "chrome": "google-chrome-stable",
    "google chrome": "google-chrome-stable",
    "chromium": "chromium",
    "firefox": "firefox",
    "brave": "brave",
    "zen": "zen-browser",
    "zen browser": "zen-browser",
    "terminal": "kitty",
    "kitty": "kitty",
    "code": "code",
    "vscode": "code",
    "vs code": "code",
    "spotify": "spotify",
    "discord": "discord",
    "telegram": "telegram-desktop",
    "steam": "steam",
    "obsidian": "obsidian",
    "files": "nautilus",
    "file manager": "nautilus",
    "browser": "brave",
    "web browser": "brave",
    "default browser": "brave",
}
MPV_SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "jarvis-mpv.sock"
# mpv does not speak MPRIS on its own. The desktop bar (Quickshell/ii) reads
# MPRIS, so load the small mpv-mpris plugin when it is available. The first path
# is the user-level copy Jarvis installs without needing root; the second is the
# Arch package path when the user has installed extra/mpv-mpris system-wide.
MPV_MPRIS_PLUGINS = (
    Path.home() / ".local/lib/jarvis/mpv-mpris/mpris.so",
    Path("/usr/lib/mpv-mpris/mpris.so"),
)
MEDIA_MONITOR: asyncio.Task | None = None
MEDIA_QUEUE_TASK: asyncio.Task | None = None
MEDIA_ACTIVE = False
MEDIA_PLAYLIST_NAME = ""
MEDIA_LAST_QUERY = ""
MEDIA_LAST_TITLE = ""
MEDIA_LAST_AUDIO_ONLY = True
MEDIA_START_HOOK: Callable[[], Awaitable[None]] | None = None
MEDIA_IDLE_HOOK: Callable[[], Awaitable[None]] | None = None
BROWSER_CLASSES = {
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "firefox",
    "brave-browser",
    "brave",
    "zen",
    "zen-browser",
}
# Jarvis always opens web content in Brave unless the user explicitly asks for
# another browser through open_app. Keep the fallbacks for distro packaging.
BRAVE_COMMANDS = ("brave", "brave-browser", "brave-browser-stable")
YOUTUBE_MUSIC_WORDS = re.compile(r"\b(song|music|audio|track|playlist|album|remix)\b", re.IGNORECASE)
YOUTUBE_VIDEO_WORDS = re.compile(
    r"\b(video|movie|film|trailer|teaser|episode|watch|documentary)\b",
    re.IGNORECASE,
)
YOUTUBE_AUDIO_ONLY_WORDS = re.compile(
    r"\b(audio[ -]?only|only audio|just audio|music only)\b",
    re.IGNORECASE,
)
YOUTUBE_COLLECTION_WORDS = re.compile(
    r"\b(?:all\s+(?:the\s+)?songs|songs\s+from|soundtracks?|album|"
    r"one\s+by\s+one|movie\s+songs)\b",
    re.IGNORECASE,
)


def safe_path(raw: str, write: bool = False, kind: str | None = None) -> Path:
    return access.safe_path(raw, write=write, kind=kind)


def _as_bool(value, default: bool = False) -> bool:
    """Coerce model/tool arguments that may arrive as strings.

    LLMs occasionally emit ``"false"`` (a non-empty string, therefore truthy)
    instead of the JSON boolean ``false``. Treat common textual forms as their
    real boolean value.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"", "0", "false", "no", "off", "video", "visible"}:
            return False
        if text in {"1", "true", "yes", "on", "audio", "audio-only", "audioonly"}:
            return True
        return True
    return bool(value)


def _youtube_audio_only(query: str, raw: object) -> bool:
    """Decide whether a YouTube request should use an audio-only mpv window.

    Jarvis is primarily a music/voice assistant, so a plain search with no
    explicit video words defaults to audio. The old behaviour defaulted to a
    visible video window, which is why a song request could suddenly show a
    large mpv window on top of the desktop.
    """
    if raw is None:
        audio_only = not bool(YOUTUBE_VIDEO_WORDS.search(query))
    else:
        audio_only = _as_bool(raw)
    # Models sometimes mark a movie or a music video as audio-only. Explicit
    # "audio only" wins; otherwise words like video/movie/trailer force a
    # visible player window.
    if YOUTUBE_AUDIO_ONLY_WORDS.search(query):
        audio_only = True
    elif YOUTUBE_VIDEO_WORDS.search(query):
        audio_only = False
    return audio_only


def _unified_diff(path: Path, before: str, after: str, limit: int = 20000) -> str:
    diff = "\n".join(
        unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile=f"{path} (before)",
            tofile=f"{path} (after)",
            lineterm="",
        )
    )
    if len(diff) > limit:
        return diff[:limit] + "\n… (diff truncated)"
    return diff


async def _run(args: list[str], timeout: float = 20, cwd: Path | None = None) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd) if cwd else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", f"Timed out after {timeout:.0f}s"
    return (
        proc.returncode or 0,
        out.decode("utf-8", "replace").strip(),
        err.decode("utf-8", "replace").strip(),
    )


def _spawn(args: list[str]) -> None:
    subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )


def _browser_binary() -> str | None:
    """Return the Brave executable Jarvis should use for web content."""
    for name in BRAVE_COMMANDS:
        binary = shutil.which(name)
        if binary:
            return binary
    return None


def _open_in_browser(target: str) -> str:
    """Open a URL or local web file in Brave, falling back to xdg-open."""
    brave = _browser_binary()
    if brave:
        _spawn([brave, target])
        return "Brave"
    _spawn(["xdg-open", target])
    return "the default browser"


def _mpv_mpris_plugin() -> Path | None:
    for path in MPV_MPRIS_PLUGINS:
        if path.is_file():
            return path
    return None


def _mpv_process_has_mpris() -> bool:
    """Check whether the mpv owning our IPC socket was started with MPRIS."""
    plugin = _mpv_mpris_plugin()
    if plugin is None:
        return False
    socket_arg = str(MPV_SOCKET)
    plugin_arg = str(plugin)
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        cmdline = raw.replace(b"\0", b" ").decode("utf-8", "replace")
        if "mpv" not in cmdline or socket_arg not in cmdline:
            continue
        return plugin_arg in cmdline or "mpris" in cmdline.lower()
    return False


def _mpv_processes() -> list[tuple[int, bool]]:
    """Return ``(pid, audio_only)`` for Jarvis mpv processes still alive."""
    socket_arg = f"--input-ipc-server={MPV_SOCKET}"
    found: list[tuple[int, bool]] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        parts = raw.replace(b"\0", b" ").decode("utf-8", "replace").split()
        if not any("mpv" in part for part in parts[:2]):
            continue
        if socket_arg not in parts:
            continue
        audio_only = any(part in {"--no-video", "--vid=no", "--vo=null"} for part in parts)
        found.append((int(entry.name), audio_only))
    return found


def _mpv_process_audio_only() -> bool:
    """Check whether the newest Jarvis mpv was started with ``--no-video``.

    mpv keeps its startup flags for its whole lifetime, so a session that was
    launched for music cannot show a video later. The caller restarts it when
    the requested mode changes.
    """
    processes = _mpv_processes()
    if not processes:
        return False
    # Choose the newest process: a previous player may still be closing while
    # the replacement has already bound the socket.
    return max(processes, key=lambda item: item[0])[1]


async def _stop_mpv_processes(timeout: float = 3.0) -> None:
    """Quit every Jarvis mpv process, escalating if one refuses to exit.

    ``keep-open=yes`` can keep a window alive briefly after the IPC socket
    disappears. Waiting for the process itself prevents a second mpv from
    starting while the old audio-only window is still on screen.
    """
    if not _mpv_processes():
        return
    _mpv_command(["quit"])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _mpv_processes():
            return
        await asyncio.sleep(0.05)
    for pid, _ in _mpv_processes():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if not _mpv_processes():
            return
        await asyncio.sleep(0.05)
    for pid, _ in _mpv_processes():
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    await asyncio.sleep(0.1)


def _media_job_id() -> str:
    return f"media-{int(time.time() * 1000)}"


def last_media_query() -> str:
    """The last successful media search, used for "play that again" follow-ups."""
    return MEDIA_LAST_QUERY


def media_is_active() -> bool:
    """True while Jarvis owns a playing or paused mpv session."""
    return MEDIA_ACTIVE


def media_status() -> str:
    """Describe the real mpv state instead of guessing from chat history."""
    global MEDIA_ACTIVE, MEDIA_PLAYLIST_NAME, MEDIA_LAST_TITLE
    if not _mpv_processes():
        if MEDIA_ACTIVE:
            MEDIA_ACTIVE = False
            MEDIA_PLAYLIST_NAME = ""
        return "Nothing is playing right now."
    snapshot = _mpv_get_many(
        (
            "idle-active",
            "media-title",
            "filename",
            "pause",
            "eof-reached",
            "time-pos",
            "duration",
        )
    )
    if not snapshot:
        return "The media player is running, but I couldn't read its status."
    title = str(
        snapshot.get("media-title")
        or snapshot.get("filename")
        or MEDIA_LAST_TITLE
        or "the current track"
    )
    if snapshot.get("eof-reached") is True:
        return f"'{title}' has finished playing."
    if snapshot.get("pause") is True:
        note = ""
        if MEDIA_PLAYLIST_NAME:
            note = f" from playlist '{MEDIA_PLAYLIST_NAME}'"
        return f"'{title}'{note} is paused."
    position = snapshot.get("time-pos")
    duration = snapshot.get("duration")
    if isinstance(position, (int, float)) and isinstance(duration, (int, float)) and duration > 0:
        minutes = int(position // 60)
        seconds = int(position % 60)
        total_minutes = int(duration // 60)
        total_seconds = int(duration % 60)
        progress = (
            f" It is at {minutes}:{seconds:02d} of {total_minutes}:{total_seconds:02d}."
        )
    elif position is None:
        progress = " It has loaded but has not started playing yet."
    else:
        progress = ""
    volume = _master_volume()
    volume_note = ""
    if volume == 0:
        volume_note = " The system volume is muted or set to zero."
    return f"'{title}' is playing.{progress}{volume_note}"


def set_media_hooks(
    *,
    on_start: Callable[[], Awaitable[None]] | None = None,
    on_idle: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """Register voice hooks without making tools.py import main.py."""
    global MEDIA_START_HOOK, MEDIA_IDLE_HOOK
    MEDIA_START_HOOK = on_start
    MEDIA_IDLE_HOOK = on_idle


async def _run_media_hook(hook: Callable[[], Awaitable[None]] | None) -> None:
    if hook is None:
        return
    try:
        await hook()
    except Exception:
        # Media must keep working even if a voice hook is temporarily unhappy.
        return


def _media_job_current(job_id: str) -> bool:
    return MEDIA_ACTIVE and str((overlay.job_snapshot() or {}).get("id") or "") == job_id


async def _begin_media(job_id: str) -> None:
    """Mark media active before the monitor starts and silence the mic."""
    global MEDIA_ACTIVE
    MEDIA_ACTIVE = True
    _cancel_media_queue()
    await _run_media_hook(MEDIA_START_HOOK)


async def _complete_media(job_id: str, title: str = "Playback finished") -> None:
    global MEDIA_ACTIVE, MEDIA_PLAYLIST_NAME
    job = overlay.job_snapshot() or {}
    if str(job.get("id") or "") != job_id:
        # A newer media request already took over; do not clear its state.
        return
    MEDIA_ACTIVE = False
    MEDIA_PLAYLIST_NAME = ""
    _cancel_media_queue()
    overlay.finish_job("done", job_id=job_id, title=title)
    await _run_media_hook(MEDIA_IDLE_HOOK)


def _cancel_media_queue() -> None:
    global MEDIA_QUEUE_TASK
    if MEDIA_QUEUE_TASK and not MEDIA_QUEUE_TASK.done():
        MEDIA_QUEUE_TASK.cancel()
    MEDIA_QUEUE_TASK = None


async def _monitor_media(job_id: str) -> None:
    """Keep the overlay's now-playing card in sync with the mpv instance."""
    global MEDIA_PLAYLIST_NAME
    properties = (
        "idle-active",
        "media-title",
        "filename",
        "pause",
        "eof-reached",
        "time-pos",
        "duration",
        "playlist-pos",
        "playlist-count",
    )
    try:
        while True:
            await asyncio.sleep(1.0)
            # Batch the property reads in one worker thread. The old code made
            # seven blocking socket calls on the event loop every second, which
            # could stall voice/UI work while a stream was buffering.
            snapshot = await asyncio.to_thread(_mpv_get_many, properties)
            if not snapshot:
                # A socket timeout while mpv is buffering is not the end of
                # playback. Only finish when the Jarvis mpv process is gone.
                if await asyncio.to_thread(_mpv_processes):
                    continue
                await _complete_media(job_id)
                return
            idle = snapshot.get("idle-active")
            if idle is True:
                await _complete_media(job_id)
                return
            # mpv pauses on the final EOF instead of going idle. Treat that as
            # the end of playback so the media job (and continuous listening)
            # does not stay suspended forever.
            if snapshot.get("eof-reached") is True and snapshot.get("pause") is True:
                await _complete_media(job_id)
                return
            title = (
                snapshot.get("media-title")
                or snapshot.get("filename")
                or "Media"
            )
            paused = bool(snapshot.get("pause"))
            position = snapshot.get("time-pos")
            duration = snapshot.get("duration")
            playlist_pos = snapshot.get("playlist-pos")
            playlist_count = snapshot.get("playlist-count")
            detail = str(title)
            if (
                isinstance(playlist_pos, int)
                and isinstance(playlist_count, int)
                and playlist_count > 1
                and playlist_pos >= 0
            ):
                detail = f"{detail} ({playlist_pos + 1}/{playlist_count})"
            progress = None
            if isinstance(position, (int, float)) and isinstance(duration, (int, float)) and duration > 0:
                progress = max(0.0, min(1.0, float(position) / float(duration)))
            if paused:
                card_title = "Paused"
            elif MEDIA_PLAYLIST_NAME:
                card_title = f"Playing {MEDIA_PLAYLIST_NAME}"
            else:
                card_title = "Now playing"
            overlay.update_job(
                job_id=job_id,
                title=card_title,
                detail=detail,
                status="paused" if paused else "playing",
                progress=progress,
            )
    except asyncio.CancelledError:
        raise
    except Exception:
        # The overlay is a best-effort display; never break playback for it.
        await _complete_media(job_id)


def _start_media_monitor(job_id: str) -> None:
    global MEDIA_MONITOR
    if MEDIA_MONITOR and not MEDIA_MONITOR.done():
        MEDIA_MONITOR.cancel()
    MEDIA_MONITOR = asyncio.create_task(_monitor_media(job_id))


def _stop_media_monitor() -> None:
    global MEDIA_MONITOR
    if MEDIA_MONITOR and not MEDIA_MONITOR.done():
        MEDIA_MONITOR.cancel()
    MEDIA_MONITOR = None


def _mpv_command(command: list) -> str | None:
    """Send one command to the Jarvis mpv instance.

    Returns ``"ok"`` on success, an error string on failure, and ``None`` when
    no Jarvis mpv socket is listening. Using the IPC socket avoids depending on
    an MPRIS plugin and works even when the player window is unfocused.
    """
    if not MPV_SOCKET.exists():
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2.0)
            sock.connect(str(MPV_SOCKET))
            sock.sendall(
                (json.dumps({"command": command, "request_id": 7}) + "\n").encode("utf-8")
            )
            stream = sock.makefile("rb")
            for _ in range(30):
                line = stream.readline()
                if not line:
                    return "mpv closed the connection"
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if message.get("request_id") != 7:
                    continue  # Event message such as "playback-restart"
                if message.get("error") == "success":
                    return "ok"
                return str(message.get("error") or "mpv rejected the command")
    except (ConnectionRefusedError, FileNotFoundError):
        # mpv exited but left its socket behind. Remove it so the next play
        # starts a fresh instance instead of repeatedly failing to connect.
        try:
            MPV_SOCKET.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    except (OSError, TimeoutError) as exc:
        return str(exc) or "mpv is not responding"
    return "mpv did not answer"


def _mpv_get(name: str):
    """Read one mpv property, or None when the player/socket is unavailable."""
    if not MPV_SOCKET.exists():
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2.0)
            sock.connect(str(MPV_SOCKET))
            sock.sendall(
                (json.dumps({"command": ["get_property", name], "request_id": 8}) + "\n").encode(
                    "utf-8"
                )
            )
            stream = sock.makefile("rb")
            for _ in range(30):
                line = stream.readline()
                if not line:
                    return None
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if message.get("request_id") != 8:
                    continue
                if message.get("error") == "success":
                    return message.get("data")
                return None
    except (ConnectionRefusedError, FileNotFoundError):
        try:
            MPV_SOCKET.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    except (OSError, TimeoutError):
        return None


def _mpv_get_many(names: tuple[str, ...] | list[str]) -> dict[str, Any]:
    """Read several mpv properties over one socket connection.

    Returns an empty dict when no responsive Jarvis mpv is available. Missing
    properties are returned as ``None`` so callers can still use the rest of
    the snapshot.
    """
    if not MPV_SOCKET.exists():
        return {}
    pending = {100 + index: name for index, name in enumerate(names)}
    result: dict[str, Any] = {}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2.0)
            sock.connect(str(MPV_SOCKET))
            for request_id, name in pending.items():
                sock.sendall(
                    (
                        json.dumps(
                            {
                                "command": ["get_property", name],
                                "request_id": request_id,
                            }
                        )
                        + "\n"
                    ).encode("utf-8")
                )
            stream = sock.makefile("rb")
            while pending:
                line = stream.readline()
                if not line:
                    break
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                request_id = message.get("request_id")
                if request_id not in pending:
                    continue
                name = pending.pop(request_id)
                if message.get("error") == "success":
                    result[name] = message.get("data")
                else:
                    result[name] = None
    except (ConnectionRefusedError, FileNotFoundError):
        try:
            MPV_SOCKET.unlink(missing_ok=True)
        except OSError:
            pass
        return {}
    except (OSError, TimeoutError):
        return result
    return result


def _mpv_available() -> bool:
    return _mpv_get("pause") is not None


async def _mpv_ready() -> bool:
    """Wait until mpv has a real file loaded rather than a dead socket."""
    for _ in range(60):
        if await asyncio.to_thread(_mpv_get, "idle-active") is False:
            return True
        if await asyncio.to_thread(_mpv_get, "path"):
            return True
        await asyncio.sleep(0.1)
    return False


async def _mpv_playback_confirmed(timeout: float = 10.0) -> bool:
    """Wait for real playback, not just a loaded file or a live socket.

    ``_mpv_ready`` returns as soon as mpv has accepted a URL. YouTube streams
    can still die while extracting or buffering after that point, which made
    Jarvis say "playing" when nothing was audible. Require a positive
    ``time-pos`` and a live mpv process before reporting success.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not await asyncio.to_thread(_mpv_processes):
            return False
        snapshot = await asyncio.to_thread(
            _mpv_get_many,
            (
                "idle-active",
                "pause",
                "eof-reached",
                "time-pos",
                "core-idle",
                "media-title",
            ),
        )
        if snapshot:
            if snapshot.get("idle-active") is True:
                return False
            if snapshot.get("eof-reached") is True:
                return False
            if snapshot.get("pause") is True:
                return False
            position = snapshot.get("time-pos")
            if isinstance(position, (int, float)) and position > 0:
                return True
        await asyncio.sleep(0.25)
    return False


async def _resolve_youtube_ids(query: str, limit: int = 1) -> list[str]:
    """Resolve a search to one or more YouTube video ids."""
    if not shutil.which("yt-dlp"):
        return []
    limit = max(1, min(int(limit), 10))
    code, out, _ = await _run(
        [
            "yt-dlp",
            "--no-warnings",
            "--skip-download",
            "--print",
            "%(id)s",
            f"ytsearch{limit}:{query}",
        ],
        timeout=35,
    )
    if code != 0:
        return []
    ids: list[str] = []
    for line in out.splitlines():
        candidate = line.strip()
        if re.fullmatch(r"[\w-]{6,}", candidate) and candidate not in ids:
            ids.append(candidate)
    return ids


async def _ensure_mpv(url: str, audio_only: bool) -> bool:
    """Reuse the running Jarvis mpv, or spawn one with a stable IPC socket.

    Old Jarvis sessions were started before the MPRIS plugin existed. If such a
    session is still alive, restart it once so desktop media widgets can see the
    playback instead of silently falling back to the browser.
    """
    if not shutil.which("mpv"):
        return False
    plugin = _mpv_mpris_plugin()
    if await asyncio.to_thread(_mpv_available):
        current_audio_only = _mpv_process_audio_only()
        # The startup flags live for the whole mpv process. Restart when the
        # user switches between audio-only and video, otherwise a session that
        # was launched for music will keep playing video sound with no picture.
        needs_restart = (
            (plugin is not None and not _mpv_process_has_mpris())
            or current_audio_only != audio_only
        )
        if not needs_restart:
            # ``loadfile ... replace`` only replaces the current entry. Without
            # clearing first, an old playlist can keep playing its previous
            # song while the new request looks queued. Clear the queue and start
            # the requested item explicitly.
            cleared = await asyncio.to_thread(_mpv_command, ["playlist-clear"])
            loaded = None
            if cleared == "ok":
                # ``playlist-clear`` keeps the currently playing entry, so
                # replace that entry as well. Appending would leave the old
                # song at position 0 and play it again.
                loaded = await asyncio.to_thread(
                    _mpv_command, ["loadfile", url, "replace"]
                )
            if loaded == "ok":
                await asyncio.to_thread(
                    _mpv_command, ["set_property", "pause", False]
                )
                if await _mpv_ready():
                    return True
        # A failed replace must not leave the old player running invisibly.
        await _stop_mpv_processes()
        MPV_SOCKET.unlink(missing_ok=True)
    try:
        MPV_SOCKET.unlink(missing_ok=True)
    except OSError:
        pass
    args = ["mpv", f"--input-ipc-server={MPV_SOCKET}"]
    if plugin is not None:
        args.append(f"--script={plugin}")
    args += [
        "--no-terminal",
        "--really-quiet",
        "--title=Jarvis Media",
        "--cache=yes",
    ]
    if audio_only:
        args += ["--no-video", "--ytdl-format=bestaudio/best"]
    else:
        args += ["--force-window=yes"]
    args.append(url)
    _spawn(args)
    for _ in range(40):
        await asyncio.sleep(0.1)
        if await asyncio.to_thread(_mpv_available):
            return await _mpv_ready()
    return False


async def _browser_media(action: str) -> str | None:
    """Fallback for YouTube in a browser: focus it and send its shortcut."""
    replies = {
        "play": "space",
        "pause": "space",
        "play-pause": "space",
        "toggle": "space",
        "stop": "space",
        "next": "shift+n",
        "previous": "shift+p",
        "prev": "shift+p",
    }
    key = replies.get(action)
    if not key or not shutil.which("wtype"):
        return None
    try:
        code, out, _ = await _run(["hyprctl", "activewindow", "-j"], timeout=3)
        window = json.loads(out) if code == 0 and out else {}
        cls = str(window.get("class") or "").lower()
        if cls not in BROWSER_CLASSES:
            code, out, _ = await _run(["hyprctl", "clients", "-j"], timeout=3)
            clients = json.loads(out) if code == 0 and out else []
            window = next(
                (
                    c
                    for c in clients
                    if c.get("mapped") is not False
                    and str(c.get("class") or "").lower() in BROWSER_CLASSES
                ),
                None,
            )
            if not window:
                return None
            address = window.get("address")
            if address:
                await _run(
                    ["hyprctl", "dispatch", "focuswindow", f"address:{address}"], timeout=3
                )
                await asyncio.sleep(0.18)
        args = ["wtype"]
        if key.startswith("shift+"):
            args += ["-M", "shift", "-k", key.split("+", 1)[1], "-m", "shift"]
        else:
            args += ["-k", key]
        proc = await asyncio.create_subprocess_exec(
            *args, stderr=asyncio.subprocess.PIPE
        )
        _, err = await proc.communicate()
        return f"Media: {action} (browser)." if proc.returncode == 0 else f"Browser key failed: {err.decode()}"
    except Exception:
        return None


def _desktop_index() -> dict[str, tuple[str, str]]:
    """name (lowercase) -> (desktop id, Exec)"""
    found: dict[str, tuple[str, str]] = {}
    dirs = [
        HOME / ".local/share/applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
    ]
    for directory in dirs:
        if not directory.exists():
            continue
        for file in directory.glob("*.desktop"):
            try:
                name = exec_line = ""
                hidden = False
                for line in file.read_text(errors="ignore").splitlines():
                    if line.startswith("Name=") and not name:
                        name = line[5:].strip()
                    elif line.startswith("Exec=") and not exec_line:
                        exec_line = line[5:].strip()
                    elif line.startswith("NoDisplay=true"):
                        hidden = True
                if name and exec_line and not hidden:
                    found.setdefault(name.lower(), (file.stem, exec_line))
            except Exception:
                continue
    return found


def _master_volume() -> int | None:
    try:
        result = subprocess.run(
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        match = re.search(r"([\d.]+)", result.stdout)
        if match:
            value = int(float(match.group(1)) * 100)
            return 0 if "[MUTED]" in result.stdout else value
    except Exception:
        pass
    return None


async def _ensure_audio_audible() -> str:
    """Make sure a new media request is actually audible.

    A muted PipeWire sink is the most common reason playback "works" (mpv and
    MPRIS show Playing) while the user hears nothing. Starting a track is an
    explicit request for sound, so clear the mute and lift a zero volume to a
    sane level. Return a short note for the tool result.
    """
    if not shutil.which("wpctl"):
        return ""
    code, out, _ = await _run(
        ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=5
    )
    if code != 0:
        return ""
    muted = "[MUTED]" in out.upper()
    match = re.search(r"Volume:\s*([\d.]+)", out)
    volume = float(match.group(1)) if match else None
    changed = False
    if muted:
        code, _, _ = await _run(
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"], timeout=5
        )
        changed = changed or code == 0
    if volume is not None and volume <= 0.001:
        code, _, _ = await _run(
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "0.30"], timeout=5
        )
        changed = changed or code == 0
    return " I also unmuted the system audio." if changed else ""


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------


async def tool_open_app(args: dict) -> str:
    query = (args.get("name") or "").strip()
    if not query:
        raise ValueError("name is required")
    key = query.lower()
    if key in APP_ALIASES and shutil.which(APP_ALIASES[key]):
        _spawn([APP_ALIASES[key]])
        return f"Opened {query}."
    apps = _desktop_index()
    if key in apps:
        _spawn(["gtk-launch", apps[key][0]])
        return f"Opened {query}."
    matches = [name for name in apps if key in name]
    if matches:
        _spawn(["gtk-launch", apps[matches[0]][0]])
        return f"Opened {matches[0]}."
    binary = shutil.which(query)
    if binary:
        _spawn([binary])
        return f"Started {binary}."
    suggestions = ", ".join(sorted(apps)[:8])
    return f"I couldn't find an app called '{query}'. Installed examples: {suggestions}"


async def tool_open_url(args: dict) -> str:
    url = (args.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        raise ValueError("Only http(s) URLs are allowed")
    browser = _open_in_browser(url)
    return f"Opened {url} in {browser}."


def _html_text(fragment: str) -> str:
    import html as html_mod

    fragment = re.sub(r"<!--.*?-->", "", fragment, flags=re.S)
    fragment = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html_mod.unescape(fragment)).strip()


def _clean_result_url(raw: str) -> str:
    raw = re.sub(r"\s*[›>]\s*", "/", raw)
    raw = raw.replace(" ", "")
    if raw.startswith("//"):
        raw = "https:" + raw
    return raw


def _query_tokens(query: str) -> list[str]:
    return [w for w in re.findall(r"[\w'-]+", query.lower()) if len(w) > 2]


def _parse_brave(html: str, query: str) -> list[str]:
    tokens = _query_tokens(query)
    positions = [m.start() for m in re.finditer(r'class="title search-snippet-title', html)]
    results: list[str] = []
    for pos in positions:
        anchor_start = html.rfind("<a ", 0, pos)
        anchor_end = html.find("</a>", pos)
        if anchor_start == -1 or anchor_end == -1:
            continue
        block = html[anchor_start:anchor_end]
        urls = re.findall(r'class="snippet-url[^"]*"[^>]*>(.*?)</cite>', block, re.S)
        url = _clean_result_url(_html_text(urls[-1])) if urls else ""
        tag = html[pos : html.find(">", pos) + 1]
        match = re.search(r'title="([^"]*)"', tag)
        title = _html_text(match.group(1)) if match else ""
        snippet = ""
        snippet_start = html.find('class="content desktop-default-regular', anchor_end)
        if snippet_start != -1:
            s = html.find(">", snippet_start) + 1
            e = html.find("</div>", s)
            snippet = _html_text(html[s:e])
        if not title or not url:
            continue
        haystack = f"{title} {url} {snippet}".lower()
        if tokens and not any(token in haystack for token in tokens):
            continue
        results.append(f"{len(results) + 1}. {title}\n{url}\n{snippet[:400]}")
        if len(results) >= 5:
            break
    return results


async def tool_web_search(args: dict) -> str:
    query = (args.get("query") or "").strip()
    if not query:
        raise ValueError("query is required")
    url = "https://search.brave.com/search?q=" + quote_plus(query) + "&source=web"
    last_error = "no response"
    for attempt in range(2):
        code, out, err = await _run(
            [
                "curl",
                "-sL",
                "--compressed",
                "--max-time",
                "15",
                "-A",
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "-H",
                "Accept-Language: en-US,en;q=0.9",
                url,
            ],
            timeout=20,
        )
        if code == 0 and out:
            results = _parse_brave(out, query)
            if results:
                return "\n\n".join(results)
            last_error = "no matching results"
        else:
            last_error = err or f"curl exit {code}"
        if attempt == 0:
            await asyncio.sleep(1.2)
    return f"Web search failed ({last_error}). Try again or phrase the query differently."


async def tool_list_windows(args: dict) -> str:
    code, out, err = await _run(["hyprctl", "clients", "-j"])
    if code != 0:
        return f"Could not list windows: {err}"
    try:
        clients = json.loads(out)
    except json.JSONDecodeError:
        return "Could not parse window list."
    lines = []
    for c in clients:
        if c.get("mapped") is False:
            continue
        title = c.get("title") or "(untitled)"
        cls = c.get("class") or c.get("initialClass") or "?"
        workspace = (c.get("workspace") or {}).get("name", "?")
        lines.append(f"- {title} [{cls}] on workspace {workspace}")
    return "\n".join(lines[:25]) if lines else "No windows open."


async def tool_focus_window(args: dict) -> str:
    title = (args.get("title") or "").strip()
    if not title:
        raise ValueError("title is required")
    code, out, err = await _run(["hyprctl", "dispatch", "focuswindow", f"title:{title}"])
    if "ok" in out.lower() or code == 0:
        return f"Focused {title}."
    code, out, err = await _run(["hyprctl", "dispatch", "focuswindow", f"class:{title}"])
    return f"Focused {title}." if code == 0 else f"Could not focus '{title}'."


async def tool_search_files(args: dict) -> str:
    query = (args.get("query") or "").strip().lower()
    raw_path = (args.get("path") or "").strip()
    limit = int(args.get("limit") or 30)
    roots: list[Path] = []
    if raw_path:
        try:
            roots = [safe_path(raw_path, kind="dir")]
        except Exception:
            # Maybe the user passed a name; try locating it.
            matches = access.locate(raw_path, kind="dir", limit=5)
            roots = [m for m in matches if access.is_allowed(m, write=False)]
            if not roots:
                raise
    else:
        roots = access._search_roots()


    all_files: list[str] = []
    seen: set[str] = set()
    for root in roots:
        def scan_root(root=root):
            if shutil.which("rg"):
                proc = subprocess.run(
                    [
                        "rg",
                        "--files",
                        "--hidden",
                        "--max-depth",
                        "7",
                        "-g",
                        "!node_modules",
                        "-g",
                        "!.git",
                        "-g",
                        "!.cache",
                        "-g",
                        "!.venv",
                        "-g",
                        "!models",
                        "-g",
                        "!Android",
                        "-g",
                        "!*.so",
                    ],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=25,
                )
                files = proc.stdout.splitlines()
            else:
                files = []
                for base, dirs, names in os.walk(root):
                    dirs[:] = [d for d in dirs if d not in {".git", "node_modules", ".cache", ".venv", "venv", "__pycache__"}]
                    if base.count(os.sep) - str(root).count(os.sep) > 6:
                        dirs[:] = []
                        continue
                    for name in names:
                        files.append(os.path.relpath(os.path.join(base, name), root))
            if query:
                files = [f for f in files if query in f.lower()]
            return [str(root / f) for f in files[:limit]]

        try:
            found = await asyncio.to_thread(scan_root)
        except subprocess.TimeoutExpired:
            all_files.append(f"(timed out searching {root})")
            continue
        for item in found:
            if item in seen:
                continue
            seen.add(item)
            all_files.append(item)
            if len(all_files) >= limit:
                break
        if len(all_files) >= limit:
            break

    if not all_files:
        where = ", ".join(str(r) for r in roots[:4])
        return f"No files matching '{query}' under {where}."
    return "\n".join(f"- {f}" for f in all_files[:limit])


async def tool_read_file(args: dict) -> str:
    path = safe_path(args.get("path") or "", kind="file")
    if not path.exists():
        return f"{path} does not exist."
    if path.is_dir():
        return f"{path} is a directory. Use list_dir."
    max_chars = int(args.get("max_chars") or 12000)
    data = path.read_text(errors="replace")
    await access.file_event("read", path, f"{len(data)} characters")
    return data[:max_chars] + ("\n… (truncated)" if len(data) > max_chars else "")


async def tool_write_file(args: dict) -> str:
    path = safe_path(args.get("path") or "", write=True)
    content = args.get("content")
    if content is None:
        raise ValueError("content is required")
    text = str(content)
    before = ""
    existed = path.exists()
    try:
        if path.is_file() and path.stat().st_size <= 1_500_000:
            before = path.read_text(errors="replace")
    except OSError:
        before = ""
    path.parent.mkdir(parents=True, exist_ok=True)
    access.record_undo(path, existed, before)
    path.write_text(text)
    diff = _unified_diff(path, before, text)
    await access.file_event("write", path, f"{len(text)} characters", diff=diff)
    return f"Wrote {len(text)} characters to {path}."


async def tool_edit_file(args: dict) -> str:
    path = safe_path(args.get("path") or "", write=True, kind="file")
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist.")
    if path.is_dir():
        raise IsADirectoryError(f"{path} is a directory.")
    old_string = args.get("old_string")
    if old_string is None:
        raise ValueError("old_string is required")
    if "new_string" not in args:
        raise ValueError("new_string is required")
    old = str(old_string)
    new = str(args.get("new_string") or "")
    if not old:
        raise ValueError("old_string must not be empty")
    before = path.read_text(errors="replace")
    count = before.count(old)
    if count == 0:
        raise ValueError("old_string was not found in the file")
    replace_all = args.get("replace_all") is True or str(args.get("replace_all") or "").lower() in {
        "1",
        "true",
        "yes",
    }
    if count > 1 and not replace_all:
        raise ValueError(f"old_string occurs {count} times; make it unique or set replace_all=true")
    after = before.replace(old, new) if replace_all else before.replace(old, new, 1)
    access.record_undo(path, True, before)
    path.write_text(after)
    diff = _unified_diff(path, before, after)
    replacements = count if replace_all else 1
    await access.file_event(
        "edit", path, f"{replacements} replacement(s)", diff=diff
    )
    return f"Edited {path} ({replacements} replacement(s))."


async def tool_list_dir(args: dict) -> str:
    path = safe_path(args.get("path") or "~", kind="dir")
    if not path.is_dir():
        return f"{path} is not a directory."
    entries = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    lines = []
    for entry in entries[:100]:
        suffix = "/" if entry.is_dir() else ""
        try:
            size = entry.stat().st_size if entry.is_file() else 0
        except OSError:
            size = 0
        lines.append(f"- {entry.name}{suffix}" + (f" ({size} bytes)" if size else ""))
    return "\n".join(lines) or f"{path} is empty."


async def tool_clipboard(args: dict) -> str:
    action = args.get("action") or "get"
    if action == "get":
        code, out, err = await _run(["wl-paste", "-n"], timeout=5)
        return out if code == 0 else f"Clipboard unavailable: {err}"
    text = str(args.get("text") or "")
    proc = await asyncio.create_subprocess_exec(
        "wl-copy", stdin=asyncio.subprocess.PIPE
    )
    await proc.communicate(text.encode())
    return "Copied to clipboard."


async def tool_set_volume(args: dict) -> str:
    mute = args.get("mute")
    if mute is True:
        await _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"])
        return "Muted."
    if mute is False:
        await _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"])
    percent = args.get("percent")
    if percent is not None:
        percent = max(0, min(150, int(percent)))
        code, out, err = await _run(
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{percent}%"]
        )
        if code != 0:
            return f"Could not set volume: {err}"
        return f"Volume set to {percent}%."
    current = _master_volume()
    return f"Volume is {current}%." if current is not None else "Could not read volume."


async def tool_play_youtube(args: dict) -> str:
    global MEDIA_PLAYLIST_NAME, MEDIA_LAST_QUERY, MEDIA_LAST_TITLE, MEDIA_LAST_AUDIO_ONLY
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("query is required")
    if _track_is_banned(query, _never_play_keys()):
        return f"'{query}' is in your Never Play list, so I didn't play it."
    audio_note = await _ensure_audio_audible()
    audio_only = _youtube_audio_only(query, args.get("audio_only"))
    try:
        count = int(args.get("count") or 1)
    except (TypeError, ValueError):
        count = 1
    count = max(1, min(count, 10))
    if YOUTUBE_COLLECTION_WORDS.search(query):
        count = max(count, 5)

    urls: list[str] = []
    if re.match(r"^https?://", query):
        url = query
        if shutil.which("yt-dlp") and re.search(r"(youtube\.com|youtu\.be)", query, re.I):
            code, out, err = await _run(
                [
                    "yt-dlp",
                    "--no-warnings",
                    "--skip-download",
                    "--print",
                    "%(id)s",
                    query,
                ],
                timeout=30,
            )
            video_id = out.splitlines()[0].strip() if code == 0 and out else ""
            if re.fullmatch(r"[\w-]{6,}", video_id):
                url = f"https://www.youtube.com/watch?v={video_id}"
            else:
                detail = (err or out or "").strip().splitlines()
                message = detail[-1] if detail else "the video is unavailable"
                return f"I couldn't play that YouTube link: {message}"
        urls = [url]
    else:
        # Resolve a few candidates for a single request so a dead first result
        # can be skipped, and the requested number for a collection.
        search_limit = count if count > 1 else 3
        ids = await _resolve_youtube_ids(query, limit=search_limit)
        urls = [f"https://www.youtube.com/watch?v={video_id}" for video_id in ids]

    if not urls:
        search_url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        browser = _open_in_browser(search_url)
        return (
            f"I couldn't resolve '{query}' to a video, so I opened the YouTube "
            f"search results in {browser}."
        )

    _cancel_media_queue()
    attempts = urls[:count] if count > 1 else urls[:3]
    played_url = ""
    for candidate in attempts:
        if await _ensure_mpv(candidate, audio_only):
            if await _mpv_playback_confirmed():
                played_url = candidate
                break
        # A candidate that loaded but never produced audio must not leave a
        # silent mpv process behind while the UI says "playing".
        await _stop_mpv_processes()
        try:
            MPV_SOCKET.unlink(missing_ok=True)
        except OSError:
            pass

    if not played_url:
        target = urls[0]
        browser = _open_in_browser(target)
        return (
            f"I couldn't start playback for '{query}'. I opened the best match "
            f"in {browser} instead."
        )

    MEDIA_PLAYLIST_NAME = ""
    kind = "audio" if audio_only else "video"
    job_id = _media_job_id()
    title = str(await asyncio.to_thread(_mpv_get, "media-title") or query)
    MEDIA_LAST_QUERY = query
    MEDIA_LAST_TITLE = title
    MEDIA_LAST_AUDIO_ONLY = audio_only
    overlay.set_job(
        job_id=job_id,
        kind="media",
        title="Now playing",
        detail=title,
        status="playing",
        progress=0.0,
    )
    await _begin_media(job_id)
    _start_media_monitor(job_id)
    queued = urls[1:count] if count > 1 else []
    if queued:
        _start_url_queue(job_id, queued)
        return (
            f"Playing '{query}' on YouTube ({kind}). Queued {len(queued)} more "
            f"track(s). Use media_control to pause, skip, or stop.{audio_note}"
        )
    return (
        f"Playing '{query}' on YouTube ({kind}). Use media_control to pause, "
        f"play, skip, or stop.{audio_note}"
    )


async def tool_media_status(args: dict) -> str:
    return media_status()


async def tool_media_control(args: dict) -> str:
    action = (args.get("action") or "play-pause").lower()
    if action in {"mute", "unmute"}:
        code, _, err = await _run(
            [
                "wpctl",
                "set-mute",
                "@DEFAULT_AUDIO_SINK@",
                "1" if action == "mute" else "0",
            ]
        )
        return "Muted." if code == 0 and action == "mute" else (
            "Unmuted." if code == 0 else f"Could not {action}: {err}"
        )
    mapping = {
        "play": "play",
        "pause": "pause",
        "play-pause": "play-pause",
        "toggle": "play-pause",
        "next": "next",
        "previous": "previous",
        "prev": "previous",
        "stop": "stop",
    }
    command = mapping.get(action)
    if not command:
        raise ValueError(f"Unknown media action '{action}'")

    mpv_commands = {
        "play": ["set_property", "pause", False],
        "pause": ["set_property", "pause", True],
        "play-pause": ["cycle", "pause"],
        "next": ["playlist-next"],
        "previous": ["playlist-prev"],
        "stop": ["stop"],
    }
    mpv_result = await asyncio.to_thread(_mpv_command, mpv_commands[command])
    if mpv_result == "ok":
        global MEDIA_PLAYLIST_NAME
        global MEDIA_ACTIVE
        job = overlay.job_snapshot() or {}
        if command == "stop":
            MEDIA_ACTIVE = False
            MEDIA_PLAYLIST_NAME = ""
            _cancel_media_queue()
            _stop_media_monitor()
            if job.get("kind") == "media":
                overlay.finish_job(
                    "stopped",
                    job_id=str(job.get("id") or ""),
                    title="Playback stopped",
                    detail=str(job.get("detail") or ""),
                )
        elif job.get("kind") == "media" and job.get("id"):
            # Restart the monitor so a paused card updates immediately.
            _start_media_monitor(str(job["id"]))
        return f"Media: {command}."

    if shutil.which("playerctl"):
        code, out, err = await _run(["playerctl", command], timeout=5)
        if code == 0:
            if command == "stop":
                MEDIA_ACTIVE = False
                MEDIA_PLAYLIST_NAME = ""
                _cancel_media_queue()
                _stop_media_monitor()
                job = overlay.job_snapshot() or {}
                if job.get("kind") == "media":
                    overlay.finish_job(
                        "stopped",
                        job_id=str(job.get("id") or ""),
                        title="Playback stopped",
                        detail=str(job.get("detail") or ""),
                    )
            return f"Media: {command}."

    browser_result = await _browser_media(command)
    if browser_result:
        return browser_result
    detail = f" ({mpv_result})" if mpv_result and mpv_result != "ok" else ""
    return (
        f"No controllable media player is active{detail}. Ask me to play the YouTube song "
        "first, or open a player that supports MPRIS."
    )


async def tool_brightness(args: dict) -> str:
    percent = int(args.get("percent") or 0)
    percent = max(1, min(100, percent))
    code, out, err = await _run(["brightnessctl", "set", f"{percent}%"])
    return f"Brightness set to {percent}%." if code == 0 else f"Could not set brightness: {err}"


async def tool_screenshot(args: dict) -> str:
    pictures = Path.home() / "Pictures"
    pictures.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    raw = args.get("path")
    path = safe_path(raw, write=True) if raw else pictures / f"jarvis-{stamp}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    code, out, err = await _run(["grim", str(path)], timeout=15)
    if code != 0:
        return f"Screenshot failed: {err}"
    await _run(["notify-send", "Jarvis", f"Screenshot saved to {path}"], timeout=5)
    return f"Screenshot saved to {path}."


async def tool_notify(args: dict) -> str:
    title = args.get("title") or "Jarvis"
    message = args.get("message") or ""
    await _run(["notify-send", str(title), str(message)], timeout=5)
    return "Notification sent."


async def tool_type_text(args: dict) -> str:
    text = str(args.get("text") or "")
    if not text:
        raise ValueError("text is required")
    proc = await asyncio.create_subprocess_exec(
        "wtype", "-", stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate(text.encode())
    return "Typed the text." if proc.returncode == 0 else f"Typing failed: {err.decode()}"


async def tool_press_keys(args: dict) -> str:
    combo = (args.get("combo") or "").strip()
    if not combo:
        raise ValueError("combo is required")
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("combo is required")
    aliases = {
        "enter": "Return",
        "return": "Return",
        "esc": "Escape",
        "escape": "Escape",
        "tab": "Tab",
        "space": "space",
        "backspace": "BackSpace",
        "delete": "Delete",
        "up": "Up",
        "down": "Down",
        "left": "Left",
        "right": "Right",
    }
    mods = []
    key = aliases.get(parts[-1].lower(), parts[-1])
    for part in parts[:-1]:
        mod = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "super": "super", "win": "super"}.get(part.lower())
        if not mod:
            raise ValueError(f"Unknown modifier '{part}'")
        mods.append(mod)
    args_list = ["wtype"]
    for mod in mods:
        args_list += ["-M", mod]
    args_list += ["-k", key]
    for mod in reversed(mods):
        args_list += ["-m", mod]
    proc = await asyncio.create_subprocess_exec(
        *args_list, stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate()
    return f"Pressed {combo}." if proc.returncode == 0 else f"Key press failed: {err.decode()}"


async def tool_lock_screen(args: dict) -> str:
    _spawn(["hyprlock"])
    return "Screen locked."


async def tool_run_command(args: dict) -> str:
    command = str(args.get("command") or "").strip()
    if not command:
        raise ValueError("command is required")
    if BLOCKED_COMMAND.search(command):
        raise PermissionError("Blocked: that command is on the safety denylist.")
    cwd = safe_path(args.get("cwd") or "~") if args.get("cwd") else HOME
    proc = await asyncio.create_subprocess_shell(
        command,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=90)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return "Command timed out after 90s."
    text = out.decode("utf-8", "replace").strip()
    return f"exit {proc.returncode}\n{text[-4000:]}" if text else f"exit {proc.returncode} (no output)"


async def tool_remember(args: dict) -> str:
    fact = str(args.get("fact") or "").strip()
    if not fact:
        raise ValueError("fact is required")
    db.add_fact(fact)
    return f"Remembered: {fact}"


async def tool_recall(args: dict) -> str:
    query = str(args.get("query") or "").strip()
    facts = db.search_facts(query)
    return "\n".join(f"- {f}" for f in facts) if facts else "I don't have anything stored about that."



async def tool_undo_file_change(args: dict) -> str:
    return await access.undo_last()

async def tool_system_info(args: dict) -> str:
    now = datetime.now()
    parts = [f"Time: {now.strftime('%A, %d %B %Y, %I:%M %p')}"]
    code, out, _ = await _run(["uptime", "-p"], timeout=3)
    if code == 0:
        parts.append(f"Uptime: {out}")
    battery = Path("/sys/class/power_supply/BAT0/capacity")
    if battery.exists():
        parts.append(f"Battery: {battery.read_text().strip()}%")
    volume = _master_volume()
    if volume is not None:
        parts.append(f"Volume: {volume}%")
    code, out, _ = await _run(["hyprctl", "activewindow", "-j"], timeout=3)
    if code == 0:
        try:
            win = json.loads(out)
            if win.get("title"):
                parts.append(f"Active window: {win['title']} [{win.get('class', '?')}]")
        except json.JSONDecodeError:
            pass
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Playlists
# ---------------------------------------------------------------------------

AUDIO_EXTENSIONS = {
    ".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".webm", ".wma",
    ".mkv", ".mp4", ".m4v",
}


def _track_text(item: Any) -> str:
    """Turn one track entry into a playable query or path."""
    if isinstance(item, dict):
        artist = str(item.get("artist") or item.get("by") or "").strip()
        for key in ("query", "url", "path", "name", "title", "song"):
            value = item.get(key)
            if value is None or str(value).strip() == "":
                continue
            text = str(value).strip()
            if artist and key in {"name", "title", "song"}:
                return f"{text} {artist}"
            return text
        return ""
    return str(item).strip().strip("\"'")


_PLACEHOLDER_TRACK = re.compile(
    r"(?i)^(?:"
    r"(?:other|more|remaining|rest|additional)\s+(?:tracks?|songs?)(?:\s+to\s+add)?"
    r"|(?:tracks?|songs?)\s+to\s+add"
    r"|etc\.?"
    r"|\.\.\."
    r")$"
)


def _track_list(value: Any) -> list[str]:
    """Accept arrays, JSON-encoded arrays, objects, or comma/newline text.

    Some local models emit ``tracks`` as a JSON string even though the schema
    says array. Parsing that here prevents ``[{"name": ...}]`` from becoming
    four comma-split pseudo-tracks.
    """
    parsed: Any = value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        if raw[:1] in {"[", "{"}:
            try:
                parsed = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                parsed = value
        else:
            parsed = value

    if isinstance(parsed, dict):
        nested = parsed.get("tracks")
        if isinstance(nested, list):
            parsed = nested
        else:
            text = _track_text(parsed)
            return [text] if text else []

    if isinstance(parsed, list):
        items = parsed
    elif isinstance(parsed, str):
        items = re.split(r"\n|;", parsed)
        if len(items) == 1:
            items = parsed.split(",")
    else:
        return []

    out: list[str] = []
    for item in items:
        text = _track_text(item)
        for clean in expand_track_entries(text):
            if clean and not _PLACEHOLDER_TRACK.match(clean):
                out.append(clean)
    return out


def _track_key(value: Any) -> str:
    """Normalize a track/query for duplicate and Never Play comparisons."""
    return " ".join(re.findall(r"[^\W_]+", str(value or "").casefold()))


def _never_play_keys() -> list[str]:
    """Return normalized tracks from the user's Never Play playlist(s)."""
    keys: list[str] = []
    for playlist in db.list_playlists():
        name_key = _track_key(playlist.get("name"))
        if name_key not in {
            "never play",
            "neverplay",
            "do not play",
            "dont play",
            "banned",
        }:
            continue
        for track in playlist.get("tracks") or []:
            key = _track_key(track)
            if key:
                keys.append(key)
    return keys


def _track_is_banned(track: str, banned_keys: list[str]) -> bool:
    """Match exact titles and title/artist variants without banning one word."""
    key = _track_key(track)
    if not key:
        return False
    words = set(key.split())
    for banned in banned_keys:
        if key == banned:
            return True
        banned_words = set(banned.split())
        if len(banned_words) >= 2 and banned_words.issubset(words):
            return True
        if len(words) >= 2 and words.issubset(banned_words):
            return True
    return False


def _playlist_playback_tracks(playlist: dict) -> tuple[list[str], int, int, int]:
    """Return playable tracks plus placeholder/banned/duplicate skip counts."""
    raw = [
        part
        for track in (playlist.get("tracks") or [])
        for part in expand_track_entries(track)
        if part
    ]
    valid = [track for track in raw if not _PLACEHOLDER_TRACK.match(track)]
    banned_keys = _never_play_keys()
    allowed = [track for track in valid if not _track_is_banned(track, banned_keys)]
    unique: list[str] = []
    seen: set[str] = set()
    for track in allowed:
        key = _track_key(track)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        unique.append(track)
    return (
        unique,
        len(raw) - len(valid),
        len(valid) - len(allowed),
        len(allowed) - len(unique),
    )


def _local_track(track: str) -> Path | None:
    raw = Path(track).expanduser()
    candidates: list[Path] = []
    if raw.is_absolute() or raw.exists():
        candidates.append(raw)
    else:
        bases: list[Path] = []
        active = access.active_project()
        if active:
            bases.append(Path(active))
        bases.extend([Path.cwd(), HOME / "Music", HOME / "Downloads", HOME])
        for base in bases:
            candidate = base / raw
            if candidate.exists():
                candidates.append(candidate)
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_file():
            continue
        if resolved.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        if access.is_allowed(resolved, write=False):
            return resolved
    return None


async def _resolve_playlist_track(track: str) -> str | None:
    track = str(track or "").strip()
    if not track:
        return None
    local = _local_track(track)
    if local is not None:
        return str(local)
    if re.match(r"^https?://", track):
        if re.search(r"(youtube\.com|youtu\.be)", track, re.I) and shutil.which("yt-dlp"):
            code, out, _ = await _run(
                ["yt-dlp", "--no-warnings", "--skip-download", "--print", "%(id)s", track],
                timeout=30,
            )
            video_id = out.splitlines()[0].strip() if code == 0 and out else ""
            return f"https://www.youtube.com/watch?v={video_id}" if re.fullmatch(r"[\w-]{6,}", video_id) else None
        return track
    if not shutil.which("yt-dlp"):
        return None
    code, out, _ = await _run(
        ["yt-dlp", "--no-warnings", "--skip-download", "--print", "%(id)s", f"ytsearch1:{track}"],
        timeout=35,
    )
    video_id = out.splitlines()[0].strip() if code == 0 and out else ""
    if re.fullmatch(r"[\w-]{6,}", video_id):
        return f"https://www.youtube.com/watch?v={video_id}"
    return None


def _playlist_line(playlist: dict, limit: int = 6) -> str:
    tracks = [
        str(track)
        for track in (playlist.get("tracks") or [])
        if not _PLACEHOLDER_TRACK.match(str(track))
    ]
    sample = ", ".join(str(track) for track in tracks[:limit])
    if len(tracks) > limit:
        sample += f", … (+{len(tracks) - limit} more)"
    return f"- {playlist['name']} ({len(tracks)} track{'s' if len(tracks) != 1 else ''})" + (
        f": {sample}" if sample else ""
    )


def _playlist_not_found(name: str) -> str:
    matches = db.find_playlists(name, limit=5)
    if len(matches) == 1:
        return (
            f"I couldn't quite match '{name}'. Did you mean "
            f"'{matches[0]['name']}'?"
        )
    if matches:
        names = ", ".join(f"'{item['name']}'" for item in matches)
        return (
            f"I found more than one playlist that could match '{name}': {names}. "
            "Which one did you mean?"
        )
    names = ", ".join(item["name"] for item in db.list_playlists()) or "none"
    return f"No playlist named '{name}'. Available playlists: {names}."


async def tool_create_playlist(args: dict) -> str:
    name = " ".join(str(args.get("name") or "").split())
    if not name:
        raise ValueError("playlist name is required")
    tracks = _track_list(args.get("tracks"))
    playlist = db.create_playlist(name, tracks)
    if tracks:
        return f"Saved playlist '{playlist['name']}' with {len(playlist['tracks'])} track(s)."
    return f"Created empty playlist '{playlist['name']}'."


async def tool_add_to_playlist(args: dict) -> str:
    name = " ".join(str(args.get("name") or "").split())
    if not name:
        raise ValueError("playlist name is required")
    tracks = _track_list(args.get("tracks"))
    if not tracks:
        raise ValueError("at least one track is required")
    playlist = db.add_playlist_tracks(name, tracks)
    return (
        f"Added {len(tracks)} track(s) to '{playlist['name']}'. "
        f"It now has {len(playlist['tracks'])} track(s)."
    )


async def tool_list_playlists(args: dict) -> str:
    playlists = db.list_playlists()
    if not playlists:
        return "There are no playlists yet."
    return "\n".join(_playlist_line(playlist) for playlist in playlists)


async def tool_delete_playlist(args: dict) -> str:
    name = " ".join(str(args.get("name") or "").split())
    if not name:
        raise ValueError("playlist name is required")
    removed = db.delete_playlist(name)
    if removed is None:
        return _playlist_not_found(name)
    return f"Deleted playlist '{removed['name']}' ({len(removed['tracks'])} track(s))."


async def _queue_playlist_tracks(
    job_id: str, tracks: list[str], known: dict[int, str] | None = None
) -> None:
    """Resolve and append later playlist tracks without blocking the reply."""
    chunk_size = 4
    known = known or {}
    try:
        for start in range(0, len(tracks), chunk_size):
            if not _media_job_current(job_id):
                return
            chunk = tracks[start : start + chunk_size]
            urls: list[str | None] = [
                known.get(start + offset) for offset in range(len(chunk))
            ]
            missing = [offset for offset, url in enumerate(urls) if not url]
            if missing:
                results = await asyncio.gather(
                    *(_resolve_playlist_track(chunk[offset]) for offset in missing),
                    return_exceptions=True,
                )
                for offset, item in zip(missing, results):
                    if isinstance(item, str) and item:
                        urls[offset] = item
            if not _media_job_current(job_id):
                return
            for item in urls:
                if not _media_job_current(job_id):
                    return
                if not item:
                    continue
                await asyncio.to_thread(
                    _mpv_command, ["loadfile", item, "append-play"]
                )
                await asyncio.sleep(0.04)
    except asyncio.CancelledError:
        raise
    except Exception:
        # A playlist queue is best-effort; the first track is already playing.
        return


async def _queue_media_urls(job_id: str, urls: list[str]) -> None:
    """Append already-resolved URLs to the current mpv playlist."""
    try:
        for url in urls:
            if not _media_job_current(job_id):
                return
            await asyncio.to_thread(
                _mpv_command, ["loadfile", url, "append-play"]
            )
            await asyncio.sleep(0.04)
    except asyncio.CancelledError:
        raise
    except Exception:
        # The first track is already playing; queuing is best effort.
        return


def _start_url_queue(job_id: str, urls: list[str]) -> None:
    global MEDIA_QUEUE_TASK
    _cancel_media_queue()
    if urls:
        MEDIA_QUEUE_TASK = asyncio.create_task(_queue_media_urls(job_id, urls))


def _start_playlist_queue(
    job_id: str, tracks: list[str], known: dict[int, str] | None = None
) -> None:
    global MEDIA_QUEUE_TASK
    _cancel_media_queue()
    if tracks:
        MEDIA_QUEUE_TASK = asyncio.create_task(
            _queue_playlist_tracks(job_id, tracks, known)
        )


async def tool_play_playlist(args: dict) -> str:
    global MEDIA_PLAYLIST_NAME
    name = " ".join(str(args.get("name") or "").split())
    if not name:
        raise ValueError("playlist name is required")
    playlist = db.get_playlist(name)
    if playlist is None:
        return _playlist_not_found(name)
    tracks, placeholders, banned, duplicates = _playlist_playback_tracks(playlist)
    if not tracks:
        if banned:
            return (
                f"Playlist '{playlist['name']}' only contains tracks on your "
                "Never Play list, so I didn't play it."
            )
        return f"Playlist '{playlist['name']}' has no playable tracks. Add songs first."
    tracks = tracks[:50]
    if _as_bool(args.get("shuffle"), False):
        random.shuffle(tracks)
    audio_note = await _ensure_audio_audible()

    audio_only = _as_bool(args.get("audio_only"), True)

    # Resolve the first few tracks concurrently, then start the first one that
    # actually plays. Sequential resolution made a broken first result stall
    # the whole playlist, and a loaded-but-dead stream was reported as playing.
    results = await asyncio.gather(
        *(_resolve_playlist_track(track) for track in tracks[:5]),
        return_exceptions=True,
    )
    candidates = [
        (index, item)
        for index, item in enumerate(results)
        if isinstance(item, str) and item
    ]
    if not candidates:
        return (
            f"I couldn't resolve the first tracks in '{playlist['name']}'. "
            "Check that yt-dlp is installed and the track names are specific."
        )

    first_url: str | None = None
    first_index = 0
    _cancel_media_queue()
    for index, candidate in candidates:
        if await _ensure_mpv(candidate, audio_only) and await _mpv_playback_confirmed():
            first_url = candidate
            first_index = index
            break
        await _stop_mpv_processes()
        try:
            MPV_SOCKET.unlink(missing_ok=True)
        except OSError:
            pass
    if not first_url:
        return "I resolved the playlist but couldn't start playback."
    resolved = {
        index: item
        for index, item in enumerate(results)
        if isinstance(item, str) and item
    }

    MEDIA_PLAYLIST_NAME = playlist["name"]
    job_id = _media_job_id()
    overlay.set_job(
        job_id=job_id,
        kind="media",
        title=f"Playing {playlist['name']}",
        detail=f"{len(tracks)} track(s)",
        status="playing",
        progress=0.0,
    )
    await _begin_media(job_id)
    _start_media_monitor(job_id)
    remaining = tracks[first_index + 1 :]
    known = {
        index - first_index - 1: item
        for index, item in resolved.items()
        if index > first_index
    }
    _start_playlist_queue(job_id, remaining, known)

    message = f"Playing playlist '{playlist['name']}'."
    if remaining:
        message += f" Queuing {len(remaining)} more track(s)."
    message += " Use media_control to pause, skip, or stop."
    if placeholders:
        message += f" I removed {placeholders} placeholder track(s)."
    if banned:
        message += f" I skipped {banned} track(s) on your Never Play list."
    if duplicates:
        message += f" I skipped {duplicates} duplicate track(s)."
    message += audio_note
    return message


# ---------------------------------------------------------------------------
# Research / documents
# ---------------------------------------------------------------------------


async def tool_fetch_url(args: dict) -> str:
    from .research import fetch_url

    url = str(args.get("url") or "").strip()
    if not url:
        raise ValueError("url is required")
    max_chars = max(500, min(20000, int(args.get("max_chars") or 6000)))
    page = await fetch_url(url, max_chars=max_chars)
    title = str(page.get("title") or "").strip()
    text = str(page.get("text") or "").strip()
    error = str(page.get("error") or "").strip()
    header = f"{title}\n{page.get('url')}" if title else str(page.get("url") or url)
    if error and not text:
        return f"Could not read {url}: {error}"
    suffix = f"\n\n(Note: {error})" if error else ""
    return f"{header}\n\n{text}{suffix}"


async def tool_research_report(args: dict) -> str:
    from .research import get_research_service, is_local_data_request

    topic = " ".join(str(args.get("topic") or "").split())
    if not topic:
        raise ValueError("topic is required")
    # Do not turn a local file/database into a web-research query.
    if (
        is_local_data_request(topic)
        or Path(topic).expanduser().exists()
        or re.search(
            r"(?i)\.(?:csv|tsv|jsonl?|sqlite3?|db|xlsx?|ods|parquet)\b", topic
        )
    ):
        return (
            "That topic points to a local file or dataset. Use read_data or "
            "query_sqlite to inspect it, then create_document for any report. "
            "Do not use web research for local data."
        )
    service = get_research_service()
    if service is None:
        return "The research service is not available yet."
    fmt = str(args.get("format") or "docx")
    path = str(args.get("path") or "").strip() or None
    max_sources = max(1, min(8, int(args.get("max_sources") or 5)))
    job = overlay.job_snapshot() or {}
    result = await service.run(
        topic,
        fmt=fmt,
        path=path,
        max_sources=max_sources,
        job_id=str(job.get("id") or "") or None,
    )
    message = f"Research report saved to {display_path(result.final_path)}."
    if result.export_error and result.plan.format in {"docx", "pdf", "odt", "rtf"}:
        message += (
            f" The {result.plan.format.upper()} export failed, so the Markdown source is at "
            f"{display_path(result.plan.source_path)}. {result.export_error}"
        )
    if result.summary:
        message += "\n" + result.summary
    if result.sources:
        message += f"\nSources used: {len(result.sources)}."
    return message


async def tool_create_document(args: dict) -> str:
    title = " ".join(str(args.get("title") or "").split()) or "Document"
    content = str(args.get("content") or "")
    if not content.strip():
        raise ValueError("content is required")
    fmt = str(args.get("format") or "docx")
    path = str(args.get("path") or "").strip() or None
    plan = plan_named_document(title, fmt=fmt, path=path)
    hub = getattr(access, "hub", None)
    if hub is not None:
        await hub.broadcast(plan.start_payload())
        chunk_size = 4000
        for index in range(0, len(content), chunk_size):
            await hub.broadcast(
                {
                    "type": "document_token",
                    "id": plan.id,
                    "text": content[index : index + chunk_size],
                }
            )
    exported, error = await save_document(plan, content)
    final = exported or plan.source_path
    if hub is not None:
        await hub.broadcast(
            {
                "type": "document_done",
                "id": plan.id,
                "content": content,
                "path": str(plan.source_path),
                "display": display_path(plan.source_path),
                "final_path": str(final),
                "final_display": display_path(final),
                "format": plan.format,
                "exported": exported is not None and exported != plan.source_path,
                "note": plan.note,
                "error": error,
            }
        )
    message = f"Saved {plan.title} to {display_path(final)}."
    if error:
        message += f" {error}"
    return message


# ---------------------------------------------------------------------------
# Local data
# ---------------------------------------------------------------------------


def _clip(text: str, limit: int = 14000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n… (truncated)"


def _read_docx(path: Path) -> str:
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml")
    root = ET.fromstring(xml)
    paragraphs: list[str] = []
    for paragraph in root.iter(f"{namespace}p"):
        text = "".join(
            node.text or "" for node in paragraph.iter(f"{namespace}t")
        ).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


async def _read_spreadsheet(path: Path) -> tuple[str, str]:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return "", "LibreOffice is not installed, so I can't read spreadsheets."
    try:
        with tempfile.TemporaryDirectory(prefix="jarvis-data-", dir="/tmp") as tmpdir:
            proc = await asyncio.create_subprocess_exec(
                soffice,
                "--headless",
                "-env:UserInstallation=file:///tmp/jarvis-libreoffice",
                "--convert-to",
                "csv",
                "--outdir",
                tmpdir,
                str(path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(), timeout=90)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return "", "Spreadsheet conversion timed out."
            produced = Path(tmpdir) / f"{path.stem}.csv"
            if produced.exists():
                return produced.read_text(encoding="utf-8", errors="replace"), ""
            detail = (err or out).decode("utf-8", "replace").strip()
            return "", f"Spreadsheet conversion failed{(': ' + detail[-300:]) if detail else '.'}"
    except Exception as exc:
        return "", f"Spreadsheet conversion failed: {exc}"


def _csv_preview(path: Path, limit: int) -> str:
    # ``utf-8-sig`` keeps a BOM out of the first column name.
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        sample = handle.read(8192)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        except csv.Error:
            dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
        reader = csv.reader(handle, dialect)
        rows: list[list[str]] = []
        for index, row in enumerate(reader):
            rows.append([str(cell) for cell in row])
            # Read one extra data row so we can say whether more exist.
            if index > limit:
                break
    if not rows:
        return "The file is empty."
    header = rows[0]
    body = rows[1:]
    more = len(body) > limit
    body = body[:limit]
    lines = ["\t|\t".join(cell[:200] for cell in header)]
    for row in body:
        lines.append("\t|\t".join(cell[:200] for cell in row))
    note = f"\n… (showing at most {limit} data rows)" if more else ""
    return (
        f"Columns ({len(header)}): {', '.join(header)}\n"
        f"Showing {len(body)} data row(s){note}\n\n" + "\n".join(lines)
    )


def _sqlite_uri(path: Path) -> str:
    return f"file:{quote(str(path))}?mode=ro"


def _sqlite_overview(path: Path) -> str:
    conn = sqlite3.connect(_sqlite_uri(path), uri=True)
    try:
        conn.row_factory = sqlite3.Row
        tables = [
            str(row["name"])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        lines = [f"SQLite database: {path}", f"Tables ({len(tables)}):"]
        for table in tables[:80]:
            quoted = table.replace('"', '""')
            try:
                count = conn.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()[0]
                lines.append(f"- {table}: {count} row(s)")
            except sqlite3.Error:
                lines.append(f"- {table}")
        lines.append("Use query_sqlite with a SELECT statement to inspect the data.")
        return "\n".join(lines)
    finally:
        conn.close()


async def tool_read_data(args: dict) -> str:
    from .research import extract_html_text, profile_local_data

    path = safe_path(args.get("path") or "", kind="file")
    if not path.exists():
        return f"{path} does not exist."
    if path.is_dir():
        return f"{path} is a directory. Use list_dir."
    limit = max(1, min(500, int(args.get("limit") or 50)))
    suffix = path.suffix.lower()
    try:
        if suffix in {".csv", ".tsv"}:
            text = _csv_preview(path, limit)
        elif suffix == ".json":
            raw = path.read_text(encoding="utf-8", errors="replace")
            data = json.loads(raw)
            if isinstance(data, list):
                text = (
                    f"JSON array with {len(data)} item(s); showing up to {limit}.\n\n"
                    + json.dumps(data[:limit], indent=2, ensure_ascii=False)
                )
            elif isinstance(data, dict):
                text = (
                    f"JSON object with {len(data)} key(s): {', '.join(str(k) for k in list(data)[:40])}\n\n"
                    + json.dumps(data, indent=2, ensure_ascii=False)
                )
            else:
                text = json.dumps(data, indent=2, ensure_ascii=False)
        elif suffix == ".jsonl":
            rows = []
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    rows.append(json.loads(line))
                    if len(rows) >= limit:
                        break
            text = f"JSONL rows (showing {len(rows)}):\n\n" + json.dumps(rows, indent=2, ensure_ascii=False)
        elif suffix == ".toml":
            data = tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
            text = json.dumps(data, indent=2, ensure_ascii=False)
        elif suffix in {".yaml", ".yml"}:
            import yaml

            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace"))
            text = json.dumps(data, indent=2, ensure_ascii=False, default=str)
        elif suffix == ".pdf":
            code, out, err = await _run(["pdftotext", "-layout", str(path), "-"], timeout=45)
            if code != 0:
                return f"Could not extract text from {path}: {err}"
            text = out
        elif suffix == ".docx":
            text = _read_docx(path)
        elif suffix in {".xlsx", ".xls", ".ods"}:
            text, error = await _read_spreadsheet(path)
            if error:
                return error
        elif suffix in {".db", ".sqlite", ".sqlite3"}:
            text = _sqlite_overview(path)
        elif suffix in {".html", ".htm"}:
            title, body = extract_html_text(path.read_text(encoding="utf-8", errors="replace"))
            text = (title + "\n\n" if title else "") + body
        else:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except UnicodeDecodeError:
                return f"{path} looks like a binary file."
        if suffix in {".csv", ".tsv", ".json", ".jsonl", ".db", ".sqlite", ".sqlite3"}:
            profile = profile_local_data(path)
            if profile:
                text = (
                    "Deterministic profile (authoritative; copy these exact totals "
                    "instead of recomputing them):\n"
                    + profile
                    + "\n\nRaw preview:\n"
                    + text
                )
        await access.file_event("read", path, f"{len(text)} characters extracted")
        return _clip(text)
    except Exception as exc:
        return f"Could not read {path}: {exc}"


async def tool_query_sqlite(args: dict) -> str:
    path = safe_path(args.get("path") or "", kind="file")
    if not path.exists():
        return f"{path} does not exist."
    query = str(args.get("query") or "").strip().rstrip(";").strip()
    if not query:
        raise ValueError("query is required")
    if ";" in query:
        raise ValueError("only one SELECT statement is allowed")
    if not re.match(r"(?is)^(select|with|pragma\s+(?:table_info|table_list|index_list))\b", query):
        raise ValueError("only read-only SELECT, WITH, or schema PRAGMA queries are allowed")
    if re.search(
        r"(?i)\b(insert|update|delete|drop|alter|create|attach|detach|replace|vacuum|reindex|trigger)\b",
        query,
    ):
        raise ValueError("write or schema-changing SQL is not allowed")
    limit = max(1, min(200, int(args.get("limit") or 50)))
    try:
        conn = sqlite3.connect(_sqlite_uri(path), uri=True)
        try:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute(query)
            if cursor.description is None:
                return "The query returned no result set."
            columns = [description[0] for description in cursor.description]
            rows = cursor.fetchmany(limit + 1)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return f"SQLite error: {exc}"
    await access.file_event("read", path, "read-only SQLite query")
    if not rows:
        return f"No rows returned. Columns: {', '.join(columns)}"
    lines = ["\t|\t".join(columns)]
    for row in rows[:limit]:
        values = []
        for value in tuple(row):
            if value is None:
                values.append("NULL")
            elif isinstance(value, bytes):
                values.append(f"<{len(value)}-byte blob>")
            else:
                values.append(str(value)[:300])
        lines.append("\t|\t".join(values))
    suffix = "\n… (more rows available)" if len(rows) > limit else ""
    return _clip(
        f"{len(rows[:limit])} row(s) (limit {limit}) from {path}\n"
        + "\n".join(lines)
        + suffix
    )


# ---------------------------------------------------------------------------
# Desktop / app automation
# ---------------------------------------------------------------------------


async def tool_open_path(args: dict) -> str:
    # Do not force ``kind="file"``: this tool deliberately opens folders too.
    path = safe_path(args.get("path") or "")
    if not path.exists():
        return f"{path} does not exist."
    if path.is_file():
        if path.suffix.lower() in {".desktop", ".sh", ".bash", ".py", ".bin", ".run"}:
            return f"I won't launch executable file {path}. Use open_app for applications."
        try:
            if os.access(path, os.X_OK):
                return f"I won't launch executable file {path}. Use open_app for applications."
        except OSError:
            pass
    if path.suffix.lower() in {".html", ".htm", ".xhtml"}:
        browser = _open_in_browser(str(path))
        return f"Opened {path} in {browser}."
    _spawn(["xdg-open", str(path)])
    return f"Opened {path}."


async def _ydotool_move(x: float, y: float) -> str | None:
    if not shutil.which("ydotool"):
        return "ydotool is not installed."
    try:
        scale = float(os.environ.get("JARVIS_YDOTOOL_SCALE", "2.0"))
    except ValueError:
        scale = 2.0
    input_x = max(0, round(float(x) / scale))
    input_y = max(0, round(float(y) / scale))
    code, out, err = await _run(
        ["ydotool", "mousemove", "-a", "-x", str(input_x), "-y", str(input_y)],
        timeout=8,
    )
    return None if code == 0 else (err or out or "ydotool mousemove failed")


async def _ydotool_click(button: str, count: int = 1) -> str | None:
    if not shutil.which("ydotool"):
        return "ydotool is not installed."
    codes = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
    code = codes.get(button.lower())
    if code is None:
        return f"Unknown mouse button '{button}'."
    args = ["ydotool", "click"]
    if count > 1:
        args += ["-r", str(count)]
    args.append(code)
    status, out, err = await _run(args, timeout=10)
    return None if status == 0 else (err or out or "ydotool click failed")


async def tool_mouse_click(args: dict) -> str:
    button = str(args.get("button") or "left").lower()
    count = max(1, min(3, int(args.get("count") or 1)))
    x = args.get("x")
    y = args.get("y")
    if x is not None and y is not None:
        error = await _ydotool_move(float(x), float(y))
        if error:
            return f"Mouse move failed: {error}"
        await asyncio.sleep(0.12)
    error = await _ydotool_click(button, count)
    if error:
        return f"Mouse click failed: {error}"
    where = f" at ({x}, {y})" if x is not None and y is not None else ""
    return f"Clicked {button} button{where}" + (f" {count} times." if count > 1 else ".")


async def tool_scroll(args: dict) -> str:
    if not shutil.which("ydotool"):
        return "Scroll failed: ydotool is not installed."
    direction = str(args.get("direction") or "down").lower()
    amount = max(1, min(20, int(args.get("amount") or 3)))
    value = -amount if direction in {"up", "left"} else amount
    code, out, err = await _run(
        ["ydotool", "mousemove", "-w", "-x", "0", "-y", str(value)],
        timeout=8,
    )
    return f"Scrolled {direction}." if code == 0 else f"Scroll failed: {err or out}"


async def _wait_for_window(pattern: str, timeout: float = 8.0) -> dict | None:
    pattern = pattern.strip().lower()
    if not pattern:
        return None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code, out, _ = await _run(["hyprctl", "clients", "-j"], timeout=3)
        if code == 0 and out:
            try:
                clients = json.loads(out)
            except json.JSONDecodeError:
                clients = []
            for client in clients:
                if client.get("mapped") is False:
                    continue
                haystack = " ".join(
                    str(client.get(key) or "")
                    for key in ("title", "class", "initialClass")
                ).lower()
                if pattern in haystack:
                    return client
        await asyncio.sleep(0.25)
    return None


async def _focus_client(client: dict) -> None:
    address = str(client.get("address") or "")
    if address:
        await _run(["hyprctl", "dispatch", "focuswindow", f"address:{address}"], timeout=3)


def _step_failed(result: str) -> bool:
    lowered = result.lower()
    return any(
        marker in lowered
        for marker in (
            "could not",
            "couldn't",
            "failed",
            "unknown",
            "not found",
            "does not exist",
            "won't",
        )
    )


_APP_ACTION_ALIASES = {
    "type_text": "type",
    "typewrite": "type",
    "write": "type",
    "press_keys": "key",
    "keypress": "key",
    "keys": "key",
    "openapp": "open_app",
    "openurl": "open_url",
    "openpath": "open_path",
}


def _normalize_app_steps(args: dict) -> None:
    """Accept arrays or JSON strings and common model action aliases."""
    steps = args.get("steps")
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError("steps must be an array") from exc
    if not isinstance(steps, list) or not steps:
        raise ValueError("steps must be a non-empty array")
    if len(steps) > 20:
        raise ValueError("at most 20 steps are allowed")
    normalized: list[Any] = []
    for raw_step in steps:
        if not isinstance(raw_step, dict):
            normalized.append(raw_step)
            continue
        step = dict(raw_step)
        action = str(step.get("action") or "").strip()
        action = _APP_ACTION_ALIASES.get(action.lower(), action)
        step["action"] = action
        if action == "type" and not step.get("text"):
            step["text"] = step.get("content") or step.get("value") or ""
        if action == "key" and not step.get("combo"):
            step["combo"] = step.get("keys") or step.get("key") or ""
        if action == "open_app" and not step.get("name"):
            step["name"] = step.get("app") or step.get("query") or ""
        normalized.append(step)
    app = " ".join(str(args.get("app") or "").split()).lower()
    if app:
        normalized = [
            step
            for step in normalized
            if not (
                isinstance(step, dict)
                and step.get("action") == "open_app"
                and str(step.get("name") or "").strip().lower() == app
            )
        ]
        if not normalized:
            normalized = [{"action": "wait", "seconds": 0.5}]
    args["steps"] = normalized


def _validate_app_task(args: dict) -> None:
    _normalize_app_steps(args)
    for index, step in enumerate(args.get("steps") or [], start=1):
        if not isinstance(step, dict) or not str(step.get("action") or "").strip():
            raise ValueError(f"step {index} must have an action")


async def tool_app_task(args: dict) -> str:
    _normalize_app_steps(args)
    app = " ".join(str(args.get("app") or "").split())
    window = " ".join(str(args.get("window") or "").split())
    steps = args.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("steps must be a non-empty array")
    if len(steps) > 20:
        raise ValueError("at most 20 steps are allowed")
    results: list[str] = []
    if app:
        opened = await tool_open_app({"name": app})
        results.append(opened)
        if _step_failed(opened):
            return "\n".join(results)
        client = await _wait_for_window(app, timeout=8.0)
        if client:
            await _focus_client(client)
            await asyncio.sleep(0.6)
            results.append(f"Focused {client.get('title') or app}.")
        else:
            await asyncio.sleep(1.0)
            results.append(f"Opened {app}; I could not confirm its window.")
    if window:
        focused = await tool_focus_window({"title": window})
        results.append(focused)
        if _step_failed(focused):
            return "\n".join(results)
        await asyncio.sleep(0.4)

    for index, raw_step in enumerate(steps, start=1):
        if not isinstance(raw_step, dict):
            results.append(f"Step {index}: invalid step; expected an object.")
            break
        action = str(raw_step.get("action") or "").strip().lower()
        try:
            if action == "type":
                text = str(raw_step.get("text") or "")
                if not text:
                    raise ValueError("text is required")
                result = await tool_type_text({"text": text})
            elif action == "key":
                combo = str(raw_step.get("combo") or "")
                if not combo:
                    raise ValueError("combo is required")
                result = await tool_press_keys({"combo": combo})
            elif action == "wait":
                seconds = max(0.0, min(15.0, float(raw_step.get("seconds") or 1)))
                await asyncio.sleep(seconds)
                result = f"Waited {seconds:g}s."
            elif action == "open_url":
                result = await tool_open_url({"url": str(raw_step.get("url") or "")})
            elif action == "open_path":
                result = await tool_open_path({"path": str(raw_step.get("path") or "")})
            elif action == "open_app":
                name = str(raw_step.get("name") or "")
                result = await tool_open_app({"name": name})
                if not _step_failed(result):
                    await asyncio.sleep(0.8)
                    client = await _wait_for_window(name, timeout=5.0)
                    if client:
                        await _focus_client(client)
                        result += f" Focused {client.get('title') or name}."
            elif action == "focus":
                result = await tool_focus_window({"title": str(raw_step.get("title") or "")})
            elif action == "click":
                payload: dict[str, Any] = {
                    "button": raw_step.get("button") or "left",
                    "count": raw_step.get("count") or 1,
                }
                if raw_step.get("x") is not None and raw_step.get("y") is not None:
                    payload["x"] = raw_step.get("x")
                    payload["y"] = raw_step.get("y")
                result = await tool_mouse_click(payload)
            elif action == "scroll":
                result = await tool_scroll(
                    {
                        "direction": raw_step.get("direction") or "down",
                        "amount": raw_step.get("amount") or 3,
                    }
                )
            else:
                raise ValueError(f"unknown action '{action}'")
        except Exception as exc:
            results.append(f"Step {index} ({action}) failed: {exc}")
            break
        results.append(f"Step {index} ({action}): {result}")
        if _step_failed(result):
            break
        await asyncio.sleep(0.25)
    return "\n".join(results)


async def tool_delegate_task(args: dict) -> str:
    from .agents import get_orchestrator

    role = str(args.get("agent") or args.get("role") or "").strip().lower()
    task = " ".join(str(args.get("task") or "").split())
    if not role:
        raise ValueError("agent is required")
    if not task:
        raise ValueError("task is required")
    orchestrator = get_orchestrator()
    if orchestrator is None:
        return "Agent orchestration is not available yet."
    return await orchestrator.delegate(role, task)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    handler: Callable[[dict], Awaitable[str]]
    risk: str = "safe"
    preview: Callable[[dict], str] | None = None
    validate: Callable[[dict], None] | None = None


def _p(props: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": required or [],
        "additionalProperties": False,
    }


def _validate_write(args: dict) -> None:
    safe_path(args.get("path") or "", write=True)
    if args.get("content") is None:
        raise ValueError("content is required")


def _validate_edit(args: dict) -> None:
    safe_path(args.get("path") or "", write=True)
    if args.get("old_string") is None:
        raise ValueError("old_string is required")
    if "new_string" not in args:
        raise ValueError("new_string is required")
    if not str(args.get("old_string") or ""):
        raise ValueError("old_string must not be empty")


def _validate_command(args: dict) -> None:
    command = str(args.get("command") or "").strip()
    if not command:
        raise ValueError("command is required")
    if BLOCKED_COMMAND.search(command):
        raise PermissionError("Blocked: that command is on the safety denylist.")


TOOLS: list[Tool] = [
    Tool(
        "open_app",
        "Open a desktop application by name (e.g. chrome, spotify, terminal).",
        _p({"name": {"type": "string", "description": "Application name"}}, ["name"]),
        tool_open_app,
    ),
    Tool(
        "open_url",
        "Open a URL in Brave, Jarvis's default browser.",
        _p({"url": {"type": "string", "description": "http or https URL"}}, ["url"]),
        tool_open_url,
    ),
    Tool(
        "play_youtube",
        "Search YouTube and play the matching song or video. Use this whenever the user asks to play something on YouTube. Set audio_only=true for songs, music, or audio; false for a video. Tracks on the Never Play list are refused.",
        _p(
            {
                "query": {
                    "type": "string",
                    "description": "Song, artist, or video to play, e.g. 'Kun Faya Kun A R Rahman'",
                },
                "audio_only": {
                    "type": "boolean",
                    "description": "True for songs/music/audio, false for video",
                },
                "count": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "description": "Number of tracks to play; use 5 for 'all songs from a movie' or an album",
                },
            },
            ["query"],
        ),
        tool_play_youtube,
        preview=lambda a: f"Play on YouTube: {a.get('query')}",
    ),
    Tool(
        "web_search",
        "Search the web with Brave (DuckDuckGo fallback) and return the top results. Use for current facts, news, prices, weather, or documentation. For a full sourced report, use research_report.",
        _p({"query": {"type": "string"}}, ["query"]),
        tool_web_search,
    ),
    Tool(
        "fetch_url",
        "Fetch a public web page or PDF and return its readable text. Use after web_search to read a promising source.",
        _p(
            {
                "url": {"type": "string"},
                "max_chars": {"type": "integer", "minimum": 500, "maximum": 20000},
            },
            ["url"],
        ),
        tool_fetch_url,
    ),
    Tool(
        "research_report",
        "Run a deep research workflow: search the web, read sources, write a cited R&D report, and save/export it. Use for research, R&D analysis, literature reviews, due diligence, or sourced reports.",
        _p(
            {
                "topic": {"type": "string", "description": "Specific research question or topic"},
                "format": {
                    "type": "string",
                    "enum": ["docx", "pdf", "md", "txt", "html", "odt", "rtf"],
                },
                "path": {"type": "string", "description": "Optional output path"},
                "max_sources": {"type": "integer", "minimum": 1, "maximum": 8},
            },
            ["topic"],
        ),
        tool_research_report,
    ),
    Tool(
        "create_document",
        "Create and save a complete document from content you have already written. Supports docx, pdf, md, txt, html, odt, and rtf.",
        _p(
            {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "format": {
                    "type": "string",
                    "enum": ["docx", "pdf", "md", "txt", "html", "odt", "rtf"],
                },
                "path": {"type": "string", "description": "Optional output path"},
            },
            ["title", "content"],
        ),
        tool_create_document,
    ),
    Tool(
        "create_playlist",
        "Create or replace a local playlist. Tracks can be song searches, YouTube URLs, or local media paths. Always pass the complete list; never add placeholder entries such as 'other tracks to add'.",
        _p(
            {
                "name": {"type": "string"},
                "tracks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Songs, YouTube URLs, or local media paths",
                },
            },
            ["name"],
        ),
        tool_create_playlist,
    ),
    Tool(
        "add_to_playlist",
        "Add tracks to a local playlist, creating it if it does not exist.",
        _p(
            {
                "name": {"type": "string"},
                "tracks": {"type": "array", "items": {"type": "string"}},
            },
            ["name", "tracks"],
        ),
        tool_add_to_playlist,
    ),
    Tool(
        "list_playlists",
        "List local playlists and their tracks.",
        _p({}),
        tool_list_playlists,
    ),
    Tool(
        "play_playlist",
        "Play a local playlist through mpv/YouTube. Resolves song searches, URLs, and local media paths. Skips placeholders and tracks on the Never Play list.",
        _p(
            {
                "name": {"type": "string"},
                "shuffle": {"type": "boolean"},
                "audio_only": {"type": "boolean"},
            },
            ["name"],
        ),
        tool_play_playlist,
        preview=lambda a: f"Play playlist: {a.get('name')}",
    ),
    Tool(
        "delete_playlist",
        "Delete a local playlist. Requires approval.",
        _p({"name": {"type": "string"}}, ["name"]),
        tool_delete_playlist,
        risk="confirm",
        preview=lambda a: f"Delete playlist: {a.get('name')}",
    ),
    Tool(
        "read_data",
        "Read structured local data: CSV, TSV, JSON, JSONL, TOML, YAML, PDF, DOCX, spreadsheets, SQLite schema, or text.",
        _p(
            {
                "path": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            ["path"],
        ),
        tool_read_data,
    ),
    Tool(
        "query_sqlite",
        "Run a read-only SELECT/WITH/schema PRAGMA query against a local SQLite database.",
        _p(
            {
                "path": {"type": "string"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            ["path", "query"],
        ),
        tool_query_sqlite,
    ),
    Tool(
        "open_path",
        "Open a document or folder in its default desktop application.",
        _p({"path": {"type": "string"}}, ["path"]),
        tool_open_path,
        preview=lambda a: f"Open: {a.get('path')}",
    ),
    Tool(
        "mouse_click",
        "Move the mouse to logical screen coordinates and click. Requires approval. Coordinates are in the same logical space as hyprctl cursorpos.",
        _p(
            {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "count": {"type": "integer", "minimum": 1, "maximum": 3},
            }
        ),
        tool_mouse_click,
        risk="confirm",
        preview=lambda a: (
            f"Click {a.get('button') or 'left'} at ({a.get('x')}, {a.get('y')})"
            if a.get("x") is not None and a.get("y") is not None
            else f"Click {a.get('button') or 'left'} at the current cursor"
        ),
    ),
    Tool(
        "scroll",
        "Scroll the focused window with the mouse wheel. Requires approval.",
        _p(
            {
                "direction": {"type": "string", "enum": ["up", "down"]},
                "amount": {"type": "integer", "minimum": 1, "maximum": 20},
            }
        ),
        tool_scroll,
        risk="confirm",
        preview=lambda a: f"Scroll {a.get('direction') or 'down'} {a.get('amount') or 3}",
    ),
    Tool(
        "app_task",
        "Perform a multi-step GUI task in an app: open/focus it, then type, press keys, click, scroll, wait, or open URLs. Requires one approval for the whole sequence.",
        _p(
            {
                "app": {"type": "string", "description": "App to open first"},
                "window": {"type": "string", "description": "Window title/class to focus"},
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 20,
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "type",
                                    "key",
                                    "wait",
                                    "open_url",
                                    "open_path",
                                    "open_app",
                                    "focus",
                                    "click",
                                    "scroll",
                                ],
                            },
                            "text": {"type": "string"},
                            "combo": {"type": "string"},
                            "seconds": {"type": "number"},
                            "url": {"type": "string"},
                            "path": {"type": "string"},
                            "name": {"type": "string"},
                            "title": {"type": "string"},
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "button": {"type": "string"},
                            "count": {"type": "integer"},
                            "direction": {"type": "string"},
                            "amount": {"type": "integer"},
                        },
                        "required": ["action"],
                    },
                },
            },
            ["steps"],
        ),
        tool_app_task,
        risk="confirm",
        validate=_validate_app_task,
        preview=lambda a: (
            f"Automate {a.get('app') or a.get('window') or 'the focused app'}: "
            + ", ".join(
                str(step.get("action") or "?")
                for step in (a.get("steps") or [])
                if isinstance(step, dict)
            )[:240]
        ),
    ),
    Tool(
        "delegate_task",
        "Delegate a multi-step job to a specialist agent. Roles: research, document, media, app, data.",
        _p(
            {
                "agent": {
                    "type": "string",
                    "enum": ["research", "document", "media", "app", "data"],
                },
                "task": {"type": "string", "description": "Self-contained task and desired result"},
            },
            ["agent", "task"],
        ),
        tool_delegate_task,
    ),
    Tool(
        "list_windows",
        "List open desktop windows and their workspaces.",
        _p({}),
        tool_list_windows,
    ),
    Tool(
        "focus_window",
        "Focus an open window by (part of) its title or class.",
        _p({"title": {"type": "string"}}, ["title"]),
        tool_focus_window,
    ),
    Tool(
        "search_files",
        "Find files by name. If the user mentions a file/folder name but not a full path, use this first.",
        _p(
            {
                "query": {"type": "string", "description": "File or folder name/fragment"},
                "path": {"type": "string", "description": "Optional folder path or name to search inside"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            ["query"],
        ),
        tool_search_files,
    ),
    Tool(
        "read_file",
        "Read a text file. Path can be a full path or just a file name (Jarvis will locate it).",
        _p(
            {
                "path": {"type": "string", "description": "Full path or file name"},
                "max_chars": {"type": "integer", "minimum": 100, "maximum": 50000},
            },
            ["path"],
        ),
        tool_read_file,
    ),
    Tool(
        "list_dir",
        "List a directory. Path can be a full path or a folder name (Jarvis will locate it).",
        _p({"path": {"type": "string", "description": "Full path or folder name"}}),
        tool_list_dir,
    ),
    Tool(
        "write_file",
        "Create or overwrite a text file. Path can be full path or file name. Writes outside an explicitly granted folder require approval.",
        _p(
            {"path": {"type": "string"}, "content": {"type": "string"}},
            ["path", "content"],
        ),
        tool_write_file,
        risk="confirm",
        preview=lambda a: f"Write {len(str(a.get('content', '')))} chars to {a.get('path')}",
        validate=_validate_write,
    ),
    Tool(
        "edit_file",
        "Replace an exact string in a text file. Prefer this over write_file for small changes. Path can be a full path or file name.",
        _p(
            {
                "path": {"type": "string", "description": "Full path or file name"},
                "old_string": {"type": "string", "description": "Exact text to find"},
                "new_string": {"type": "string", "description": "Replacement text"},
                "replace_all": {"type": "boolean"},
            },
            ["path", "old_string", "new_string"],
        ),
        tool_edit_file,
        risk="confirm",
        preview=lambda a: (
            f"Edit {a.get('path')}: replace {str(a.get('old_string', ''))[:80]!r} "
            f"with {str(a.get('new_string', ''))[:80]!r}"
        ),
        validate=_validate_edit,
    ),
    Tool(
        "clipboard",
        "Read or write the system clipboard.",
        _p(
            {
                "action": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string", "description": "Text to copy when action=set"},
            },
            ["action"],
        ),
        tool_clipboard,
    ),
    Tool(
        "set_volume",
        "Set, mute, or unmute the speaker volume.",
        _p(
            {
                "percent": {"type": "integer", "minimum": 0, "maximum": 150},
                "mute": {"type": "boolean"},
            }
        ),
        tool_set_volume,
    ),
    Tool(
        "media_status",
        "Check what is actually playing or paused right now. Use this before claiming playback worked or when the user says the sound is not playing.",
        _p({}),
        tool_media_status,
    ),
    Tool(
        "media_control",
        "Pause, play, toggle, skip, or stop the current YouTube/media playback. Use this immediately when the user says pause, play, next, previous, or stop.",
        _p(
            {
                "action": {
                    "type": "string",
                    "enum": ["play", "pause", "play-pause", "next", "previous", "stop"],
                }
            },
            ["action"],
        ),
        tool_media_control,
    ),
    Tool(
        "brightness",
        "Set screen brightness as a percentage (1-100).",
        _p({"percent": {"type": "integer", "minimum": 1, "maximum": 100}}, ["percent"]),
        tool_brightness,
    ),
    Tool(
        "screenshot",
        "Capture the whole screen and save it as a PNG.",
        _p({"path": {"type": "string", "description": "Optional save path"}}),
        tool_screenshot,
    ),
    Tool(
        "notify",
        "Show a desktop notification. Only use this when the user explicitly asks to be notified; never for greetings or normal conversation.",
        _p({"title": {"type": "string"}, "message": {"type": "string"}}, ["message"]),
        tool_notify,
    ),
    Tool(
        "type_text",
        "Type text into the currently focused window. Requires user approval.",
        _p({"text": {"type": "string"}}, ["text"]),
        tool_type_text,
        risk="confirm",
        preview=lambda a: f"Type into the focused window: {str(a.get('text', ''))[:160]}",
    ),
    Tool(
        "press_keys",
        "Press a keyboard shortcut such as 'super+j' or 'ctrl+c' on the focused window. Requires approval.",
        _p({"combo": {"type": "string"}}, ["combo"]),
        tool_press_keys,
        risk="confirm",
        preview=lambda a: f"Press keys: {a.get('combo')}",
    ),
    Tool(
        "lock_screen",
        "Lock the desktop session. Requires approval.",
        _p({}),
        tool_lock_screen,
        risk="confirm",
        preview=lambda a: "Lock the screen",
    ),
    Tool(
        "run_command",
        "Run a shell command on this computer. Requires explicit user approval; dangerous commands are blocked.",
        _p(
            {
                "command": {"type": "string"},
                "cwd": {"type": "string", "description": "Optional working directory"},
            },
            ["command"],
        ),
        tool_run_command,
        risk="confirm",
        preview=lambda a: f"$ {a.get('command')}",
        validate=_validate_command,
    ),
    Tool(
        "undo_file_change",
        "Undo the last file write/edit made by Jarvis in this session.",
        _p({}),
        tool_undo_file_change,
    ),
    Tool(
        "remember",
        "Store a durable fact about the user for later conversations.",
        _p({"fact": {"type": "string"}}, ["fact"]),
        tool_remember,
    ),
    Tool(
        "recall",
        "Look up stored facts about the user.",
        _p({"query": {"type": "string"}}, ["query"]),
        tool_recall,
    ),
    Tool(
        "system_info",
        "Get the current time, uptime, battery, volume, and active window.",
        _p({}),
        tool_system_info,
    ),
]

REGISTRY: dict[str, Tool] = {tool.name: tool for tool in TOOLS}


def tools_schema(names: list[str] | tuple[str, ...] | None = None) -> list[dict]:
    selected = TOOLS if names is None else [tool for tool in TOOLS if tool.name in set(names)]
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
        for tool in selected
    ]


def _preview(tool: Tool, args: dict) -> str:
    if tool.preview:
        try:
            return tool.preview(args)
        except Exception:
            pass
    if not args:
        return tool.name
    return f"{tool.name}({json.dumps(args, ensure_ascii=False)[:300]})"


_AUTO_APPROVE_FILE_TOOLS = {"write_file", "edit_file"}


def _approval_args(tool_name: str, args: dict) -> dict:
    """Normalise arguments that mean the same thing for "Always approve".

    The model sometimes includes ``cwd: "/home/user"`` and sometimes omits it
    or writes ``~``. Those are the same command, so they should not create a
    different remembered approval.
    """
    normalized = dict(args or {})
    if tool_name != "run_command":
        return normalized
    if isinstance(normalized.get("command"), str):
        normalized["command"] = normalized["command"].strip()
    cwd = normalized.pop("cwd", None)
    if not cwd:
        return normalized
    try:
        resolved = access.resolve_user_path(str(cwd))
        resolved = resolved.resolve()
    except Exception:
        normalized["cwd"] = str(cwd)
        return normalized
    if resolved != HOME.resolve():
        normalized["cwd"] = str(resolved)
    return normalized


def _auto_approved_file_write(tool_name: str, args: dict) -> bool:
    if tool_name not in _AUTO_APPROVE_FILE_TOOLS:
        return False
    raw = args.get("path")
    if not raw:
        return False
    try:
        path = access.resolve_user_path(str(raw))
    except Exception:
        return False
    return access.has_write_grant(path)


async def execute(
    call,
    approvals,
    allowed: set[str] | tuple[str, ...] | None = None,
) -> tuple[str, bool]:
    """Run one tool call. Returns (result text, approved flag)."""
    if allowed is not None and call.name not in set(allowed):
        return f"Tool '{call.name}' is not available to this agent.", False
    tool = REGISTRY.get(call.name)
    if tool is None:
        return f"Unknown tool '{call.name}'. Available: {', '.join(REGISTRY)}", False
    if tool.validate:
        try:
            tool.validate(call.arguments)
        except Exception as exc:
            return f"Tool validation failed: {exc}", False
    approved: bool | None = None
    if tool.risk == "confirm":
        if _auto_approved_file_write(tool.name, call.arguments):
            approved = True
        else:
            approved = await approvals.request(
                tool.name,
                _approval_args(tool.name, call.arguments),
                _preview(tool, call.arguments),
                tool.risk,
            )
            if not approved:
                db.log_action(tool.name, call.arguments, False, "denied by user", approved=False)
                return "The user denied this action. Do not retry it; ask what they would like instead.", False
    try:
        result = await tool.handler(call.arguments)
        db.log_action(tool.name, call.arguments, True, result, approved=approved)
        return result, bool(approved) if approved is not None else True
    except Exception as exc:
        db.log_action(tool.name, call.arguments, False, str(exc), approved=approved)
        return f"Tool '{tool.name}' failed: {exc}", False
