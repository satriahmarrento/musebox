# Musebox Handoff

## What Musebox is

Browser-first YouTube Music radio for Termux (Android), Linux, and macOS. It searches YouTube Music, builds a local personalized station from likes/dislikes/bans/skips, and plays it through a loopback web player while mpv keeps the playlist/timeline state.

- Repo: `https://github.com/satriahmarrento/musebox`
- Branch: `main`
- Data dir: `~/.config/musebox/`
- Default player URL: `http://127.0.0.1:8765/`

## Current state

All recent work is pushed to `main` (HEAD around `532a95a`, 2026-12-28). The app is functional and verified locally with:

- `python3 -m unittest discover -s tests -v` → **34 tests pass**
- Live real-stream tests through mpv + local proxy (0 googlevideo 403s)
- Headless Chromium (Playwright) tests for seek drag, keyboard seek, pause/resume, next/prev, track transition, idle recovery, stop/recover, and like/dislike/ban CRUD

### Recent fixes/features

- **Seekable progress bar**: native range slider, drag/touch scrub with preview, ±5s/±30s keyboard seek, media-session seek, backend `seek` action clamped to track duration, synced to mpv + browser audio.
- **Playback continuity**:
  - Feeder handles mpv idle (`playlist-pos = -1`) with replacement playback + aligned `entries`.
  - `loadfile append` while idle no longer deadlocks; feeder recovers next queued track.
  - mpv plays through the local chunked stream proxy, not direct googlevideo URLs.
  - Proxy splits upstream requests into bounded 512 KiB `Range` chunks (googlevideo rejects open-ended/huge ranges with 403), validates chunk metadata, retries 403/410 by refreshing URLs/visitor tokens, and supports suffix ranges.
  - Monitor tracks `(playlist-pos, track-id)` so first track after idle replacement is logged/written to `current.json`.
- **Bottom layout collision fixed**:
  - Body is a `100dvh` flex shell.
  - `.app` is the only scrolling area.
  - `.bottom-chrome` holds mini-player + bottom nav outside the scroll area with opaque background/z-index.
  - Full player hides topbar/bottom-chrome and uses full viewport.
- **Full CRUD for feedback**:
  - Player Like/Dislike/Ban buttons toggle: like/unlike, dislike/undislike, ban/unban, with `aria-pressed` + active styles.
  - Liked/Disliked/Banned list rows have trash delete buttons.
  - Banned Songs section + quick card added.
  - `remove_event` handles `unlike`, `undislike`, `unskip`, `unban`; decrements counts and reverses artist weights; repeat bans don't double-penalize.
  - CLI: `musebox-unlike`, `musebox-undislike`, `musebox-unskip`, `musebox-unban`.
- **Backend hardening**:
  - Preference writes use process/thread file lock (`fcntl.flock` + RLock) and unique atomic temp files; corrupt profiles are backed up as `.corrupt-*`; malformed key types repaired.
  - Preferences loader caches by file stat; `log_play` runs in-process via `prefs.log_event`.
  - Atomic JSON writes for current/visitor/cache/lock/control.
  - `Mpv.query` uses unique request ids.
  - Fixed macOS `/proc` crash in `_kill_stale_mpv`; PID reuse guarded by cmdline/`ps` checks; lock release checks ownership.
  - Banned tracks filtered from collections; `RadioControl.start` rejects banned seeds without killing current radio.
  - Mood routing uses full-match regex so `"Pop Smoke ..."` / `"Rock ..."` aren’t treated as moods.
  - yt-dlp fallback runs once (`-f` format chain, 60s timeout) instead of up to 7×45s.
  - Loopback guard now only rejects non-loopback `Host` on any request and checks `Origin`/`Sec-Fetch-Site` on mutating `/action/*` + `/start` (fixes mobile “forbidden”).
  - Desktop browser launch via `xdg-open`/`open` fallback; `install.sh` works from any cwd.
- **Frontend polish/robustness**:
  - Transport buttons work before browser audio is armed; browser audio failure falls back to unmuted mpv (`mpv-audio` action).
  - `startStation` waits for new server PID, cancels stale polls, handles banned errors.
  - Request sequence guards/timeouts on state/home/queue/search/start; `api()` has AbortController timeout.
  - Stop UI resets cleanly and recovers when a new radio starts on same port.
  - `enableBrowserAudio` starts mute request + media play inside tap gesture.
  - Banned/unliked/disliked rows remove; broken artwork fallback; dock next hidden while Browser prompt visible; wider touch targets; search field 16px; labels on icon search buttons; live status; back-stack for list/player routing.
- **E2E streaming fix**: earlier commits `075ace5` (512 KiB chunked proxy), `ee823ea` (seek + continuity), `442639a` (bottom chrome), `6a18141` (swarm hardening), `1a04225` (feedback CRUD), `532a95a` (forbidden guard + opaque bottom chrome).

## Architecture / file map

- `bin/musebox` — CLI entry (`--query` → `musebox_radio.py`).
- `bin/musebox-control` — reopen web player (am/xdg-open/open; respects `MUSEBOX_NO_BROWSER`).
- `bin/musebox-like|dislike|skip|ban|unlike|undislike|unskip|unban` — CLI feedback wrappers.
- `bin/musebox-show|reset` — inspect/reset taste profile.
- `lib/musebox_radio.py` — YTM search/queue, scoring/ranking, URL resolution, mpv IPC/playlist/feeder/monitor, stream server startup, single-instance lock.
- `lib/musebox_control.py` — ThreadingHTTPServer loopback app + `/state`, `/home-data`, `/queue-data`, `/search`, `/start`, `/stream/*`, `/art/*`, `/action/*`; chunked range proxy; loopback origin guard; artwork cache.
- `lib/musebox_preferences.py` — taste profile load/save/locking/cache, `log_event`, `remove_event`, search, CLI commands (`seed`, `log`, `remove`, `show`, `reset`).
- `lib/app.html` — single-page browser app (HTML/CSS/vanilla JS): routing, audio/mediaSession, seek slider, bottom chrome, CRUD lists, inline SVG icons.
- `lib/feedback.sh` — mpv key binding wrapper for like/dislike/ban.
- `install.sh` — copies lib + bin into `~/.config/musebox/lib` and `~/.local/bin` / `$PREFIX/bin`; migrates old `ytfzf` profile.
- `tests/test_control.py` — control server/API/stream proxy/RadioControl tests.
- `tests/test_preferences.py` — locking/concurrency/corrupt profile/remove_event tests.
- `tests/test_radio_policy.py` — ranking/filtering/seed/yt-dlp/mood tests.

## APIs / actions

Web actions: `toggle`, `play`, `pause`, `next`, `prev`, `like`, `dislike`, `skip`, `ban`, `unlike`, `undislike`, `unskip`, `unban`, `stop`, `seek`, `browser-audio`, `mpv-audio`.

- Seek: `/action/seek?position=<seconds>`
- Feedback delete: `/action/unlike?id=<video-id>` (same for `undislike`, `unskip`, `unban`); no `id` targets current track.
- Feedback create: `/action/like`, `/action/dislike`, `/action/ban`, `/action/skip` (targets current track).
- State includes: `pid`, `id`, `title`, `artist`, `position`, `duration`, `paused`, `likes`, `dislikes`, `skips`, `banned`.
- Home data includes: `recent`, `history`, `liked`, `disliked`, `banned_songs`, `artists`, `stats`.

## Run / develop / deploy

```bash
# run tests
python3 -m unittest discover -s tests -v

# syntax checks
python3 -m py_compile lib/*.py tests/*.py
bash -n install.sh
# inline JS check (extract app.html <script> and run node --check)

# install / deploy to device or desktop
bash install.sh

# start (after installing)
musebox "coldplay yellow"
# or directly from checkout (uses current lib, data still ~/.config/musebox):
python3 lib/musebox_radio.py --query "coldplay yellow"
```

On the phone/device after a pull: `git pull && bash install.sh`, then restart musebox / reload the browser tab.

## Known limitations / next steps

- **Queue row click**: tapping a track in “Berikutnya” starts a new radio seeded on it instead of jumping to that queue index. Could add a `jump|<index>` action + queue index in `/queue-data`.
- **Multi-tab audio**: no cross-tab leader lock; duplicating a tab could arm two browser audio players. `sessionStorage` audio-ready flag is per-tab.
- **YouTube reliability**: googlevideo can still 403/rate-limit if fresh URL resolution itself is blocked; chunked proxy + visitor refresh mitigates common 403 patterns. yt-dlp fallback single attempt (60s) may need tuning if YT changes.
- **Terminal ban/skip semantics**: web `ban` skips immediately; terminal `musebox-ban` records ban for future queues but doesn’t force-skip current track (monitor removes banned upcoming entries; current ban skip could be added carefully without double-skip race with web action).
- **History delete**: CRUD delete exists for likes/dislikes/bans/skips; no “remove from history” UI/endpoint.
- **Impeccable detector** still reports pre-existing dynamic-artwork warnings (`<img>` with no src until JS loads it, opacity fade-in). These are intentional lazy cover/fallback behavior; not fixed.
- **Platform coverage**: verified on Linux with mpv 0.42 + headless Chromium; not re-verified on actual Android/Termux or macOS hardware. macOS `/proc` crash fixed in code.
- **No committed Playwright suite**: browser checks were run with temporary scripts in `/tmp/opencode/pw`; only Python unittest suite is committed.
- **install.sh live overwrite**: copies files while a running process may still use old modules; restart radio after install.

## Quick troubleshooting

- If browser shows `forbidden`: make sure loopback host is `127.0.0.1`/`localhost`/`[::1]`; update installed `lib/musebox_control.py` via `bash install.sh`. Mutating requests from cross-site origins are intentionally rejected.
- If progress bar/controls are missing: browser cache/old page; reload after deploy.
- If mpv logs `403`: ensure proxy code is installed (`lib/musebox_control.py` chunked range relay) and mpv uses local `/stream/<id>` URLs via `stream_base`; check `radio.log`/terminal output for proxy 403 retries.
- If no audio on browser: tap **Putar di browser** once; if audio errors, app falls back to unmuted mpv automatically.
- Preferences recovery: check `~/.config/musebox/preferences.json.corrupt-*` if profile bad; delete/restore manually if needed.
