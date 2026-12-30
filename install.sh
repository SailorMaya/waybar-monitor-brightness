#!/usr/bin/env bash
# Copies the brightness dropdown to ~/.config/waybar/monitor-brightness
set -euo pipefail
cd "$(dirname "$0")"
DEST="${XDG_CONFIG_HOME:-$HOME/.config}/waybar/monitor-brightness"
mkdir -p "$DEST/modules"
install -m 755 scripts/monitor-brightness.py "$DEST/"
[ -e "$DEST/modules/monitorbrightness.jsonc" ] || install -m 644 modules/monitorbrightness.jsonc "$DEST/modules/"
command -v ddcutil >/dev/null || echo "Note: ddcutil is not installed yet (sudo pacman -S ddcutil)"
echo "Installed to $DEST"
echo "Next: add the module to your waybar config (see README), then: pkill -SIGUSR2 waybar"
