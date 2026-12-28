import glob
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))
import musebox_preferences as prefs


class PreferenceStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pref_path = os.path.join(self.tmp.name, "preferences.json")
        self.current_path = os.path.join(self.tmp.name, "current.json")
        patches = [
            mock.patch.object(prefs, "CONFIG_DIR", self.tmp.name),
            mock.patch.object(prefs, "PREF_PATH", self.pref_path),
            mock.patch.object(prefs, "CURRENT_PATH", self.current_path),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        prefs._CACHE["stat"] = None
        prefs._CACHE["data"] = None

    def test_concurrent_events_are_not_lost(self):
        errors = []

        def log_like(index):
            try:
                prefs.log_event("like", f"vid{index:05d}", "Title", "Artist")
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)

        with redirect_stdout(io.StringIO()):
            threads = [threading.Thread(target=log_like, args=(i,)) for i in range(12)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        data = prefs.load()
        self.assertEqual(len(data["tracks"]), 12)
        self.assertTrue(all(track.get("likes") == 1
                            for track in data["tracks"].values()))

    def test_corrupt_preferences_is_backed_up_not_silently_overwritten(self):
        with open(self.pref_path, "w", encoding="utf-8") as handle:
            handle.write("{broken json")
        data = prefs.load()
        self.assertEqual(data["tracks"], {})
        backups = glob.glob(self.pref_path + ".corrupt-*")
        self.assertEqual(len(backups), 1)
        with open(backups[0], encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "{broken json")

    def test_non_dict_preferences_is_backed_up_and_wrong_key_types_are_repaired(self):
        with open(self.pref_path, "w", encoding="utf-8") as handle:
            handle.write("[]")
        self.assertEqual(prefs.load()["banned"], [])
        self.assertEqual(len(glob.glob(self.pref_path + ".corrupt-*")), 1)

        with open(self.pref_path, "w", encoding="utf-8") as handle:
            json.dump({"artists": [], "tracks": [], "banned": {}, "seed_uses": []},
                      handle)
        data = prefs.load()
        self.assertEqual(data["artists"], {})
        self.assertEqual(data["tracks"], {})
        self.assertEqual(data["banned"], [])
        self.assertEqual(data["seed_uses"], {})

    def test_log_event_ignores_empty_video_id(self):
        with redirect_stdout(io.StringIO()):
            prefs.log_event("ban", "", "No id", "Artist")
        data = prefs.load()
        self.assertEqual(data["banned"], [])
        self.assertEqual(data["tracks"], {})
        history = os.path.join(self.tmp.name, "history.jsonl")
        self.assertFalse(os.path.exists(history))

    def test_load_sees_external_preferences_update(self):
        prefs.save({"artists": {"a": 1}, "tracks": {}, "banned": [],
                    "seed_uses": {}})
        self.assertEqual(prefs.load()["artists"], {"a": 1})
        with open(self.pref_path, "w", encoding="utf-8") as handle:
            json.dump({"artists": {"b": 2}, "tracks": {}, "banned": ["x"],
                       "seed_uses": {}}, handle)
        self.assertEqual(prefs.load()["artists"], {"b": 2})


if __name__ == "__main__":
    unittest.main()
