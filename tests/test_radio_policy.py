import os
import random
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))
import musebox_radio
import musebox_preferences


class RadioPolicyTests(unittest.TestCase):
    def test_banned_and_duplicate_ids_are_never_returned(self):
        rows = [
            {"id": "blocked", "title": "Banned", "artist": "A"},
            {"id": "seen", "title": "Played", "artist": "B"},
            {"id": "new", "title": "New", "artist": "C"},
            {"id": "new", "title": "Duplicate", "artist": "D"},
        ]
        result = musebox_radio.filter_banned(rows, {"blocked"}, {"seen"})
        self.assertEqual([row["id"] for row in result], ["new"])

    def test_collection_rows_split_liked_and_disliked_tracks(self):
        data = {
            "artists": {},
            "tracks": {
                "aaaaaa1": {"title": "Loved", "artist": "A", "likes": 2},
                "bbbbbb2": {"title": "Nope", "artist": "B", "dislikes": 1},
                "cccccc3": {"title": "Neutral", "artist": "C"},
                "dddddd4": {"title": "Liked once", "artist": "D", "likes": 1},
            },
            "banned": [],
            "seed_uses": {},
        }
        with mock.patch.object(musebox_radio.prefs, "load", return_value=data):
            liked = musebox_radio.collection_rows("liked")
            disliked = musebox_radio.collection_rows("disliked")
        self.assertEqual([row["id"] for row in liked], ["aaaaaa1", "dddddd4"])
        self.assertEqual(liked[0]["count"], 2)
        self.assertEqual([row["id"] for row in disliked], ["bbbbbb2"])

    def test_recommendations_favor_liked_artists_and_cooldown_recent_tracks(self):
        rows = [
            {"id": "liked", "title": "Liked artist", "artist": "Artist A"},
            {"id": "disliked", "title": "Disliked artist", "artist": "Artist B"},
            {"id": "recent", "title": "Recent play", "artist": "Artist C"},
        ]
        prefs = {
            "artists": {"artist a": 20, "artist b": -20},
            "tracks": {},
            "seed_uses": {},
            "banned": [],
        }
        random.seed(7)
        ranked = musebox_radio.rank_recommendations(rows, prefs, recent={"recent"})
        self.assertEqual(ranked[0]["id"], "liked")
        self.assertNotEqual(ranked[0]["id"], "recent")

    def test_seed_picker_never_returns_a_banned_search_result(self):
        rows = [
            {"id": "blocked", "title": "Banned", "artist": "Artist A"},
            {"id": "allowed", "title": "Allowed", "artist": "Artist B"},
        ]
        data = {"artists": {}, "tracks": {}, "seed_uses": {}, "banned": ["blocked"]}
        with mock.patch.object(musebox_preferences, "search", return_value=rows), \
             mock.patch.object(musebox_preferences, "load", return_value=data), \
             mock.patch.object(musebox_preferences, "save"):
            self.assertEqual(musebox_preferences.pick_seed("test query"), "allowed")

    def test_seed_picker_saves_metadata_for_first_track_title(self):
        rows = [{"id": "seed", "title": "Seed title", "artist": "Seed artist"}]
        data = {"artists": {}, "tracks": {}, "seed_uses": {}, "banned": []}
        with tempfile.TemporaryDirectory() as tmp:
            pref_path = os.path.join(tmp, "preferences.json")
            current_path = os.path.join(tmp, "current.json")
            with mock.patch.object(musebox_preferences, "PREF_PATH", pref_path), \
                 mock.patch.object(musebox_preferences, "CURRENT_PATH", current_path), \
                 mock.patch.object(musebox_preferences, "search", return_value=rows), \
                 mock.patch.object(musebox_preferences, "load", return_value=data):
                self.assertEqual(musebox_preferences.pick_seed("genre query"), "seed")
                with open(current_path, encoding="utf-8") as handle:
                    current = __import__("json").load(handle)
                self.assertEqual(current["title"], "Seed title")
                self.assertEqual(current["artist"], "Seed artist")


if __name__ == "__main__":
    unittest.main()
