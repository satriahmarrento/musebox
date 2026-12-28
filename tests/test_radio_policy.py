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
            "banned": ["aaaaaa1"],
            "seed_uses": {},
        }
        with mock.patch.object(musebox_radio.prefs, "load", return_value=data):
            liked = musebox_radio.collection_rows("liked")
            disliked = musebox_radio.collection_rows("disliked")
            banned = musebox_radio.collection_rows("banned")
        self.assertEqual([row["id"] for row in liked], ["dddddd4"])
        self.assertEqual([row["id"] for row in disliked], ["bbbbbb2"])
        self.assertEqual([row["id"] for row in banned], ["aaaaaa1"])
        self.assertEqual(banned[0]["title"], "Loved")

    def test_mood_routing_does_not_capture_artist_names(self):
        self.assertTrue(musebox_radio.MOOD_RE.match("lofi hip hop"))
        self.assertTrue(musebox_radio.MOOD_RE.match("chill"))
        self.assertTrue(musebox_radio.MOOD_RE.match("hip hop"))
        self.assertFalse(musebox_radio.MOOD_RE.match("Pop Smoke"))
        self.assertFalse(musebox_radio.MOOD_RE.match("Rock and Roll"))
        self.assertFalse(musebox_radio.MOOD_RE.match("Jazz Cafe"))

    def test_rank_rotates_recent_artists_and_caps_same_artist(self):
        rows = [
            {"id": "a1", "title": "A1", "artist": "Artist A"},
            {"id": "a2", "title": "A2", "artist": "Artist A"},
            {"id": "a3", "title": "A3", "artist": "Artist A"},
            {"id": "a4", "title": "A4", "artist": "Artist A"},
            {"id": "b1", "title": "B1", "artist": "Artist B"},
            {"id": "c1", "title": "C1", "artist": "Artist C"},
        ]
        prefs = {"artists": {"artist a": 3}, "tracks": {}, "seed_uses": {}, "banned": []}
        random.seed(4)
        ranked = musebox_radio.rank_recommendations(
            rows, prefs, previous_artist="Artist A", recent_artists={"artist a": 6}
        )
        top4 = [row["artist"] for row in ranked[:4]]
        self.assertLessEqual(top4.count("Artist A"), 2)
        self.assertIn("Artist B", top4)
        self.assertIn(ranked[0]["artist"], ("Artist B", "Artist C"))
        self.assertNotEqual(ranked[0]["artist"], "Artist A")

    def test_related_liked_seeds_stay_in_current_artist_context(self):
        prefs = {"tracks": {
            "joji1": {"title": "Joji A", "artist": "Joji", "likes": 1},
            "joji2": {"title": "Joji B", "artist": "Joji", "likes": 3},
            "hiphop1": {"title": "Hip Hop", "artist": "Drake", "likes": 5},
            "joji_banned": {"title": "Joji Banned", "artist": "Joji", "likes": 9},
        }}
        primary = [
            {"id": "p1", "title": "Song", "artist": "Joji"},
            {"id": "p2", "title": "Other", "artist": "Rex Orange County"},
        ]
        related = musebox_radio.related_liked_seed_ids(
            prefs, primary, current_artist="Joji", banned={"joji_banned"}
        )
        self.assertEqual(related, ["joji2", "joji1"])

    def test_pick_seed_does_not_inject_unrelated_liked_artists(self):
        rows = [{"id": "seed1", "title": "Lofi", "artist": "Artist A"}]
        data = {"artists": {"some other artist": 9.0}, "tracks": {}, "seed_uses": {},
                "banned": []}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(musebox_preferences, "PREF_PATH",
                                   os.path.join(tmp, "preferences.json")), \
                 mock.patch.object(musebox_preferences, "CURRENT_PATH",
                                   os.path.join(tmp, "current.json")), \
                 mock.patch.object(musebox_preferences, "search", return_value=rows) as search:
                with mock.patch.object(musebox_preferences, "load", return_value=data):
                    with mock.patch.object(musebox_preferences, "save"):
                        self.assertEqual(musebox_preferences.pick_seed("lofi"), "seed1")
        search.assert_called_once_with("lofi")

    def test_liked_seed_ids_sort_by_likes_and_skip_banned(self):
        prefs = {"tracks": {
            "z": {"likes": 1}, "a": {"likes": 3}, "banned": {"likes": 5},
            "none": {"plays": 2},
        }}
        self.assertEqual(musebox_radio.liked_seed_ids(prefs, {"banned"}), ["a", "z"])

    def test_recent_artist_counts_reads_recent_plays(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "history.jsonl"), "w", encoding="utf-8") as handle:
                handle.write('{"kind":"play","id":"x","artist":"Artist A"}\n')
                handle.write('{"kind":"like","id":"x","artist":"Artist A"}\n')
                handle.write('{"kind":"play","id":"y","artist":"Artist B"}\n')
            with mock.patch.object(musebox_radio, "CONFIG_DIR", tmp):
                counts = musebox_radio.recent_artist_counts()
        self.assertEqual(counts, {"artist b": 1, "artist a": 1})

    def test_stale_cached_403_url_is_replaced_with_fresh_resolution(self):
        cached = {"vid123": {"url": "https://stale.example/403", "ts": 9e18}}
        with mock.patch.object(musebox_radio, "_cache_load", return_value=cached), \
             mock.patch.object(musebox_radio, "_cache_delete") as cache_delete, \
             mock.patch.object(musebox_radio, "probe_url", return_value=False), \
             mock.patch.object(musebox_radio, "resolve_innertube",
                               return_value=("https://fresh.example/audio", {"title": "T"})) as inner, \
             mock.patch.object(musebox_radio, "_cache_store") as cache_store:
            url, meta = musebox_radio.resolve_track("vid123")
        self.assertEqual(url, "https://fresh.example/audio")
        self.assertEqual(meta["title"], "T")
        cache_delete.assert_called_once_with("vid123")
        inner.assert_called_once_with("vid123", force_visitor=False)
        cache_store.assert_called_once()

    def test_ytdlp_fallback_skips_validated_bad_urls(self):
        def fake_run(args, **kwargs):
            return type("P", (), {
                "stdout": "https://bad.example/403\nhttps://good.example/audio\n"
            })()
        with mock.patch.object(musebox_radio.subprocess, "run", side_effect=fake_run) as run, \
             mock.patch.object(musebox_radio, "probe_url",
                               side_effect=lambda url: "good.example" in url) as probe:
            url = musebox_radio.resolve_ytdlp("vid123")
        self.assertEqual(url, "https://good.example/audio")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(probe.call_count, 2)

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
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(musebox_preferences, "PREF_PATH",
                                   os.path.join(tmp, "preferences.json")), \
                 mock.patch.object(musebox_preferences, "CURRENT_PATH",
                                   os.path.join(tmp, "current.json")), \
                 mock.patch.object(musebox_preferences, "search", return_value=rows), \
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
