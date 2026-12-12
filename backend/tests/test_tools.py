"""Tests for tool argument coercion and YouTube playback mode selection."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app import tools
from app.tools import (
    _approval_args,
    _as_bool,
    _normalize_app_steps,
    _validate_app_task,
    _youtube_audio_only,
)


class BoolTests(unittest.TestCase):
    def test_string_false_is_false(self) -> None:
        # This is the exact shape some models emit for a JSON boolean.
        self.assertFalse(_as_bool("false"))
        self.assertFalse(_as_bool("no"))
        self.assertFalse(_as_bool("off"))

    def test_string_true_is_true(self) -> None:
        self.assertTrue(_as_bool("true"))
        self.assertTrue(_as_bool("yes"))
        self.assertTrue(_as_bool("on"))

    def test_real_values_and_default(self) -> None:
        self.assertFalse(_as_bool(False))
        self.assertTrue(_as_bool(True))
        self.assertTrue(_as_bool(None, default=True))
        self.assertFalse(_as_bool(None, default=False))


class AppTaskNormalizationTests(unittest.TestCase):
    def test_json_string_steps_and_action_aliases(self) -> None:
        args = {
            "steps": (
                '[{"action": "open_app", "name": "xterm"}, '
                '{"action": "type_text", "text": "echo hi"}, '
                '{"action": "press_keys", "combo": "Return"}]'
            )
        }
        _validate_app_task(args)
        steps = args["steps"]
        self.assertIsInstance(steps, list)
        self.assertEqual([step["action"] for step in steps], ["open_app", "type", "key"])
        self.assertEqual(steps[1]["text"], "echo hi")
        self.assertEqual(steps[2]["combo"], "Return")

    def test_real_array_is_preserved(self) -> None:
        args = {"steps": [{"action": "wait", "seconds": 1}]}
        _normalize_app_steps(args)
        self.assertEqual(args["steps"], [{"action": "wait", "seconds": 1}])

    def test_duplicate_open_app_step_is_removed(self) -> None:
        args = {
            "app": "xterm",
            "steps": [
                {"action": "open_app", "name": "xterm"},
                {"action": "wait", "seconds": 1},
            ],
        }
        _validate_app_task(args)
        self.assertEqual(args["steps"], [{"action": "wait", "seconds": 1}])

    def test_only_duplicate_open_app_leaves_a_wait_step(self) -> None:
        args = {"app": "xterm", "steps": [{"action": "open_app", "name": "XTerm"}]}
        _validate_app_task(args)
        self.assertEqual(args["steps"], [{"action": "wait", "seconds": 0.5}])

    def test_empty_steps_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _validate_app_task({"steps": "[]"})


class ApprovalArgsTests(unittest.TestCase):
    def test_run_command_default_cwd_is_normalised(self) -> None:
        base = {"command": "echo hi"}
        home = str(Path.home())
        self.assertEqual(_approval_args("run_command", base), base)
        self.assertEqual(_approval_args("run_command", {**base, "cwd": home}), base)
        self.assertEqual(_approval_args("run_command", {**base, "cwd": "~"}), base)
        self.assertEqual(_approval_args("run_command", {**base, "cwd": ""}), base)
        self.assertEqual(
            _approval_args("run_command", {"command": "  echo hi  ", "cwd": home}),
            base,
        )

    def test_run_command_other_cwd_is_kept(self) -> None:
        args = {"command": "echo hi", "cwd": "/tmp"}
        self.assertEqual(_approval_args("run_command", args), args)

    def test_other_tools_are_untouched(self) -> None:
        args = {"message": "hi", "cwd": "~"}
        self.assertEqual(_approval_args("notify", args), args)


class YouTubeModeTests(unittest.TestCase):
    def test_string_false_plays_video(self) -> None:
        self.assertFalse(_youtube_audio_only("Bhanumathi Tamil Movie", "false"))

    def test_movie_forces_video_even_if_model_says_audio(self) -> None:
        self.assertFalse(_youtube_audio_only("Anbe Sivam full movie", True))

    def test_music_defaults_to_audio(self) -> None:
        self.assertTrue(_youtube_audio_only("Kun Faya Kun song", None))

    def test_explicit_audio_only_wins(self) -> None:
        self.assertTrue(_youtube_audio_only("Anbe Sivam movie audio only", False))

    def test_video_word_beats_music_word(self) -> None:
        self.assertFalse(_youtube_audio_only("Kun Faya Kun music video", True))


class BrowserSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_open_url_uses_brave(self) -> None:
        spawn = MagicMock()
        with (
            patch.object(
                tools.shutil,
                "which",
                side_effect=lambda name: "/usr/bin/brave" if name == "brave" else None,
            ),
            patch.object(tools, "_spawn", spawn),
        ):
            result = await tools.tool_open_url({"url": "https://example.com"})

        spawn.assert_called_once_with(["/usr/bin/brave", "https://example.com"])
        self.assertIn("Brave", result)

    async def test_open_url_falls_back_when_brave_is_missing(self) -> None:
        spawn = MagicMock()
        with (
            patch.object(tools.shutil, "which", return_value=None),
            patch.object(tools, "_spawn", spawn),
        ):
            result = await tools.tool_open_url({"url": "https://example.com"})

        spawn.assert_called_once_with(["xdg-open", "https://example.com"])
        self.assertIn("default browser", result)

    async def test_open_app_browser_alias_uses_brave(self) -> None:
        spawn = MagicMock()
        with (
            patch.object(
                tools.shutil,
                "which",
                side_effect=lambda name: "/usr/bin/brave" if name == "brave" else None,
            ),
            patch.object(tools, "_spawn", spawn),
        ):
            result = await tools.tool_open_app({"name": "browser"})

        spawn.assert_called_once_with(["brave"])
        self.assertIn("Opened browser", result)


if __name__ == "__main__":
    unittest.main()
