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


ACTIONS = {"toggle", "play", "pause", "next", "prev", "like", "dislike", "skip",
           "ban", "unlike", "undislike", "unskip", "unban", "stop", "seek",
           "browser-audio", "mpv-audio", "sync"}
FEEDBACK_ACTIONS = {"like", "dislike", "skip", "ban", "unlike", "undislike", "unskip", "unban"}
ART_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
ART_CACHE = {}
ART_LOCK = threading.Lock()
ART_CACHE_LIMIT = 200
STREAM_CHUNK = 512 * 1024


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
                    if len(ART_CACHE) >= ART_CACHE_LIMIT:
                        ART_CACHE.pop(next(iter(ART_CACHE)), None)
                    ART_CACHE[video_id] = data
                return data
        except Exception:
            continue
    return None


def start_server(controller, host="127.0.0.1", port=8765, resolver=None):
    """Start the loopback controller; falls back to a random free port."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype, cache="no-store"):
            if isinstance(body, str):
                body = body.encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache)
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def _request_allowed(self, mutating=False):
            host = (self.headers.get("Host") or "").strip().lower()
            if host:
                if host.startswith("["):
                    name = host.split("]", 1)[0] + "]"
                elif host.count(":") == 1:
                    name = host.rsplit(":", 1)[0]
                else:
                    name = host
                if name not in ("127.0.0.1", "localhost", "[::1]"):
                    return False
            if not mutating:
                return True
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin:
                parsed = urllib.parse.urlsplit(origin)
                if parsed.scheme not in ("http", "https") or \
                        (parsed.hostname or "") not in ("127.0.0.1", "localhost", "::1"):
                    return False
            site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if site and site not in ("same-origin", "same-site", "none"):
                return False
            return True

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
            current_url = url

            def open_range(cstart, cend):
                nonlocal current_url
                last_error = None
                for attempt in range(3):
                    headers = {"User-Agent": "Mozilla/5.0", "Accept": "*/*",
                               "Range": f"bytes={cstart}-{cend}"}
                    try:
                        req = urllib.request.Request(current_url, headers=headers)
                        return urllib.request.urlopen(req, timeout=25)
                    except urllib.error.HTTPError as exc:
                        last_error = exc
                        if exc.code not in (403, 410) or attempt == 2:
                            raise
                        try:
                            fresh = resolver(video_id, force_fresh=True)
                            fresh_url = fresh[0] if isinstance(fresh, tuple) else fresh
                        except Exception:
                            fresh_url = None
                        if not fresh_url:
                            raise
                        current_url = fresh_url
                raise last_error

            def parse_range(value):
                if not value or not value.startswith("bytes="):
                    return None
                spec = value[6:].split(",")[0].strip()
                if "-" not in spec:
                    return None
                first, last = spec.split("-", 1)
                first, last = first.strip(), last.strip()
                try:
                    if not first:
                        return ("suffix", int(last)) if last else None
                    start = int(first)
                    end = int(last) if last else None
                    if start < 0 or (end is not None and end < start):
                        return None
                    return ("range", start, end)
                except ValueError:
                    return None

            def total_from(response):
                crange = response.headers.get("Content-Range") or ""
                if "/" in crange:
                    try:
                        return int(crange.rsplit("/", 1)[1])
                    except ValueError:
                        return None
                if response.status == 200:
                    length = response.headers.get("Content-Length") or ""
                    if length.isdigit():
                        return int(length)
                return None

            parsed = parse_range(self.headers.get("Range"))
            has_range = parsed is not None
            start, end = 0, None
            if parsed and parsed[0] == "suffix":
                try:
                    probe = open_range(0, 0)
                    total = total_from(probe)
                    probe.close()
                except Exception:
                    self._send(502, "upstream unreachable", "text/plain; charset=utf-8")
                    return
                if not total:
                    self._send(416, "range not satisfiable", "text/plain; charset=utf-8")
                    return
                start = max(0, total - parsed[1])
                end = total - 1
            elif parsed:
                start, end = parsed[1], parsed[2]

            chunk_end = start + STREAM_CHUNK - 1
            if end is not None:
                chunk_end = min(chunk_end, end)
            try:
                upstream = open_range(start, chunk_end)
            except urllib.error.HTTPError as exc:
                self._send(exc.code, "upstream error", "text/plain; charset=utf-8")
                return
            except Exception:
                self._send(502, "upstream unreachable", "text/plain; charset=utf-8")
                return

            headers_sent = False
            try:
                ctype = upstream.headers.get("Content-Type", "audio/webm")
                if upstream.status == 200:
                    length = upstream.headers.get("Content-Length")
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    if length:
                        self.send_header("Content-Length", length)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    headers_sent = True
                    while True:
                        data = upstream.read(64 * 1024)
                        if not data:
                            break
                        self.wfile.write(data)
                    return

                total = total_from(upstream)
                if total is None:
                    # Fallback: relay the bounded upstream response as-is.
                    self.send_response(upstream.status)
                    self.send_header("Content-Type", ctype)
                    for name in ("Content-Length", "Content-Range"):
                        value = upstream.headers.get(name)
                        if value:
                            self.send_header(name, value)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    headers_sent = True
                    while True:
                        data = upstream.read(64 * 1024)
                        if not data:
                            break
                        self.wfile.write(data)
                    return

                if has_range:
                    if end is None or end >= total:
                        end = total - 1
                    if start >= total or end < start:
                        self._send(416, "range not satisfiable", "text/plain; charset=utf-8")
                        return
                    status = 206
                else:
                    start = 0
                    end = total - 1
                    status = 200

                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(end - start + 1))
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                headers_sent = True

                # googlevideo can answer open-ended/full or >~512KB ranges with
                # HTTP 403; relay in bounded chunks and re-resolve on 403.
                pos = start
                resp = upstream
                try:
                    while pos <= end:
                        remaining = end - pos + 1
                        got = 0
                        while got < remaining:
                            data = resp.read(min(64 * 1024, remaining - got))
                            if not data:
                                break
                            self.wfile.write(data)
                            got += len(data)
                        pos += got
                        if pos > end:
                            break
                        try:
                            resp.close()
                        except Exception:
                            pass
                        if got == 0:
                            break
                        resp = open_range(pos, min(pos + STREAM_CHUNK - 1, end))
                        if resp.status != 206:
                            break
                        crange = resp.headers.get("Content-Range") or ""
                        try:
                            if int(crange.split()[1].split("-")[0]) != pos:
                                break
                        except Exception:
                            break
                finally:
                    if resp is not None:
                        try:
                            resp.close()
                        except Exception:
                            pass
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                if not headers_sent:
                    self._send(502, "upstream unreachable", "text/plain; charset=utf-8")
            finally:
                try:
                    upstream.close()
                except Exception:
                    pass

        def do_GET(self):
            split = urllib.parse.urlsplit(self.path)
            path = split.path
            params = urllib.parse.parse_qs(split.query)
            mutating = path.startswith("/action/") or path == "/start"
            if not self._request_allowed(mutating):
                self._send(403, "forbidden", "text/plain; charset=utf-8")
                return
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
                        self._send(200, data, "image/jpeg",
                                   cache="public, max-age=86400, immutable")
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
                        elif name == "sync":
                            result = controller.action(name, value={
                                "id": (params.get("id") or [""])[0],
                                "position": (params.get("position") or [""])[0],
                                "duration": (params.get("duration") or [""])[0],
                                "paused": (params.get("paused") or [""])[0],
                            })
                        elif (name in FEEDBACK_ACTIONS or name == "next") and (params.get("id") or params.get("video_id")):
                            value = (params.get("id") or params.get("video_id"))[0]
                            result = controller.action(name, value=value)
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
