import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
                           "Banned Songs", "History", "Baru diputar", "/search",
                           "/start", "bottom-nav", "mini-dock", "view-player",
                           "hashchange", "row-remove", "i-trash", "removeOption"):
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
            result = json.loads(urllib.request.urlopen(base + "/action/unlike?id=abc123").read())
            self.assertEqual(result["ok"], True)
            result = json.loads(urllib.request.urlopen(base + "/action/next?id=abc123").read())
            self.assertEqual(result["ok"], True)
            result = json.loads(urllib.request.urlopen(
                base + "/action/sync?id=abc123&position=12.5&duration=180&paused=0"
            ).read())
            self.assertEqual(result["ok"], True)
            self.assertEqual(controller.calls[:5],
                             ["start:abc123", "next", "seek:42.5", "unlike:abc123", "next:abc123"])
            self.assertEqual(controller.calls[5],
                             "sync:{'id': 'abc123', 'position': '12.5', 'duration': '180', 'paused': '0'}")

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

            for headers in ({"Origin": "http://evil.example"},
                            {"Sec-Fetch-Site": "cross-site"}):
                request = urllib.request.Request(base + "/action/like",
                                                 headers=headers)
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request)
                self.assertEqual(caught.exception.code, 403)
                caught.exception.close()
            request = urllib.request.Request(base + "/states")
            request.add_header("Host", "evil.example")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            self.assertEqual(caught.exception.code, 403)
            caught.exception.close()
            # Top-level page loads with a loopback Host (with or without port)
            # must never be blocked.
            request = urllib.request.Request(base + "/", headers={"Host": "localhost"})
            with urllib.request.urlopen(request) as page:
                self.assertEqual(page.status, 200)
        finally:
            server.shutdown()
            server.server_close()


class StreamProxyTests(unittest.TestCase):
    def test_proxy_chunks_ranges_and_recovers_from_403(self):
        payload = bytes(range(256)) * 4096  # 1 MiB
        state = {"fresh": 0, "ranges": []}

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if "/stale/" in self.path:
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                rng = self.headers.get("Range", "")
                parts = rng[6:].split("-") if rng.startswith("bytes=") else []
                if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                start, end = int(parts[0]), int(parts[1])
                if start >= len(payload) or end - start + 1 > 512 * 1024:
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(end, len(payload) - 1)
                body = payload[start:end + 1]
                state["ranges"].append((start, end))
                self.send_response(206)
                self.send_header("Content-Type", "audio/webm")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Range",
                                 f"bytes {start}-{end}/{len(payload)}")
                self.end_headers()
                self.wfile.write(body)

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        upstream.daemon_threads = True
        threading.Thread(target=upstream.serve_forever, daemon=True).start()

        def resolver(video_id, force_fresh=False):
            if force_fresh:
                state["fresh"] += 1
                return (f"http://127.0.0.1:{upstream.server_port}/fresh/{video_id}", {})
            return (f"http://127.0.0.1:{upstream.server_port}/stale/{video_id}", {})

        server = musebox_control.start_server(object(), port=0, resolver=resolver)
        try:
            base = f"http://127.0.0.1:{server.server_port}"

            request = urllib.request.Request(base + "/stream/abc123",
                                             headers={"Range": "bytes=0-"})
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.read(), payload)
                total = response.headers["Content-Range"].rsplit("/", 1)[1]
                self.assertEqual(int(total), len(payload))
            self.assertGreaterEqual(state["fresh"], 1)
            self.assertTrue(all(end - start + 1 <= 512 * 1024
                                for start, end in state["ranges"]))

            request = urllib.request.Request(base + "/stream/abc123",
                                             headers={"Range": "bytes=100-199"})
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.headers["Content-Range"],
                                 f"bytes 100-199/{len(payload)}")
                self.assertEqual(response.read(), payload[100:200])

            request = urllib.request.Request(base + "/stream/abc123",
                                             headers={"Range": "bytes=-128"})
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.headers["Content-Range"],
                                 f"bytes {len(payload)-128}-{len(payload)-1}/{len(payload)}")
                self.assertEqual(response.read(), payload[-128:])

            with urllib.request.urlopen(base + "/stream/abc123", timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), payload)
        finally:
            server.shutdown()
            server.server_close()
            upstream.shutdown()
            upstream.server_close()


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
        self.control.action("mpv-audio")
        self.assertEqual(self.player.commands[-1], ("set_property", "mute", False))
        self.assertFalse(self.player.props["mute"])

    def test_state_includes_server_pid(self):
        self.assertIsInstance(self.control.state()["pid"], int)

    def test_start_rejects_banned_seed_without_spawning(self):
        with mock.patch.object(musebox_radio.prefs, "load",
                               return_value={"banned": ["blocked1"]}), \
             mock.patch.object(musebox_radio.subprocess, "Popen") as popen:
            result = self.control.start("blocked1")
        self.assertFalse(result["ok"])
        popen.assert_not_called()

    def test_state_reports_taste_flags_for_current_track(self):
        data = {"tracks": {"abc": {"likes": 2, "dislikes": 1}},
                "banned": ["abc"], "artists": {}}
        with mock.patch.object(musebox_radio.prefs, "load", return_value=data):
            state = self.control.state()
        self.assertEqual(state["likes"], 2)
        self.assertEqual(state["dislikes"], 1)
        self.assertTrue(state["banned"])

    def test_queue_returns_upcoming_tracks(self):
        self.entries.append({"id": "next1", "title": "Next", "artist": "B"})
        self.assertEqual(self.control.queue()["upcoming"][0]["id"], "next1")
        state = self.control.state()
        self.assertEqual(state["next"]["id"], "next1")
        self.assertEqual([r["id"] for r in state["upcoming"]], ["next1"])

    def test_next_with_from_id_avoids_double_skip(self):
        self.entries.append({"id": "next1", "title": "Next", "artist": "B"})
        res = self.control.action("next", "other")
        self.assertEqual(res["skipped"], False)
        self.assertIn("state", res)
        self.assertEqual(self.player.commands, [])
        self.player.props["playlist-pos"] = 0
        orig_command = self.player.command
        def advance(*args):
            ok = orig_command(*args)
            if args == ("playlist-next", "force"):
                self.player.props["playlist-pos"] = 1
            return ok
        self.player.command = advance
        res = self.control.action("next", "abc")
        self.assertEqual(res["skipped"], True)
        self.assertEqual(res["state"]["id"], "next1")
        self.assertEqual(self.player.commands[-1], ("playlist-next", "force"))

    def test_queue_is_empty_while_mpv_is_idle(self):
        self.player.props["playlist-pos"] = -1
        self.assertEqual(self.control.queue()["upcoming"], [])
        self.assertIsNone(self.control.state()["next"])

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
        empty = {"tracks": {}, "banned": [], "artists": {}}
        with mock.patch.object(musebox_radio.prefs, "log_event") as log_event, \
             mock.patch.object(musebox_radio.prefs, "load", return_value=empty):
            self.control.action("like")
            log_event.assert_called_with("like", "abc", "Song", "Artist")
            self.control.action("ban")
            log_event.assert_called_with("ban", "abc", "Song", "Artist")
        self.assertEqual(self.player.commands[-1], ("playlist-next", "force"))

    def test_feedback_delete_actions_use_target_track(self):
        data = {"tracks": {"abc": {"title": "Song", "artist": "Artist"}},
                "banned": ["abc"], "artists": {}}
        with mock.patch.object(musebox_radio.prefs, "load", return_value=data), \
             mock.patch.object(musebox_radio.prefs, "remove_event",
                               return_value=True) as remove_event:
            for action, value in (("unlike", None), ("undislike", "other12"),
                                  ("unban", "abc"), ("unskip", None)):
                self.assertTrue(self.control.action(action, value)["ok"])
        self.assertEqual([call.args for call in remove_event.call_args_list],
                         [("unlike", "abc"), ("undislike", "other12"),
                          ("unban", "abc"), ("unskip", "abc")])
        with mock.patch.object(musebox_radio.prefs, "load", return_value=data), \
             mock.patch.object(musebox_radio.prefs, "remove_event",
                               return_value=False):
            self.assertFalse(self.control.action("unban", "abc")["ok"])


class BrowserPlayerTests(unittest.TestCase):
    def test_browser_player_lifecycle_and_sync(self):
        player = musebox_radio.BrowserPlayer()
        entries = [{"id": "t1", "title": "One", "artist": "A"}]
        control = musebox_radio.RadioControl(player, entries, threading.Lock())
        self.assertIsNone(player.proc.poll())
        self.assertTrue(player.play("http://127.0.0.1/stream/t1", "One"))
        self.assertTrue(player.append("http://127.0.0.1/stream/t2", "Two"))
        entries.append({"id": "t2", "title": "Two", "artist": "B"})
        self.assertTrue(player.append("http://127.0.0.1/stream/t3", "Three"))
        entries.append({"id": "t3", "title": "Three", "artist": "C"})

        state = control.state()
        self.assertTrue(state["browser_only"])
        self.assertEqual(state["id"], "t1")
        self.assertEqual([r["id"] for r in state["upcoming"]], ["t2", "t3"])

        # Sync updates matching track, ignores stale track IDs.
        res = control.action("sync", {"id": "t1", "position": "45.5", "duration": "200", "paused": "0"})
        self.assertTrue(res["applied"])
        res = control.action("sync", {"id": "stale", "position": "99", "duration": "200", "paused": "1"})
        self.assertFalse(res["applied"])
        state = control.state()
        self.assertEqual(state["position"], 45.5)
        self.assertEqual(state["duration"], 200.0)
        self.assertFalse(state["paused"])

        # Next advances synchronously without waiting or double-skipping.
        res = control.action("next", "t1")
        self.assertTrue(res["skipped"])
        self.assertEqual(res["state"]["id"], "t2")
        self.assertEqual(res["state"]["position"], 0.0)
        self.assertEqual([r["id"] for r in res["state"]["upcoming"]], ["t3"])
        res = control.action("next", "t1")
        self.assertFalse(res["skipped"])
        self.assertEqual(res["state"]["id"], "t2")

        # Remove adjusts playlist count/pos, quit ends wait().
        player.command("playlist-remove", 2)
        entries.pop(2)
        self.assertEqual(player.query(None, "playlist-count"), 2)
        player.command("playlist-prev")
        self.assertEqual(control.state()["id"], "t1")
        player.command("quit")
        self.assertEqual(player.proc.poll(), 0)
        self.assertEqual(player.wait(), 0)


if __name__ == "__main__":
    unittest.main()
