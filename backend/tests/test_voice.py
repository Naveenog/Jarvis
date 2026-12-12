from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from app.voice.tts import TTS, _TAMIL, clean_for_speech, next_sentence


class FakeHub:
    def __init__(self) -> None:
        self.state = "idle"
        self.events: list[dict] = []

    async def broadcast(self, event: dict) -> None:
        self.events.append(event)

    async def set_state(self, state: str) -> None:
        self.state = state


class TextTests(unittest.TestCase):
    def test_clean_for_speech_removes_markdown(self) -> None:
        self.assertEqual(
            clean_for_speech("**Hello** `world` [link](https://example.com)."),
            "Hello world .",
        )

    def test_next_sentence_splits_and_keeps_remainder(self) -> None:
        sentence, rest = next_sentence("Hello there. How are you?")
        self.assertEqual(sentence, "Hello there.")
        self.assertEqual(rest, "How are you?")

    def test_next_sentence_force_flush(self) -> None:
        self.assertEqual(next_sentence("No punctuation here", force=True), ("No punctuation here", ""))

    def test_tamil_detection(self) -> None:
        self.assertTrue(_TAMIL.search("வணக்கம் ஜார்விஸ்"))
        self.assertFalse(_TAMIL.search("Hello Jarvis"))


class PlayerTests(unittest.TestCase):
    def test_player_prefers_pipewire(self) -> None:
        def which(name: str) -> str | None:
            return "/usr/bin/pw-play" if name == "pw-play" else None

        with patch("app.voice.tts.shutil.which", side_effect=which):
            command = TTS._player_command("/tmp/speech.wav")
        self.assertEqual(command, ["/usr/bin/pw-play", "/tmp/speech.wav"])

    def test_player_falls_back_to_pulse(self) -> None:
        def which(name: str) -> str | None:
            return "/usr/bin/paplay" if name == "paplay" else None

        with patch("app.voice.tts.shutil.which", side_effect=which):
            command = TTS._player_command("/tmp/speech.wav")
        self.assertEqual(command, ["/usr/bin/paplay", "/tmp/speech.wav"])

    def test_no_player_available(self) -> None:
        with patch("app.voice.tts.shutil.which", return_value=None):
            self.assertIsNone(TTS._player_command("/tmp/speech.wav"))


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.hub = FakeHub()
        self.tts = TTS(self.hub)

    async def asyncTearDown(self) -> None:
        await self.tts.stop()
        if self.tts.worker is not None:
            self.tts.worker.cancel()
            try:
                await self.tts.worker
            except asyncio.CancelledError:
                pass
            self.tts.worker = None

    async def test_playback_failure_resets_idle(self) -> None:
        def boom(text: str) -> None:
            raise RuntimeError("audio sink disappeared")

        self.tts._speak_sync = boom  # type: ignore[method-assign]
        await self.tts.start()
        await self.tts.feed("Hello there.")
        await self.tts.flush()
        for _ in range(200):
            if not self.tts.is_busy:
                break
            await asyncio.sleep(0.01)
        self.assertFalse(self.tts.is_busy)
        self.assertEqual(self.hub.state, "idle")
        self.assertTrue(any(e.get("tts") == "error" for e in self.hub.events))

    async def test_stop_terminates_player_and_resets_state(self) -> None:
        class FakeProcess:
            def __init__(self) -> None:
                self.terminated = False

            def terminate(self) -> None:
                self.terminated = True

        process = FakeProcess()
        self.tts._stream = process
        self.tts.speaking = True
        self.hub.state = "speaking"

        await self.tts.stop()

        self.assertTrue(process.terminated)
        self.assertFalse(self.tts.speaking)
        self.assertEqual(self.hub.state, "idle")
        self.assertEqual(self.tts._pending, 0)
