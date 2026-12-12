"""Tests for grant parsing, path/name resolution, project context and undo."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.access import (
    HOME,
    AccessGrant,
    AccessManager,
    _clean_target,
    display_path,
    parse_user_command,
)

BLOCKED = Path("/etc")


class ParseTests(unittest.TestCase):
    def test_grant_folder_name(self) -> None:
        parsed = parse_user_command("I give you access to the jarvis folder")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.kind, "grant")
        self.assertEqual(parsed.mode, "write")
        self.assertEqual(parsed.target, "jarvis")

    def test_grant_complete_computer(self) -> None:
        parsed = parse_user_command("give complete access to computer")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.kind, "grant")
        self.assertIn(parsed.target.lower(), {"computer", "my computer"})

    def test_read_only_mode(self) -> None:
        parsed = parse_user_command("give read-only access to ~/Documents")
        assert parsed is not None
        self.assertEqual(parsed.mode, "read")
        self.assertEqual(parsed.target, "~/Documents")

    def test_revoke(self) -> None:
        parsed = parse_user_command("revoke access to /tmp/example")
        assert parsed is not None
        self.assertEqual(parsed.kind, "revoke")
        self.assertEqual(parsed.target, "/tmp/example")

    def test_non_command(self) -> None:
        self.assertIsNone(parse_user_command("what is the weather today?"))

    def test_clean_target_spoken_filename(self) -> None:
        self.assertEqual(_clean_target("notes dot txt"), "notes.txt")
        self.assertEqual(_clean_target("the jarvis folder"), "jarvis")


class DisplayTests(unittest.TestCase):
    def test_home(self) -> None:
        self.assertEqual(display_path(HOME), "~")

    def test_child(self) -> None:
        self.assertEqual(display_path(HOME / "jarvis"), "~/jarvis")

    def test_outside(self) -> None:
        self.assertEqual(display_path(Path("/tmp/x")), "/tmp/x")


class ResolveTests(unittest.TestCase):
    """Name resolution prefers the active project without touching the real DB."""

    def setUp(self) -> None:
        self.manager = AccessManager()
        self._saved_roots = list(self.manager._active_roots)
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis-test-", dir="/tmp"))
        (self.tmp / "package.json").write_text("{}")
        (self.tmp / "config.toml").write_text("root = true\n")
        (self.tmp / ".env").write_text("SECRET=1\n")
        sub = self.tmp / "src"
        sub.mkdir()
        (sub / "config.toml").write_text("root = false\n")
        self.manager._active_roots = [str(self.tmp)]

    def tearDown(self) -> None:
        self.manager._active_roots = self._saved_roots
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_bare_name_in_active_project(self) -> None:
        path = self.manager.resolve_user_path("config.toml")
        self.assertEqual(path, (self.tmp / "config.toml").resolve())

    def test_dotfile_in_active_project(self) -> None:
        path = self.manager.resolve_user_path(".env")
        self.assertEqual(path, (self.tmp / ".env").resolve())

    def test_relative_slash_in_active_project(self) -> None:
        path = self.manager.resolve_user_path("src/config.toml")
        self.assertEqual(path, (self.tmp / "src" / "config.toml").resolve())

    def test_new_bare_file_goes_to_active_project(self) -> None:
        path = self.manager.resolve_user_path("fresh.txt", write=True)
        self.assertEqual(path, (self.tmp / "fresh.txt").resolve())

    def test_new_relative_file_goes_to_active_project(self) -> None:
        path = self.manager.resolve_user_path("notes/today.txt", write=True)
        self.assertEqual(path, (self.tmp / "notes" / "today.txt").resolve())

    def test_explicit_absolute_path_is_not_rewritten(self) -> None:
        target = Path("/tmp/jarvis-does-not-exist-xyz.txt")
        self.assertEqual(self.manager.resolve_user_path(str(target), write=True), target)

    def test_active_project_reported(self) -> None:
        self.assertEqual(self.manager.active_project(), str(self.tmp))

    def test_project_detection(self) -> None:
        self.assertTrue(self.manager._looks_like_project(self.tmp))
        self.assertFalse(self.manager._looks_like_project(HOME))
        plain = Path(tempfile.mkdtemp(prefix="jarvis-plain-", dir="/tmp"))
        try:
            self.assertFalse(self.manager._looks_like_project(plain))
        finally:
            shutil.rmtree(plain, ignore_errors=True)

    def test_ambiguous_name_raises_with_candidates(self) -> None:
        # Two equally-scored matches must prompt instead of guessing.
        self.manager._active_roots = []
        first = Path("/tmp/jarvis-a/config.toml")
        second = Path("/tmp/jarvis-b/config.toml")
        with patch.object(self.manager, "locate", return_value=[first, second]):
            with self.assertRaises(FileNotFoundError) as ctx:
                self.manager.resolve_user_path("config.toml")
        self.assertIn("multiple matches", str(ctx.exception))
        self.assertIn("config.toml", str(ctx.exception))


class SafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manager = AccessManager()

    def test_blocks_system_paths(self) -> None:
        with self.assertRaises(PermissionError):
            self.manager._validate_grant(BLOCKED)

    def test_blocks_filesystem_root(self) -> None:
        with self.assertRaises(PermissionError):
            self.manager._validate_grant(Path("/"))

    def test_blocks_secrets(self) -> None:
        with self.assertRaises(PermissionError):
            self.manager._validate_grant(HOME / ".ssh")

    def test_full_access_targets_are_safe(self) -> None:
        targets = self.manager.full_access_targets()
        self.assertTrue(targets)
        for path in targets:
            self.assertNotEqual(path, Path("/"))
            self.assertNotIn(path, {Path("/etc"), Path("/usr"), Path("/var/lib")})


class UndoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.manager = AccessManager()
        self.tmp = Path(tempfile.mkdtemp(prefix=".jarvis-undo-", dir=HOME))
        self.manager.hub = None

    async def asyncTearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_undo_restores_previous_content(self) -> None:
        path = self.tmp / "note.txt"
        path.write_text("before")
        self.manager.record_undo(path, True, "before")
        path.write_text("after")
        result = await self.manager.undo_last()
        self.assertIn("Restored", result)
        self.assertEqual(path.read_text(), "before")

    async def test_undo_removes_created_file(self) -> None:
        path = self.tmp / "created.txt"
        self.manager.record_undo(path, False, "")
        path.write_text("new")
        result = await self.manager.undo_last()
        self.assertIn("Removed", result)
        self.assertFalse(path.exists())

    async def test_undo_empty(self) -> None:
        result = await self.manager.undo_last()
        self.assertIn("No file change", result)

    async def test_project_command_roundtrip(self) -> None:
        project = HOME / "jarvis"
        if not project.is_dir():
            self.skipTest("~/jarvis not present")
        with patch("app.access.db.set_setting", lambda key, value: None):
            reply, _ = await self.manager.handle_user_command(f"use project {project}")
            self.assertIn("Active project", reply)
            self.assertEqual(self.manager.active_project(), str(project.resolve()))
            reply, _ = await self.manager.handle_user_command("clear project")
            self.assertIn("cleared", reply)
            self.assertIsNone(self.manager.active_project())

    async def test_project_natural_phrasings(self) -> None:
        project = HOME / "jarvis"
        if not project.is_dir():
            self.skipTest("~/jarvis not present")
        phrasings = [
            "set the active project to jarvis",
            "use jarvis as the active project",
            "work on the jarvis project",
            "the active project is jarvis",
        ]
        with patch("app.access.db.set_setting", lambda key, value: None):
            for phrase in phrasings:
                reply, _ = await self.manager.handle_user_command(phrase)
                self.assertIn("Active project", reply, phrase)
                self.assertEqual(self.manager.active_project(), str(project.resolve()), phrase)
                await self.manager.handle_user_command("clear the active project")
                self.assertIsNone(self.manager.active_project(), phrase)

    async def test_revoke_clears_active_project(self) -> None:
        self.manager._active_roots = [str(self.tmp.resolve())]
        row = {
            "id": 4242,
            "path": str(self.tmp.resolve()),
            "mode": "write",
            "is_dir": 1,
            "source": "test",
            "created_at": 0.0,
        }
        self.manager._grants[4242] = AccessGrant.from_row(row)
        with (
            patch("app.access.db.remove_grant", return_value=row),
            patch("app.access.db.log_action"),
            patch("app.access.db.set_setting", lambda key, value: None),
            patch.object(self.manager, "_broadcast_state", new=AsyncMock()),
        ):
            removed = await self.manager.revoke(grant_id=4242)
        self.assertEqual(len(removed), 1)
        self.assertIsNone(self.manager.active_project())


if __name__ == "__main__":
    unittest.main()
