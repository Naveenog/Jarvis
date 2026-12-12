"""Deterministic media-request routing tests."""

from __future__ import annotations

import unittest

from app.media_intent import classify_media_request


class MediaIntentTests(unittest.TestCase):
    def test_song_by_artist_uses_audio(self) -> None:
        intent = classify_media_request("Play the song Flame by Katseye.")
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertEqual(intent.query, "Flame by Katseye")
        self.assertTrue(intent.audio_only)
        self.assertEqual(intent.count, 1)

    def test_all_songs_from_movie_queues_tracks(self) -> None:
        intent = classify_media_request("Play me all the songs from the movie Sing.")
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertIn("Sing", intent.query)
        self.assertIn("songs", intent.query)
        self.assertTrue(intent.audio_only)
        self.assertGreaterEqual(intent.count, 5)

    def test_song_from_movie_is_single_track(self) -> None:
        intent = classify_media_request("Play the song from the movie Scene.")
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertIn("Scene", intent.query)
        self.assertEqual(intent.count, 1)

    def test_media_followup_without_verb_is_playback(self) -> None:
        history = [
            {
                "role": "assistant",
                "content": "Which song from the movie should I play?",
            }
        ]
        intent = classify_media_request(
            "Flaming song from the movies.",
            history,
        )
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertIn("Flaming", intent.query)

    def test_sound_complaint_checks_status(self) -> None:
        intent = classify_media_request("Sounds not playing.")
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "status")

    def test_what_is_playing_checks_status(self) -> None:
        intent = classify_media_request("What song is playing?")
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "status")

    def test_audio_only_switch_replays_last_query(self) -> None:
        intent = classify_media_request(
            "Only audio is enough, no need of video.",
            last_query="Scene movie songs",
        )
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertEqual(intent.query, "Scene movie songs")
        self.assertTrue(intent.audio_only)

    def test_earlier_song_uses_last_query(self) -> None:
        intent = classify_media_request(
            "Play the audio of the earlier song you have been playing.",
            last_query="Kun Faya Kun",
        )
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertEqual(intent.query, "Kun Faya Kun")

    def test_bare_play_resumes_active_media(self) -> None:
        intent = classify_media_request("Play the song.", media_active=True)
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "control")
        self.assertEqual(intent.control, "play")

    def test_bare_play_replays_last_track_when_idle(self) -> None:
        intent = classify_media_request(
            "Play the song.",
            last_query="Kun Faya Kun",
            media_active=False,
        )
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertEqual(intent.query, "Kun Faya Kun")

    def test_play_some_music_has_a_query(self) -> None:
        intent = classify_media_request("Play some music.")
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertEqual(intent.query, "music")

    def test_play_playlist_name_variants(self) -> None:
        cases = {
            "Play the Hip Hop Tamil playlist.": "Hip Hop Tamil",
            "Play playlist Hip Hop Tamil.": "Hip Hop Tamil",
            "Play my playlist called Hip Hop Tamil.": "Hip Hop Tamil",
            "Play my Hiphop tamil playlist.": "Hiphop tamil",
            "Stream the playlist named Hip Hop Tamil.": "Hip Hop Tamil",
            "Play me the playlist which has been saved as Hip Hop Tamil.": "Hip Hop Tamil",
            "Play the playlist stored as Hip Hop Tamil.": "Hip Hop Tamil",
            "Play the hip-hop Tamil playlist which has been saved in the backend.": "hip-hop Tamil",
            "Play the Hip Hop Tamil playlist saved in the backend.": "Hip Hop Tamil",
            "Play the playlist which is called Hip Hop Tamil.": "Hip Hop Tamil",
            "Play the songs from the playlist Melody Tamil.": "Melody Tamil",
            "Play all the songs from the playlist Melody Tamil.": "Melody Tamil",
        }
        for text, expected in cases.items():
            intent = classify_media_request(text)
            self.assertIsNotNone(intent, text)
            assert intent is not None
            self.assertEqual(intent.action, "playlist", text)
            self.assertEqual(intent.query, expected, text)

    def test_playlist_shuffle_is_detected(self) -> None:
        intent = classify_media_request("Shuffle my Hip Hop Tamil playlist.")
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "playlist")
        self.assertTrue(intent.shuffle)

    def test_playlist_without_name_asks_which(self) -> None:
        for text in (
            "Play the playlist.",
            "Play the playlist on the backend.",
            "Play the songs in the playlist.",
            "Play all the songs from the playlist.",
        ):
            intent = classify_media_request(text)
            self.assertIsNotNone(intent, text)
            assert intent is not None
            self.assertEqual(intent.action, "clarify", text)

    def test_control_commands(self) -> None:
        pause = classify_media_request("Pause the music.")
        self.assertIsNotNone(pause)
        assert pause is not None
        self.assertEqual((pause.action, pause.control), ("control", "pause"))

        nxt = classify_media_request("Next song.")
        self.assertIsNotNone(nxt)
        assert nxt is not None
        self.assertEqual((nxt.action, nxt.control), ("control", "next"))

        stop = classify_media_request("Close the video.")
        self.assertIsNotNone(stop)
        assert stop is not None
        self.assertEqual((stop.action, stop.control), ("control", "stop"))

    def test_bare_control_is_media_when_playing(self) -> None:
        back = classify_media_request("Go back.", media_active=True)
        self.assertIsNotNone(back)
        assert back is not None
        self.assertEqual((back.action, back.control), ("control", "previous"))

    def test_non_media_control_targets_are_not_media(self) -> None:
        self.assertIsNone(classify_media_request("Next page."))
        self.assertIsNone(classify_media_request("Stop the timer."))
        self.assertIsNone(classify_media_request("Close the browser."))
        self.assertIsNone(classify_media_request("Back to the main page."))
        self.assertIsNone(
            classify_media_request("Back to the main page.", media_active=True)
        )

    def test_media_mentions_with_other_actions_are_not_playback(self) -> None:
        history = [
            {"role": "assistant", "content": "Which song should I play next?"}
        ]
        self.assertIsNone(
            classify_media_request("Create a playlist of the songs.", history)
        )
        self.assertIsNone(
            classify_media_request(
                "I want to add this song to my playlist.", history
            )
        )
        self.assertIsNone(
            classify_media_request("Write a report about movie music.", history)
        )
        self.assertIsNone(classify_media_request("Open the video.", history))

    def test_status_question_wins_over_action_words(self) -> None:
        intent = classify_media_request("Show me what's playing.")
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "status")

    def test_play_request_ignores_trailing_playlist_command(self) -> None:
        intent = classify_media_request(
            "Play the song Flame and add it to my playlist."
        )
        self.assertIsNotNone(intent)
        assert intent is not None
        self.assertEqual(intent.action, "play")
        self.assertEqual(intent.query, "Flame")

    def test_normal_question_is_not_media_action(self) -> None:
        self.assertIsNone(classify_media_request("What is your favourite movie?"))
        self.assertIsNone(classify_media_request("How do I install a package?"))
        self.assertIsNone(classify_media_request("What song should I play?"))


if __name__ == "__main__":
    unittest.main()
