"""Tests for the local playlist store."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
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

    def test_pasted_numbered_list_is_split_into_tracks(self) -> None:
        blob = (
            "Evergreen melodies\n"
            "1. Ilaya Nila – Payanangal Mudivathillai\n"
            "2. Mandram Vandha – Mouna Ragam\n"
            "3. Poonkathave Thaal Thiravai – Nizhalgal"
        )
        playlist = self.db.create_playlist("Melody Tamil", [blob])
        self.assertEqual(
            playlist["tracks"],
            [
                "Ilaya Nila – Payanangal Mudivathillai",
                "Mandram Vandha – Mouna Ragam",
                "Poonkathave Thaal Thiravai – Nizhalgal",
            ],
        )

    def test_existing_numbered_blob_is_migrated(self) -> None:
        now = time.time()
        con = sqlite3.connect(self.db.path)
        with con:
            con.execute(
                "INSERT INTO playlists(name, tracks, created_at, updated_at) VALUES(?,?,?,?)",
                (
                    "Old Blob",
                    json.dumps(["Header\n1. Song A\n2. Song B"]),
                    now,
                    now,
                ),
            )
        con.close()

        self.db._migrate()
        self.assertEqual(
            self.db.get_playlist("Old Blob")["tracks"], ["Song A", "Song B"]
        )

    def test_misheard_name_matches_closest_playlist(self) -> None:
        self.db.create_playlist("Melody Tamil", ["A"])
        self.db.create_playlist("Melody Latest", ["B"])
        playlist = self.db.get_playlist("Melo Ritamo")
        self.assertIsNotNone(playlist)
        assert playlist is not None
        self.assertEqual(playlist["name"], "Melody Tamil")

    def test_loose_name_matches_playlist(self) -> None:
        self.db.create_playlist("Hiphop tamil", ["A", "B"])
        for name in (
            "Hip Hop Tamil Playlist",
            "hiphop tamil",
            "Hip-Hop Tamil",
            "Tamil Hip Hop",
        ):
            playlist = self.db.get_playlist(name)
            self.assertIsNotNone(playlist, name)
            assert playlist is not None
            self.assertEqual(playlist["name"], "Hiphop tamil", name)

    def test_loose_name_does_not_match_unrelated_playlist(self) -> None:
        self.db.create_playlist("Hiphop tamil", ["A"])
        self.assertIsNone(self.db.get_playlist("Hip Hop Malayalam"))

    def test_create_reuses_normalized_name(self) -> None:
        self.db.create_playlist("Hiphop tamil", ["Old"])
        updated = self.db.create_playlist("Hip Hop Tamil Playlist", ["New"])
        self.assertEqual(updated["name"], "Hiphop tamil")
        self.assertEqual(updated["tracks"], ["New"])
        self.assertEqual(len(self.db.list_playlists()), 1)

    def test_ambiguous_playlist_name_asks_for_a_choice(self) -> None:
        import sqlite3
        import time

        now = time.time()
        con = sqlite3.connect(self.db.path)
        with con:
            con.execute(
                "INSERT INTO playlists(name, tracks, created_at, updated_at) VALUES(?,?,?,?)",
                ("Hiphop tamil", "[]", now, now),
            )
            con.execute(
                "INSERT INTO playlists(name, tracks, created_at, updated_at) VALUES(?,?,?,?)",
                ("Hip Hop Tamil", "[]", now, now),
            )
        con.close()

        self.assertIsNone(self.db.get_playlist("Hip-Hop Tamil"))
        matches = self.db.find_playlists("Hip-Hop Tamil")
        self.assertEqual(
            sorted(item["name"] for item in matches),
            ["Hip Hop Tamil", "Hiphop tamil"],
        )
        with self.assertRaises(ValueError):
            self.db.add_playlist_tracks("Hip-Hop Tamil", ["New"])

    def test_delete_requires_a_confident_match(self) -> None:
        self.db.create_playlist("Hiphop tamil", ["A"])
        self.assertIsNone(self.db.delete_playlist("Hip Hop Malayalam"))
        self.assertIsNotNone(self.db.delete_playlist("Hip-Hop Tamil"))


if __name__ == "__main__":
    unittest.main()
