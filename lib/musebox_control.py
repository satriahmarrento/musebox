#!/usr/bin/env python3
"""Loopback web app for the running musebox radio (SPA: home, search, library, player)."""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.html")


def app_page():
    with open(APP_PATH, "r", encoding="utf-8") as handle:
        return handle.read()


ACTIONS = {"toggle", "play", "pause", "next", "prev", "like", "dislike", "skip", "ban", "stop", "seek", "browser-audio"}
ART_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
ART_CACHE = {}
ART_LOCK = threading.Lock()


def fetch_art(video_id):
    if not ART_RE.match(video_id):
        return None
    with ART_LOCK:
        cached = ART_CACHE.get(video_id)
    if cached is not None:
        return cached
    for name in ("maxresdefault.jpg", "mqdefault.jpg"):
        url = f"https://i.ytimg.com/vi/{video_id}/{name}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
            if data and len(data) > 500:
                with ART_LOCK:
                    ART_CACHE[video_id] = data
                return data
        except Exception:
            continue
    with ART_LOCK:
        ART_CACHE[video_id] = None
    return None


def start_server(controller, host="127.0.0.1", port=8765, resolver=None):
    """Start the loopback controller; falls back to a random free port."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype):
            if isinstance(body, str):
                body = body.encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def _proxy_stream(self, video_id):
            """Relay real audio to the browser so Chrome creates a media session."""
            if resolver is None or not ART_RE.match(video_id):
                self._send(404, "not found", "text/plain; charset=utf-8")
                return
            try:
                url, _meta = resolver(video_id)
            except Exception:
                url = None
            if not url:
                self._send(404, "no stream", "text/plain; charset=utf-8")
                return
            headers = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}
            rng = self.headers.get("Range")
            if rng:
                headers["Range"] = rng

            def open_upstream(target):
                req = urllib.request.Request(target, headers=headers)
                return urllib.request.urlopen(req, timeout=25)

            try:
                upstream = open_upstream(url)
            except urllib.error.HTTPError as exc:
                if exc.code in (403, 410):
                    try:
                        fresh = resolver(video_id, force_fresh=True)
                        fresh_url = fresh[0] if isinstance(fresh, tuple) else fresh
                    except TypeError:
                        fresh_url = None
                    except Exception:
                        fresh_url = None
                    if fresh_url:
                        try:
                            upstream = open_upstream(fresh_url)
                        except urllib.error.HTTPError as exc2:
                            self._send(exc2.code, "upstream error", "text/plain; charset=utf-8")
                            return
                        except Exception:
                            self._send(502, "upstream unreachable", "text/plain; charset=utf-8")
                            return
                    else:
                        self._send(exc.code, "upstream error", "text/plain; charset=utf-8")
                        return
                else:
                    self._send(exc.code, "upstream error", "text/plain; charset=utf-8")
                    return
            except Exception:
                self._send(502, "upstream unreachable", "text/plain; charset=utf-8")
                return
            try:
                with upstream:
                    self.send_response(upstream.status)
                    self.send_header("Content-Type",
                                     upstream.headers.get("Content-Type", "audio/webm"))
                    length = upstream.headers.get("Content-Length")
                    if length:
                        self.send_header("Content-Length", length)
                    crange = upstream.headers.get("Content-Range")
                    if crange:
                        self.send_header("Content-Range", crange)
                    self.send_header("Accept-Ranges",
                                     upstream.headers.get("Accept-Ranges", "bytes"))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    while True:
                        chunk = upstream.read(64 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def do_GET(self):
            split = urllib.parse.urlsplit(self.path)
            path = split.path
            params = urllib.parse.parse_qs(split.query)
            try:
                if path in ("/", "/home", "/player"):
                    self._send(200, app_page(), "text/html; charset=utf-8")
                elif path == "/state":
                    self._send(200, json.dumps(controller.state()),
                               "application/json; charset=utf-8")
                elif path == "/home-data":
                    self._send(200, json.dumps(controller.home()),
                               "application/json; charset=utf-8")
                elif path == "/queue-data":
                    self._send(200, json.dumps(controller.queue()),
                               "application/json; charset=utf-8")
                elif path == "/search":
                    query = (params.get("q") or [""])[0].strip()
                    results = controller.search(query) if query else []
                    self._send(200, json.dumps({"query": query, "results": results}),
                               "application/json; charset=utf-8")
                elif path == "/start":
                    video_id = (params.get("id") or [""])[0]
                    title = (params.get("title") or [""])[0]
                    artist = (params.get("artist") or [""])[0]
                    self._send(200, json.dumps(controller.start(video_id, title, artist)),
                               "application/json; charset=utf-8")
                elif path.startswith("/stream/"):
                    self._proxy_stream(path[len("/stream/"):])
                elif path.startswith("/art/"):
                    video_id = path[5:]
                    if video_id.endswith(".jpg"):
                        video_id = video_id[:-4]
                    data = fetch_art(video_id)
                    if data:
                        self._send(200, data, "image/jpeg")
                    else:
                        self._send(404, "no artwork", "text/plain; charset=utf-8")
                elif path.startswith("/action/"):
                    name = path[len("/action/"):]
                    if name not in ACTIONS:
                        self._send(404, json.dumps({"ok": False, "message": "aksi tidak dikenal"}),
                                   "application/json; charset=utf-8")
                        return
                    try:
                        if name == "seek":
                            position = (params.get("position") or [""])[0]
                            result = controller.action(name, value=position)
                        else:
                            result = controller.action(name)
                    except Exception as exc:
                        result = {"ok": False, "message": str(exc)}
                    self._send(200, json.dumps(result or {"ok": True}),
                               "application/json; charset=utf-8")
                else:
                    self._send(404, "not found", "text/plain; charset=utf-8")
            except Exception as exc:
                self._send(500, "error: " + str(exc), "text/plain; charset=utf-8")

    server = None
    for _ in range(24):
        try:
            server = ThreadingHTTPServer((host, port), Handler)
            break
        except OSError:
            if port == 0:
                raise
            time.sleep(0.25)
    if server is None:
        server = ThreadingHTTPServer((host, 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
