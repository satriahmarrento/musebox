# 🎵 Musebox

Browser-first music radio for Termux, Linux, and macOS. Search a song or artist, get a continuous personalized station, and control it from a proper web player with artwork, progress, and native Chrome media controls.

Musebox is the successor to `yt-cli`. The old terminal-centered flow is replaced by a browser player while the playlist engine, taste learning, and queue automation run locally.

## ✨ Features

- **YouTube Music–style mobile flow** — one persistent SPA at `http://127.0.0.1:8765/` with bottom navigation (**Beranda**, **Cari**, **Library**), mini-player dock, and a full-screen player overlay.
- **Persistent playback** — browser audio lives at the app root, so switching Beranda/Cari/Library/playlist or opening another tab does not tear down the player; music keeps going. Audio state survives backgrounding/reload when Chrome allows autoplay and re-syncs safely on track changes.
- **Seekable progress** — drag or tap the progress bar to jump anywhere in the track, or use the slider keyboard controls (±5 seconds, Shift ±30 seconds).
- **Resilient streaming** — mpv and the browser both play through the local chunked proxy, so 403-prone long requests are split into safe ranges and stale URLs are refreshed automatically.
- **Reliable saved taste** — likes, dislikes, bans, and history are written with file locking and atomic replaces, preserving changes across terminal and web feedback.
- **Up-next queue** — the full player shows the next tracks from the live queue, and library counts refresh immediately after like/dislike/ban.
- **Spotify-style home & library** — search songs/artists, mood shortcuts, recently played shelf, **Liked Songs**, **Disliked Songs**, **Banned Songs**, history playlist, and favourite-artist chips; tap any track to start radio from it, or remove likes/dislikes/bans directly from the list.
- **Native Chrome media controls** — audio is played by the browser itself, so Chrome shows the media notification / lock-screen controls like YouTube Music: play, pause, next, previous, artwork, title, and artist.
- **Exact-first radio** — `musebox "coldplay yellow"` plays the matching track first, then continues into a shuffled personalized station.
- **Smarter next-track engine** — blends the current radio only with liked tracks whose artist is already connected to that radio/current artist (no cross-genre mixing), caps and rotates repeated artists, adds discovery for connected unseen artists, cools down recent plays, and weights likes/dislikes/skips with capped affinity so one favourite artist can't dominate.
- **Bans are enforced** — banned tracks never enter new queues and are removed from upcoming entries if banned mid-session.
- **Continuous queue** — the station keeps fetching fresh recommendations instead of stopping after a fixed 20-track list.
- **Validated streams** — every resolved audio URL is probed before queueing; stale/403 URLs are refreshed with a new visitor token or fall back to validated yt-dlp audio formats.
- **One session** — starting `musebox` again cleanly stops the previous session; no double audio.
- **Local data** — preferences and history live in `~/.config/musebox/`.
- **Migration** — install automatically carries over your old `yt-cli` / `ytfzf` taste profile once.

## 🚀 Install

### Termux (Android)

```bash
git clone https://github.com/satriahmarrento/musebox.git
cd musebox
bash install.sh
```

### Linux / macOS

```bash
git clone https://github.com/satriahmarrento/musebox.git
cd musebox
bash install.sh
```

Requirements: Python 3, `mpv`, `curl`. `yt-dlp` is used as a fallback resolver.

## 🎮 Usage

```bash
# Start a station (open home page in browser)
musebox "coldplay yellow"

# Reopen the Musebox home page while musebox is running
musebox-control

# Web player routes:
#   http://127.0.0.1:8765/        Beranda / Home
#   http://127.0.0.1:8765/player  Full player

# Taste feedback (ID = YouTube video ID)
musebox-like    VIDEO_ID "Title" "Artist"
musebox-dislike VIDEO_ID "Title" "Artist"
musebox-skip    VIDEO_ID "Title" "Artist"
musebox-ban     VIDEO_ID "Title" "Artist"

# Remove feedback (full CRUD)
musebox-unlike    VIDEO_ID
musebox-undislike VIDEO_ID
musebox-unskip    VIDEO_ID
musebox-unban     VIDEO_ID

# Inspect / reset your taste profile
musebox-show
musebox-reset
```

### First tap

On the web player, tap **Putar di browser** on the cover once. Chrome requires a user gesture before audio can play. After that tap:

- audio plays in the browser tab
- Chrome creates the native media notification / lock-screen controls
- the local `mpv` process is muted and stays in sync as the queue/timeline engine
- notify/skip/like/dislike/ban controls stay in sync from the web player

You can also control playback from the terminal with the `mpv` key bindings when running in a terminal: `y` like, `x` dislike, `b` ban.

### Environment

```bash
MUSEBOX_NO_BROWSER=1 musebox "lofi hip hop"   # don't auto-open browser page
MUSEBOX_PORT=8765 musebox "lofi hip hop"      # choose web player port
```

## 📁 Data

```text
~/.config/musebox/
├── preferences.json   # artists, tracks, bans, seed history
├── history.jsonl      # play/feedback events
├── url_cache.json     # short-lived stream URL cache
├── visitor.json       # YouTube visitor token
├── current.json       # current track metadata
└── control.json       # active web player URL
```

Existing `~/.config/ytfzf/preferences.json` and `history.jsonl` are migrated on first install if `~/.config/musebox` has no profile yet.

## 🧪 Development

```bash
python3 -m unittest discover -s tests -v
```

## Notes

- Musebox uses YouTube Music's public web endpoints directly and does not require a YouTube account or cookies.
- The web player is bound to `127.0.0.1` only and is intended to be opened on the same device.
- Playback still depends on YouTube Music availability and mobile-network conditions.
