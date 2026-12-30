#!/usr/bin/env bash
# Copies the brightness dropdown to ~/.config/waybar/monitor-brightness
set -euo pipefail
cd "$(dirname "$0")"
DEST="${XDG_CONFIG_HOME:-$HOME/.config}/waybar/monitor-brightness"
mkdir -p "$DEST/modules"
install -m 755 scripts/monitor-brightness.py "$DEST/"
if [ ! -e "$DEST/modules/monitorbrightness.jsonc" ]; then     # keep your edited copy
    if [ "$DEST" = "$HOME/.config/waybar/monitor-brightness" ]; then
        install -m 644 modules/monitorbrightness.jsonc "$DEST/modules/"
    else                                                       # XDG_CONFIG_HOME elsewhere: point the module there
        sed "s|\$HOME/.config/waybar/monitor-brightness|$DEST|g" modules/monitorbrightness.jsonc > "$DEST/modules/monitorbrightness.jsonc"
        chmod 644 "$DEST/modules/monitorbrightness.jsonc"
    fi
fi
command -v ddcutil >/dev/null || echo "Note: ddcutil is not installed yet (sudo pacman -S ddcutil)"
echo "Installed to $DEST"
echo "Next: add the module to your waybar config (see README), then: pkill -SIGUSR2 waybar"
