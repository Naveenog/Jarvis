from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

import numpy as np

from ..hub import Hub
from ..overlay import overlay
from .audio_utils import SAMPLE_RATE, rms, trim_silence
from .stt import STT


class Microphone:
    """Push-to-talk capture from the default input device."""

    def __init__(self, stt: STT, hub: Hub) -> None:
        self.stt = stt
        self.hub = hub
        self.on_final: Callable[[str, str], Awaitable[None]] | None = None
        self.on_idle: Callable[[], Awaitable[None]] | None = None
        self.recording = False
        self._stream = None
        self._chunks: list[np.ndarray] = []
        self._level = 0.0
        self._level_task: asyncio.Task | None = None
        self._started_at = 0.0
        self._busy = False

    async def start(self) -> None:
        if self.recording:
            return
        try:
            import sounddevice as sd
        except Exception as exc:
            await self.hub.broadcast({"type": "error", "message": f"Audio unavailable: {exc}"})
            return

        self._chunks = []
        self._level = 0.0
        self._started_at = time.time()
        try:
            stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=1600,
                callback=self._callback,
            )
            stream.start()
        except Exception as exc:
            await self.hub.broadcast({"type": "error", "message": f"Microphone error: {exc}"})
            return

        self._stream = stream
        self.recording = True
        await self.hub.set_state("listening")
        self._level_task = asyncio.create_task(self._emit_levels())

    def _callback(self, indata, frames, time_info, status) -> None:
        audio = np.frombuffer(bytes(indata), dtype=np.int16).astype(np.float32) / 32768.0
        self._chunks.append(audio)
        self._level = min(1.0, rms(audio) * 14.0)

    async def _emit_levels(self) -> None:
        try:
            while self.recording:
                await self.hub.broadcast({"type": "level", "value": round(self._level, 3)})
                overlay.set_level(self._level)
                if time.time() - self._started_at > 60:
                    await self.stop()
                    return
                await asyncio.sleep(0.08)
        except asyncio.CancelledError:
            pass

    async def cancel(self) -> None:
        """Stop capture immediately without sending the audio to STT."""
        if not self.recording:
            return
        self.recording = False
        if self._level_task:
            self._level_task.cancel()
            self._level_task = None
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self._chunks = []
        await self.hub.broadcast({"type": "level", "value": 0})
        overlay.set_level(0.0)
        await self.hub.set_state("idle")

    async def stop(self) -> None:
        if not self.recording:
            return
        self.recording = False
        # ``_emit_levels`` calls stop() when the 60-second capture limit is
        # reached. Cancelling that task here would cancel the current
        # coroutine and leave ``_busy`` stuck after transcription starts.
        current = asyncio.current_task()
        if self._level_task and self._level_task is not current:
            self._level_task.cancel()
        self._level_task = None
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

        chunks, self._chunks = self._chunks, []
        await self.hub.broadcast({"type": "level", "value": 0})
        overlay.set_level(0.0)
        if not chunks:
            await self.hub.set_state("idle")
            if self.on_idle:
                await self.on_idle()
            return
        audio = np.concatenate(chunks)
        audio = trim_silence(audio)
        if audio.size < SAMPLE_RATE * 0.25:
            await self.hub.broadcast({"type": "info", "message": "I didn't catch that."})
            await self.hub.set_state("idle")
            if self.on_idle:
                await self.on_idle()
            return

        if self._busy:
            await self.hub.broadcast({"type": "info", "message": "Still processing the previous request."})
            await self.hub.set_state("idle")
            if self.on_idle:
                await self.on_idle()
            return

        self._busy = True
        try:
            await self.hub.set_state("thinking")
            await self.hub.broadcast({"type": "status", "stt": "transcribing"})
            try:
                text, language = await self.stt.transcribe(audio)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.hub.broadcast(
                    {"type": "error", "message": f"Transcription failed: {exc}"}
                )
                await self.hub.set_state("idle")
                return

            await self.hub.broadcast({"type": "status", "stt": "ready"})
            text = text.strip()
            if not text:
                await self.hub.broadcast({"type": "info", "message": "I didn't catch that."})
                await self.hub.set_state("idle")
                return

            overlay.set_text("user", text)
            await self.hub.broadcast(
                {"type": "transcript", "text": text, "language": language, "final": True}
            )
            if self.on_final:
                await self.on_final(text, language)
        finally:
            # Always release the busy flag, including when a long CPU Whisper
            # transcription is cancelled. Otherwise every later PTT press is
            # rejected with "Still processing the previous request."
            self._busy = False
            if self.on_idle:
                await self.on_idle()
