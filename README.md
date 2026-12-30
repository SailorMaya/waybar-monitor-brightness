# waybar-monitor-brightness

<img src="assets/banner.png" alt="waybar-monitor-brightness">

A brightness dropdown for external monitors in [Waybar](https://github.com/Alexays/Waybar) on Hyprland. It has one slider per monitor plus an "All monitors" slider, and it uses DDC/CI through [ddcutil](https://www.ddcutil.com/), so it changes the monitor's real backlight, not a software dimming overlay.

## Screenshot

<img src="screenshots/brightness-menu.png" width="400" alt="Brightness dropdown with an All monitors slider and one slider per monitor">

The bar icon is outlined in pink.

## What it does

Click the monitor icon <img src="screenshots/brightness-icon.png" height="18" alt="monitor icon"> in the bar to open the dropdown under the mouse, on the monitor you clicked. It shows:

- an **All monitors** slider, which sets every monitor at once and starts at their average
- one slider for each monitor, labelled with its connector (DP-1, HDMI-A-1, …) and model name

Details:

- **Fast to open:** the first `ddcutil detect` takes a few seconds, so detected monitors and their last brightness are cached in `~/.cache/monitor-brightness/`. The menu opens instantly from the cache and reads the real values in the background.
- **Monitor changes:** detection runs again when you plug in or remove a monitor, and at most once a day otherwise.
- **Smooth dragging:** DDC is slow, so while you drag a slider only the latest value is sent to each monitor and older ones are skipped. Each monitor is updated on its own, so a slow one doesn't hold up the others.
- **Monitors without DDC/CI**, such as many TVs, aren't listed.
- **Closing:** the menu closes on a second click on the icon, on Esc, about a second after the mouse leaves it, or after 10 s if you never move the mouse onto it.

## Requirements

- Waybar and Hyprland. The menu uses `hyprctl` to find the cursor and monitor.
- Python 3, PyGObject, GTK 4 and gtk4-layer-shell
- `ddcutil`, plus monitors with **DDC/CI turned on**. It's usually a setting in the monitor's on-screen menu and is often on by default.
- A [Nerd Font](https://www.nerdfonts.com/) for the bar icon. The default is `nf-md-monitor_multiple` (U+F037A); you can set `format` in `monitorbrightness.jsonc` to any other icon or text.

Arch:

```sh
sudo pacman -S ddcutil python-gobject gtk4 gtk4-layer-shell
```

Arch's ddcutil package includes a udev rule that gives the logged-in user access to the monitors' I²C buses, so you don't need to join the `i2c` group. On other distros you may need to load the `i2c-dev` module and add yourself to the `i2c` group.

Check that ddcutil can see your monitors:

```sh
ddcutil detect
ddcutil --bus 4 getvcp 10    # brightness of the monitor on /dev/i2c-4
```

## Install

1. Clone and run the installer. It copies everything to `~/.config/waybar/monitor-brightness/`.

   ```sh
   git clone https://github.com/SailorMaya/waybar-monitor-brightness.git
   cd waybar-monitor-brightness
   ./install.sh
   ```

2. Add the module to your Waybar config:

   ```jsonc
   {
     "include": ["~/.config/waybar/monitor-brightness/modules/monitorbrightness.jsonc"],
     "modules-right": ["custom/monitorbrightness"]
   }
   ```

   If your config already has an `include` list or `modules-right`, add these entries to the existing ones.

3. Reload Waybar: `pkill -SIGUSR2 waybar`.

If the menu doesn't open, run `~/.config/waybar/monitor-brightness/monitor-brightness.py` in a terminal to see the error.

## Troubleshooting

- **"No monitor with DDC/CI found":** turn on DDC/CI in the monitor's menu, then check `ddcutil detect`. Some docks and KVM switches don't pass DDC through.
- **A monitor is missing after you changed cables:** delete `~/.cache/monitor-brightness/displays.json` to force detection to run again.
- **Menu colors:** they're in the `CSS` string at the top of the script. If your GTK theme overrides them, raise the style provider's priority near the end of the script, for example to `Gtk.STYLE_PROVIDER_PRIORITY_USER + 10`.
- **Why the menu closes:** set `DEBUG = True` in the script to log the reason it closes to `~/.cache/monitor-brightness/debug.log`.

## Credits

Made by [SailorMaya](https://github.com/SailorMaya) together with [Claude](https://claude.com/claude-code) (Anthropic), which wrote much of the code.

## License

[MIT](LICENSE)
