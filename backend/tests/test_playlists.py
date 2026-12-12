"""Tests for the local playlist store."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.db import Database


class PlaylistDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="jarvis-playlists-")
        self.db = Database(Path(self.temp.name) / "test.db")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_create_get_and_case_insensitive_lookup(self) -> None:
        created = self.db.create_playlist("Road Trip", ["Song A", "Song B"])
        self.assertEqual(created["tracks"], ["Song A", "Song B"])
        self.assertEqual(self.db.get_playlist("road trip")["name"], "Road Trip")

    def test_create_same_name_replaces_tracks(self) -> None:
        self.db.create_playlist("Focus", ["Old"])
        updated = self.db.create_playlist("focus", ["New"])
        self.assertEqual(updated["tracks"], ["New"])
        self.assertEqual(len(self.db.list_playlists()), 1)

    def test_add_tracks_creates_missing_playlist(self) -> None:
        playlist = self.db.add_playlist_tracks("Evening", ["One", "Two"])
        self.assertEqual(playlist["name"], "Evening")
        self.assertEqual(self.db.get_playlist("Evening")["tracks"], ["One", "Two"])

        appended = self.db.add_playlist_tracks("Evening", ["Three"])
        self.assertEqual(appended["tracks"], ["One", "Two", "Three"])

    def test_list_and_delete(self) -> None:
        self.db.create_playlist("B", ["2"])
        self.db.create_playlist("A", ["1"])
        self.assertEqual([item["name"] for item in self.db.list_playlists()], ["A", "B"])

        removed = self.db.delete_playlist("a")
        self.assertIsNotNone(removed)
        self.assertEqual(removed["name"], "A")
        self.assertIsNone(self.db.get_playlist("A"))
        self.assertEqual([item["name"] for item in self.db.list_playlists()], ["B"])

    def test_placeholder_tracks_are_filtered(self) -> None:
        from app.tools import _track_list

        tracks = _track_list(
            ["Kun Faya Kun A R Rahman", "other tracks to add", "remaining songs", "etc."]
        )
        self.assertEqual(tracks, ["Kun Faya Kun A R Rahman"])


if __name__ == "__main__":
    unittest.main()
