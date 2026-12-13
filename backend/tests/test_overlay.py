"""Tests for the runtime overlay state file."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app.overlay import Overlay


class OverlayHiddenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="jarvis-overlay-")
        self.env = patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.temp.name})
        self.env.start()
        self.overlay = Overlay()

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    def payload(self) -> dict:
        return json.loads(self.overlay.path.read_text(encoding="utf-8"))

    def test_overlay_starts_visible(self) -> None:
        self.assertFalse(self.overlay.hidden_snapshot())
        self.assertFalse(self.payload()["hidden"])

    def test_toggle_hidden_round_trips_through_state_file(self) -> None:
        self.assertTrue(self.overlay.toggle_hidden())
        self.assertTrue(self.payload()["hidden"])
        self.assertFalse(self.overlay.toggle_hidden())
        self.assertFalse(self.payload()["hidden"])

    def test_state_updates_do_not_clear_hidden(self) -> None:
        self.overlay.set_hidden(True)
        self.overlay.update(state="listening", text="hello")
        payload = self.payload()
        self.assertTrue(payload["hidden"])
        self.assertEqual(payload["state"], "listening")
        self.assertEqual(payload["text"], "hello")


if __name__ == "__main__":
    unittest.main()
