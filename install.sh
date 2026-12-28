#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

echo "🎵 Installing Musebox..."

# 1. Detect Termux vs standard Linux/macOS
if [ -n "$PREFIX" ] && [ -d "$PREFIX" ]; then
    echo "🤖 Termux environment detected."
    missing=""
    for cmd in python3 mpv yt-dlp curl; do
        command -v "$cmd" >/dev/null 2>&1 || missing="$missing $cmd"
    done
    if [ -n "$missing" ]; then
        pkg install -y $missing
    fi
    BIN_DIR="$PREFIX/bin"
    CONFIG_BASE="$HOME/.config"
else
    BIN_DIR="$HOME/.local/bin"
    CONFIG_BASE="$HOME/.config"
    mkdir -p "$BIN_DIR"
    missing=""
    for cmd in python3 mpv yt-dlp curl; do
        command -v "$cmd" >/dev/null 2>&1 || missing="$missing $cmd"
    done
    if [ -n "$missing" ]; then
        echo "⚠️ Missing optional/runtime tools:$missing"
        echo "   Install them with your package manager. python3, mpv and curl are required."
    fi
fi

# 2. Copy commands + engine
mkdir -p "$CONFIG_BASE/musebox/lib"
cp lib/musebox_preferences.py lib/musebox_radio.py lib/musebox_control.py lib/app.html lib/feedback.sh "$CONFIG_BASE/musebox/lib/"
chmod +x "$CONFIG_BASE/musebox/lib/musebox_preferences.py" \
         "$CONFIG_BASE/musebox/lib/musebox_radio.py" \
         "$CONFIG_BASE/musebox/lib/musebox_control.py" \
         "$CONFIG_BASE/musebox/lib/feedback.sh"

cp bin/musebox bin/musebox-control \
   bin/musebox-like bin/musebox-dislike bin/musebox-skip bin/musebox-ban \
   bin/musebox-unlike bin/musebox-undislike bin/musebox-unskip bin/musebox-unban \
   bin/musebox-show bin/musebox-reset "$BIN_DIR/"
chmod +x "$BIN_DIR/musebox" "$BIN_DIR/musebox-control" \
         "$BIN_DIR/musebox-like" "$BIN_DIR/musebox-dislike" "$BIN_DIR/musebox-skip" \
         "$BIN_DIR/musebox-ban" "$BIN_DIR/musebox-unlike" "$BIN_DIR/musebox-undislike" \
         "$BIN_DIR/musebox-unskip" "$BIN_DIR/musebox-unban" \
         "$BIN_DIR/musebox-show" "$BIN_DIR/musebox-reset"

# 3. Carry over taste/history from yt-cli once.
if [ ! -f "$CONFIG_BASE/musebox/preferences.json" ] && [ -f "$CONFIG_BASE/ytfzf/preferences.json" ]; then
    cp "$CONFIG_BASE/ytfzf/preferences.json" "$CONFIG_BASE/musebox/preferences.json"
    [ -f "$CONFIG_BASE/ytfzf/history.jsonl" ] && cp "$CONFIG_BASE/ytfzf/history.jsonl" "$CONFIG_BASE/musebox/history.jsonl"
    echo "📦 Migrated yt-cli taste profile to ~/.config/musebox"
fi

echo ""
echo "✅ Musebox installed!"
echo "🎵 Start:      musebox \"nama lagu\""
echo "🎛️  Controller: musebox-control"
echo "❤️  Feedback:   musebox-like / musebox-dislike / musebox-ban"
