#!/usr/bin/env python3
"""Waybar dropdown: one brightness slider per monitor (DDC/CI via ddcutil).

Click the bar icon to open it under the mouse, click again (or press Esc, or
move the mouse away) to close it. Monitors without DDC/CI (some TVs) are not
listed. Detected monitors and their last brightness are cached, so the menu
opens instantly; the real values are read in the background.
"""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

LAYER_SHELL_LIB = next((p for p in ("/usr/lib/libgtk4-layer-shell.so", "/usr/lib64/libgtk4-layer-shell.so",
                                     "/usr/lib/x86_64-linux-gnu/libgtk4-layer-shell.so",
                                     "/usr/lib/aarch64-linux-gnu/libgtk4-layer-shell.so")
                        if os.path.exists(p)), None)
if LAYER_SHELL_LIB and LAYER_SHELL_LIB not in os.environ.get("LD_PRELOAD", ""):
    # gtk4-layer-shell must be loaded before libwayland-client (required for Python)
    os.environ["LAYER_SHELL_ORIG_PRELOAD"] = os.environ.get("LD_PRELOAD", "")
    os.environ["LD_PRELOAD"] = (LAYER_SHELL_LIB + " " + os.environ.get("LD_PRELOAD", "")).strip()
    os.execv(sys.executable, [sys.executable] + sys.argv)
if "LAYER_SHELL_ORIG_PRELOAD" in os.environ:
    # Loaded at startup now. Don't pass it on to the programs this script starts (hyprctl & co.):
    # it would load GTK4 into each of them.
    _orig_preload = os.environ.pop("LAYER_SHELL_ORIG_PRELOAD")
    if _orig_preload:
        os.environ["LD_PRELOAD"] = _orig_preload
    else:
        os.environ.pop("LD_PRELOAD", None)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402
from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402

RUNTIME = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
PIDFILE = os.path.join(RUNTIME, "waybar-monitor-brightness.pid")
CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "monitor-brightness")
CACHE = os.path.join(CACHE_DIR, "displays.json")
DETECT_MAX_AGE = 24 * 3600     # re-run the slow `ddcutil detect` at most daily (or when monitors change)
WIDTH = 340
CLOSE_AFTER_LEAVE_MS = 1200
CLOSE_IF_UNTOUCHED_MS = 10000   # opened but the mouse never went into the menu
DEBUG_LOG = os.path.join(CACHE_DIR, "debug.log")
DEBUG = False                   # True: log why the menu closes to DEBUG_LOG

CSS = """
window.brightness { background: transparent; }
.panel {
  background: alpha(@theme_bg_color, 0.96);
  border: 1px solid alpha(@theme_fg_color, 0.15);
  border-radius: 14px;
  padding: 12px 16px 14px 16px;
}
.title { font-weight: bold; margin-bottom: 4px; }
.name { font-weight: bold; }
.model { opacity: 0.6; font-size: 0.9em; }
.value { min-width: 3em; font-feature-settings: "tnum"; }
.hint { opacity: 0.6; font-size: 0.9em; }
scale { min-height: 22px; }
"""


# --------------------------------------------------------------- single instance
def toggle_existing():
    """If the menu is already open, close it and exit (a second click closes)."""
    try:
        pid = int(open(PIDFILE).read().strip())
        # only a real monitor-brightness.py: a pidfile left by a crash may point at a reused pid
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
    except (OSError, ValueError):
        return
    if pid == os.getpid() or not any(a.endswith(b"monitor-brightness.py") for a in cmd):
        return
    os.kill(pid, signal.SIGTERM)
    debug(f"close: icon clicked again (pid {pid})")
    sys.exit(0)


# --------------------------------------------------------------- ddcutil
def ddc(*args, timeout=15):
    p = subprocess.run(["ddcutil", *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout


def hypr_monitors():
    try:
        return json.loads(subprocess.check_output(["hyprctl", "monitors", "-j"], text=True))
    except Exception:
        return []


def detect():
    """Displays that answer DDC/CI: [{bus, connector, model}]"""
    _, out = ddc("detect", "--terse", timeout=60)
    displays = []
    for block in re.split(r"\n(?=\S)", out):
        if not block.startswith("Display"):
            continue                       # "Invalid display" = no DDC/CI
        bus = re.search(r"/dev/i2c-(\d+)", block)
        conn = re.search(r"DRM[_ ]connector:\s*\S*?-((?:DP|HDMI|DVI|eDP|VGA)\S*)", block)
        mon = re.search(r"Monitor:\s*(\S+)", block)
        if bus:
            model = mon.group(1).split(":")[1] if mon and ":" in mon.group(1) else ""
            displays.append({"bus": int(bus.group(1)),
                             "connector": conn.group(1) if conn else f"i2c-{bus.group(1)}",
                             "model": model})
    return displays


def debug(msg):
    if not DEBUG:
        return
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(DEBUG_LOG, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{os.getpid()}] {msg}\n")
    except OSError:
        pass


def load_cache():
    try:
        return json.load(open(CACHE))
    except Exception:
        return {}


def save_cache(c):
    """Only called from the GTK main thread (background threads hand their results over with idle_add)."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(c, f)
    os.replace(tmp, CACHE)


def get_brightness(bus):
    rc, out = ddc("--bus", str(bus), "getvcp", "10", "--brief")
    m = re.search(r"VCP 10 \S+ (\d+) (\d+)", out)
    if rc != 0 or not m:
        return None
    cur, mx = int(m.group(1)), int(m.group(2)) or 100
    return round(cur * 100 / mx)


WRITERS = []


class BusWriter:
    """Sends the latest slider value to one monitor; drops values that were
    overtaken while ddcutil was busy (dragging a slider doesn't queue up)."""

    def __init__(self, bus):
        self.bus, self.value, self.cond, self.busy = bus, None, threading.Condition(), False
        threading.Thread(target=self.loop, daemon=True).start()
        WRITERS.append(self)

    def idle(self):
        with self.cond:
            return self.value is None and not self.busy

    def set(self, value):
        with self.cond:
            self.value = value
            self.cond.notify()

    def loop(self):
        while True:
            with self.cond:
                while self.value is None:
                    self.cond.wait()
                v, self.value, self.busy = self.value, None, True
            try:
                ddc("--bus", str(self.bus), "setvcp", "10", str(v), "--noverify")
            finally:
                with self.cond:
                    self.busy = False


# --------------------------------------------------------------- UI
class Menu(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)
        self.add_css_class("brightness")
        self.rows, self.writers, self.debounce = {}, {}, {}
        self.touched = set()          # monitors the user moved: background reads mustn't undo that
        self.cache = load_cache()
        self.leave_timer = None
        self.was_active = False

        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "waybar-brightness")
        LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.ON_DEMAND)
        LayerShell.set_anchor(self, LayerShell.Edge.TOP, True)
        LayerShell.set_anchor(self, LayerShell.Edge.LEFT, True)
        self.place_under_cursor()

        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.box.add_css_class("panel")
        self.box.set_size_request(WIDTH, -1)
        title = Gtk.Label(label="Monitor brightness", xalign=0)
        title.add_css_class("title")
        self.box.append(title)
        self.status = Gtk.Label(xalign=0)
        self.status.add_css_class("hint")
        self.box.append(self.status)
        self.set_child(self.box)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda c, k, *a: k == Gdk.KEY_Escape and self.close_because("Esc"))
        self.add_controller(keys)
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self.on_enter)
        motion.connect("leave", self.on_leave)
        self.add_controller(motion)
        self.entered = False
        self.untouched_timer = GLib.timeout_add(CLOSE_IF_UNTOUCHED_MS, self.close_untouched)
        debug("opened")

        displays = self.cache.get("displays")
        if displays:
            self.build(displays)
        else:
            self.status.set_text("Looking for monitors… (first time takes a few seconds)")
        threading.Thread(target=self.refresh, daemon=True).start()

    # position: under the mouse on the monitor that was clicked
    def place_under_cursor(self):
        try:
            cx, cy = (int(v) for v in subprocess.check_output(["hyprctl", "cursorpos"], text=True).split(","))
        except Exception:
            return
        for m in hypr_monitors():
            w, h = m["width"] / m["scale"], m["height"] / m["scale"]
            if m.get("transform", 0) % 2:                 # rotated 90/270
                w, h = h, w
            if m["x"] <= cx < m["x"] + w and m["y"] <= cy < m["y"] + h:
                for gm in Gdk.Display.get_default().get_monitors():
                    if gm.get_connector() == m["name"]:
                        LayerShell.set_monitor(self, gm)
                left = int(cx - m["x"] - WIDTH / 2)
                LayerShell.set_margin(self, LayerShell.Edge.LEFT, max(8, min(left, int(w) - WIDTH - 40)))
                LayerShell.set_margin(self, LayerShell.Edge.TOP, 6)
                return

    def build(self, displays):
        for c in list(self.rows):
            self.box.remove(self.rows.pop(c)["box"])
        names = {m["name"]: f'{m["make"]} {m["model"]}'.strip() for m in hypr_monitors()}
        order = {m["name"]: (m["x"], m["y"]) for m in hypr_monitors()}
        displays = sorted(displays, key=lambda d: order.get(d["connector"], (1e9, 0)))
        if len(displays) > 1:
            self.add_row("__all__", "All monitors", "", self.average())
        for d in displays:
            pretty = names.get(d["connector"], d["model"])
            self.add_row(d["connector"], d["connector"], pretty,
                         self.cache.get("values", {}).get(d["connector"], 50), d["bus"])
        self.status.set_visible(False)

    def add_row(self, key, name, model, value, bus=None):
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head = Gtk.Box(spacing=8)
        lab = Gtk.Label(label=name, xalign=0)
        lab.add_css_class("name")
        head.append(lab)
        if model:
            sub = Gtk.Label(label=model, xalign=0, hexpand=True, ellipsize=3)
            sub.add_css_class("model")
            head.append(sub)
        else:
            head.append(Gtk.Label(hexpand=True))
        val = Gtk.Label(label=f"{value}%", xalign=1)
        val.add_css_class("value")
        head.append(val)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        scale.set_draw_value(False)
        scale.set_value(value)
        handler = scale.connect("value-changed", self.on_change, key)
        row.append(head)
        row.append(scale)
        self.box.append(row)
        self.rows[key] = {"box": row, "scale": scale, "label": val, "handler": handler, "bus": bus}
        if bus is not None:
            old = self.writers.get(key)
            self.writers[key] = old if old and old.bus == bus else BusWriter(bus)

    def average(self):
        vals = [v for k, v in self.cache.get("values", {}).items()
                if any(d["connector"] == k for d in self.cache.get("displays", []))]
        return round(sum(vals) / len(vals)) if vals else 50

    def set_row(self, key, value):
        r = self.rows.get(key)
        if not r or value is None:
            return
        r["scale"].handler_block(r["handler"])
        r["scale"].set_value(value)
        r["scale"].handler_unblock(r["handler"])
        r["label"].set_text(f"{value}%")

    def on_change(self, scale, key):
        v = int(round(scale.get_value()))
        self.rows[key]["label"].set_text(f"{v}%")
        targets = [k for k in self.rows if k != "__all__"] if key == "__all__" else [key]
        self.touched.update(targets)
        self.touched.add(key)
        if key == "__all__":
            for k in targets:
                self.set_row(k, v)
        for k in targets:
            self.cache.setdefault("values", {})[k] = v
            if k in self.debounce:
                GLib.source_remove(self.debounce[k])
            self.debounce[k] = GLib.timeout_add(120, self.send, k, v)

    def send(self, key, value):
        self.debounce.pop(key, None)
        self.writers[key].set(value)
        return False

    # background: (re)detect monitors if needed, then read real values
    # (runs in a thread; everything that touches self.cache or widgets goes through idle_add)
    def refresh(self):
        connected = sorted(m["name"] for m in hypr_monitors())
        c = self.cache
        displays = c.get("displays")
        stale = time.time() - c.get("detected_at", 0) > DETECT_MAX_AGE or c.get("connected") != connected
        if stale or not displays:
            try:
                displays = detect()
            except FileNotFoundError:
                GLib.idle_add(self.status.set_text, "ddcutil is not installed (sudo pacman -S ddcutil)")
                return
            except Exception as e:
                GLib.idle_add(self.status.set_text, f"Monitor detection failed: {e}")
                return
            GLib.idle_add(self.apply_detect, displays, connected)
            if not displays:
                return
        threads = []
        for d in displays:
            def read(d=d):
                v = get_brightness(d["bus"])
                if v is not None:
                    GLib.idle_add(self.apply_read, d["connector"], v)
            t = threading.Thread(target=read, daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        GLib.idle_add(self.reads_done)

    def apply_detect(self, displays, connected):
        self.cache.update(displays=displays, connected=connected, detected_at=time.time())
        save_cache(self.cache)
        if displays:
            self.build(displays)
        else:
            self.status.set_text("No monitor with DDC/CI found (enable DDC/CI in the monitor's menu)")
        return False

    def apply_read(self, key, value):
        if key not in self.touched:            # the user already moved it: keep their value
            self.cache.setdefault("values", {})[key] = value
            self.set_row(key, value)
        return False

    def reads_done(self):
        if "__all__" not in self.touched:
            self.set_row("__all__", self.average())
        save_cache(self.cache)
        return False

    # closing behaviour (not on focus loss: Hyprland moves focus right after
    # the click on the bar, which made the menu close immediately)
    def close_because(self, why):
        debug(f"close: {why}")
        self.close()
        return False

    def close_untouched(self):
        self.untouched_timer = None
        if not self.entered:
            self.close_because("mouse never entered the menu")
        return False

    def on_enter(self, *_):
        self.entered = True
        if self.leave_timer:
            GLib.source_remove(self.leave_timer)
            self.leave_timer = None

    def on_leave(self, *_):
        if self.leave_timer:
            GLib.source_remove(self.leave_timer)
        self.leave_timer = GLib.timeout_add(CLOSE_AFTER_LEAVE_MS, self.close_because, "mouse left the menu")

    def do_close_request(self):
        for k, src in list(self.debounce.items()):   # flush pending changes
            GLib.source_remove(src)
            self.writers[k].set(self.cache["values"][k])
        save_cache(self.cache)
        return False


def main():
    toggle_existing()
    open(PIDFILE, "w").write(str(os.getpid()))
    try:
        app = Gtk.Application(application_id=None)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)

        def activate(a):
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            Menu(a).present()
        app.connect("activate", activate)
        def on_term(*_):
            def close_all():
                for w in app.get_windows():
                    w.close()                    # flushes pending values and saves the cache
                app.quit()
            GLib.idle_add(close_all)
        signal.signal(signal.SIGTERM, on_term)
        app.run([])
        # let the last brightness changes reach the monitors
        deadline = time.time() + 8
        while time.time() < deadline and not all(w.idle() for w in WRITERS):
            time.sleep(0.05)
    finally:
        try:
            if open(PIDFILE).read().strip() == str(os.getpid()):
                os.unlink(PIDFILE)
        except OSError:
            pass


if __name__ == "__main__":
    main()
