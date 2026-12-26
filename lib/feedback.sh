#!/bin/sh
# Called by mpv key bindings (L/D/B) to record feedback for the current track.
exec python3 "$HOME/.config/musebox/lib/musebox_preferences.py" log "$1" --current
