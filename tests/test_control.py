import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))
import musebox_control
import musebox_radio


class FakePlayer:
    sock = None

    def __init__(self):
        self.commands = []
        self.props = {
            "playlist-pos": 0,
            "time-pos": 12.5,
            "duration": 180.0,
            "pause": False,
        }

    def query(self, sock, prop):
        return self.props.get(prop)

    def command(self, *args):
        self.commands.append(args)
        if args == ("cycle", "pause"):
            self.props["pause"] = not self.props["pause"]
        elif args[:2] == ("set_property", "pause"):
            self.props["pause"] = bool(args[2])
        elif args[:2] == ("set_property", "mute"):
            self.props["mute"] = bool(args[2])
        return True


class ControlServerTests(unittest.TestCase):
    def test_page_state_and_action_endpoints(self):
        class Controller:
            def __init__(self):
                self.calls = []

            def state(self):
                return {"title": "Song", "artist": "Artist", "paused": False,
                        "position": 1, "duration": 10}

            def action(self, name, value=None):
                self.calls.append(name if value is None else f"{name}:{value}")
                return {"ok": True, "message": name}

            def home(self):
                return {"recent": [], "history": [],
                        "liked": [{"id": "abc123", "title": "Liked", "artist": "A", "count": 1}],
                        "disliked": [], "artists": [],
                        "stats": {"tracks": 1, "banned": 0, "liked": 1,
                                  "disliked": 0, "history": 0}}

            def search(self, query):
                return [{"id": "s12345", "title": "Result " + query, "artist": "A"}]

            def queue(self):
                return {"upcoming": [{"id": "next12", "title": "Next", "artist": "B"}]}

            def start(self, video_id, title="", artist=""):
                self.calls.append("start:" + video_id)
                return {"ok": True, "id": video_id}

        controller = Controller()
        server = musebox_control.start_server(controller, port=0)
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            home = urllib.request.urlopen(base + "/").read().decode()
            for marker in ("Mau dengar apa", "Liked Songs", "Disliked Songs",
                           "History", "Baru diputar", "/search", "/start",
                           "bottom-nav", "mini-dock", "view-player",
                           "hashchange"):
                self.assertIn(marker, home)

            page = urllib.request.urlopen(base + "/player").read().decode()
            for marker in ("toggle", "prev", "next", "like", "dislike", "ban",
                           "mediaSession", "setActionHandler", "MediaMetadata",
                           "/art/", "/stream/", "id=\"audio\"",
                           "id=\"p-seek\"", "type=\"range\"", "/action/seek?position="):
                self.assertIn(marker, page)

            home_data = json.loads(urllib.request.urlopen(base + "/home-data").read())
            self.assertEqual(home_data["liked"][0]["id"], "abc123")

            queue = json.loads(urllib.request.urlopen(base + "/queue-data").read())
            self.assertEqual(queue["upcoming"][0]["id"], "next12")

            results = json.loads(urllib.request.urlopen(base + "/search?q=test").read())
            self.assertEqual(results["results"][0]["title"], "Result test")

            started = json.loads(urllib.request.urlopen(base + "/start?id=abc123").read())
            self.assertEqual(started["ok"], True)

            state = json.loads(urllib.request.urlopen(base + "/state").read())
            self.assertEqual(state["title"], "Song")

            result = json.loads(urllib.request.urlopen(base + "/action/next").read())
            self.assertEqual(result["ok"], True)
            result = json.loads(urllib.request.urlopen(base + "/action/seek?position=42.5").read())
            self.assertEqual(result["ok"], True)
            self.assertEqual(controller.calls, ["start:abc123", "next", "seek:42.5"])

            with mock.patch.object(musebox_control, "fetch_art", return_value=b"\xff\xd8jpeg"):
                with urllib.request.urlopen(base + "/art/abc123.jpg") as art:
                    self.assertEqual(art.status, 200)
                    self.assertEqual(art.headers.get_content_type(), "image/jpeg")

            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(base + "/action/nope")
            caught.exception.close()
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(base + "/stream/abc123")
            caught.exception.close()
        finally:
            server.shutdown()
            server.server_close()


class RadioControlTests(unittest.TestCase):
    def setUp(self):
        self.player = FakePlayer()
        self.entries = [{"id": "abc", "title": "Song", "artist": "Artist"}]
        self.control = musebox_radio.RadioControl(self.player, self.entries, threading.Lock())

    def test_state_returns_current_track_and_playback_properties(self):
        state = self.control.state()
        self.assertEqual(state["title"], "Song")
        self.assertEqual(state["artist"], "Artist")
        self.assertEqual(state["position"], 12.5)
        self.assertFalse(state["paused"])

    def test_transport_actions(self):
        self.control.action("toggle")
        self.assertEqual(self.player.commands[-1], ("cycle", "pause"))
        self.control.action("pause")
        self.assertEqual(self.player.commands[-1], ("set_property", "pause", True))
        self.assertTrue(self.player.props["pause"])
        self.control.action("play")
        self.assertEqual(self.player.commands[-1], ("set_property", "pause", False))
        self.assertFalse(self.player.props["pause"])
        self.control.action("next")
        self.assertEqual(self.player.commands[-1], ("playlist-next", "force"))
        self.control.action("prev")
        self.assertEqual(self.player.commands[-1], ("playlist-prev", "force"))
        self.control.action("stop")
        self.assertEqual(self.player.commands[-1], ("quit",))

    def test_browser_audio_mutes_mpv(self):
        self.control.action("browser-audio")
        self.assertEqual(self.player.commands[-1], ("set_property", "mute", True))
        self.assertTrue(self.player.props["mute"])

    def test_queue_returns_upcoming_tracks(self):
        self.entries.append({"id": "next1", "title": "Next", "artist": "B"})
        self.assertEqual(self.control.queue()["upcoming"][0]["id"], "next1")

    def test_queue_is_empty_while_mpv_is_idle(self):
        self.player.props["playlist-pos"] = -1
        self.assertEqual(self.control.queue()["upcoming"], [])

    def test_pending_ahead_handles_idle_and_unknown_values(self):
        self.assertEqual(musebox_radio.pending_ahead(-1, 4), 0)
        self.assertEqual(musebox_radio.pending_ahead(None, 4), 0)
        self.assertEqual(musebox_radio.pending_ahead(0, 4), 3)
        self.assertEqual(musebox_radio.pending_ahead(3, 4), 0)

    def test_seek_action_clamps_to_track_duration(self):
        self.assertEqual(self.control.action("seek", 42.5),
                         {"ok": True, "position": 42.5})
        self.assertEqual(self.player.commands[-1], ("seek", 42.5, "absolute"))
        self.assertEqual(self.control.action("seek", 999),
                         {"ok": True, "position": 180.0})
        self.assertEqual(self.player.commands[-1], ("seek", 180.0, "absolute"))
        self.assertEqual(self.control.action("seek", -5),
                         {"ok": True, "position": 0.0})
        self.assertEqual(self.player.commands[-1], ("seek", 0.0, "absolute"))
        self.assertFalse(self.control.action("seek", "nope")["ok"])
        self.assertFalse(self.control.action("seek", "nan")["ok"])

    def test_like_and_ban_feedback(self):
        with mock.patch.object(musebox_radio.prefs, "log_event") as log_event:
            self.control.action("like")
            log_event.assert_called_with("like", "abc", "Song", "Artist")
            self.control.action("ban")
            log_event.assert_called_with("ban", "abc", "Song", "Artist")
        self.assertEqual(self.player.commands[-1], ("playlist-next", "force"))


if __name__ == "__main__":
    unittest.main()
