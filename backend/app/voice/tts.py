from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Awaitable, Callable

from ..config import config, resolve_path
from ..hub import Hub

log = logging.getLogger("jarvis.tts")

_TAMIL = re.compile(r"[\u0B80-\u0BFF]")
_SENTENCE = re.compile(r"(?<=[.!?。！？])\s+|\n+")
_MD = re.compile(r"[*_`#>]+")


def clean_for_speech(text: str) -> str:
    text = _MD.sub(" ", text)
    text = re.sub(r"\[[^\]]*\]\([^)]*\)", " ", text)  # markdown links
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def next_sentence(buffer: str, force: bool = False) -> tuple[str | None, str]:
    """Pull one speakable sentence off the front of a streaming buffer."""
    match = _SENTENCE.search(buffer)
    if match:
        sentence = buffer[: match.end()].strip()
        return sentence, buffer[match.end() :]
    if force and buffer.strip():
        return buffer.strip(), ""
    if len(buffer) > 260:
        cut = max(buffer.rfind(",", 0, 260), buffer.rfind(" ", 0, 220))
        if cut > 80:
            return buffer[: cut + 1].strip(), buffer[cut + 1 :]
    return None, buffer


class TTS:
    """Piper voice output. Sentences are queued as tokens stream in."""

    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.on_idle: Callable[[], Awaitable[None]] | None = None
        self.queue: asyncio.Queue[str | None] = asyncio.Queue()
        self.worker: asyncio.Task | None = None
        self.buffer = ""
        self.enabled = bool(config.tts.enabled)
        self.speaking = False
        self._voices: dict[str, object] = {}
        self._voice_lock = threading.Lock()
        self._stop = threading.Event()
        self._stream = None
        self._pending = 0
        self._warned: set[str] = set()

    async def start(self) -> None:
        if self.worker is None:
            self.worker = asyncio.create_task(self._run())
        missing = [
            str(p)
            for p in (resolve_path(config.tts.en_voice), resolve_path(config.tts.ta_voice))
            if not p.exists()
        ]
        if missing and self.enabled:
            self.enabled = False
            await self.hub.broadcast(
                {
                    "type": "status",
                    "tts": "missing",
                    "detail": "Run scripts/setup_voices.sh to download voices.",
                }
            )

    async def feed(self, text: str) -> None:
        if not self.enabled or not text:
            return
        self.buffer += text
        while True:
            sentence, rest = next_sentence(self.buffer)
            if not sentence:
                break
            self.buffer = rest
            sentence = clean_for_speech(sentence)
            if sentence:
                self._pending += 1
                await self.queue.put(sentence)

    async def flush(self) -> None:
        if not self.enabled:
            return
        sentence, self.buffer = next_sentence(self.buffer, force=True)
        self.buffer = ""
        if sentence:
            cleaned = clean_for_speech(sentence)
            if cleaned:
                self._pending += 1
                await self.queue.put(cleaned)

    async def stop(self) -> None:
        self.buffer = ""
        self._stop.set()
        while not self.queue.empty():
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._pending = 0
        stream = self._stream
        if stream is not None:
            try:
                if hasattr(stream, "terminate"):
                    stream.terminate()
                else:
                    stream.abort(ignore_errors=True)
            except Exception:
                pass
        if self.speaking:
            self.speaking = False
            await self.hub.set_state("idle")

    def _load_voice(self, lang: str):
        path = resolve_path(config.tts.ta_voice if lang == "ta" else config.tts.en_voice)
        key = str(path)
        with self._voice_lock:
            if key in self._voices:
                return self._voices[key]
            if not path.exists():
                raise FileNotFoundError(
                    f"Voice model {path.name} is missing. Run scripts/setup_voices.sh"
                )
            from piper import PiperVoice

            voice = PiperVoice.load(path)
            self._voices[key] = voice
            return voice

    @property
    def is_busy(self) -> bool:
        return self.speaking or self._pending > 0 or not self.queue.empty()

    async def _run(self) -> None:
        while True:
            text = await self.queue.get()
            if text is None:
                continue
            if self._stop.is_set():
                self._stop = threading.Event()
            self._pending = max(0, self._pending - 1)
            if not self.speaking:
                self.speaking = True
                await self.hub.set_state("speaking")
            try:
                await asyncio.to_thread(self._speak_sync, text)
            except Exception as exc:
                log.warning("speech playback failed: %s", exc)
                await self.hub.broadcast({"type": "status", "tts": "error", "detail": str(exc)})
            finally:
                if self._pending == 0 and self.queue.empty():
                    self.speaking = False
                    await self.hub.set_state("idle")
                    if self.on_idle:
                        await self.on_idle()

    @staticmethod
    def _player_command(path: str) -> list[str] | None:
        # PipeWire/Pulse players are supervised subprocesses: if a sink is
        # suspended or EasyEffects restarts, we can kill them instead of
        # blocking the speech worker forever in a PortAudio write.
        for name, args in (
            ("pw-play", ["pw-play"]),
            ("paplay", ["paplay"]),
            ("aplay", ["aplay", "-q"]),
        ):
            binary = shutil.which(name)
            if binary:
                return [binary, *args[1:], path]
        return None

    def _play_with_sounddevice(self, path: Path, sample_rate: int) -> None:
        import sounddevice as sd

        with wave.open(str(path), "rb") as wav:
            data = wav.readframes(wav.getnframes())
        stream = sd.RawOutputStream(samplerate=sample_rate, channels=1, dtype="int16")
        self._stream = stream
        try:
            with stream:
                stream.write(data)
        finally:
            self._stream = None

    def _speak_sync(self, text: str) -> None:
        lang = "ta" if _TAMIL.search(text) else "en"
        try:
            voice = self._load_voice(lang)
        except Exception:
            voice = self._load_voice("en")
        stop = self._stop
        sample_rate = int(getattr(getattr(voice, "config", None), "sample_rate", 22050))

        handle = tempfile.NamedTemporaryFile(prefix="jarvis-tts-", suffix=".wav", delete=False)
        path = Path(handle.name)
        handle.close()
        try:
            frames = 0
            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(sample_rate)
                for chunk in voice.synthesize(text):
                    if stop.is_set():
                        return
                    audio = chunk.audio_int16_bytes
                    wav.writeframes(audio)
                    frames += len(audio) // 2
            if stop.is_set() or frames == 0:
                return

            duration = frames / max(1, sample_rate)
            command = self._player_command(str(path))
            if command is None:
                self._play_with_sounddevice(path, sample_rate)
                return

            proc = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            self._stream = proc
            deadline = time.monotonic() + max(10.0, duration + 10.0)
            try:
                while proc.poll() is None:
                    if stop.is_set():
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                        return
                    if time.monotonic() > deadline:
                        proc.kill()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            pass
                        raise RuntimeError("Audio playback timed out")
                    time.sleep(0.05)
                error = proc.stderr.read() if proc.stderr else ""
                if proc.returncode not in (0, None) and not stop.is_set():
                    raise RuntimeError(
                        error.strip() or f"Audio player exited with code {proc.returncode}"
                    )
            finally:
                self._stream = None
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
