#!/usr/bin/env python3
"""Local taste engine for the YouTube Music radio.

Tracks what you like, dislike, ban and play, then ranks YouTube Music search
results so `musebox` drifts towards artists you respond well to and away from the
ones you skip. All state lives in ~/.config/musebox/preferences.json.
"""

import copy
import json
import math
import os
import random
import re
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from urllib.request import Request, urlopen

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

CONFIG_DIR = os.path.expanduser("~/.config/musebox")
PREF_PATH = os.path.join(CONFIG_DIR, "preferences.json")
CURRENT_PATH = os.path.join(CONFIG_DIR, "current.json")
LOCK_PATH = PREF_PATH + ".lock"
_CACHE = {"stat": None, "data": None}
_LOCK = threading.RLock()
_LOCK_STATE = threading.local()
CLIENT_VERSION = "1.20261117.06.00"
USER_AGENT = ("Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36")

EMPTY = {"artists": {}, "tracks": {}, "banned": [], "seed_uses": {}}

# How strongly each action moves an artist's score.
WEIGHTS = {"like": 2.0, "dislike": -1.2, "skip": -0.6, "ban": -3.0, "play": 0.15}
UNDO_FIELDS = {"unlike": ("likes", "like"), "undislike": ("dislikes", "dislike"),
               "unskip": ("skips", "skip")}

# Compilations and clip-farms dominate YouTube search; they are bad seeds.
JUNK_RE = re.compile(
    r"\b(live|cover|karaoke|tutorial|remix|unofficial|mix|playlist|compilation|loop|reaction)\b"
    r"|\|\||\b1 hour\b|\bfull album\b",
    re.IGNORECASE,
)


def is_junk(title, artist):
    return bool(JUNK_RE.search(f"{title} {artist}"))


KIND_WORDS = {"song", "video", "album", "single", "ep", "playlist"}


def parse_artist(text):
    """YTM rows read 'Song • Coldplay | 2.4B plays', so the artist is not [0]."""
    parts = [part.strip() for part in (text or "").split(" • ")]
    if not parts:
        return ""
    if parts[0].lower() in KIND_WORDS:
        parts = parts[1:]
    return parts[0].split(" | ")[0].strip() if parts else ""


def _empty():
    return {k: (v.copy() if isinstance(v, (dict, list)) else v) for k, v in EMPTY.items()}


@contextmanager
def _profile_lock():
    """Serialize preference writes across threads and processes."""
    with _LOCK:
        depth = getattr(_LOCK_STATE, "depth", 0)
        if depth:
            _LOCK_STATE.depth = depth + 1
            try:
                yield
            finally:
                _LOCK_STATE.depth = depth
            return
        handle = None
        if fcntl is not None:
            lock_path = PREF_PATH + ".lock"
            os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
            handle = open(lock_path, "a+", encoding="utf-8")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        _LOCK_STATE.depth = 1
        try:
            yield
        finally:
            _LOCK_STATE.depth = 0
            if handle is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                handle.close()


def _atomic_write_json(path, payload, indent=None):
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


def _backup_corrupt():
    try:
        backup = f"{PREF_PATH}.corrupt-{time.time_ns()}"
        os.replace(PREF_PATH, backup)
    except OSError:
        pass


def _normalize(data):
    if not isinstance(data, dict):
        return None
    result = _empty()
    for key, default in EMPTY.items():
        value = data.get(key, default)
        if isinstance(default, dict):
            if not isinstance(value, dict):
                value = default.copy()
        elif isinstance(default, list):
            if not isinstance(value, list):
                value = default.copy()
        result[key] = value
    for key, value in data.items():
        if key not in result:
            result[key] = value
    return result


def load():
    try:
        st = os.stat(PREF_PATH)
    except OSError:
        _CACHE["stat"] = None
        _CACHE["data"] = None
        return _empty()
    key = (PREF_PATH, st.st_mtime_ns, st.st_size, st.st_ino)
    if _CACHE["stat"] == key and _CACHE["data"] is not None:
        return copy.deepcopy(_CACHE["data"])
    try:
        with open(PREF_PATH, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except Exception:
        _backup_corrupt()
        _CACHE["stat"] = None
        _CACHE["data"] = None
        return _empty()
    data = _normalize(raw)
    if data is None:
        _backup_corrupt()
        _CACHE["stat"] = None
        _CACHE["data"] = None
        return _empty()
    _CACHE["stat"] = key
    _CACHE["data"] = copy.deepcopy(data)
    return data


def _save_unlocked(data):
    _atomic_write_json(PREF_PATH, data, indent=2)
    try:
        st = os.stat(PREF_PATH)
        _CACHE["stat"] = (PREF_PATH, st.st_mtime_ns, st.st_size, st.st_ino)
        _CACHE["data"] = copy.deepcopy(data)
    except OSError:
        _CACHE["stat"] = None
        _CACHE["data"] = None


def save(data):
    with _profile_lock():
        _save_unlocked(data)


# ---------------------------------------------------------------- YTM search

def search(query, timeout=20):
    payload = {
        "context": {"client": {"clientName": "WEB_REMIX",
                               "clientVersion": CLIENT_VERSION,
                               "hl": "en", "gl": "US"}},
        "query": query,
    }
    req = Request("https://music.youtube.com/youtubei/v1/search",
                  data=json.dumps(payload).encode(),
                  headers={"Content-Type": "application/json",
                           "User-Agent": USER_AGENT})
    with urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)

    rows = []

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        item = node.get("musicResponsiveListItemRenderer")
        if item:
            vid = (item.get("playlistItemData") or {}).get("videoId")
            cols = []
            for col in item.get("flexColumns", []) or []:
                runs = (col.get("musicResponsiveListItemFlexColumnRenderer", {})
                        .get("text", {}).get("runs", []) or [])
                cols.append("".join(run.get("text", "") for run in runs))
            if vid:
                title = cols[0] if cols else "Unknown"
                artist = parse_artist(cols[1]) if len(cols) > 1 else ""
                if not is_junk(title, artist):
                    rows.append({"id": vid, "title": title, "artist": artist})
        card = node.get("musicCardShelfRenderer")
        if card:
            vid = ((card.get("onTap") or {}).get("watchEndpoint") or {}).get("videoId")
            if not vid:
                for button in card.get("buttons", []) or []:
                    vid = (button.get("buttonRenderer", {})
                           .get("navigationEndpoint", {})
                           .get("watchEndpoint", {}).get("videoId"))
                    if vid:
                        break
            if vid:
                title = "".join(r.get("text", "") for r in (card.get("title", {}).get("runs") or []))
                artist = parse_artist("".join(r.get("text", "") for r in
                                     (card.get("subtitle", {}).get("runs") or [])))
                if not is_junk(title, artist):
                    rows.insert(0, {"id": vid, "title": title, "artist": artist})
        for value in node.values():
            walk(value)

    walk(data)
    seen, unique = set(), []
    for row in rows:
        if row["id"] not in seen:
            seen.add(row["id"])
            unique.append(row)
    return unique[:20]


# ------------------------------------------------------------------ scoring

def score_track(row, data, now):
    track = data["tracks"].get(row["id"], {})
    artist_key = (row.get("artist") or "").strip().lower()
    affinity = float(data["artists"].get(artist_key, 0))

    value = 100.0
    # tanh keeps a single favourite artist strong without letting it drown
    # out every other signal in the pool.
    value += 55.0 * math.tanh(affinity / 5.0)
    value += float(track.get("likes", 0)) * 25.0
    value -= float(track.get("dislikes", 0)) * 22.0
    value -= float(track.get("skips", 0)) * 10.0
    value -= float(data["seed_uses"].get(row["id"], 0)) * 6.0
    if float(track.get("plays", 0)) == 0:
        value += 8.0

    last = track.get("last_play")
    if last:
        hours = (now - last) / 3600.0
        if hours < 1:
            value -= 60.0      # just heard it
        elif hours < 6:
            value -= 25.0 * (6 - hours) / 5.0

    if row["id"] in data["banned"]:
        value -= 1000.0

    # Exploration keeps the radio from collapsing into one artist.
    value += random.random() * 18.0
    return value


def liked_artists(data, limit=6):
    ranked = sorted(data["artists"].items(), key=lambda kv: kv[1], reverse=True)
    return [name for name, value in ranked if value > 0.5][:limit]


def pick_seed(query):
    now = time.time()

    candidates = []
    try:
        candidates.extend(search(query))
    except Exception:
        return None

    if not candidates:
        return None

    with _profile_lock():
        data = load()
        banned = set(data.get("banned", []))
        candidates = [row for row in candidates if row["id"] not in banned]
        if not candidates:
            return None

        seen, pool = set(), []
        for row in candidates:
            if row["id"] not in seen:
                seen.add(row["id"])
                pool.append(row)

        pool.sort(key=lambda row: score_track(row, data, now), reverse=True)
        shortlist = pool[:max(3, min(8, len(pool)))]
        weights = [max(1, len(shortlist) - index) for index in range(len(shortlist))]
        chosen = random.choices(shortlist, weights=weights, k=1)[0]

        data["seed_uses"][chosen["id"]] = data["seed_uses"].get(chosen["id"], 0) + 1
        track = data["tracks"].setdefault(chosen["id"], {})
        track.update({"title": chosen["title"], "artist": chosen["artist"]})
        save(data)
        try:
            _atomic_write_json(CURRENT_PATH, {**chosen, "duration": ""})
        except Exception:
            pass
    return chosen["id"]


# ----------------------------------------------------------------- feedback

def _current_meta():
    try:
        with open(CURRENT_PATH, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return {}


def log_event(kind, video_id, title="", artist=""):
    video_id = (video_id or "").strip()
    if not video_id:
        return
    kind = kind.lower()
    now = time.time()
    with _profile_lock():
        data = load()
        track = data["tracks"].setdefault(video_id, {})
        if title:
            track["title"] = title
        if artist:
            track["artist"] = artist

        banned_now = False
        if kind == "play":
            track["plays"] = track.get("plays", 0) + 1
            track["last_play"] = now
        elif kind == "like":
            track["likes"] = track.get("likes", 0) + 1
        elif kind in ("dislike", "skip"):
            track["dislikes" if kind == "dislike" else "skips"] = \
                track.get("dislikes" if kind == "dislike" else "skips", 0) + 1
        elif kind == "ban":
            if video_id not in data["banned"]:
                data["banned"].append(video_id)
                banned_now = True

        artist_key = (artist or track.get("artist") or "").strip().lower()
        if artist_key and not (kind == "ban" and not banned_now):
            delta = WEIGHTS.get(kind, 0)
            data["artists"][artist_key] = round(data["artists"].get(artist_key, 0) + delta, 3)

        save(data)

        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(os.path.join(CONFIG_DIR, "history.jsonl"), "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"ts": int(now), "kind": kind, "id": video_id,
                                         "title": track.get("title", ""),
                                         "artist": track.get("artist", "")},
                                        ensure_ascii=False) + "\n")
        except Exception:
            pass

    label = {"like": "❤ LIKE", "dislike": "👎 DISLIKE", "skip": "⏭ SKIP",
             "ban": "🚫 BAN", "play": "▶ PLAY"}.get(kind, kind.upper())
    name = track.get("title") or video_id
    who = track.get("artist") or ""
    print(f"{label}: {name}{(' — ' + who) if who else ''}", flush=True)


def remove_event(kind, video_id):
    """Undo a like/dislike/skip/ban (delete it from the taste profile)."""
    kind = (kind or "").lower()
    video_id = (video_id or "").strip()
    if not video_id or kind not in ("unlike", "undislike", "unskip", "unban"):
        return False
    now = time.time()
    with _profile_lock():
        data = load()
        track = data["tracks"].get(video_id)
        changed = False
        delta = 0.0
        if kind == "unban":
            if video_id in data["banned"]:
                data["banned"] = [vid for vid in data["banned"] if vid != video_id]
                changed = True
                delta = -WEIGHTS["ban"]
        else:
            field, base = UNDO_FIELDS[kind]
            if track and int(track.get(field) or 0) > 0:
                count = int(track.get(field) or 0) - 1
                if count:
                    track[field] = count
                else:
                    track.pop(field, None)
                changed = True
                delta = -WEIGHTS[base]
        if not changed:
            return False
        track = track or {}
        artist_key = (track.get("artist") or "").strip().lower()
        if artist_key and delta:
            data["artists"][artist_key] = round(
                data["artists"].get(artist_key, 0) + delta, 3)
        save(data)
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(os.path.join(CONFIG_DIR, "history.jsonl"), "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"ts": int(now), "kind": kind, "id": video_id,
                                         "title": track.get("title", ""),
                                         "artist": track.get("artist", "")},
                                        ensure_ascii=False) + "\n")
        except Exception:
            pass
    label = {"unlike": "♡ UNLIKE", "undislike": "↩ UNDISLIKE",
             "unskip": "↩ UNSKIP", "unban": "✓ UNBAN"}[kind]
    name = track.get("title") or video_id
    who = track.get("artist") or ""
    print(f"{label}: {name}{(' — ' + who) if who else ''}", flush=True)
    return True


def main(argv):
    if len(argv) < 2:
        print("usage: musebox_preferences.py <seed|log|show|reset> ...", file=sys.stderr)
        return 2

    command = argv[1]

    if command == "seed":
        seed = pick_seed(argv[2] if len(argv) > 2 else "")
        if not seed:
            return 1
        print(seed)
        return 0

    if command == "exact-first":
        query = argv[2] if len(argv) > 2 else ""
        if not query:
            return 1
        try:
            rows = search(query)
        except Exception:
            return 1
        if not rows:
            return 1
        banned = set(load().get("banned", []))
        row = next((candidate for candidate in rows if candidate["id"] not in banned), None)
        if row is None:
            return 1
        print(json.dumps(row, ensure_ascii=False))
        return 0

    if command == "log":
        if len(argv) < 3:
            return 2
        kind = argv[2]
        if len(argv) < 4 or argv[3] == "--current":
            meta = _current_meta()
            log_event(kind, meta.get("id", ""), meta.get("title", ""), meta.get("artist", ""))
        else:
            log_event(kind, argv[3], argv[4] if len(argv) > 4 else "",
                      argv[5] if len(argv) > 5 else "")
        return 0

    if command in ("remove", "undo"):
        if len(argv) < 4:
            print("usage: musebox_preferences.py remove <unlike|undislike|unskip|unban> <video-id>",
                  file=sys.stderr)
            return 2
        kind = argv[2]
        video_id = argv[3]
        if video_id == "--current":
            video_id = _current_meta().get("id", "")
        remove_event(kind, video_id)
        return 0

    if command == "show":
        data = load()
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    if command == "reset":
        save({k: (v.copy() if isinstance(v, (dict, list)) else v) for k, v in EMPTY.items()})
        return 0

    print(f"unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
