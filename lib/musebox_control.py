#!/usr/bin/env python3
"""Loopback web remote for the running musebox radio (phone-friendly controls)."""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


PAGE = r"""<!doctype html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0b0d12">
<title>musebox</title>
<style>
:root {
  color-scheme: dark;
  --bg: oklch(12.5% 0.022 268);
  --surface: oklch(20% 0.028 268);
  --surface-hi: oklch(26% 0.032 268);
  --text: oklch(97% 0.008 250);
  --muted: oklch(76% 0.022 255);
  --faint: oklch(65% 0.02 255);
  --line: oklch(36% 0.028 265 / .7);
  --accent: oklch(84% 0.19 145);
  --accent-ink: oklch(20% 0.075 150);
  --danger: oklch(73% 0.17 22);
  --track: oklch(28% 0.022 265);
  --art: none;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
html, body { min-height: 100%; }
body {
  margin: 0;
  min-height: 100dvh;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  display: grid;
  place-items: center;
  overflow-x: hidden;
}
body::before {
  content: "";
  position: fixed;
  inset: 0;
  z-index: -2;
  background: var(--art) center / cover no-repeat;
  filter: blur(72px) saturate(1.25);
  opacity: .42;
  transform: scale(1.18);
}
body::after {
  content: "";
  position: fixed;
  inset: 0;
  z-index: -1;
  background: linear-gradient(180deg, oklch(11% 0.02 268 / .62) 0%, oklch(9% 0.02 268 / .93) 70%);
  pointer-events: none;
}
.player {
  width: min(100%, 430px);
  padding: max(20px, env(safe-area-inset-top)) 22px max(22px, env(safe-area-inset-bottom));
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.topbar { display: flex; align-items: center; gap: 9px; min-height: 24px; }
.brand { font-size: .95rem; font-weight: 700; letter-spacing: -.01em; color: var(--text); text-decoration: none; }
.nav-link { color: var(--muted); text-decoration: none; font-size: .78rem; font-weight: 600; padding: 6px 10px; border-radius: 999px; transition: background-color .18s ease, color .18s ease; }
.nav-link:hover { background: var(--surface); color: var(--text); }
.nav-link:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.dot {
  width: 8px; height: 8px; border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 4px oklch(84% 0.19 145 / .16);
}
body.is-paused .dot { background: var(--muted); box-shadow: 0 0 0 4px oklch(76% 0.022 255 / .13); }
.status { margin-left: auto; color: var(--muted); font-size: .76rem; font-weight: 550; letter-spacing: .01em; }
.cover-wrap {
  position: relative;
  width: 100%;
  aspect-ratio: 1;
  border-radius: 26px;
  overflow: hidden;
  background: var(--surface);
  box-shadow: 0 24px 60px oklch(3% 0 0 / .55);
  display: grid;
  place-items: center;
}
.cover-fallback { position: absolute; inset: 0; display: grid; place-items: center; color: var(--faint); }
.cover-fallback svg { width: 34%; height: 34%; opacity: .55; }
.cover { position: relative; width: 100%; height: 100%; object-fit: cover; display: block; opacity: 0; transition: opacity .24s ease; }
.cover.loaded { opacity: 1; }
.gate {
  position: absolute; inset: 0; border: 0; padding: 24px;
  background: linear-gradient(180deg, oklch(10% 0.02 268 / .42), oklch(8% 0.02 268 / .82));
  color: var(--text); font: inherit; cursor: pointer;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 14px;
  text-align: center;
}
.gate.hidden { display: none; }
.gate:focus-visible { outline: 2px solid var(--accent); outline-offset: -4px; }
.gate-play {
  width: 70px; height: 70px; border-radius: 50%; background: var(--accent); color: var(--accent-ink);
  display: grid; place-items: center; box-shadow: 0 14px 34px oklch(3% 0 0 / .45);
}
.gate-play .icon { width: 30px; height: 30px; }
.gate strong { font-size: 1.05rem; font-weight: 700; display: block; }
.gate small { display: block; margin-top: 5px; color: var(--muted); font-size: .79rem; line-height: 1.35; }
#audio { display: none; }
.track { text-align: center; display: flex; flex-direction: column; gap: 5px; min-height: 72px; }
.title {
  margin: 0;
  font-size: 1.375rem;
  line-height: 1.24;
  font-weight: 720;
  letter-spacing: -.015em;
  text-wrap: balance;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.artist { margin: 0; color: var(--muted); font-size: .98rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.timeline { display: flex; flex-direction: column; gap: 8px; }
progress {
  --progress-bar-radius: 99px;
  appearance: none;
  inline-size: 100%;
  block-size: 6px;
  border: 0 solid;
  border-radius: var(--progress-bar-radius);
  overflow: clip;
  background: var(--track);
}
progress::-webkit-progress-bar { background: transparent; }
progress::-webkit-progress-value { background: var(--accent); border-radius: var(--progress-bar-radius); transition: inline-size .25s linear; }
progress::-moz-progress-bar { background: var(--accent); border-radius: var(--progress-bar-radius); transition: inline-size .25s linear; }
.times { display: flex; justify-content: space-between; color: var(--faint); font-size: .76rem; font-variant-numeric: tabular-nums; }
.transport { display: flex; justify-content: center; align-items: center; gap: 26px; }
.control {
  width: 58px; height: 58px; border: 0; border-radius: 50%;
  background: var(--surface-hi); color: var(--text);
  display: grid; place-items: center; cursor: pointer;
  transition: background-color .18s ease, color .18s ease;
}
.control:hover { background: oklch(31% 0.035 268); }
.control:focus-visible, .chip:focus-visible, #stop:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
#toggle { width: 76px; height: 76px; background: var(--accent); color: var(--accent-ink); }
#toggle:hover { background: oklch(88% 0.185 145); }
.icon { width: 26px; height: 26px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
#toggle .icon { width: 32px; height: 32px; }
.feedback { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.chip {
  min-height: 48px; padding: 0 10px; border: 1px solid var(--line); border-radius: 14px;
  background: transparent; color: var(--muted); font: inherit; font-size: .79rem; font-weight: 600;
  display: flex; align-items: center; justify-content: center; gap: 7px; cursor: pointer;
  transition: background-color .18s ease, color .18s ease, border-color .18s ease;
}
.chip .icon { width: 19px; height: 19px; }
.chip:hover { background: var(--surface); color: var(--text); }
#like:hover { color: oklch(84% 0.15 12); border-color: oklch(46% 0.1 12); }
#dislike:hover { color: oklch(82% 0.13 240); border-color: oklch(46% 0.09 240); }
#ban:hover { color: var(--danger); border-color: oklch(44% 0.11 22); }
.footer { display: flex; justify-content: center; }
#stop {
  border: 0; background: transparent; color: var(--faint);
  font: inherit; font-size: .78rem; padding: 9px 16px; border-radius: 10px; cursor: pointer;
  transition: background-color .18s ease, color .18s ease;
}
#stop:hover { color: var(--text); background: var(--surface); }
#stop.armed { color: var(--danger); background: oklch(24% 0.04 22); }
#toast {
  position: fixed; left: 50%; bottom: max(22px, env(safe-area-inset-bottom));
  transform: translate(-50%, 10px); opacity: 0; pointer-events: none;
  background: var(--surface-hi); color: var(--text); border: 1px solid var(--line);
  padding: 10px 16px; border-radius: 999px; font-size: .79rem; font-weight: 550;
  box-shadow: 0 12px 30px oklch(3% 0 0 / .45);
  transition: opacity .18s ease, transform .18s ease;
}
#toast.show { opacity: 1; transform: translate(-50%, 0); }
body.empty .transport button, body.empty .feedback button { opacity: .42; pointer-events: none; }
@media (prefers-reduced-motion: no-preference) {
  .control:active, .chip:active { transform: scale(.94); }
  .control, .chip { transition: background-color .18s ease, color .18s ease, border-color .18s ease, transform .12s ease; }
}
@media (min-width: 700px) and (min-height: 760px) {
  .player { gap: 22px; }
  .cover-wrap { border-radius: 30px; }
}
@media (max-height: 660px) {
  .player { gap: 14px; }
  .cover-wrap { max-width: 250px; margin: 0 auto; }
  .title { font-size: 1.2rem; }
}
</style>
</head>
<body>
<svg width="0" height="0" aria-hidden="true" focusable="false" style="position:absolute">
  <defs>
    <symbol id="i-prev" viewBox="0 0 24 24"><path d="M6 5v14M19 6l-9 6 9 6V6Z"/></symbol>
    <symbol id="i-next" viewBox="0 0 24 24"><path d="M18 5v14M5 6l9 6-9 6V6Z"/></symbol>
    <symbol id="i-play" viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5-11-6.5Z" fill="currentColor" stroke="none"/></symbol>
    <symbol id="i-pause" viewBox="0 0 24 24"><path d="M8 5h3v14H8zM13 5h3v14h-3z" fill="currentColor" stroke="none"/></symbol>
    <symbol id="i-heart" viewBox="0 0 24 24"><path d="M12 20s-7-4.35-7-10a4 4 0 0 1 7-2.65A4 4 0 0 1 19 10c0 5.65-7 10-7 10Z"/></symbol>
    <symbol id="i-thumb-down" viewBox="0 0 24 24"><path d="M17 14V4H8.5a2 2 0 0 0-2 1.5l-2 6A2 2 0 0 0 6.5 14H10l-1 4.5a1.8 1.8 0 0 0 3.2 1.2L17 14Zm0 0h3V4h-3"/></symbol>
    <symbol id="i-ban" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="m6 6 12 12"/></symbol>
    <symbol id="i-stop" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></symbol>
    <symbol id="i-note" viewBox="0 0 24 24"><path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/></symbol>
  </defs>
</svg>

<main class="player">
  <header class="topbar">
    <a class="brand" href="/">musebox</a>
    <span class="dot" aria-hidden="true"></span>
    <a class="nav-link" href="/">Beranda</a>
    <span class="status" id="status">Memuat</span>
  </header>

  <div class="cover-wrap">
    <div class="cover-fallback" aria-hidden="true"><svg class="icon"><use href="#i-note"/></svg></div>
    <img class="cover" id="cover" alt="" width="512" height="512" decoding="async">
    <button class="gate" id="gate" type="button">
      <span class="gate-play"><svg class="icon"><use href="#i-play"/></svg></span>
      <span><strong>Putar di browser</strong><small>Sekali tap untuk memutar audio di halaman ini dan mengaktifkan kontrol notifikasi Chrome</small></span>
    </button>
  </div>

  <section class="track" aria-live="polite">
    <h1 class="title" id="title">Memuat…</h1>
    <p class="artist" id="artist"></p>
  </section>

  <section class="timeline" aria-label="Progres lagu">
    <progress id="progress" max="1" value="0" aria-label="Progres lagu"></progress>
    <div class="times"><time id="pos">0:00</time><time id="dur">0:00</time></div>
  </section>

  <section class="transport" aria-label="Kontrol pemutaran">
    <button class="control" id="prev" type="button" aria-label="Sebelumnya"><svg class="icon"><use href="#i-prev"/></svg></button>
    <button class="control" id="toggle" type="button" aria-label="Jeda"><svg class="icon"><use href="#i-pause"/></svg></button>
    <button class="control" id="next" type="button" aria-label="Berikutnya"><svg class="icon"><use href="#i-next"/></svg></button>
  </section>

  <section class="feedback" aria-label="Umpan balik">
    <button class="chip" id="like" type="button"><svg class="icon"><use href="#i-heart"/></svg><span>Like</span></button>
    <button class="chip" id="dislike" type="button"><svg class="icon"><use href="#i-thumb-down"/></svg><span>Dislike</span></button>
    <button class="chip" id="ban" type="button"><svg class="icon"><use href="#i-ban"/></svg><span>Ban</span></button>
  </section>

  <div class="footer"><button id="stop" type="button">Hentikan radio</button></div>
  <div id="toast" role="status" aria-live="polite"></div>
  <audio id="audio" preload="auto"></audio>
</main>

<script>
const $ = (id) => document.getElementById(id);
const fmt = (sec) => { sec = Math.max(0, Math.floor(Number(sec) || 0)); return Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0"); };
const audio = $("audio");
const ms = "mediaSession" in navigator ? navigator.mediaSession : null;

let busy = false, stopped = false, audioReady = false, audioTrackId = "";
let lastId = "", mediaTrackId = "", lastState = null, toastTimer, stopTimer;

function toast(msg) {
  $("toast").textContent = msg;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 1900);
}
function setIcon(button, symbol) {
  const use = button.querySelector("use");
  if (use) use.setAttribute("href", "#" + symbol);
}
async function fetchState() {
  try {
    const r = await fetch("/state", { cache: "no-store" });
    return await r.json();
  } catch (e) { return null; }
}

function syncAudio(s, forceSeek) {
  if (!audioReady || !s || !s.id) return;
  const paused = Boolean(s.paused);
  if (s.id !== audioTrackId) {
    audioTrackId = s.id;
    const seekTo = Number(s.position) || 0;
    const wantPlay = !paused;
    audio.src = "/stream/" + encodeURIComponent(s.id);
    audio.load();
    audio.addEventListener("loadedmetadata", () => {
      if (seekTo > 0 && (!audio.duration || seekTo < audio.duration - 0.5)) {
        try { audio.currentTime = seekTo; } catch (e) {}
      }
      if (wantPlay) audio.play().catch(() => {});
    }, { once: true });
    return;
  }
  if (forceSeek) {
    const pos = Number(s.position) || 0;
    if (pos > 0 && (!audio.duration || pos < audio.duration - 0.5)) {
      try { audio.currentTime = pos; } catch (e) {}
    }
  }
  if (paused) {
    if (!audio.paused) audio.pause();
  } else {
    if (audio.paused) audio.play().catch(() => {});
    const pos = Number(s.position) || 0;
    if (audio.duration && Math.abs(audio.currentTime - pos) > 3) {
      try { audio.currentTime = Math.min(pos, Math.max(0, audio.duration - 0.2)); } catch (e) {}
    }
  }
}

async function enableBrowserAudio() {
  if (audioReady || stopped) return;
  const s = lastState || await fetchState();
  if (!s || !s.id) { toast("Belum ada lagu yang diputar"); return; }
  try { await fetch("/action/browser-audio", { cache: "no-store" }); } catch (e) {}
  audioReady = true;
  $("gate").classList.add("hidden");
  syncAudio(s, true);
  audio.play().catch(() => {});
  refresh();
}

async function act(name) {
  if (busy || stopped) return;
  busy = true;
  try {
    const r = await fetch("/action/" + name, { cache: "no-store" });
    const j = await r.json();
    if (j && j.message) toast(j.message);
    if (name === "stop" && j && j.ok !== false) {
      stopped = true;
      audioReady = false;
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      audioTrackId = "";
      if (ms) { ms.metadata = null; ms.playbackState = "none"; }
      $("status").textContent = "Berhenti";
      $("title").textContent = "Radio dihentikan";
      $("artist").textContent = "";
      document.body.classList.add("empty");
    } else {
      await refresh();
    }
  } catch (e) { toast("Koneksi terputus"); }
  setTimeout(() => { busy = false; }, 140);
}

function updateArtwork(id) {
  if (id === lastId) return;
  lastId = id;
  const cover = $("cover");
  if (!id) {
    cover.removeAttribute("src");
    cover.classList.remove("loaded");
    document.documentElement.style.setProperty("--art", "none");
    return;
  }
  const src = "/art/" + encodeURIComponent(id) + ".jpg";
  document.documentElement.style.setProperty("--art", 'url("' + src + '")');
  cover.classList.remove("loaded");
  cover.onload = () => cover.classList.add("loaded");
  cover.onerror = () => cover.classList.remove("loaded");
  cover.src = src;
}

async function refresh() {
  if (stopped) return;
  const s = await fetchState();
  if (!s) return;
  lastState = s;
  const paused = Boolean(s.paused);
  $("title").textContent = s.title || "Tidak ada lagu";
  $("artist").textContent = s.artist || "";
  $("status").textContent = paused ? "Dijeda" : "Memutar";
  $("toggle").setAttribute("aria-label", paused ? "Putar" : "Jeda");
  setIcon($("toggle"), paused ? "i-play" : "i-pause");
  document.body.classList.toggle("is-paused", paused);
  document.body.classList.toggle("empty", !s.id);
  document.title = s.title ? s.title + " · musebox" : "musebox";
  updateArtwork(s.id || "");
  syncAudio(s, false);

  const duration = Number(s.duration) || 0;
  const position = Number(s.position) || 0;
  $("progress").value = duration > 0 ? Math.min(1, Math.max(0, position / duration)) : 0;
  $("pos").textContent = fmt(position);
  $("dur").textContent = fmt(duration);

  if (ms && audioReady) {
    if (s.id && s.id !== mediaTrackId && typeof MediaMetadata !== "undefined") {
      mediaTrackId = s.id;
      const art = location.origin + "/art/" + encodeURIComponent(s.id) + ".jpg";
      ms.metadata = new MediaMetadata({
        title: s.title || "musebox",
        artist: s.artist || "",
        album: "musebox",
        artwork: [{ src: art, sizes: "512x512", type: "image/jpeg" }]
      });
    }
    ms.playbackState = paused ? "paused" : "playing";
    if (duration > 0 && position <= duration) {
      try { ms.setPositionState({ duration, position, playbackRate: 1 }); } catch (e) {}
    }
  }
}

function requireAudio(then) {
  if (!audioReady) { enableBrowserAudio(); return; }
  then();
}

if (ms) {
  const bind = (action, handler) => { try { ms.setActionHandler(action, handler); } catch (e) {} };
  bind("play", () => requireAudio(() => { audio.play().catch(() => {}); act("play"); }));
  bind("pause", () => requireAudio(() => { audio.pause(); act("pause"); }));
  bind("previoustrack", () => requireAudio(() => act("prev")));
  bind("nexttrack", () => requireAudio(() => act("next")));
  bind("stop", () => act("stop"));
}

$("gate").onclick = enableBrowserAudio;
$("prev").onclick = () => requireAudio(() => act("prev"));
$("toggle").onclick = () => requireAudio(() => act("toggle"));
$("next").onclick = () => requireAudio(() => act("next"));
$("like").onclick = () => act("like");
$("dislike").onclick = () => act("dislike");
$("ban").onclick = () => act("ban");
$("stop").onclick = () => {
  const btn = $("stop");
  if (!btn.classList.contains("armed")) {
    btn.classList.add("armed");
    btn.textContent = "Tekan lagi untuk berhenti";
    toast("Tekan lagi untuk menghentikan radio");
    clearTimeout(stopTimer);
    stopTimer = setTimeout(() => { btn.classList.remove("armed"); btn.textContent = "Hentikan radio"; }, 3200);
    return;
  }
  clearTimeout(stopTimer);
  btn.classList.remove("armed");
  act("stop");
};
audio.addEventListener("ended", () => refresh());
audio.addEventListener("error", () => { if (audioReady) toast("Gagal memuat audio di browser"); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>
"""

HOME_PAGE = r"""<!doctype html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0b0d12">
<title>musebox</title>
<style>
:root {
  color-scheme: dark;
  --bg: oklch(12.5% 0.022 268);
  --surface: oklch(20% 0.028 268);
  --surface-hi: oklch(26% 0.032 268);
  --text: oklch(97% 0.008 250);
  --muted: oklch(76% 0.022 255);
  --faint: oklch(65% 0.02 255);
  --line: oklch(36% 0.028 265 / .7);
  --accent: oklch(84% 0.19 145);
  --accent-ink: oklch(20% 0.075 150);
  --danger: oklch(73% 0.17 22);
  --art: none;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
[hidden] { display: none !important; }
html, body { min-height: 100%; }
body {
  margin: 0;
  min-height: 100dvh;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  overflow-x: hidden;
}
body::before {
  content: "";
  position: fixed;
  inset: 0;
  z-index: -2;
  background: var(--art) center / cover no-repeat;
  filter: blur(90px) saturate(1.2);
  opacity: .26;
  transform: scale(1.2);
}
body::after {
  content: "";
  position: fixed;
  inset: 0;
  z-index: -1;
  background: linear-gradient(180deg, oklch(11% 0.02 268 / .76) 0%, oklch(9% 0.02 268 / .96) 76%);
  pointer-events: none;
}
.app { width: min(100%, 980px); margin: 0 auto; padding: max(20px, env(safe-area-inset-top)) 20px calc(118px + env(safe-area-inset-bottom)); }
.topbar { display: flex; align-items: center; gap: 9px; margin-bottom: 28px; }
.brand { font-size: 1rem; font-weight: 750; letter-spacing: -.01em; color: var(--text); text-decoration: none; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 4px oklch(84% 0.19 145 / .16); }
.tabs { margin-left: auto; display: flex; gap: 4px; align-items: center; }
.tab { border: 0; background: transparent; color: var(--muted); font: inherit; font-size: .8rem; font-weight: 600; padding: 7px 12px; border-radius: 999px; cursor: pointer; text-decoration: none; }
.tab:hover { color: var(--text); background: var(--surface); }
.tab.active { color: var(--accent-ink); background: var(--accent); }
.tab:focus-visible, .quick-card:focus-visible, .track-card:focus-visible, .row:focus-visible, .link-btn:focus-visible, .back:focus-visible, .chip-artist:focus-visible, .dock button:focus-visible, .dock a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.hero { max-width: 560px; margin-bottom: 20px; }
.hero h1 { margin: 0 0 8px; font-size: 2rem; line-height: 1.12; letter-spacing: -.025em; text-wrap: balance; }
.hero p { margin: 0; color: var(--muted); font-size: .9rem; line-height: 1.5; max-width: 46ch; }
.search { display: flex; gap: 10px; max-width: 680px; }
.search input { flex: 1; min-width: 0; height: 52px; border: 1px solid var(--line); border-radius: 15px; background: var(--surface); color: var(--text); padding: 0 16px; font: inherit; font-size: .95rem; outline: none; }
.search input::placeholder { color: var(--faint); }
.search input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px oklch(84% 0.19 145 / .18); }
.search button { height: 52px; padding: 0 18px; border: 0; border-radius: 15px; background: var(--accent); color: var(--accent-ink); font: inherit; font-size: .88rem; font-weight: 700; display: inline-flex; align-items: center; gap: 8px; cursor: pointer; transition: background-color .18s ease; }
.search button:hover { background: oklch(88% 0.185 145); }
.icon { width: 20px; height: 20px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; flex: 0 0 auto; }
.icon-solid { fill: currentColor; stroke: none; }
.quick-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 24px 0 8px; }
.quick-card { display: flex; align-items: center; gap: 13px; min-height: 82px; border: 0; border-radius: 16px; padding: 13px 14px; background: var(--surface); color: var(--text); font: inherit; text-align: left; cursor: pointer; transition: background-color .18s ease; }
.quick-card:hover { background: var(--surface-hi); }
.quick-cover { width: 52px; height: 52px; border-radius: 12px; display: grid; place-items: center; flex: 0 0 auto; color: white; }
.quick-cover.history { background: linear-gradient(135deg, oklch(55% 0.14 250), oklch(34% 0.12 280)); }
.quick-cover.liked { background: linear-gradient(135deg, oklch(70% 0.18 340), oklch(48% 0.18 300)); }
.quick-cover.disliked { background: linear-gradient(135deg, oklch(52% 0.14 25), oklch(29% 0.08 25)); }
.quick-card strong { display: block; font-size: .92rem; }
.quick-card small { display: block; margin-top: 3px; color: var(--muted); font-size: .76rem; }
.section { margin: 28px 0; }
.section-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.section h2 { margin: 0 0 12px; font-size: 1.15rem; letter-spacing: -.01em; }
.section-head h2 { margin: 0; }
.link-btn { border: 0; background: transparent; color: var(--muted); font: inherit; font-size: .78rem; font-weight: 600; padding: 5px 7px; border-radius: 8px; cursor: pointer; }
.link-btn:hover { color: var(--text); background: var(--surface); }
.cards { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 14px; }
.track-card { border: 0; background: transparent; padding: 0; text-align: left; color: var(--text); font: inherit; cursor: pointer; display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.track-cover { position: relative; width: 100%; aspect-ratio: 1; border-radius: 14px; overflow: hidden; background: var(--surface); box-shadow: 0 10px 24px oklch(3% 0 0 / .3); }
.track-cover img { width: 100%; height: 100%; object-fit: cover; display: block; }
.play-chip { position: absolute; right: 9px; bottom: 9px; width: 36px; height: 36px; border-radius: 50%; background: var(--accent); color: var(--accent-ink); display: grid; place-items: center; box-shadow: 0 8px 18px oklch(3% 0 0 / .45); opacity: 0; transform: translateY(4px); transition: opacity .18s ease, transform .18s ease; }
.track-card:hover .play-chip, .track-card:focus-visible .play-chip { opacity: 1; transform: translateY(0); }
.track-name { font-size: .85rem; font-weight: 650; line-height: 1.28; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.track-who { color: var(--muted); font-size: .75rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.rows { display: flex; flex-direction: column; gap: 3px; }
.row { display: grid; grid-template-columns: 44px minmax(0, 1fr) auto; align-items: center; gap: 12px; width: 100%; border: 0; background: transparent; color: var(--text); font: inherit; text-align: left; padding: 8px 10px; border-radius: 12px; cursor: pointer; transition: background-color .15s ease; }
.row:hover { background: var(--surface); }
.row img { width: 44px; height: 44px; border-radius: 10px; object-fit: cover; background: var(--surface-hi); display: block; }
.row-mid { min-width: 0; }
.row-title { display: block; font-size: .87rem; font-weight: 620; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row-artist { display: block; color: var(--muted); font-size: .75rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px; }
.row-meta { color: var(--faint); font-size: .72rem; white-space: nowrap; font-variant-numeric: tabular-nums; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; }
.chip-artist { border: 1px solid var(--line); background: transparent; color: var(--muted); font: inherit; font-size: .8rem; font-weight: 600; padding: 9px 14px; border-radius: 999px; cursor: pointer; transition: background-color .18s ease, color .18s ease; }
.chip-artist:hover { background: var(--surface); color: var(--text); }
.view-head { display: flex; align-items: center; gap: 12px; margin: 2px 0 18px; }
.back { width: 40px; height: 40px; border-radius: 50%; border: 0; background: var(--surface); color: var(--text); display: grid; place-items: center; cursor: pointer; flex: 0 0 auto; }
.back:hover { background: var(--surface-hi); }
.view-head h2 { margin: 0; font-size: 1.35rem; letter-spacing: -.015em; }
.view-sub { color: var(--muted); font-size: .78rem; margin-top: 3px; }
.empty { border: 1px dashed var(--line); border-radius: 16px; padding: 22px; text-align: center; color: var(--muted); font-size: .84rem; }
.dock { position: fixed; left: 50%; bottom: max(12px, env(safe-area-inset-bottom)); transform: translateX(-50%); width: min(calc(100% - 20px), 720px); background: oklch(21% 0.028 268 / .97); border: 1px solid var(--line); border-radius: 18px; padding: 9px 10px; display: flex; align-items: center; gap: 10px; box-shadow: 0 16px 40px oklch(3% 0 0 / .5); z-index: 20; }
.dock img { width: 46px; height: 46px; border-radius: 10px; object-fit: cover; background: var(--surface-hi); flex: 0 0 auto; }
.dock-info { min-width: 0; flex: 1; }
.dock-title { font-size: .85rem; font-weight: 650; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dock-artist { color: var(--muted); font-size: .73rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px; }
.dock button { width: 42px; height: 42px; border: 0; border-radius: 50%; background: var(--surface-hi); color: var(--text); display: grid; place-items: center; cursor: pointer; flex: 0 0 auto; }
.dock button:hover { background: oklch(31% 0.035 268); }
.player-link { display: inline-flex; align-items: center; height: 40px; padding: 0 13px; border-radius: 999px; background: var(--accent); color: var(--accent-ink); text-decoration: none; font-size: .77rem; font-weight: 700; flex: 0 0 auto; }
#toast { position: fixed; left: 50%; bottom: calc(88px + env(safe-area-inset-bottom)); transform: translate(-50%, 8px); opacity: 0; pointer-events: none; background: var(--surface-hi); color: var(--text); border: 1px solid var(--line); padding: 9px 15px; border-radius: 999px; font-size: .79rem; font-weight: 550; box-shadow: 0 12px 30px oklch(3% 0 0 / .45); transition: opacity .18s ease, transform .18s ease; z-index: 30; max-width: calc(100vw - 32px); text-align: center; }
#toast.show { opacity: 1; transform: translate(-50%, 0); }
@media (max-width: 760px) {
  .cards { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .quick-grid { grid-template-columns: 1fr; }
  .hero h1 { font-size: 1.65rem; }
}
@media (max-width: 420px) {
  .cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .search button span { display: none; }
  .search button { padding: 0 16px; }
  .player-link { padding: 0 11px; }
}
@media (prefers-reduced-motion: no-preference) {
  .quick-card:active, .track-card:active, .row:active, .dock button:active, .back:active { transform: scale(.97); }
}
</style>
</head>
<body>
<svg width="0" height="0" aria-hidden="true" focusable="false" style="position:absolute">
  <defs>
    <symbol id="h-search" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></symbol>
    <symbol id="h-back" viewBox="0 0 24 24"><path d="m14 6-6 6 6 6"/></symbol>
    <symbol id="h-play" viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5-11-6.5Z" fill="currentColor" stroke="none"/></symbol>
    <symbol id="h-pause" viewBox="0 0 24 24"><path d="M8 5h3v14H8zM13 5h3v14h-3z" fill="currentColor" stroke="none"/></symbol>
    <symbol id="h-next" viewBox="0 0 24 24"><path d="M18 5v14M5 6l9 6-9 6V6Z"/></symbol>
    <symbol id="h-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></symbol>
    <symbol id="h-heart" viewBox="0 0 24 24"><path d="M12 20s-7-4.35-7-10a4 4 0 0 1 7-2.65A4 4 0 0 1 19 10c0 5.65-7 10-7 10Z"/></symbol>
    <symbol id="h-thumb" viewBox="0 0 24 24"><path d="M17 14V4H8.5a2 2 0 0 0-2 1.5l-2 6A2 2 0 0 0 6.5 14H10l-1 4.5a1.8 1.8 0 0 0 3.2 1.2L17 14Zm0 0h3V4h-3"/></symbol>
    <symbol id="h-note" viewBox="0 0 24 24"><path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/></symbol>
  </defs>
</svg>

<main class="app">
  <header class="topbar">
    <a class="brand" href="/">musebox</a>
    <span class="dot" aria-hidden="true"></span>
    <nav class="tabs" aria-label="Navigasi utama">
      <button class="tab active" id="tab-home" type="button">Beranda</button>
      <a class="tab" href="/player">Player</a>
    </nav>
  </header>

  <section id="view-home">
    <div class="hero">
      <h1>Mau dengar apa hari ini?</h1>
      <p>Cari lagu atau artist. Musebox memutar pilihanmu dulu, lalu melanjutkan radio yang nyambung dengan selera kamu.</p>
    </div>
    <form class="search" id="search-form" role="search">
      <input id="search-input" type="search" placeholder="Cari lagu atau artist…" autocomplete="off" aria-label="Cari lagu atau artist">
      <button type="submit"><svg class="icon"><use href="#h-search"/></svg><span>Cari</span></button>
    </form>

    <div class="quick-grid" id="quick-grid"></div>

    <section class="section">
      <div class="section-head"><h2>Baru diputar</h2><button class="link-btn" id="open-history" type="button">Lihat semua</button></div>
      <div class="cards" id="recent-cards"></div>
    </section>

    <section class="section">
      <div class="section-head"><h2>Liked Songs</h2><button class="link-btn" id="open-liked" type="button">Lihat semua</button></div>
      <div class="rows" id="liked-rows"></div>
    </section>

    <section class="section">
      <div class="section-head"><h2>Disliked Songs</h2><button class="link-btn" id="open-disliked" type="button">Lihat semua</button></div>
      <div class="rows" id="disliked-rows"></div>
    </section>

    <section class="section">
      <div class="section-head"><h2>Artist favorit</h2></div>
      <div class="chips" id="artist-chips"></div>
    </section>
  </section>

  <section id="view-list" hidden>
    <div class="view-head">
      <button class="back" id="back-home" type="button" aria-label="Kembali ke beranda"><svg class="icon"><use href="#h-back"/></svg></button>
      <div><h2 id="list-title">Liked Songs</h2><div class="view-sub" id="list-sub"></div></div>
    </div>
    <div class="rows" id="list-rows"></div>
  </section>

  <div class="dock" id="dock">
    <img id="dock-cover" alt="" width="92" height="92">
    <div class="dock-info"><div class="dock-title" id="dock-title">Belum ada lagu</div><div class="dock-artist" id="dock-artist">Jalankan musebox untuk mulai</div></div>
    <button id="dock-toggle" type="button" aria-label="Putar"><svg class="icon"><use href="#h-play"/></svg></button>
    <button id="dock-next" type="button" aria-label="Berikutnya"><svg class="icon"><use href="#h-next"/></svg></button>
    <a class="player-link" href="/player">Player</a>
  </div>
  <div id="toast" role="status" aria-live="polite"></div>
</main>

<script>
const $ = (id) => document.getElementById(id);
const homeState = { data: null, starting: null, searchSeq: 0 };
let toastTimer, dockArtId = "";

function toast(msg) {
  $("toast").textContent = msg;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 2000);
}
function setIcon(button, symbol) {
  const use = button.querySelector("use");
  if (use) use.setAttribute("href", "#" + symbol);
}
function artwork(id) { return "/art/" + encodeURIComponent(id) + ".jpg"; }
async function api(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}

async function startStation(row) {
  if (!row || !row.id || homeState.starting) return;
  homeState.starting = row.id;
  toast("Memulai " + (row.title || "lagu") + "…");
  try {
    const j = await api("/start?" + new URLSearchParams({ id: row.id, title: row.title || "", artist: row.artist || "" }));
    if (!j.ok) { toast(j.message || "Gagal memutar"); homeState.starting = null; return; }
  } catch (e) { toast("Koneksi terputus"); homeState.starting = null; return; }
  const target = row.id;
  const started = Date.now();
  const timer = setInterval(async () => {
    let s = null;
    try { s = await api("/state"); } catch (e) {}
    if (s && s.id === target) {
      clearInterval(timer);
      location.href = "/player";
    } else if (Date.now() - started > 20000) {
      clearInterval(timer);
      homeState.starting = null;
      toast("Server belum siap. Coba lagi.");
    }
  }, 400);
}

function makeRow(row, metaText) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "row";
  const img = document.createElement("img");
  img.loading = "lazy"; img.width = 44; img.height = 44; img.alt = "";
  img.src = artwork(row.id);
  const mid = document.createElement("span");
  mid.className = "row-mid";
  const title = document.createElement("span");
  title.className = "row-title"; title.textContent = row.title || row.id;
  const artist = document.createElement("span");
  artist.className = "row-artist"; artist.textContent = row.artist || "Unknown artist";
  mid.append(title, artist);
  const meta = document.createElement("span");
  meta.className = "row-meta"; meta.textContent = metaText || "";
  btn.append(img, mid, meta);
  btn.addEventListener("click", () => startStation(row));
  return btn;
}

function makeCard(row) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "track-card";
  const cover = document.createElement("span");
  cover.className = "track-cover";
  const img = document.createElement("img");
  img.loading = "lazy"; img.alt = ""; img.src = artwork(row.id);
  const chip = document.createElement("span");
  chip.className = "play-chip";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon"); svg.innerHTML = '<use href="#h-play"></use>';
  chip.append(svg);
  cover.append(img, chip);
  const name = document.createElement("span");
  name.className = "track-name"; name.textContent = row.title || row.id;
  const who = document.createElement("span");
  who.className = "track-who"; who.textContent = row.artist || "Unknown artist";
  btn.append(cover, name, who);
  btn.addEventListener("click", () => startStation(row));
  return btn;
}

function fillRows(container, rows, emptyText, metaFn) {
  container.replaceChildren();
  if (!rows || !rows.length) {
    const empty = document.createElement("div");
    empty.className = "empty"; empty.textContent = emptyText;
    container.append(empty);
    return;
  }
  const fragment = document.createDocumentFragment();
  rows.forEach((row) => fragment.append(makeRow(row, metaFn ? metaFn(row) : "")));
  container.append(fragment);
}

function openList(title, sub, rows, metaFn, emptyText) {
  $("view-home").hidden = true;
  $("view-list").hidden = false;
  $("tab-home").classList.remove("active");
  $("list-title").textContent = title;
  $("list-sub").textContent = sub;
  fillRows($("list-rows"), rows, emptyText || "Belum ada lagu.", metaFn);
  window.scrollTo(0, 0);
}

function showHome() {
  $("view-list").hidden = true;
  $("view-home").hidden = false;
  $("tab-home").classList.add("active");
  window.scrollTo(0, 0);
}

function renderHome(data) {
  const quick = $("quick-grid");
  quick.replaceChildren();
  const cards = [
    { kind: "history", cls: "history", icon: "h-clock", label: "History", count: data.history.length + " lagu" },
    { kind: "liked", cls: "liked", icon: "h-heart", label: "Liked Songs", count: data.liked.length + " lagu" },
    { kind: "disliked", cls: "disliked", icon: "h-thumb", label: "Disliked Songs", count: data.disliked.length + " lagu" }
  ];
  cards.forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "quick-card";
    const cover = document.createElement("span");
    cover.className = "quick-cover " + item.cls;
    cover.innerHTML = '<svg class="icon"><use href="#' + item.icon + '"></use></svg>';
    const text = document.createElement("span");
    const strong = document.createElement("strong"); strong.textContent = item.label;
    const small = document.createElement("small"); small.textContent = item.count;
    text.append(strong, small);
    btn.append(cover, text);
    btn.addEventListener("click", () => openCollection(item.kind));
    quick.append(btn);
  });

  const recent = data.recent || [];
  const recentBox = $("recent-cards");
  recentBox.replaceChildren();
  if (recent.length) {
    recent.slice(0, 6).forEach((row) => recentBox.append(makeCard(row)));
  } else {
    const empty = document.createElement("div");
    empty.className = "empty"; empty.textContent = "Belum ada lagu yang diputar. Cari lagu di atas untuk mulai.";
    recentBox.append(empty);
  }

  fillRows($("liked-rows"), (data.liked || []).slice(0, 5),
           "Belum ada lagu yang di-like. Tekan hati di player untuk menyimpan lagu.",
           (row) => row.count + " like");
  fillRows($("disliked-rows"), (data.disliked || []).slice(0, 5),
           "Belum ada lagu yang di-dislike.", (row) => row.count + " dislike");

  const chips = $("artist-chips");
  chips.replaceChildren();
  (data.artists || []).forEach((artist) => {
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "chip-artist";
    btn.textContent = artist.name;
    btn.addEventListener("click", () => {
      $("search-input").value = artist.name;
      runSearch(artist.name);
    });
    chips.append(btn);
  });
  if (!(data.artists || []).length) {
    const empty = document.createElement("div");
    empty.className = "empty"; empty.textContent = "Tekan like di player untuk membentuk artist favorit.";
    chips.append(empty);
  }
}

function openCollection(kind) {
  const data = homeState.data;
  if (!data) return;
  if (kind === "liked") {
    openList("Liked Songs", data.liked.length + " lagu", data.liked,
             (row) => row.count + " like", "Belum ada lagu yang di-like.");
  } else if (kind === "disliked") {
    openList("Disliked Songs", data.disliked.length + " lagu", data.disliked,
             (row) => row.count + " dislike", "Belum ada lagu yang di-dislike.");
  } else {
    openList("History", data.history.length + " lagu terakhir", data.history,
             "", "Belum ada riwayat lagu.");
  }
}

async function runSearch(query) {
  const q = (query || "").trim();
  if (!q) return;
  const seq = ++homeState.searchSeq;
  openList('Mencari "' + q + '"', "Mencari di YouTube Music…", [], null, "");
  try {
    const data = await api("/search?q=" + encodeURIComponent(q));
    if (seq !== homeState.searchSeq) return;
    const rows = data.results || [];
    openList('Hasil untuk "' + q + '"', rows.length + " lagu", rows, "",
             "Tidak ada hasil untuk pencarian ini.");
  } catch (e) {
    if (seq !== homeState.searchSeq) return;
    openList('Hasil untuk "' + q + '"', "Pencarian gagal", [], null, "Tidak bisa menghubungi server.");
  }
}

async function loadHome() {
  try {
    const data = await api("/home-data");
    homeState.data = data;
    renderHome(data);
  } catch (e) {
    homeState.data = null;
  }
}

let dockState = null;
async function refreshDock() {
  try {
    const s = await api("/state");
    dockState = s;
    if (s.id) {
      $("dock-title").textContent = s.title || s.id;
      $("dock-artist").textContent = s.artist || "Unknown artist";
      if (s.id !== dockArtId) {
        dockArtId = s.id;
        $("dock-cover").src = artwork(s.id);
        document.documentElement.style.setProperty("--art", 'url("' + artwork(s.id) + '")');
      }
      setIcon($("dock-toggle"), s.paused ? "h-play" : "h-pause");
      $("dock-toggle").setAttribute("aria-label", s.paused ? "Putar" : "Jeda");
    } else {
      $("dock-title").textContent = "Belum ada lagu";
      $("dock-artist").textContent = "Cari lagu di atas untuk mulai";
      setIcon($("dock-toggle"), "h-play");
    }
  } catch (e) {
    dockState = null;
    $("dock-artist").textContent = "Musebox tidak aktif";
  }
}

async function dockAction(action) {
  try {
    await fetch("/action/" + action, { cache: "no-store" });
    await refreshDock();
  } catch (e) { toast("Koneksi terputus"); }
}

$("search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  runSearch($("search-input").value);
});
$("tab-home").addEventListener("click", showHome);
$("back-home").addEventListener("click", showHome);
$("open-history").addEventListener("click", () => openCollection("history"));
$("open-liked").addEventListener("click", () => openCollection("liked"));
$("open-disliked").addEventListener("click", () => openCollection("disliked"));
$("dock-toggle").addEventListener("click", () => dockAction("toggle"));
$("dock-next").addEventListener("click", () => dockAction("next"));
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) { loadHome(); refreshDock(); }
});
loadHome();
refreshDock();
setInterval(refreshDock, 1000);
</script>
</body>
</html>
"""

ACTIONS = {"toggle", "play", "pause", "next", "prev", "like", "dislike", "skip", "ban", "stop", "browser-audio"}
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
            try:
                req = urllib.request.Request(url, headers=headers)
                upstream = urllib.request.urlopen(req, timeout=25)
            except urllib.error.HTTPError as exc:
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
                if path in ("/", "/home"):
                    self._send(200, HOME_PAGE, "text/html; charset=utf-8")
                elif path == "/player":
                    self._send(200, PAGE, "text/html; charset=utf-8")
                elif path == "/state":
                    self._send(200, json.dumps(controller.state()),
                               "application/json; charset=utf-8")
                elif path == "/home-data":
                    self._send(200, json.dumps(controller.home()),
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
