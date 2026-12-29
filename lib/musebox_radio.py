#!/usr/bin/env python3
"""YouTube Music radio: prefetched streams, titles on screen, like/dislike keys.

Why the prefetch: mpv's ytdl hook runs yt-dlp per track (~5s on Termux) before
audio starts, which is the "always buffering" symptom. URLs are resolved ahead
of time and appended to a single mpv over IPC instead.

Keys (active while playing):
    L  like        D  dislike        B  ban
"""

import itertools
import json
import math
import os
import random
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import musebox_preferences as prefs  # noqa: E402  (local module in ~/.config/musebox/lib)
import musebox_control  # noqa: E402

CONFIG_DIR = os.path.expanduser("~/.config/musebox")
LIB_DIR = os.path.dirname(os.path.abspath(__file__))
LOCK_PATH = os.path.join(CONFIG_DIR, "radio.lock")
IPC_PATH = os.path.join(CONFIG_DIR, "radio.sock")
CACHE_PATH = os.path.join(CONFIG_DIR, "url_cache.json")
VISITOR_PATH = os.path.join(CONFIG_DIR, "visitor.json")
CURRENT_PATH = os.path.join(CONFIG_DIR, "current.json")
KEYS_PATH = os.path.join(CONFIG_DIR, "radio-keys.conf")
CONTROL_PATH = os.path.join(CONFIG_DIR, "control.json")
FEEDBACK = os.path.join(LIB_DIR, "feedback.sh")

CACHE_TTL = 900
VISITOR_TTL = 30 * 60
CLIENT_VERSION = "1.20261117.06.00"
USER_AGENT = ("Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36")
FORMATS = ["251", "140", "250", "249", "234", "233", "139"]
PREFETCH_AHEAD = 3
MPV_AHEAD = 3
CACHE_LOCK = threading.Lock()
MOOD_RE = re.compile(
    r"^(lofi(\s+hip\s*hop)?|chill|hip\s*hop|rock|jazz|pop|rap|mood|mix)"
    r"(\s+(music|mix|playlist|beats|vibes))?$",
    re.I,
)


def _write_json_atomic(path, payload, indent=None):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".",
                               suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=indent)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

# VisionOS needs no JS player and returns direct audio URLs in one request.
# YouTube demands a visitorData token or it answers LOGIN_REQUIRED.
PLAYER_URL = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
PAGE_URL = "https://www.youtube.com/"
PLAYER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/26.0 Safari/605.1.15")
PLAYER_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": PLAYER_UA,
    "X-YouTube-Client-Name": "101",
    "X-YouTube-Client-Version": "1.02",
}
PLAYER_CONTEXT = {"client": {
    "clientName": "VISIONOS", "clientVersion": "1.02",
    "deviceMake": "Apple", "deviceModel": "RealityDevice17,1",
    "userAgent": PLAYER_UA, "osName": "visionOS", "osVersion": "26.5.23O471",
    "hl": "en", "gl": "US",
}}
_VISITOR = {"value": None, "ts": 0.0}
_VISITOR_LOCK = threading.Lock()


# ------------------------------------------------------------------ YTM data

def fetch_queue(seed_id, limit=20):
    """Return [{id,title,artist,duration}] starting with the seed."""
    try:
        from urllib.request import Request, urlopen
    except Exception:
        return []

    try:
        payload = {
            "context": {"client": {"clientName": "WEB_REMIX",
                                   "clientVersion": CLIENT_VERSION,
                                   "hl": "en", "gl": "US"}},
            "videoId": seed_id,
            "playlistId": "RDAMVM" + seed_id,
        }
        req = Request("https://music.youtube.com/youtubei/v1/next",
                      data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json",
                               "User-Agent": USER_AGENT})
        with urlopen(req, timeout=20) as resp:
            data = json.load(resp)
    except Exception:
        return []

    rows = []

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        panel = node.get("playlistPanelVideoRenderer")
        if panel:
            vid = panel.get("videoId")
            title = "".join(r.get("text", "") for r in (panel.get("title", {}).get("runs") or []))
            artist = "".join(r.get("text", "") for r in
                             (panel.get("shortBylineText", {}).get("runs") or []))
            length = "".join(r.get("text", "") for r in
                             (panel.get("lengthText", {}).get("runs") or []))
            if vid:
                rows.append({"id": vid, "title": title, "artist": artist,
                             "duration": length})
        for value in node.values():
            walk(value)

    walk(data)
    seen, queue = set(), []
    for row in rows:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        queue.append(row)
        if len(queue) >= limit:
            break
    return queue


def recent_track_ids(limit=120):
    """Return recent played track IDs (play events only), newest first."""
    path = os.path.join(CONFIG_DIR, "history.jsonl")
    ids = set()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            rows = deque(handle, maxlen=max(limit * 3, 120))
        for line in reversed(rows):
            try:
                event = json.loads(line)
            except Exception:
                continue
            if event.get("kind") == "play" and event.get("id"):
                ids.add(event["id"])
                if len(ids) >= limit:
                    break
    except Exception:
        pass
    return ids


def recent_artist_counts(limit=80):
    """Play counts per artist over recent history, used as a rotation cooldown."""
    path = os.path.join(CONFIG_DIR, "history.jsonl")
    counts = {}
    plays = 0
    try:
        with open(path, "r", encoding="utf-8") as handle:
            rows = deque(handle, maxlen=max(limit * 3, 200))
        for line in reversed(rows):
            try:
                event = json.loads(line)
            except Exception:
                continue
            if event.get("kind") != "play":
                continue
            artist = (event.get("artist") or "").strip().lower()
            if artist:
                counts[artist] = counts.get(artist, 0) + 1
            plays += 1
            if plays >= limit:
                break
    except Exception:
        pass
    return counts


def pending_ahead(pos, count):
    """Queued tracks after the current one; 0 when mpv is idle or unknown."""
    if not isinstance(pos, int) or pos < 0 or not isinstance(count, int) or count <= 0:
        return 0
    return max(0, count - pos - 1)


def filter_banned(rows, banned, seen=()):
    """Never enqueue a banned track; de-duplicate the batch and session."""
    blocked = set(banned) | set(seen)
    result = []
    for row in rows:
        video_id = row.get("id")
        if video_id and video_id not in blocked:
            blocked.add(video_id)
            result.append(row)
    return result


def rank_recommendations(rows, preferences, recent=(), previous_artist="",
                         recent_artists=None):
    """Taste-weighted shuffle with artist cooldowns and discovery.

    Signals: liked/disliked tracks, artist affinity (capped), recent-track
    cooldown, recent-artist rotation, per-batch artist cap, unseen-artist
    discovery bonus, and a small exploration term from score_track.
    """
    now = time.time()
    recent = set(recent)
    recent_artists = recent_artists or {}
    candidates = list(rows)
    fresh = [row for row in candidates if row["id"] not in recent]
    if fresh:
        candidates = fresh

    ordered = []
    batch_artists = {}
    while candidates:
        scores = []
        for row in candidates:
            value = prefs.score_track(row, preferences, now)
            artist = (row.get("artist") or "").strip().lower()
            track = preferences.get("tracks", {}).get(row["id"], {})
            affinity = float(preferences.get("artists", {}).get(artist, 0)) if artist else 0.0
            if artist:
                # Rotation: artists heard a lot recently get pushed down.
                value -= 16.0 * min(6, recent_artists.get(artist, 0))
                value -= 28.0 * batch_artists.get(artist, 0)
                if batch_artists.get(artist, 0) >= 2:
                    value -= 140.0
                if previous_artist and artist == previous_artist.strip().lower():
                    value -= 40.0
                if artist not in recent_artists and affinity > -1.0:
                    value += 8.0  # discovery: introduce a connected, unheard artist
                if affinity < -2.0:
                    value -= 35.0 * min(3.0, abs(affinity) / 2.0)
            elif float(track.get("plays", 0)) == 0:
                value += 5.0
            scores.append(value)
        floor = min(scores)
        weights = [max(1.0, score - floor + 1.0) for score in scores]
        index = random.choices(range(len(candidates)), weights=weights, k=1)[0]
        row = candidates.pop(index)
        ordered.append(row)
        artist = (row.get("artist") or "").strip().lower()
        if artist:
            batch_artists[artist] = batch_artists.get(artist, 0) + 1
        previous_artist = row.get("artist") or previous_artist
    return ordered


# -------------------------------------------------------------- media lookup

def _cache_load():
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _cache_store(video_id, url, meta=None):
    try:
        with CACHE_LOCK:
            now = time.time()
            data = {k: v for k, v in _cache_load().items()
                    if isinstance(v, dict) and now - v.get("ts", 0) < CACHE_TTL}
            entry = {"url": url, "ts": now}
            for key in ("title", "artist"):
                if meta and meta.get(key):
                    entry[key] = meta[key]
            data[video_id] = entry
            _write_json_atomic(CACHE_PATH, data)
    except Exception:
        pass


def get_visitor(force=False):
    """Cached anonymous visitorData token; fetched from the homepage if absent."""
    with _VISITOR_LOCK:
        now = time.time()
        if (not force and _VISITOR["value"]
                and now - _VISITOR.get("ts", 0) < VISITOR_TTL):
            return _VISITOR["value"]
        saved = {}
        try:
            with open(VISITOR_PATH, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
        except Exception:
            saved = {}
        if not force:
            value = saved.get("value")
            if (value and now - saved.get("ts", 0) < VISITOR_TTL):
                _VISITOR["value"] = value
                _VISITOR["ts"] = saved.get("ts", now)
                return value
        value = None
        try:
            req = Request(PAGE_URL, headers={"User-Agent": PLAYER_UA,
                                             "Accept-Language": "en-US,en;q=0.9"})
            with urlopen(req, timeout=8) as resp:
                html = resp.read().decode("utf-8", "ignore")
            match = re.search(r'"visitorData":"([^"]+)"', html)
            value = match.group(1) if match else None
        except Exception:
            value = None
        if value:
            previous = _VISITOR.get("value") or saved.get("value")
            _VISITOR["value"] = value
            _VISITOR["ts"] = now
            try:
                _write_json_atomic(VISITOR_PATH, {"value": value, "ts": now})
            except Exception:
                pass
            if previous and previous != value:
                # URLs signed for an older visitor token can be rejected by
                # googlevideo with HTTP 403; drop cached URLs from that token.
                with CACHE_LOCK:
                    try:
                        os.unlink(CACHE_PATH)
                    except OSError:
                        pass
        return value


def probe_url(url, timeout=8):
    """Check that a media URL is actually playable (not a stale 403)."""
    if not url:
        return False
    try:
        req = Request(url, headers={"User-Agent": PLAYER_UA,
                                    "Range": "bytes=0-1", "Accept": "*/*"})
        with urlopen(req, timeout=timeout) as resp:
            return resp.status in (200, 206)
    except Exception as exc:
        close = getattr(exc, "close", None)
        if close:
            try:
                close()
            except Exception:
                pass
        return False


def resolve_innertube(video_id, force_visitor=False):
    """Return (validated audio URL, metadata) from the player API."""
    for attempt in (0, 1):
        visitor = get_visitor(force=force_visitor or attempt == 1)
        if not visitor:
            continue
        client = dict(PLAYER_CONTEXT["client"], visitorData=visitor)
        payload = {"context": {"client": client}, "videoId": video_id,
                   "contentCheckOk": True, "racyCheckOk": True}
        try:
            req = Request(PLAYER_URL, data=json.dumps(payload).encode(),
                          headers=PLAYER_HEADERS)
            with urlopen(req, timeout=8) as resp:
                data = json.load(resp)
        except Exception:
            continue
        fmts = (data.get("streamingData") or {}).get("adaptiveFormats") or []
        audio = [f for f in fmts
                 if (f.get("mimeType") or "").startswith("audio") and f.get("url")]
        if audio:
            # Highest bitrate first; if that signed URL 403s, try the next format
            # and finally refresh the visitor token for freshly signed URLs.
            audio.sort(key=lambda f: int(f.get("bitrate", 0) or 0), reverse=True)
            details = data.get("videoDetails") or {}
            meta = {"title": details.get("title", ""),
                    "artist": details.get("author", ""),
                    "duration": details.get("lengthSeconds", "")}
            for fmt in audio:
                candidate = fmt.get("url")
                if candidate and probe_url(candidate):
                    return candidate, meta
            continue
        status = (data.get("playabilityStatus") or {}).get("status")
        if status != "LOGIN_REQUIRED":
            return None, {}
    return None, {}


def resolve_ytdlp(video_id):
    args = [shutil.which("yt-dlp") or "yt-dlp", "-f", "/".join(FORMATS), "-g",
            "--no-warnings", "--no-playlist",
            "https://www.youtube.com/watch?v=" + video_id]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("http") and probe_url(line):
            return line
    return None


def _cache_delete(video_id):
    try:
        with CACHE_LOCK:
            data = _cache_load()
            if video_id not in data:
                return
            data.pop(video_id, None)
            _write_json_atomic(CACHE_PATH, data)
    except Exception:
        pass


def resolve_track(video_id, force_fresh=False):
    """Return (validated URL, metadata) from cache, player API, then yt-dlp."""
    if not force_fresh:
        with CACHE_LOCK:
            cached = _cache_load().get(video_id)
        if cached and time.time() - cached.get("ts", 0) < CACHE_TTL and cached.get("url"):
            if probe_url(cached["url"]):
                return cached["url"], cached
            _cache_delete(video_id)  # stale 403 URL from an older token/session

    url, meta = resolve_innertube(video_id, force_visitor=force_fresh)
    if not url:
        url, meta = resolve_ytdlp(video_id), meta or {}
    if url:
        _cache_store(video_id, url, meta)
    return url, meta


def resolve_url(video_id):
    return resolve_track(video_id)[0]


def resolve_proxy(video_id, force_fresh=False):
    """Resolver for the local stream proxy: reuse cache without a probe round-trip."""
    if not force_fresh:
        with CACHE_LOCK:
            cached = _cache_load().get(video_id)
        if cached and time.time() - cached.get("ts", 0) < CACHE_TTL and cached.get("url"):
            return cached["url"], cached
    return resolve_track(video_id, force_fresh=True)


# --------------------------------------------------------------------- mpv

def build_keys_conf():
    """Merge the user's key bindings with our feedback keys."""
    lines = []
    user_conf = os.path.expanduser("~/.config/mpv/input.conf")
    if os.path.exists(user_conf):
        try:
            with open(user_conf, "r", encoding="utf-8") as handle:
                lines.append(handle.read())
        except Exception:
            pass
    if os.path.exists(FEEDBACK):
        quoted = shlex.quote(FEEDBACK)
        lines.append("\n# ytm radio feedback (y=like x=dislike b=ban)\n")
        lines.append(f"y run {quoted} like\n")
        lines.append(f"x run {quoted} dislike\n")
        lines.append(f"b run {quoted} ban\n")
    try:
        with open(KEYS_PATH, "w", encoding="utf-8") as handle:
            handle.write("".join(lines))
    except Exception:
        return None
    return KEYS_PATH


class Mpv:
    def __init__(self, keys_conf):
        env_ao = os.environ.get("MUSEBOX_AO") or ""
        if os.path.exists(IPC_PATH):
            try:
                os.unlink(IPC_PATH)
            except OSError:
                pass

        cmd = [shutil.which("mpv") or "mpv",
               "--no-video", "--idle=yes", "--no-resume-playback",
               "--volume=75", "--cache=yes", "--cache-secs=5",
               "--demuxer-readahead-secs=10", "--network-timeout=20",
               "--ytdl=no", "--user-agent=" + PLAYER_UA,
               "--input-ipc-server=" + IPC_PATH, "--input-terminal=yes",
               "--term-playing-msg=▶ ${media-title}"]
        if keys_conf:
            cmd.append("--input-conf=" + keys_conf)
        if env_ao:
            cmd.insert(1, "--ao=" + env_ao)

        self.proc = subprocess.Popen(cmd)
        self.lock = threading.Lock()
        self._query_ids = itertools.count(1)
        _write_lock(os.getpid(), self.proc.pid)

        for _ in range(250):
            if os.path.exists(IPC_PATH):
                break
            time.sleep(0.02)
        self.sock = self._connect()

    @staticmethod
    def _connect(timeout=10.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(5)
                sock.connect(IPC_PATH)
                return sock
            except OSError:
                time.sleep(0.05)
        return None

    def command(self, *args):
        return self._send(self.sock, *args)

    def _send(self, sock, *args):
        if sock is None:
            return False
        try:
            with self.lock:
                sock.sendall((json.dumps({"command": list(args)}) + "\n").encode())
            return True
        except OSError:
            return False

    def query(self, sock, prop):
        if sock is None:
            return None
        request_id = next(self._query_ids)
        try:
            with self.lock:
                sock.sendall((json.dumps({"command": ["get_property", prop],
                                          "request_id": request_id}) + "\n").encode())
                deadline = time.time() + 5
                buf = b""
                while time.time() < deadline:
                    chunk = sock.recv(65536)
                    if not chunk:
                        return None
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            msg = json.loads(line.decode())
                        except Exception:
                            continue
                        if msg.get("request_id") == request_id:
                            return msg.get("data")
        except Exception:
            return None
        return None

    def play(self, url, label):
        return self.command("loadfile", url, "replace", -1,
                            {"force-media-title": label})

    def append(self, url, label):
        return self.command("loadfile", url, "append", -1,
                            {"force-media-title": label})

    def wait(self):
        return self.proc.wait()

    def terminate(self):
        if self.proc.poll() is not None:
            return
        try:
            self.proc.terminate()
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


# ------------------------------------------------------------- bookkeeping

def _write_lock(wrapper_pid, mpv_pid):
    try:
        _write_json_atomic(LOCK_PATH, {"wrapper": wrapper_pid, "mpv": mpv_pid})
    except Exception:
        pass


def _kill_pid(pid):
    if not pid:
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    for _ in range(20):
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def _pid_matches(pid, marker):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            return marker in handle.read()
    except FileNotFoundError:
        if os.path.isdir("/proc"):
            return False
    except Exception:
        return False
    try:
        out = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                             capture_output=True, text=True, timeout=2).stdout
        return marker.decode("utf-8", "ignore") in out
    except Exception:
        return False


def _kill_stale_mpv():
    if not os.path.isdir("/proc"):
        return
    marker = IPC_PATH.encode()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == os.getpid():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                cmdline = handle.read()
        except Exception:
            continue
        if marker in cmdline and b"mpv" in cmdline:
            _kill_pid(pid)


def acquire_single_instance():
    old = {}
    try:
        with open(LOCK_PATH, "r", encoding="utf-8") as handle:
            raw = (handle.read() or "").strip()
        if raw:
            parsed = json.loads(raw)
            old = parsed if isinstance(parsed, dict) else {"wrapper": parsed}
    except Exception:
        old = {}
    markers = {"mpv": IPC_PATH.encode(), "wrapper": b"musebox_radio.py"}
    for key in ("mpv", "wrapper"):
        pid = old.get(key)
        if pid and pid != os.getpid() and _pid_matches(pid, markers[key]):
            _kill_pid(pid)
    _kill_stale_mpv()
    _write_lock(os.getpid(), None)


def release_single_instance():
    try:
        with open(LOCK_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and data.get("wrapper") == os.getpid():
            os.unlink(LOCK_PATH)
    except Exception:
        pass


def write_current(track):
    try:
        _write_json_atomic(CURRENT_PATH, track)
    except Exception:
        pass


def log_play(track):
    try:
        prefs.log_event("play", track["id"], track.get("title", ""),
                        track.get("artist", ""))
    except Exception:
        pass


def label_for(track):
    title = track.get("title") or track["id"]
    artist = track.get("artist") or ""
    return f"{title} — {artist}" if artist else title


def recent_tracks(limit=8):
    """Most recently played tracks from history, newest first, de-duplicated."""
    path = os.path.join(CONFIG_DIR, "history.jsonl")
    rows, seen = [], set()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = deque(handle, maxlen=500)
        for line in reversed(lines):
            try:
                event = json.loads(line)
            except Exception:
                continue
            if event.get("kind") != "play":
                continue
            video_id = event.get("id")
            if not video_id or video_id in seen:
                continue
            seen.add(video_id)
            rows.append({"id": video_id, "title": event.get("title", ""),
                         "artist": event.get("artist", "")})
            if len(rows) >= limit:
                break
    except Exception:
        pass
    return rows


def liked_seed_ids(preferences, banned=()):
    """Video IDs of tracks the user liked, strongest first, minus bans."""
    blocked = set(banned)
    rows = []
    for video_id, track in preferences.get("tracks", {}).items():
        if video_id in blocked:
            continue
        likes = int(track.get("likes") or 0)
        if likes > 0:
            rows.append((likes, video_id))
    rows.sort(key=lambda item: (-item[0], item[1]))
    return [video_id for _, video_id in rows]


def related_liked_seed_ids(preferences, primary_rows, current_artist="", banned=()):
    """Liked tracks only from artists already in the current radio/artist.

    This prevents mixing unrelated genres (e.g. a hip-hop liked track into a
    Joji session): new seeds must be connected to the current radio context.
    """
    blocked = set(banned)
    context_artists = set()
    for row in primary_rows or []:
        artist = (row.get("artist") or "").strip().lower()
        if artist:
            context_artists.add(artist)
    if current_artist:
        context_artists.add(current_artist.strip().lower())
    if not context_artists:
        return []
    rows = []
    for video_id, track in preferences.get("tracks", {}).items():
        if video_id in blocked:
            continue
        likes = int(track.get("likes") or 0)
        artist = (track.get("artist") or "").strip().lower()
        if likes > 0 and artist and artist in context_artists:
            rows.append((likes, video_id))
    rows.sort(key=lambda item: (-item[0], item[1]))
    return [video_id for _, video_id in rows]


def collection_rows(kind, limit=None, data=None):
    """Tracks you liked, disliked, or banned, newest-taste first."""
    data = data if data is not None else prefs.load()
    banned = set(data.get("banned", []))
    if kind == "banned":
        rows, seen = [], set()
        tracks = data.get("tracks", {})
        for video_id in data.get("banned", []):
            if video_id in seen:
                continue
            seen.add(video_id)
            info = tracks.get(video_id, {})
            rows.append({"id": video_id, "title": info.get("title", ""),
                         "artist": info.get("artist", "")})
        rows.sort(key=lambda row: (row["title"].lower(), row["id"]))
        return rows[:limit] if limit else rows
    if kind == "history":
        return [row for row in recent_tracks(limit or 200)
                if row.get("id") not in banned]
    field = "likes" if kind == "liked" else "dislikes"
    rows = []
    for video_id, track in data.get("tracks", {}).items():
        count = int(track.get(field) or 0)
        if count > 0 and video_id not in banned:
            rows.append({"id": video_id, "title": track.get("title", ""),
                         "artist": track.get("artist", ""), "count": count})
    rows.sort(key=lambda row: (-row["count"], row["title"].lower()))
    return rows[:limit] if limit else rows


class _BrowserProc:
    """Minimal process-like handle for BrowserPlayer."""
    def __init__(self, done):
        self._done = done

    def poll(self):
        return 0 if self._done.is_set() else None


class BrowserPlayer:
    """Lightweight in-memory playlist/clock for browser-only playback (no mpv)."""
    browser_only = True

    def __init__(self):
        self.lock = threading.Lock()
        self.sock = None
        self._done = threading.Event()
        self.proc = _BrowserProc(self._done)
        self.pos = -1
        self.count = 0
        self.paused = False
        self.position = 0.0
        self.duration = 0.0

    def query(self, sock, prop):
        with self.lock:
            if prop == "playlist-pos":
                return self.pos
            if prop == "playlist-count":
                return self.count
            if prop == "time-pos":
                return self.position
            if prop == "duration":
                return self.duration
            if prop == "pause":
                return self.paused
        return None

    def command(self, *args):
        if not args:
            return False
        cmd = args[0]
        with self.lock:
            if cmd == "cycle" and len(args) > 1 and args[1] == "pause":
                self.paused = not self.paused
                return True
            if cmd == "set_property" and len(args) > 2:
                prop, val = args[1], args[2]
                if prop == "pause":
                    self.paused = bool(val)
                return True
            if cmd == "seek" and len(args) > 1:
                try:
                    target = float(args[1])
                except (TypeError, ValueError):
                    return False
                if math.isfinite(target):
                    self.position = max(0.0, target)
                return True
            if cmd == "playlist-next":
                if self.pos + 1 < self.count:
                    self.pos += 1
                    self.position = 0.0
                    self.duration = 0.0
                    self.paused = False
                return True
            if cmd == "playlist-prev":
                if self.pos > 0:
                    self.pos -= 1
                    self.position = 0.0
                    self.duration = 0.0
                    self.paused = False
                return True
            if cmd == "playlist-remove" and len(args) > 1:
                try:
                    idx = int(args[1])
                except (TypeError, ValueError):
                    return False
                if 0 <= idx < self.count:
                    self.count -= 1
                    if idx < self.pos:
                        self.pos -= 1
                    elif idx == self.pos:
                        self.position = 0.0
                        self.duration = 0.0
                        if self.pos >= self.count:
                            self.pos = self.count - 1
                return True
            if cmd == "quit":
                self._done.set()
                return True
        return True

    def sync(self, position=None, duration=None, paused=None):
        with self.lock:
            if position is not None and math.isfinite(position) and position >= 0:
                self.position = float(position)
            if duration is not None and math.isfinite(duration) and duration > 0:
                self.duration = float(duration)
            if paused is not None:
                self.paused = bool(paused)

    def play(self, url, label):
        with self.lock:
            self.pos = 0
            self.count = 1
            self.position = 0.0
            self.duration = 0.0
            self.paused = False
        return True

    def append(self, url, label):
        with self.lock:
            self.count += 1
            if self.pos < 0:
                self.pos = 0
        return True

    def wait(self):
        self._done.wait()
        return 0

    def terminate(self):
        self._done.set()


class RadioControl:
    """Adapter between the phone web remote and the active player/playlist."""
    ACTIONS = ("toggle", "play", "pause", "next", "prev", "like", "dislike", "skip",
               "ban", "unlike", "undislike", "unskip", "unban", "stop", "seek",
               "browser-audio", "mpv-audio", "sync")

    def __init__(self, player, entries, entries_lock):
        self.player = player
        self.entries = entries
        self.entries_lock = entries_lock

    def _pos(self):
        pos = self.player.query(self.player.sock, "playlist-pos")
        return pos if isinstance(pos, int) else None

    def current(self):
        pos = self._pos()
        if pos is None:
            return None
        with self.entries_lock:
            if 0 <= pos < len(self.entries):
                return dict(self.entries[pos])
        return None

    def _upcoming_at(self, pos, limit=8):
        if not isinstance(pos, int) or pos < 0:
            return []
        with self.entries_lock:
            return [
                {"id": row["id"], "title": row.get("title", ""), "artist": row.get("artist", "")}
                for row in self.entries[pos + 1:pos + 1 + limit]
                if row.get("id")
            ]

    def _next_at(self, pos):
        upcoming = self._upcoming_at(pos, limit=1)
        return upcoming[0] if upcoming else None

    def state(self):
        pos = self._pos()
        track = {}
        if isinstance(pos, int):
            with self.entries_lock:
                if 0 <= pos < len(self.entries):
                    track = dict(self.entries[pos])
        track_id = track.get("id", "")
        upcoming = self._upcoming_at(pos)
        data = prefs.load()
        meta = data.get("tracks", {}).get(track_id, {}) if track_id else {}
        return {
            "pid": os.getpid(),
            "browser_only": bool(getattr(self.player, "browser_only", False)),
            "id": track_id,
            "title": track.get("title", "") or track_id,
            "artist": track.get("artist", ""),
            "next": upcoming[0] if upcoming else None,
            "upcoming": upcoming,
            "position": self.player.query(self.player.sock, "time-pos") or 0.0,
            "duration": self.player.query(self.player.sock, "duration") or 0.0,
            "paused": bool(self.player.query(self.player.sock, "pause")),
            "likes": int(meta.get("likes") or 0),
            "dislikes": int(meta.get("dislikes") or 0),
            "skips": int(meta.get("skips") or 0),
            "banned": bool(track_id and track_id in set(data.get("banned", []))),
        }

    def home(self):
        data = prefs.load()
        ranked = sorted(((name, float(score)) for name, score in data.get("artists", {}).items()
                         if float(score) > 0), key=lambda item: item[1], reverse=True)[:8]
        liked = collection_rows("liked", data=data)
        disliked = collection_rows("disliked", data=data)
        banned_songs = collection_rows("banned", data=data)
        history = collection_rows("history", limit=200, data=data)
        return {
            "recent": history[:8],
            "history": history,
            "liked": liked,
            "disliked": disliked,
            "banned_songs": banned_songs,
            "artists": [{"name": name, "score": score} for name, score in ranked],
            "stats": {
                "tracks": len(data.get("tracks", {})),
                "banned": len(banned_songs),
                "liked": len(liked),
                "disliked": len(disliked),
                "history": len(history),
            },
        }

    def search(self, query):
        return prefs.search(query)

    def queue(self):
        pos = self._pos()
        with self.entries_lock:
            if isinstance(pos, int) and 0 <= pos < len(self.entries):
                upcoming = [dict(row) for row in self.entries[pos + 1:pos + 9]]
            else:
                upcoming = []
        return {"upcoming": upcoming}

    def start(self, video_id, title="", artist=""):
        if not video_id or not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            return {"ok": False, "message": "ID lagu tidak valid"}
        if video_id in set(prefs.load().get("banned", [])):
            return {"ok": False, "message": "Lagu ini ada di daftar ban"}
        write_current({"id": video_id, "title": title, "artist": artist, "duration": ""})
        env = dict(os.environ)
        env["MUSEBOX_NO_BROWSER"] = "1"
        env["MUSEBOX_RESTART_DELAY"] = "0.6"
        port = getattr(self, "port", None)
        if port:
            env["MUSEBOX_PORT"] = str(port)
        try:
            subprocess.Popen(
                [sys.executable, os.path.join(LIB_DIR, "musebox_radio.py"), video_id, "20"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
                start_new_session=True)
        except Exception as exc:
            return {"ok": False, "message": f"Gagal memulai radio: {exc}"}
        return {"ok": True, "id": video_id}

    def action(self, name, value=None):
        if name not in self.ACTIONS:
            return {"ok": False, "message": "Aksi tidak dikenal"}
        if name == "sync":
            if not isinstance(value, dict):
                return {"ok": False, "message": "Data sinkronisasi tidak valid"}
            track_id = (value.get("id") or "").strip()
            current = self.current() or {}
            current_id = current.get("id", "")
            if track_id and current_id and track_id != current_id:
                return {"ok": True, "applied": False}
            pos_val = dur_val = paused_val = None
            raw_pos = value.get("position")
            if raw_pos not in (None, ""):
                try:
                    pos_val = float(raw_pos)
                except (TypeError, ValueError):
                    pos_val = None
            raw_dur = value.get("duration")
            if raw_dur not in (None, ""):
                try:
                    dur_val = float(raw_dur)
                except (TypeError, ValueError):
                    dur_val = None
            raw_paused = value.get("paused")
            if raw_paused not in (None, ""):
                paused_val = str(raw_paused).lower() in ("1", "true", "yes")
            sync_fn = getattr(self.player, "sync", None)
            if callable(sync_fn):
                sync_fn(position=pos_val, duration=dur_val, paused=paused_val)
            return {"ok": True, "applied": True}
        if name == "seek":
            try:
                target = float(value)
            except (TypeError, ValueError):
                return {"ok": False, "message": "Posisi tidak valid"}
            if not math.isfinite(target):
                return {"ok": False, "message": "Posisi tidak valid"}
            target = max(0.0, target)
            duration = self.player.query(self.player.sock, "duration")
            if isinstance(duration, (int, float)) and math.isfinite(duration) and duration > 0:
                target = min(target, float(duration))
            self.player.command("seek", target, "absolute")
            return {"ok": True, "position": target}
        if name == "toggle":
            self.player.command("cycle", "pause")
            return {"ok": True}
        if name in ("play", "pause"):
            self.player.command("set_property", "pause", name == "pause")
            return {"ok": True}
        if name == "browser-audio":
            # The browser plays the audible copy so Chrome shows media controls;
            # mpv stays as the queue/timeline engine without sound.
            self.player.command("set_property", "mute", True)
            return {"ok": True}
        if name == "mpv-audio":
            self.player.command("set_property", "mute", False)
            return {"ok": True}
        if name == "next":
            from_id = (value or "").strip() if isinstance(value, str) else ""
            if from_id:
                current = self.current() or {}
                current_id = current.get("id", "")
                if current_id and current_id != from_id:
                    return {"ok": True, "skipped": False, "state": self.state()}
            self.player.command("playlist-next", "force")
            if from_id:
                # Wait briefly on the server (where timers aren't throttled) so
                # the backgrounded browser immediately receives the next queue.
                deadline = time.time() + 1.5
                while time.time() < deadline:
                    now = self.current() or {}
                    now_id = now.get("id", "")
                    if now_id and now_id != from_id:
                        break
                    time.sleep(0.05)
                return {"ok": True, "skipped": True, "state": self.state()}
            return {"ok": True, "skipped": True}
        if name == "prev":
            self.player.command("playlist-prev", "force")
            return {"ok": True}
        if name == "stop":
            self.player.command("quit")
            return {"ok": True, "message": "musebox dihentikan"}
        track = self.current() or {}
        current_id = track.get("id", "")
        if name in ("like", "dislike", "skip", "ban",
                    "unlike", "undislike", "unskip", "unban"):
            track_id = (value or "").strip() or current_id
            if not track_id:
                return {"ok": False, "message": "Tidak ada lagu yang diputar"}
            data = prefs.load()
            meta = data.get("tracks", {}).get(track_id, {})
            title = meta.get("title") or (track.get("title", "") if track_id == current_id else "")
            artist = meta.get("artist") or (track.get("artist", "") if track_id == current_id else "")
            if name in ("unlike", "undislike", "unskip", "unban"):
                if not prefs.remove_event(name, track_id):
                    return {"ok": False, "message": "Tidak ada data untuk dihapus"}
                return {"ok": True, "message": {
                    "unlike": "Like dihapus",
                    "undislike": "Dislike dihapus",
                    "unskip": "Skip dihapus",
                    "unban": "Ban dicabut",
                }[name]}
            if name == "ban" and track_id in set(data.get("banned", [])):
                return {"ok": True, "message": "Sudah ada di daftar ban"}
            prefs.log_event(name, track_id, title, artist)
            if name == "ban":
                if not current_id or track_id == current_id:
                    self.player.command("playlist-next", "force")
                return {"ok": True, "message": "Diban — lanjut lagu berikutnya"}
            return {"ok": True, "message": {
                "like": "Disukai ❤",
                "dislike": "Tidak suka 👎",
                "skip": "Dilewati ⏭",
            }.get(name, name)}
        return {"ok": False, "message": "Aksi tidak dikenal"}


def write_control_url(url):
    try:
        _write_json_atomic(CONTROL_PATH, {"pid": os.getpid(), "url": url})
    except Exception:
        pass


def clear_control_url():
    try:
        with open(CONTROL_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if data.get("pid") == os.getpid():
            os.unlink(CONTROL_PATH)
    except Exception:
        pass


# --------------------------------------------------------------------- main

def seed_from_query(query):
    """Exact-first for song queries, smart-ranked seed for mood/genre queries."""
    if MOOD_RE.match(query):
        seed = prefs.pick_seed(query)
        if not seed:
            print("Tidak ada hasil untuk: " + query, file=sys.stderr)
        return seed, None
    try:
        rows = prefs.search(query)
    except Exception:
        rows = []
    if not rows:
        print("Tidak ada hasil untuk: " + query, file=sys.stderr)
        return None, None
    banned = set(prefs.load().get("banned", []))
    row = next((candidate for candidate in rows if candidate["id"] not in banned), None)
    if row is None:
        print("Tidak ada hasil untuk: " + query, file=sys.stderr)
        return None, None
    write_current({"id": row["id"], "title": row.get("title", ""),
                   "artist": row.get("artist", ""), "duration": ""})
    return row["id"], row


def main():
    args = sys.argv[1:]
    if not args:
        print("usage: musebox_radio.py SEED_ID [LIMIT] | --query QUERY", file=sys.stderr)
        return 2

    # Warm a fresh visitor token in parallel with the search so the first
    # player request can fire the moment the seed id is known.
    threading.Thread(target=get_visitor, kwargs={"force": True}, daemon=True).start()

    exact_row = None
    if args[0] == "--query":
        query = " ".join(args[1:]).strip()
        if not query:
            print("usage: musebox <judul lagu>", file=sys.stderr)
            return 2
        seed_id, exact_row = seed_from_query(query)
        if not seed_id:
            return 1
        limit = 20
    else:
        seed_id = args[0]
        limit = int(args[1]) if len(args) > 1 else 20
    delay = float(os.environ.get("MUSEBOX_RESTART_DELAY") or 0)
    if delay > 0:
        time.sleep(delay)
    player = None
    server = None

    def _shutdown(signum, frame):
        raise SystemExit(0)

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(sig, _shutdown)
        except Exception:
            pass

    acquire_single_instance()
    try:
        preferences = prefs.load()
        if seed_id in set(preferences.get("banned", [])):
            print("Seed ini ada di daftar ban; unban dulu untuk memutarnya.", file=sys.stderr)
            return 1

        # Start the slow queue fetch and the first URL lookup concurrently,
        # and bring mpv up while both are in flight.
        queue_box = {}

        def load_queue():
            try:
                queue_box["rows"] = fetch_queue(seed_id, limit)
            except Exception:
                queue_box["rows"] = []

        threading.Thread(target=load_queue, daemon=True).start()

        url_box = {}

        def resolve_first():
            try:
                url, meta = resolve_track(seed_id)
                url_box["url"] = url
                url_box["meta"] = meta
            except Exception:
                url_box["url"] = None
                url_box["meta"] = {}

        tr = threading.Thread(target=resolve_first, daemon=True)
        tr.start()

        use_mpv = os.environ.get("MUSEBOX_MPV") == "1"
        if use_mpv:
            player = Mpv(build_keys_conf())
            if player.sock is None:
                print("Gagal terhubung ke mpv.", file=sys.stderr)
                return 1
        else:
            player = BrowserPlayer()
            _write_lock(os.getpid(), None)

        tr.join()
        first_url = url_box.get("url")
        if not first_url:
            print("Gagal resolve stream.", file=sys.stderr)
            return 1

        first = None
        if exact_row is not None:
            first = {"id": seed_id, "title": exact_row.get("title", ""),
                     "artist": exact_row.get("artist", ""), "duration": ""}
        if first is None:
            try:
                with open(CURRENT_PATH, "r", encoding="utf-8") as handle:
                    current = json.load(handle)
                if current.get("id") == seed_id:
                    first = current
            except Exception:
                pass
        if first is None:
            meta = url_box.get("meta") or {}
            first = {"id": seed_id, "title": meta.get("title", ""),
                     "artist": meta.get("artist", ""),
                     "duration": meta.get("duration", "")}

        entries = [first]
        ready = []
        ready_condition = threading.Condition()
        entries_lock = threading.Lock()
        session_ids = {seed_id}
        session_history = deque([seed_id], maxlen=200)
        recent_ids = recent_track_ids()
        last_artist = first.get("artist", "")

        control = RadioControl(player, entries, entries_lock)
        stream_base = None
        try:
            port = int(os.environ.get("MUSEBOX_PORT", "8765"))
            server = musebox_control.start_server(control, port=port, resolver=resolve_proxy)
            control_url = f"http://127.0.0.1:{server.server_port}"
            stream_base = control_url
            control.port = server.server_port
            write_control_url(control_url)
            print(f"🎵 Musebox: {control_url}  (player: {control_url}/player)", flush=True)
            if os.environ.get("MUSEBOX_NO_BROWSER") != "1":
                if shutil.which("am"):
                    subprocess.Popen(
                        ["am", "start", "-a", "android.intent.action.VIEW", "-d", control_url],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                elif shutil.which("xdg-open"):
                    subprocess.Popen(["xdg-open", control_url],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                elif shutil.which("open"):
                    subprocess.Popen(["open", control_url],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            print(f"⚠ Web player tidak aktif: {exc}", flush=True)

        if use_mpv:
            print("Musebox aktif. Buka web player di browser, atau tekan y/x/b/q di terminal.", flush=True)
        else:
            print("Musebox aktif (browser-only, tanpa mpv). Audio diputar langsung di browser.", flush=True)
        # Play through the local proxy so stale/403 URLs are refreshed the same
        # way for mpv and the browser audio element.
        first_target = f"{stream_base}/stream/{seed_id}" if stream_base else first_url
        player.play(first_target, label_for(first))

        def player_alive():
            return player.proc.poll() is None

        def prefetch():
            nonlocal last_artist, session_ids
            cursor = seed_id
            empty_batches = 0
            while player_alive():
                preferences = prefs.load()
                banned = set(preferences.get("banned", []))
                base_seed = seed_id if (cursor != seed_id and random.random() < 0.25) else cursor
                try:
                    candidates = fetch_queue(base_seed, limit)
                except Exception:
                    candidates = []
                # Blend a second radio only from liked tracks whose artist is
                # already part of this radio/current context. Never inject an
                # unrelated genre from the wider liked library.
                related_ids = related_liked_seed_ids(
                    preferences, candidates, current_artist=last_artist, banned=banned
                )
                if related_ids and random.random() < 0.55:
                    secondary = random.choice(related_ids[:min(len(related_ids), 20)])
                    if secondary != base_seed:
                        try:
                            candidates.extend(fetch_queue(secondary, max(8, limit // 2)))
                        except Exception:
                            pass
                candidates = filter_banned(candidates, banned, session_ids)

                if not candidates:
                    empty_batches += 1
                    if empty_batches >= 2:
                        # Cycle from the original seed but retain a cooldown for
                        # recently played IDs; a YTM queue should never end a session.
                        cursor = seed_id
                        session_ids = set(list(session_history)[-30:])
                        empty_batches = 0
                    time.sleep(2)
                    continue

                empty_batches = 0
                ordered = rank_recommendations(
                    candidates, preferences, recent_ids, last_artist,
                    recent_artists=recent_artist_counts()
                )
                queued = False
                for track in ordered:
                    if not player_alive():
                        return
                    while player_alive():
                        with ready_condition:
                            if len(ready) < PREFETCH_AHEAD:
                                break
                            ready_condition.wait(timeout=0.5)
                    if not player_alive():
                        return

                    # The ban list may have changed while yt-dlp was resolving.
                    if track["id"] in set(prefs.load().get("banned", [])):
                        continue
                    url = resolve_url(track["id"])
                    if not url:
                        continue
                    with ready_condition:
                        ready.append((track, url))
                        ready_condition.notify_all()
                    session_ids.add(track["id"])
                    session_history.append(track["id"])
                    last_artist = track.get("artist", "")
                    cursor = track["id"]
                    queued = True

                if not queued:
                    cursor = seed_id
                    time.sleep(1)

        def feeder():
            while player_alive():
                pos = player.query(player.sock, "playlist-pos")
                if pos is None:
                    time.sleep(0.2)
                    continue
                idle = pos < 0
                count = player.query(player.sock, "playlist-count")
                if not idle:
                    if not isinstance(count, int):
                        time.sleep(0.2)
                        continue
                    if pending_ahead(pos, count) >= MPV_AHEAD:
                        time.sleep(0.3)
                        continue

                with ready_condition:
                    if not ready:
                        ready_condition.wait(timeout=0.5)
                        continue
                    item = ready.pop(0)
                    ready_condition.notify_all()
                track, url = item
                if track["id"] in set(prefs.load().get("banned", [])):
                    continue
                target = f"{stream_base}/stream/{track['id']}" if stream_base else url
                if idle:
                    # append to an idle mpv never starts playback; replace the
                    # finished playlist and reset entries so pos 0 stays aligned.
                    with entries_lock:
                        if player.play(target, label_for(track)):
                            entries.clear()
                            entries.append(track)
                elif player.append(target, label_for(track)):
                    with entries_lock:
                        entries.append(track)

        threading.Thread(target=prefetch, daemon=True).start()
        threading.Thread(target=feeder, daemon=True).start()

        def monitor():
            sock = None if getattr(player, "browser_only", False) else Mpv._connect(timeout=20)
            last = None
            while player_alive():
                pos = player.query(sock, "playlist-pos")
                track = None
                with entries_lock:
                    if isinstance(pos, int) and 0 <= pos < len(entries):
                        track = dict(entries[pos])
                if track is not None:
                    key = (pos, track.get("id"))
                    if key != last:
                        last = key
                        write_current(track)
                        log_play(track)
                elif isinstance(pos, int):
                    last = None

                # If a song is banned during playback, remove it from mpv's
                # already-appended upcoming queue as well as future batches.
                banned = set(prefs.load().get("banned", []))
                if isinstance(pos, int) and pos >= 0:
                    with entries_lock:
                        remove = [i for i in range(len(entries) - 1, pos, -1)
                                  if entries[i].get("id") in banned]
                        for index in remove:
                            player.command("playlist-remove", index)
                            entries.pop(index)
                time.sleep(0.4)

        threading.Thread(target=monitor, daemon=True).start()

        code = player.wait()
        return code or 0
    except SystemExit:
        return 0
    finally:
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        clear_control_url()
        if player is not None:
            player.terminate()
        release_single_instance()


if __name__ == "__main__":
    sys.exit(main())
