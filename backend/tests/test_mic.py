"""Regression tests for push-to-talk lifecycle state."""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import numpy as np

from app.voice import mic as mic_module
from app.voice.audio_utils import SAMPLE_RATE
from app.voice.mic import Microphone


class FakeHub:
    def __init__(self) -> None:
        self.state = "idle"
        self.events: list[dict] = []

    async def broadcast(self, event: dict) -> None:
        self.events.append(event)

    async def set_state(self, state: str) -> None:
        self.state = state


class FakeStream:
    def stop(self) -> None:
        pass

    def close(self) -> None:
        pass


class FakeSTT:
    def __init__(self) -> None:
        self.calls = 0

    async def transcribe(self, audio: np.ndarray) -> tuple[str, str]:
        self.calls += 1
        return "hello", "en"


class MicLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def make_mic(self, stt: object | None = None) -> Microphone:
        mic = Microphone(stt or FakeSTT(), FakeHub())  # type: ignore[arg-type]
        mic.recording = True
        mic._stream = FakeStream()  # type: ignore[assignment]
        mic._chunks = [np.full(SAMPLE_RATE, 0.1, dtype=np.float32)]
        return mic

    async def test_stop_from_level_task_does_not_cancel_itself(self) -> None:
        stt = FakeSTT()
        mic = self.make_mic(stt)
        mic._level_task = asyncio.current_task()
        mic.on_final = AsyncMock()
        mic.on_idle = AsyncMock()

        with patch.object(mic_module.overlay, "set_text"):
            await mic.stop()

        self.assertEqual(stt.calls, 1)
        self.assertFalse(mic.recording)
        self.assertFalse(mic._busy)
        mic.on_final.assert_awaited_once_with("hello", "en")
        mic.on_idle.assert_awaited_once()

    async def test_busy_flag_clears_when_transcription_is_cancelled(self) -> None:
        started = asyncio.Event()

        class BlockingSTT:
            async def transcribe(self, audio: np.ndarray) -> tuple[str, str]:
                started.set()
                await asyncio.Event().wait()
                return "", ""

        mic = self.make_mic(BlockingSTT())
        task = asyncio.create_task(mic.stop())
        await asyncio.wait_for(started.wait(), timeout=1)
        self.assertTrue(mic._busy)

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(mic._busy)


if __name__ == "__main__":
    unittest.main()
