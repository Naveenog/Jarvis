"""Regression tests for playlist filtering and mpv hand-off."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from app import tools
from app.db import Database


class FakeOverlay:
    def __init__(self) -> None:
        self.job: dict | None = None

    def set_job(self, **kwargs) -> None:
        self.job = dict(kwargs)
        self.job["id"] = kwargs["job_id"]

    def job_snapshot(self) -> dict | None:
        return dict(self.job) if self.job else None

    def update_job(self, **kwargs) -> None:
        if self.job:
            self.job.update(kwargs)

    def finish_job(self, status: str = "done", **kwargs) -> None:
        if self.job is None:
            return
        job_id = kwargs.get("job_id")
        if job_id is not None and self.job.get("id") != job_id:
            return
        self.job["status"] = status
        for key in ("title", "detail"):
            if kwargs.get(key) is not None:
                self.job[key] = kwargs[key]


class MediaPlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="jarvis-media-")
        self.old_db = tools.db
        self.old_overlay = tools.overlay
        self.old_start_hook = tools.MEDIA_START_HOOK
        self.old_idle_hook = tools.MEDIA_IDLE_HOOK
        self.db = Database(Path(self.temp.name) / "test.db")
        self.overlay = FakeOverlay()
        tools.db = self.db
        tools.overlay = self.overlay  # type: ignore[assignment]
        tools.MEDIA_ACTIVE = False
        tools.MEDIA_PLAYLIST_NAME = ""
        tools.MEDIA_LAST_QUERY = ""
        tools.MEDIA_LAST_TITLE = ""
        tools.MEDIA_QUEUE_TASK = None
        tools.MEDIA_MONITOR = None
        tools.set_media_hooks(on_start=None, on_idle=None)

    async def asyncTearDown(self) -> None:
        tools._cancel_media_queue()
        tools.db = self.old_db
        tools.overlay = self.old_overlay  # type: ignore[assignment]
        tools.set_media_hooks(
            on_start=self.old_start_hook,
            on_idle=self.old_idle_hook,
        )
        tools.MEDIA_ACTIVE = False
        tools.MEDIA_PLAYLIST_NAME = ""
        tools.MEDIA_LAST_QUERY = ""
        tools.MEDIA_LAST_TITLE = ""
        self.temp.cleanup()

    async def test_long_playlist_queues_every_track(self) -> None:
        self.db.create_playlist("Long", [f"Song {index}" for index in range(60)])

        async def resolve(track: str) -> str:
            return f"url:{track}"

        resolver = AsyncMock(side_effect=resolve)
        ensure = AsyncMock(return_value=True)
        command = MagicMock(return_value="ok")
        start_queue = MagicMock()
        with (
            patch.object(tools, "_resolve_playlist_track", resolver),
            patch.object(tools, "_ensure_mpv", ensure),
            patch.object(tools, "_mpv_command", command),
            patch.object(
                tools, "_mpv_playback_confirmed", new=AsyncMock(return_value=True)
            ),
            patch.object(
                tools, "_ensure_audio_audible", new=AsyncMock(return_value="")
            ),
            patch.object(tools, "_start_media_monitor"),
            patch.object(tools, "_start_playlist_queue", start_queue),
        ):
            result = await tools.tool_play_playlist({"name": "Long"})

        self.assertIn("Queuing 59 more", result)
        self.assertEqual(len(start_queue.call_args.args[1]), 59)

    async def test_playlist_filters_banned_placeholders_and_duplicates(self) -> None:
        self.db.create_playlist(
            "Mix",
            ["Good One", "Bad Song", "Good One", "other tracks to add", "Good Two"],
        )
        self.db.create_playlist("Never Play", ["Bad Song"])

        async def resolve(track: str) -> str:
            return f"url:{track}"

        resolver = AsyncMock(side_effect=resolve)
        ensure = AsyncMock(return_value=True)
        command = MagicMock(return_value="ok")
        with (
            patch.object(tools, "_resolve_playlist_track", resolver),
            patch.object(tools, "_ensure_mpv", ensure),
            patch.object(tools, "_mpv_command", command),
            patch.object(tools, "_mpv_playback_confirmed", new=AsyncMock(return_value=True)),
            patch.object(tools, "_ensure_audio_audible", new=AsyncMock(return_value="")),
            patch.object(tools, "_start_media_monitor"),
        ):
            result = await tools.tool_play_playlist({"name": "Mix"})
            if tools.MEDIA_QUEUE_TASK is not None:
                await tools.MEDIA_QUEUE_TASK

        self.assertEqual(ensure.await_args.args, ("url:Good One", True))
        self.assertEqual(
            [call.args[0] for call in resolver.await_args_list],
            ["Good One", "Good Two"],
        )
        appended = [
            call.args[0]
            for call in command.call_args_list
            if call.args and call.args[0][:1] == ["loadfile"]
        ]
        self.assertEqual(appended, [["loadfile", "url:Good Two", "append-play"]])
        self.assertIn("Never Play", result)
        self.assertIn("placeholder", result)
        self.assertIn("duplicate", result)
        self.assertTrue(tools.media_is_active())

    async def test_direct_play_rejects_never_play_track(self) -> None:
        self.db.create_playlist("Never Play", ["Kun Faya Kun A R Rahman"])
        ensure = AsyncMock(return_value=True)
        with patch.object(tools, "_ensure_mpv", ensure):
            result = await tools.tool_play_youtube({"query": "Kun Faya Kun"})
        self.assertIn("Never Play", result)
        ensure.assert_not_awaited()

    async def test_play_youtube_verifies_playback_and_records_query(self) -> None:
        monitor = MagicMock()
        begin = AsyncMock()
        with (
            patch.object(
                tools, "_resolve_youtube_ids", new=AsyncMock(return_value=["abc123"])
            ),
            patch.object(tools, "_ensure_mpv", new=AsyncMock(return_value=True)),
            patch.object(
                tools,
                "_mpv_playback_confirmed",
                new=AsyncMock(return_value=True),
            ),
            patch.object(tools, "_mpv_get", return_value="Flame - Katseye"),
            patch.object(tools, "_ensure_audio_audible", new=AsyncMock(return_value="")),
            patch.object(tools, "_begin_media", begin),
            patch.object(tools, "_start_media_monitor", monitor),
            patch.object(tools, "_start_url_queue") as queue,
        ):
            result = await tools.tool_play_youtube(
                {"query": "Flame Katseye", "audio_only": True}
            )

        self.assertIn("Playing", result)
        self.assertIn("audio", result)
        self.assertEqual(tools.last_media_query(), "Flame Katseye")
        self.assertEqual(tools.MEDIA_LAST_TITLE, "Flame - Katseye")
        self.assertTrue(tools.MEDIA_LAST_AUDIO_ONLY)
        queue.assert_not_called()
        begin.assert_awaited_once()
        monitor.assert_called_once()

    async def test_collection_request_queues_several_tracks(self) -> None:
        urls = [f"id{i}" for i in range(5)]
        with (
            patch.object(
                tools, "_resolve_youtube_ids", new=AsyncMock(return_value=urls)
            ),
            patch.object(tools, "_ensure_mpv", new=AsyncMock(return_value=True)),
            patch.object(
                tools,
                "_mpv_playback_confirmed",
                new=AsyncMock(return_value=True),
            ),
            patch.object(tools, "_mpv_get", return_value="Movie Song"),
            patch.object(tools, "_ensure_audio_audible", new=AsyncMock(return_value="")),
            patch.object(tools, "_begin_media", new=AsyncMock()),
            patch.object(tools, "_start_media_monitor"),
            patch.object(tools, "_start_url_queue") as queue,
        ):
            result = await tools.tool_play_youtube(
                {"query": "Sing movie songs", "audio_only": True}
            )

        self.assertIn("Queued 4 more", result)
        queue.assert_called_once()
        queued_urls = queue.call_args.args[1]
        self.assertEqual(len(queued_urls), 4)

    async def test_play_youtube_reports_unverified_playback(self) -> None:
        browser = MagicMock(return_value="Brave")
        stop = AsyncMock()
        with (
            patch.object(
                tools, "_resolve_youtube_ids", new=AsyncMock(return_value=["abc123"])
            ),
            patch.object(tools, "_ensure_mpv", new=AsyncMock(return_value=True)),
            patch.object(
                tools,
                "_mpv_playback_confirmed",
                new=AsyncMock(return_value=False),
            ),
            patch.object(tools, "_ensure_audio_audible", new=AsyncMock(return_value="")),
            patch.object(tools, "_stop_mpv_processes", stop),
            patch.object(tools, "_open_in_browser", browser),
            patch.object(tools, "MPV_SOCKET", Path(self.temp.name) / "mpv.sock"),
        ):
            result = await tools.tool_play_youtube(
                {"query": "Broken Stream", "audio_only": True}
            )

        self.assertIn("couldn't start playback", result)
        self.assertEqual(tools.last_media_query(), "")
        stop.assert_awaited_once()
        browser.assert_called_once()

    async def test_music_search_defaults_to_audio(self) -> None:
        self.assertTrue(tools._youtube_audio_only("Flame Katseye", None))
        self.assertFalse(tools._youtube_audio_only("Sing movie trailer", None))

    async def test_media_status_reports_real_state(self) -> None:
        with patch.object(tools, "_mpv_processes", return_value=[]):
            self.assertIn("Nothing is playing", tools.media_status())

        snapshot = {
            "idle-active": False,
            "media-title": "Flame",
            "filename": "",
            "pause": False,
            "eof-reached": False,
            "time-pos": 42.0,
            "duration": 180.0,
        }
        with (
            patch.object(tools, "_mpv_processes", return_value=[(1, True)]),
            patch.object(tools, "_mpv_get_many", return_value=snapshot),
            patch.object(tools, "_master_volume", return_value=50),
        ):
            status = tools.media_status()
        self.assertIn("'Flame' is playing", status)
        self.assertIn("0:42", status)

        paused = {**snapshot, "pause": True}
        with (
            patch.object(tools, "_mpv_processes", return_value=[(1, True)]),
            patch.object(tools, "_mpv_get_many", return_value=paused),
            patch.object(tools, "_master_volume", return_value=0),
        ):
            status = tools.media_status()
        self.assertIn("is paused", status)

    async def test_media_status_warns_when_muted(self) -> None:
        snapshot = {
            "idle-active": False,
            "media-title": "Flame",
            "filename": "",
            "pause": False,
            "eof-reached": False,
            "time-pos": None,
            "duration": None,
        }
        with (
            patch.object(tools, "_mpv_processes", return_value=[(1, True)]),
            patch.object(tools, "_mpv_get_many", return_value=snapshot),
            patch.object(tools, "_master_volume", return_value=0),
        ):
            status = tools.media_status()
        self.assertIn("has not started playing", status)
        self.assertIn("muted or set to zero", status)

    async def test_muted_sink_is_unmuted_before_playback(self) -> None:
        calls: list[list[str]] = []

        async def run(args: list[str], timeout: float = 20, cwd=None):
            calls.append(args)
            if args[:2] == ["wpctl", "get-volume"]:
                return 0, "Volume: 0.68 [MUTED]", ""
            return 0, "", ""

        with (
            patch.object(tools.shutil, "which", return_value="/usr/bin/wpctl"),
            patch.object(tools, "_run", side_effect=run),
        ):
            note = await tools._ensure_audio_audible()

        self.assertIn("unmuted", note)
        self.assertTrue(
            any(
                call[:2] == ["wpctl", "set-mute"]
                and call[-1] == "0"
                for call in calls
            )
        )

    async def test_ensure_mpv_clears_old_queue_before_loading(self) -> None:
        calls: list[list] = []

        def command(value: list) -> str:
            calls.append(value)
            return "ok"

        with (
            patch.object(tools.shutil, "which", return_value="/usr/bin/mpv"),
            patch.object(tools, "_mpv_mpris_plugin", return_value=None),
            patch.object(tools, "_mpv_available", return_value=True),
            patch.object(tools, "_mpv_process_audio_only", return_value=True),
            patch.object(tools, "_mpv_command", side_effect=command),
            patch.object(tools, "_mpv_ready", new=AsyncMock(return_value=True)),
        ):
            started = await tools._ensure_mpv("https://example.test/video", True)

        self.assertTrue(started)
        self.assertEqual(calls[0], ["playlist-clear"])
        self.assertEqual(calls[1], ["loadfile", "https://example.test/video", "replace"])
        self.assertEqual(calls[2], ["set_property", "pause", False])

    async def test_ensure_mpv_restarts_when_replace_fails(self) -> None:
        def command(value: list) -> str:
            return "ok" if value == ["playlist-clear"] else "error"

        stop = AsyncMock()
        spawn = MagicMock()
        with (
            patch.object(tools.shutil, "which", return_value="/usr/bin/mpv"),
            patch.object(tools, "_mpv_mpris_plugin", return_value=None),
            patch.object(tools, "_mpv_available", return_value=True),
            patch.object(tools, "_mpv_process_audio_only", return_value=False),
            patch.object(tools, "_mpv_command", side_effect=command),
            patch.object(tools, "_stop_mpv_processes", stop),
            patch.object(tools, "_spawn", spawn),
            patch.object(tools, "_mpv_ready", new=AsyncMock(return_value=True)),
        ):
            started = await tools._ensure_mpv("https://example.test/video", True)

        self.assertTrue(started)
        stop.assert_awaited_once()
        spawn.assert_called_once()

    async def test_media_active_lifecycle_runs_voice_hooks(self) -> None:
        start_hook = AsyncMock()
        idle_hook = AsyncMock()
        tools.set_media_hooks(on_start=start_hook, on_idle=idle_hook)
        self.overlay.set_job(
            job_id="media-test",
            kind="media",
            title="Now playing",
            detail="Track",
            status="playing",
            progress=0.0,
        )

        await tools._begin_media("media-test")
        self.assertTrue(tools.media_is_active())
        start_hook.assert_awaited_once()

        await tools._complete_media("media-test")
        self.assertFalse(tools.media_is_active())
        idle_hook.assert_awaited_once()
        self.assertEqual(self.overlay.job["status"], "done")

    async def test_media_monitor_treats_final_eof_as_finished(self) -> None:
        self.overlay.set_job(
            job_id="media-test",
            kind="media",
            title="Now playing",
            detail="Track",
            status="playing",
            progress=0.0,
        )
        tools.MEDIA_ACTIVE = True
        snapshots = [
            {
                "idle-active": False,
                "media-title": "Track",
                "filename": "",
                "pause": False,
                "eof-reached": False,
                "time-pos": 1.0,
                "duration": 2.0,
                "playlist-pos": 0,
                "playlist-count": 1,
            },
            {
                "idle-active": False,
                "media-title": "Track",
                "filename": "",
                "pause": True,
                "eof-reached": True,
                "time-pos": 2.0,
                "duration": 2.0,
                "playlist-pos": 0,
                "playlist-count": 1,
            },
        ]

        async def no_sleep(_: float) -> None:
            return None

        with (
            patch.object(tools.asyncio, "sleep", no_sleep),
            patch.object(tools, "_mpv_get_many", side_effect=snapshots),
            patch.object(tools, "_mpv_processes", return_value=[(1, True)]),
        ):
            await asyncio.wait_for(tools._monitor_media("media-test"), timeout=5)

        self.assertFalse(tools.media_is_active())
        self.assertEqual(self.overlay.job["status"], "done")

    async def test_continuous_listening_stays_off_while_media_is_active(self) -> None:
        from app import main

        start = AsyncMock()
        with (
            patch.object(main, "media_is_active", return_value=True),
            patch.object(main.chat, "continuous", True),
            patch.object(main.mic, "recording", False),
            patch.object(main.mic, "_busy", False),
            patch.object(main.hub, "state", "idle"),
            patch.object(main.mic, "start", start),
        ):
            await main.maybe_start_continuous()

        start.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
