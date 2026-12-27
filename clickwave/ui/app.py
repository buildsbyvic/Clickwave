"""Clickwave's window and the controller behind it."""

import copy
import ctypes
import os
import re
import secrets
import sys
import threading
import time

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from .. import obs, sounds, updates, winutil
from ..audio import AudioManager
from ..common import (
    APP_NAME, APP_VERSION, APPDATA_DIR, ICON_PATH, ISSUES_URL, LOG_PATH, LOGO_PATH, PACKS_DIR, log,
    migrate_from_gd_click, setup_logging,
)
from ..decode import AUDIO_EXTENSIONS, NEEDS_WEB_MEDIA_EXTENSIONS, DecodeError
from ..dock import DockServer
from ..engine import ClickEngine
from ..errors import friendly
from ..games import GameWatcher
from ..history import History
from ..inputs import input_label, split_combo
from ..overlay import STATS_DIR, OverlayServer, write_stat_files
from ..settings import DEFAULT_INPUTS, Settings
from ..tuner import key_tones
from .theme import T, apply_theme, init_fonts, style_sheet
from .toast import Toast
from .widgets import (
    NavButton, Select, ask_name, button, confirm, drop_menu, menu, paint_title_bar, recolor, set_kind, show_message,
    side_margin, text,
)

CPS_TEST_SECONDS = 10
OGG_STORE_URL = "ms-windows-store://pdp/?ProductId=9N5TDP8VCMHS"
PAGES = [("play", "Play", "play_page"), ("sounds", "Sounds", "sounds"), ("games", "Games", "games"),
         ("stream", "Stream", "stream"), ("history", "History", "history"), ("settings", "Settings", "settings")]


class EventBridge(QObject):
    """Stands in for a queue: put() works from any thread, the UI gets a signal. No polling."""
    event = Signal(object)

    def put(self, item):
        self.event.emit(item)


class App(QObject):
    """Settings + engine + everything the pages can ask for. Pages listen to `changed(topic)`."""
    changed = Signal(str)
    run_ui = Signal(object)
    status = Signal(str, str)      # message, kind ("" | "ok" | "warn")
    wave = Signal(object, float, float)
    hit = Signal(str, bool)

    def __init__(self):
        super().__init__()
        self.settings = s = Settings()
        self.quitting = False
        self.win = None
        self.tray = None
        self.toast = Toast()
        self.bridge = EventBridge()
        self.bridge.event.connect(self.on_event)
        self.run_ui.connect(lambda fn: fn())
        self.show_requests = winutil.ShowRequests()
        self.fg = winutil.ForegroundTracker()
        self.watcher = GameWatcher()
        self.history = History()
        self._timers = {}
        self._warned = set()

        moved = sounds.migrate_legacy_sounds()
        if moved:
            s.pset("pack", moved)
        if s.upgraded_from:
            self.upgrade()
        elif not s["onboarded"]:
            s["whats_new"] = "welcome"
        # The first start of a new version always shows the window, even if set to open minimized.
        self.first_run = s["seen_version"] != APP_VERSION
        news = s["seen_version"].rsplit(".", 1)[0] != APP_VERSION.rsplit(".", 1)[0]       # a small fix has none
        if self.first_run and news and s["whats_new"] != "welcome":
            s["whats_new"], s["tab"] = APP_VERSION, 0

        self.audio = AudioManager(s["backend"])
        self.engine = ClickEngine(self.bridge, self.audio)
        self.lifetime_base = s["lifetime_clicks"]
        self.overlay = OverlayServer()
        self.dock = DockServer(lambda *cmd: self.run_ui.emit(lambda: self.dock_command(*cmd)), self.dock_state)
        self._down = set()
        self._dock_packs = None      # list for the dock, rebuilt when sounds change

        self.capture = None            # None | "input" | ("hotkey", action)
        self.capture_token = None
        self._capture_ended = -1.0
        self.peak_cps = 0
        self.last_click = None
        self.cps_test = None           # {"state", "count", "start"}
        self.test_result = None        # (big, small, until)
        self.output_note = ("", "")
        self.output_keys = []
        self.update_info = None
        self._mend_at, self._mend_wait = None, 0.5      # see _mend_outputs
        self._update_tries = 0

        apply_theme(s["theme"], s["accent"])
        self.apply_engine_config()
        self.apply_devices()
        self.engine.rebuild()
        self.engine.start_listeners()
        self.overlay.set_style(s["overlay_style"])
        if not s["overlay_token"]:
            s["overlay_token"] = secrets.token_urlsafe(16)
            s["overlay_url_notice"] = bool(s["onboarded"])
        self.overlay.token = s["overlay_token"]
        if s["overlay"]:
            self.overlay.start(s["overlay_port"])
        self.push_overlay_keys()
        self.dock.token = s["dock_token"] = s["dock_token"] or secrets.token_urlsafe(16)
        if s["dock"]:
            self.dock.start(s["dock_port"])
        self.changed.connect(self.on_dock_topic)
        self.setup_tray()
        self.sync_autostart()

        self._fast = QTimer(self, interval=100)
        self._fast.timeout.connect(self._tick)
        self._slow = QTimer(self, interval=500)
        self._slow.timeout.connect(self._slow_tick)
        self._slow_n = 0
        self._slow.start()
        if s["check_updates"]:
            QTimer.singleShot(4000, lambda: self.check_updates(manual=False))
        if s["start_on_launch"]:
            self.set_running(True, feedback=False)

    def upgrade(self):
        """First run of version 5 with older settings. Every pack now plays at one matched loudness,
        so volumes are converted to sound the same as they did."""
        s = self.settings
        s.backup()
        for prof in s.data["profiles"].values():
            try:
                gain = sounds.pack_level(prof["pack"])
                prof["volume"] = max(1 if prof["volume"] else 0, min(200, round(prof["volume"] / gain)))
            except Exception:
                log.exception("Volume conversion failed")
        s["whats_new"] = APP_VERSION
        s["window"] = None
        s["tab"] = 0
        log.info("Upgraded settings from version %s", s.upgraded_from)

    # ============================================================
    # Helpers
    # ============================================================
    def later(self, name, ms, fn):
        """Run fn once after ms; calling again with the same name restarts the wait."""
        t = self._timers.get(name)
        if t is None:
            t = self._timers[name] = QTimer(self, singleShot=True)
            t.timeout.connect(lambda: self._timers[name].fn())
        t.fn = fn
        t.start(ms)

    def save_soon(self):
        self.later("save", 400, self.save)

    def save(self):
        self.settings["lifetime_clicks"] = self.lifetime_base + self.engine.lifetime
        if not self.settings.save() and "save" not in self._warned:
            self._warned.add("save")
            self.show_error(getattr(self.settings, "last_error", ""), "Couldn't save your settings")

    def rebuild_soon(self):
        self.later("rebuild", 90, self.engine.rebuild)

    def say(self, message, kind=""):
        self.status.emit(message, kind)

    def popup(self, message, color=None):
        if self.settings["toast"]:
            self.toast.show_text(message, color, self.settings["toast_position"])

    def show_error(self, error, title="Something went wrong", parent=None):
        t, summary, fix = friendly(error, title)
        log.warning("%s: %s", t, error)
        link = None
        if NEEDS_WEB_MEDIA_EXTENSIONS in str(error):
            link = ("Get it from the Microsoft Store", lambda: winutil.open_path(OGG_STORE_URL))
        show_message(parent or self.win, t, summary, fix, link)

    # ============================================================
    # Engine and devices
    # ============================================================
    def apply_engine_config(self):
        s, e = self.settings, self.engine
        e.volume = s.p("volume") / 100.0
        e.release_volume = s.p("release_volume") / 100.0
        e.pack = s.p("pack")
        e.tune = dict(s.p("tune"))
        e.pitch = s.p("pitch_variation")
        e.humanize = s.p("humanize")
        e.overrides = copy.deepcopy(s.p("overrides"))
        e.key_tones = key_tones(s.p("inputs")) if s.p("key_tones") else {}
        e.set_inputs(s.p("inputs"))
        e.app_filter = frozenset(s.p("apps")) if (s.p("app_filter") and s.p("apps")) else None
        e.hotkeys = {combo: action for action, combo in s["hotkeys"].items()
                     if combo and not (action == "mute_self" and s["stream_mode"] == "app")}
        e.dynamics = s.p("dynamics")
        e.soft_s = s.p("soft_ms") / 1000.0

    def apply_devices(self):
        s, a = self.settings, self.audio
        note = None
        monitor = a.default()
        if s["monitor_device"]:
            found = a.find(s["monitor_device"])
            if found is None:
                note = ("Your chosen device isn't connected. Using the system default.", "warn")
            else:
                monitor = found
        app_mode = s["stream_mode"] == "app"
        st = s["stream_device"]
        if app_mode or st is None:
            stream = None
        elif st == "auto":
            stream = a.find_cable()
        else:
            stream = a.find(st)
            if stream is None:
                note = note or ("Your stream device isn't connected.", "warn")
        keys = []
        if (app_mode or s["hear_myself"]) and monitor:
            keys.append(monitor)
        if not app_mode and s["send_to_stream"] and stream and stream not in keys:
            keys.append(stream)
        if not app_mode and s["send_to_stream"] and st == "auto" and stream is None:
            note = note or ("No virtual cable found.", "warn")
        elif not keys:
            note = note or ("No output is on, so clicks are silent.", "warn")
        levels = {}
        if stream:
            levels[stream] = s["stream_level"] / 100.0
        if monitor:
            levels[monitor] = s["monitor_level"] / 100.0
        self.engine.output_keys = self.output_keys = keys
        self.engine.cue_key = monitor
        self.engine.device_levels = levels
        self.output_note = note or ("", "")

    def devices_changed(self):
        self.apply_devices()
        self.apply_engine_config()
        self.engine.rebuild()
        self.changed.emit("devices")
        self.save_soon()

    def _wanted(self):
        return [k for k in dict.fromkeys(self.output_keys + [self.engine.cue_key]) if k]

    def devices_polled(self):
        """Something was plugged in, unplugged or made the default. Only touch the sound if that concerns us:
        rendering it again while you play can hold a click up."""
        def now():
            return list(self.output_keys), self.engine.cue_key, dict(self.engine.device_levels)
        before = now()
        self.apply_devices()
        if now() != before or self.audio.broken(self._wanted()):
            self.engine.rebuild()
        self.changed.emit("devices")

    def _mend_outputs(self):
        """Bring back an output that stopped working or wouldn't open. Quickly at first, then less and less often."""
        broken, now = self.audio.broken(self._wanted()), time.monotonic()
        if not broken:
            self._mend_at, self._mend_wait = None, 0.5
        elif self._mend_at is None:
            self._mend_at = now + 0.4            # it may just be opening
        elif now >= self._mend_at:
            self.engine.mend(broken)
            self._mend_wait = min(20.0, self._mend_wait * 2)
            self._mend_at = now + self._mend_wait

    def device_name(self):
        key = self.output_keys[0] if self.output_keys else None
        return self.audio.name_of(key) if key and self.output_note[1] != "bad" else None

    def refresh_devices(self):
        self.audio.refresh()
        self.devices_changed()
        n = len(self.audio.devices)
        self.say(f"Found {n} output device{'' if n == 1 else 's'}", "ok")

    def set_backend(self, value):
        self.settings["backend"] = value
        self.audio.set_backend(value)
        if value != "legacy" and self.audio.backend != "wasapi":
            self.say("Low latency isn't available here. Using compatibility mode.", "warn")
        self.devices_changed()

    def latency_text(self):
        lats = [d.latency_ms for d in self.engine._devices if getattr(d, "latency_ms", None)]
        return f"About {max(lats):.0f} ms" if lats else ""

    def test_device(self, which):
        s, a = self.settings, self.audio
        if which == "monitor":
            key = (a.find(s["monitor_device"]) if s["monitor_device"] else None) or a.default()
            level = s["monitor_level"] / 100.0
        else:
            st = s["stream_device"]
            key = a.find_cable() if st == "auto" else (a.find(st) if st else None)
            level = s["stream_level"] / 100.0
        if not key:
            self.say("No device selected", "warn")
        elif self.engine.preview_device(key, level):
            self.say(f"Played a click on {a.name_of(key) or 'the device'}", "ok")

    # ============================================================
    # Events from the engine
    # ============================================================
    def on_event(self, ev):
        if self.quitting:
            return
        try:
            kind = ev[0]
            if kind == "hit":
                _, ident, down = ev
                self.hit.emit(ident, down)
                self.overlay.hit(ident, down)
                (self._down.add if down else self._down.discard)(ident)
                self.dock.send({"type": "hit", "id": ident, "down": down})
                if down and self.cps_test is not None:
                    self._test_hit()
            elif kind == "wave":
                outline, gain = ev[2]
                self.wave.emit(outline, gain, ev[3])
                if self.dock.connected:
                    self.dock.send({"type": "wave", "gain": gain, "outline": [round(v, 3) for v in outline]})
            elif kind == "played":
                self.last_click = time.time()
                self.history.click(ev[1])
            elif kind == "hotkey":
                self.do_action(ev[1])
            elif kind == "captured":
                self.on_captured(*ev[1:])
            elif kind == "rebuilt":
                self.on_rebuilt()
            elif kind == "injected":
                self.say(f"Ignored a macro press of {input_label(ev[1])}. Only real presses click.", "warn")
        except Exception:
            log.exception("Event handling failed")

    def on_rebuilt(self):
        missing = getattr(self.engine, "fallback_from", None)
        if missing and missing not in self._warned:
            self._warned.add(missing)
            self.say(f"The sound '{missing}' is gone. Playing Classic instead.", "warn")
        opened = {d.key for d in self.engine._devices}
        closed = [k for k in self.output_keys if k not in opened]
        if closed:
            self.output_note = (f"Couldn't open {self.audio.name_of(closed[0]) or 'the output device'}. "
                                "Another app may be using it.", "bad")
        elif self.output_note[1] == "bad":
            self.apply_devices()                 # it's back
        self.changed.emit("output")

    # ============================================================
    # Running, stats, CPS test
    # ============================================================
    def toggle_running(self):
        self.set_running(not self.engine.running, feedback=False)

    def set_running(self, running, feedback=True):
        if running == self.engine.running:
            return
        self.engine.set_running(running)
        if running:
            self.history.begin(self.settings.profile_name)
            self._hist_at = time.time()
            self._fast.start()
        else:
            self.history.finish()
            if self.cps_test:
                self.cps_test = None
            self._fast.stop()
            self.overlay.stats(0, self.peak_cps, self.engine.total_presses)
            self.changed.emit("history")
        if self.settings["cue_sound"]:
            self.engine.play_cue(running)
        if feedback:
            self.popup("Listening" if running else "Stopped", T.ok if running else T.faint)
        self.changed.emit("running")
        self.changed.emit("stats")

    def reset_stats(self):
        self.engine.reset_stats()
        self.peak_cps = 0
        self.changed.emit("stats")

    def stats(self):
        e = self.engine
        return {"cps": e.cps() if e.running else 0, "peak": self.peak_cps, "session": e.total_presses,
                "lifetime": self.lifetime_base + e.lifetime}

    def _tick(self):
        e, s = self.engine, self.settings
        cps = e.cps()
        self.peak_cps = max(self.peak_cps, cps)
        if cps > s["best_cps"]:
            s["best_cps"] = cps
        self.overlay.stats(cps, self.peak_cps, e.total_presses)
        now = time.time()
        if now - self._hist_at >= 1.0:
            self._hist_at = now
            self.history.second(cps, now)
        t = self.cps_test
        if t and t["state"] == "running" and time.perf_counter() - t["start"] >= CPS_TEST_SECONDS:
            self._finish_test()
        self.changed.emit("stats")

    def start_cps_test(self):
        if self.cps_test:
            self.cps_test = None
        elif not self.settings.p("inputs"):
            self.say("Add a key first", "warn")
            return
        else:
            self.set_running(True, feedback=False)
            self.cps_test = {"state": "armed", "count": 0, "start": None}
            self.test_result = None
        self.changed.emit("stats")

    def _test_hit(self):
        t = self.cps_test
        if t["state"] == "armed":
            t.update(state="running", start=time.perf_counter(), count=1)
        else:
            t["count"] += 1

    def _finish_test(self):
        t, self.cps_test = self.cps_test, None
        cps = t["count"] / CPS_TEST_SECONDS
        best = self.settings["best_test"]
        if cps > best:
            self.settings["best_test"] = round(cps, 2)
            self.save_soon()
        small = "New personal best" if cps > best else f"Your best is {best:.1f}"
        self.test_result = (f"{cps:.1f} CPS", small, time.time() + 8)
        self.popup(f"{cps:.1f} CPS", T.ok if cps > best else T.accent)

    def center_message(self):
        """What the waveform says in its middle, if anything."""
        t = self.cps_test
        if t:
            if t["state"] == "armed":
                return "Start tapping", f"{CPS_TEST_SECONDS} second CPS test"
            left = max(0.0, CPS_TEST_SECONDS - (time.perf_counter() - t["start"]))
            return f"{left:.1f}", f"{t['count']} clicks"
        if self.test_result and time.time() < self.test_result[2]:
            return self.test_result[:2]
        if not self.engine.running:
            hk = self.settings["hotkeys"].get("toggle")
            return "Stopped", f"Press Start or {input_label(hk)}" if hk else "Press Start"
        if not self.settings.p("inputs"):
            return "No keys yet", "Add one below"
        if self.game_paused():
            return "Waiting for your game", "Clicks only play inside it"
        return None, ""

    def game_paused(self):
        allowed = self.engine.app_filter
        if allowed is None or not self.engine.running:
            return False
        pid, exe = self.fg.current()
        return pid != winutil.OWN_PID and exe not in allowed

    # ============================================================
    # Sound
    # ============================================================
    def set_volume(self, v):
        self.settings.pset("volume", v)
        self.engine.volume = v / 100.0
        self.dock_soon()
        self.rebuild_soon()
        self.save_soon()

    def set_release(self, v):
        self.settings.pset("release_volume", v)
        self.engine.release_volume = v / 100.0
        self.dock_soon()
        self.rebuild_soon()
        self.save_soon()

    def set_profile_option(self, key, value):
        """pitch_variation, humanize, dynamics, soft_ms, key_tones"""
        self.settings.pset(key, value)
        self.apply_engine_config()
        self.rebuild_soon()
        self.save_soon()

    def preview(self, ident=None):
        """A press and release on your speakers, once any pending change has rendered."""
        self.later("preview", 260, lambda: self._preview_now(ident))

    def _preview_now(self, ident):
        self.engine.preview(ident, "press")
        QTimer.singleShot(95, lambda: self.engine.preview(ident, "release"))

    def select_pack(self, name):
        self.settings.pset("pack", name)
        self.engine.pack = name
        self.engine.rebuild()
        self.changed.emit("pack")
        self.preview()
        self.save_soon()

    def set_tune(self, tune):
        self.settings.pset("tune", dict(tune))
        self.engine.tune = dict(tune)
        self.rebuild_soon()
        self.later("tune_preview", 420, lambda: self._preview_now(None))
        self.save_soon()

    def save_tuned(self):
        src = self.settings.p("pack")
        ask_name(self.win, "Save as a new sound", sounds.unique_pack_name(f"{sounds.pack_title(src)} tuned"),
                 lambda name: self._bake(src, sounds.safe_pack_name(name)), self.check_pack_name)

    def _bake(self, src, name):
        try:
            sounds.bake_pack(src, name, self.settings.p("tune"))
        except (DecodeError, OSError) as e:
            self.show_error(e, "Couldn't save the sound")
            return
        self.settings.pset("tune", {"soft": 0, "depth": 0, "length": 100, "pitch": 0})
        self.apply_engine_config()
        self.select_pack(name)
        self.changed.emit("packs")
        self.say(f"Saved '{name}'", "ok")

    def check_pack_name(self, name, current=None):
        clean = sounds.safe_pack_name(name)
        if not clean:
            return "Give it a name"
        taken = {p.name.lower() for p in sounds.list_packs()} | {"classic", "default"}
        if clean != current and clean.lower() in taken:
            return "That name is taken"
        return None

    def packs_changed(self, name=None):
        if name:
            self.engine.banks.pop(name, None)
        self.apply_engine_config()
        self.engine.rebuild()
        self.changed.emit("packs")
        self.changed.emit("pack")
        self.save_soon()

    def rename_pack(self, old):
        def do(new):
            new = sounds.safe_pack_name(new)
            try:
                sounds.rename_pack(old, new)
            except OSError as e:
                self.show_error(e, "Couldn't rename it")
                return
            self.settings.rename_pack_everywhere(old, new)
            self.packs_changed(old)
        ask_name(self.win, "Rename sound", old, do, lambda n: self.check_pack_name(n, old))

    def delete_pack(self, name):
        def do():
            sounds.delete_pack(name)
            self.settings.rename_pack_everywhere(name, sounds.STARTER_PACK)
            self.packs_changed(name)
        confirm(self.win, "Delete sound", f"Move '{name}' to the Recycle Bin? Profiles using it switch to "
                                          f"{sounds.STARTER_PACK}.", do)

    def duplicate_pack(self, name):
        try:
            new = sounds.duplicate_pack(name)
        except OSError as e:
            self.show_error(e, "Couldn't copy it")
            return
        self.changed.emit("packs")
        self.say(f"Created '{new}'", "ok")

    def export_pack(self, name):
        path, _ = QFileDialog.getSaveFileName(self.win, "Export sound", f"{sounds.pack_title(name)}.zip", "Zip (*.zip)")
        if not path:
            return
        try:
            sounds.export_pack(name, path)
            self.say(f"Exported '{sounds.pack_title(name)}'", "ok")
        except OSError as e:
            self.show_error(e, "Export failed")

    def edit_pack(self, name):
        from .pack_editor import PackEditor
        PackEditor(self, name).present()

    # ---- importing ----
    def _start_dir(self):
        home = os.path.expanduser("~")
        for path in (os.path.join(home, "mechvibes_custom"), os.path.join(home, "Downloads")):
            if os.path.isdir(path):
                return path
        return home

    def _import(self, work):
        self.say("Importing…")

        def runner():
            try:
                result = work()
                self.run_ui.emit(lambda: self._imported(result))
            except Exception as e:
                if not isinstance(e, (DecodeError, OSError, ValueError, KeyError)):
                    log.exception("Import failed")
                err = e
                self.run_ui.emit(lambda: (self.say(""), self.show_error(err, "Import failed")))
        threading.Thread(target=runner, daemon=True).start()

    def _imported(self, result):
        if not result.packs:
            self.say("")
            self.show_error(result.errors[0] if result.errors else "no audio files found", "Import failed")
            return
        self.changed.emit("packs")
        self.select_pack(result.packs[0][0])
        skipped = f", {len(result.errors)} files skipped" if result.errors else ""
        more = f" and {len(result.packs) - 1} more" if len(result.packs) > 1 else ""
        self.say(f"Added '{result.packs[0][0]}'{more}{skipped}", "ok")

    def import_zip(self):
        path, _ = QFileDialog.getOpenFileName(self.win, "Choose a sound pack", self._start_dir(), "Zip (*.zip);;All files (*)")
        if path:
            self._import(lambda: sounds.import_zip(path))

    def import_folder(self):
        path = QFileDialog.getExistingDirectory(self.win, "Choose a sound pack folder", self._start_dir())
        if path:
            self._import(lambda: sounds.import_folder(path))

    def import_files(self):
        exts = " ".join("*" + e for e in AUDIO_EXTENSIONS)
        paths, _ = QFileDialog.getOpenFileNames(self.win, "Choose sounds", self._start_dir(), f"Audio ({exts});;All files (*)")
        if paths:
            ask_name(self.win, "Name this sound", sounds.unique_pack_name("My sound"),
                     lambda name: self._import(lambda: sounds.import_files(paths, name)), self.check_pack_name, ok="Add",
                     hint="Files with 'release' in the name become the key-up sound. The rest are presses.")

    def import_recording(self):
        from .importer import ImportRecording
        ImportRecording(self).present()

    def recording_saved(self, name):
        self.changed.emit("packs")
        self.select_pack(name)
        self.say(f"Added '{name}'", "ok")

    def open_packs_folder(self):
        os.makedirs(PACKS_DIR, exist_ok=True)
        winutil.open_path(PACKS_DIR)

    # ============================================================
    # Keys
    # ============================================================
    def push_overlay_keys(self):
        self.overlay.set_keys([(i, input_label(i)) for i in self.settings.p("inputs")], T.stream_accent)

    def inputs_changed(self):
        self.apply_engine_config()
        self.engine.rebuild()
        self.push_overlay_keys()
        self.changed.emit("inputs")
        self.save_soon()

    def remove_input(self, ident):
        s = self.settings
        s.pset("inputs", [i for i in s.p("inputs") if i != ident])
        s.pset("overrides", {k: v for k, v in s.p("overrides").items() if k != ident})
        self.inputs_changed()

    def reset_inputs(self):
        self.settings.pset("inputs", list(DEFAULT_INPUTS))
        self.settings.pset("overrides", {})
        self.inputs_changed()

    def override(self, ident):
        return {"pack": None, "volume": None, "pan": 0, **(self.settings.p("overrides").get(ident) or {})}

    def set_override(self, ident, **values):
        ov = {**self.override(ident), **values}
        if ov["volume"] == 100:
            ov["volume"] = None
        overrides = dict(self.settings.p("overrides"))
        if ov["pack"] or ov["volume"] is not None or ov["pan"]:
            overrides[ident] = ov
        else:
            overrides.pop(ident, None)
        self.settings.pset("overrides", overrides)
        self.engine.overrides = copy.deepcopy(overrides)
        self.rebuild_soon()
        self.preview(ident)
        self.changed.emit("overrides")
        self.save_soon()

    def begin_capture(self, what):
        """what: "input" or ("hotkey", action). Asking for the same one again cancels it."""
        same = self.capture == what
        self.cancel_capture()
        if same or time.monotonic() - self._capture_ended < 0.4:
            return
        self.capture = what
        self.capture_token = self.engine.begin_capture("input" if what == "input" else "hotkey")
        self.changed.emit("capture")

    def cancel_capture(self):
        if self.capture:
            self.capture = self.capture_token = None
            self.engine.cancel_capture()
            self.changed.emit("capture")

    def on_captured(self, token, target, ident, pos):
        if token != self.capture_token or not self.capture:
            return
        was, s = self.capture, self.settings
        if ident == "mouse:left" and self.win.on_capture_cap():
            ident = None                  # clicking the waiting cap again means "never mind"
            self._capture_ended = time.monotonic()
        self.capture = self.capture_token = None
        self.engine.cancel_capture()
        if was == "input" and ident:
            if ident in s.p("inputs"):
                self.say(f"{input_label(ident)} is already here", "warn")
            elif ident in s["hotkeys"].values():
                self.say(f"{input_label(ident)} is a hotkey. Change that in Settings first.", "warn")
            else:
                s.pset("inputs", s.p("inputs") + [ident])
                self.inputs_changed()
                self.say(f"Added {input_label(ident)}", "ok")
        elif was != "input" and ident:
            action = was[1]
            base = split_combo(ident)[1]
            if base in s.p("inputs"):
                self.say(f"You play with {input_label(base)}. Pick another key.", "warn")
            elif any(c == ident and a != action for a, c in s["hotkeys"].items()):
                self.say(f"{input_label(ident)} is already a hotkey", "warn")
            else:
                self.set_hotkey(action, ident)
        self.changed.emit("capture")

    def set_hotkey(self, action, combo):
        self.settings["hotkeys"][action] = combo
        self.apply_engine_config()
        self.changed.emit("hotkeys")
        self.save_soon()

    def do_action(self, action):
        s = self.settings
        if action == "toggle":
            self.set_running(not self.engine.running)
        elif action in ("vol_up", "vol_down"):
            v = s.p("volume")
            v = (v // 10 + 1) * 10 if action == "vol_up" else (-(-v // 10) - 1) * 10      # the next full ten
            self.set_volume(max(0, min(200, v)))
            self.changed.emit("volume")
            self.popup(f"Volume {s.p('volume')}%", T.accent)
        elif action == "next_profile":
            names = s.profile_names()
            if len(names) < 2:
                self.popup("Only one profile", T.faint)
            else:
                self.switch_profile(names[(names.index(s.profile_name) + 1) % len(names)], tell=True)
        elif action == "mute_self" and s["stream_mode"] == "cable":
            s["hear_myself"] = not s["hear_myself"]
            self.devices_changed()
            self.popup("You hear clicks" if s["hear_myself"] else "Muted for you only", T.accent)

    # ============================================================
    # Profiles and games
    # ============================================================
    def profile_changed(self, tell=None):
        self.cancel_capture()
        if self.engine.running:           # history is kept per profile
            self.history.finish()
            self.history.begin(self.settings.profile_name)
        self.apply_engine_config()
        self.engine.rebuild()
        self.push_overlay_keys()
        self.changed.emit("profile")
        self.save_soon()
        if tell:
            self.popup(tell, T.accent)

    def switch_profile(self, name, tell=False):
        if name in self.settings.profile_names() and name != self.settings.profile_name:
            self.settings.switch_profile(name)
            self.profile_changed(name if tell else None)

    def check_profile_name(self, name, current=None):
        if not name:
            return "Give it a name"
        if len(name) > 32:
            return "Keep it under 32 characters"
        if name != current and name in self.settings.profile_names():
            return "That name is taken"
        return None

    def new_profile(self, copy_from=None):
        s = self.settings
        ask_name(self.win, "Copy profile" if copy_from else "New profile", f"{copy_from} copy" if copy_from else "",
                 lambda n: (s.create_profile(n, copy_from), self.profile_changed()), self.check_profile_name, ok="Create")

    def rename_profile(self, old):
        s = self.settings
        ask_name(self.win, "Rename profile", old, lambda n: (s.rename_profile(old, n), self.profile_changed()),
                 lambda n: self.check_profile_name(n, old))

    def delete_profile(self, name):
        confirm(self.win, "Delete profile", f"Delete '{name}' and its keys and sound settings? This can't be undone.",
                lambda: (self.settings.delete_profile(name), self.profile_changed()))

    def profile_menu(self, name):
        many = len(self.settings.profile_names()) > 1
        return [("New profile", self.new_profile), ("Copy", lambda: self.new_profile(name)),
                ("Rename", lambda: self.rename_profile(name)), None,
                ("Delete", lambda: self.delete_profile(name), {"enabled": many})]

    def add_game(self, profile, exe):
        exe = os.path.basename(exe).lower()
        p = self.settings.data["profiles"][profile]
        if exe and exe not in p["apps"]:
            p["apps"].append(exe)
            self.games_changed()

    def remove_game(self, profile, exe):
        p = self.settings.data["profiles"][profile]
        p["apps"] = [a for a in p["apps"] if a != exe]
        self.games_changed()

    def set_only_in_game(self, profile, on):
        self.settings.data["profiles"][profile]["app_filter"] = on
        self.games_changed()

    def games_changed(self):
        self.watcher.look_again()
        self.apply_engine_config()
        self.changed.emit("games")
        self.save_soon()

    def game_menu(self, profile):
        have = set(self.settings.data["profiles"][profile]["apps"])
        items = []
        for exe, title in winutil.running_apps()[:20]:
            if exe not in have:
                short = title if len(title) <= 40 else title[:39] + "…"
                items.append((f"{short}  ({exe})", lambda x=exe: self.add_game(profile, x)))
        items = items or [("No other apps are open", None)]
        return items + [None, ("Browse for an .exe…", lambda: self._browse_game(profile))]

    def _browse_game(self, profile):
        path, _ = QFileDialog.getOpenFileName(self.win, "Choose the game", "", "Programs (*.exe)")
        if path:
            self.add_game(profile, path)

    def _watch_games(self):
        s = self.settings
        if not s["auto_switch"]:
            return
        pid, exe = self.fg.current()
        if pid == winutil.OWN_PID:
            exe = None
        for what, arg in self.watcher.update(pid, exe, s.data["profiles"], s.profile_name, self.engine.running,
                                             winutil.pid_alive):
            if what == "switch":
                self.switch_profile(arg)
            elif what == "start":
                self.set_running(True, feedback=False)
                self.popup(f"Listening: {s.profile_name}", T.ok)
            elif what == "stop" and s["auto_stop"]:
                self.set_running(False)

    # ============================================================
    # Overlay
    # ============================================================
    def set_overlay(self, on):
        self.settings["overlay"] = on
        if on:
            self.overlay.start(self.settings["overlay_port"])
            self.push_overlay_keys()
        else:
            self.overlay.stop()
        self.changed.emit("overlay")
        self.save_soon()

    def set_overlay_style(self, style):
        self.settings["overlay_style"] = style
        self.overlay.set_style(style)
        self.save_soon()

    def copy_overlay_url(self):
        QGuiApplication.clipboard().setText(self.overlay.url)
        self.settings["overlay_url_notice"] = False
        self.say("Link copied", "ok")
        self.changed.emit("overlay")
        self.save_soon()

    def edit_overlay(self):
        from .overlay_editor import OverlayEditor
        OverlayEditor(self).present()

    # ============================================================
    # OBS dock
    # ============================================================
    def set_dock(self, on):
        self.settings["dock"] = on
        self._dock_packs = None
        if on:
            self.dock.start(self.settings["dock_port"])
        else:
            self.dock.stop()
        self.changed.emit("dock")
        self.save_soon()

    def copy_dock_url(self):
        QGuiApplication.clipboard().setText(self.dock.url)
        self.say("Link copied", "ok")

    def capture_names(self):
        """{recording device id: name}, so the OBS check can tell a cable from a microphone."""
        try:
            return dict(self.audio.capture_devices())
        except Exception as e:
            log.info("Recording devices unavailable: %s", e)
            return {}

    def cable_name(self):
        """The virtual cable clicks are sent to, or None."""
        s, a = self.settings, self.audio
        if s["stream_mode"] != "cable" or not s["send_to_stream"] or s["stream_device"] is None:
            return None
        key = a.find_cable() if s["stream_device"] == "auto" else a.find(s["stream_device"])
        return a.name_of(key) if key else None

    def must_stay_visible(self):
        """OBS can't capture the sound of a window that is hidden in the tray, so then it stays on the taskbar."""
        return self.settings["stream_mode"] == "app" and obs.app_captured()

    def sync_test(self):
        from .sync import SyncDialog
        SyncDialog(self).present()

    def dock_soon(self):
        if self.dock.running:
            self.later("dock", 30, self.dock.refresh)

    def on_dock_topic(self, topic):
        if not self.dock.running:
            return
        if topic == "packs":
            self._dock_packs = None
        if topic == "stats":
            self.dock.stats(self.stats(), list(self.center_message()), self.cps_test is not None)
        elif topic in ("running", "profile", "inputs", "pack", "packs", "volume", "hotkeys", "games", "look"):
            self.dock_soon()

    def dock_state(self):
        s, hk = self.settings, self.settings["hotkeys"].get("toggle")
        if self._dock_packs is None:
            self._dock_packs = [{"name": p.name, "title": p.title, "blurb": p.blurb, "builtin": p.builtin}
                                for p in sounds.list_packs()]
        names = {"on": "on_accent", "side": "cap_side"}
        return {
            "theme": {k: getattr(T, names.get(k, k)) for k in ("bg", "card", "well", "raised", "hover", "line", "text", "muted",
                                                               "faint", "track", "accent", "on", "cap", "side")},
            "running": self.engine.running, "hotkey": input_label(hk) if hk else "",
            "pack": s.p("pack"), "volume": s.p("volume"), "release": s.p("release_volume"),
            "packs": self._dock_packs, "profile": s.profile_name, "profiles": s.profile_names(),
            "testing": self.cps_test is not None,
            "keys": [{"id": i, "label": input_label(i).split(" ")[0] if input_label(i)[:1] in "↑↓←→" else input_label(i),
                      "down": i in self._down} for i in s.p("inputs")],
            "stats": self.stats(), "message": list(self.center_message()),
        }

    def dock_command(self, name, value):
        """A click in the dock. Same functions the window uses, so the same rules apply."""
        if self.quitting:
            return
        if name == "running":
            self.set_running(value, feedback=False)
        elif name in ("volume", "release"):
            if name == "volume":
                self.set_volume(max(0, min(200, value)))
            else:
                self.set_release(max(0, min(100, value)))
            self.changed.emit("volume")
        elif name == "pack" and any(p.name == value for p in sounds.list_packs()):
            self.select_pack(value)
        elif name == "profile":
            self.switch_profile(value)
        elif name == "preview":
            self.preview()
        elif name == "test":
            self.start_cps_test()
        elif name == "show":
            self.win.show_front()

    def open_stats_folder(self):
        os.makedirs(STATS_DIR, exist_ok=True)
        winutil.open_path(STATS_DIR)

    # ============================================================
    # Settings, updates, reports
    # ============================================================
    def set_global(self, key, value):
        self.settings[key] = value
        self.save_soon()

    def set_look(self, theme=None, accent=None):
        s = self.settings
        s["theme"], s["accent"] = theme or s["theme"], accent or s["accent"]
        apply_theme(s["theme"], s["accent"])
        self.push_overlay_keys()
        self.changed.emit("look")
        QTimer.singleShot(0, self.win.rebuild)      # not from inside the control being replaced
        self.save_soon()

    def set_stream_mode(self, value):
        self.settings["stream_mode"] = value
        self.devices_changed()
        self.changed.emit("stream_mode")

    def dismiss_news(self):
        self.settings["whats_new"] = ""
        self.settings["onboarded"] = True
        self.changed.emit("news")
        self.save_soon()

    def reset_settings(self):
        def do():
            self.set_running(False, feedback=False)
            self.overlay.stop()
            self.dock.stop()
            keep = {k: self.settings[k] for k in ("overlay_token", "dock_token")}      # links in OBS stay valid
            self.settings.reset()
            for k, v in keep.items():
                self.settings[k] = v
            self._down.clear()
            self.overlay.set_style(self.settings["overlay_style"])
            self.settings["onboarded"] = True
            self.apply_devices()
            self.apply_engine_config()
            self.engine.rebuild()
            self.setup_tray()
            self.sync_autostart()
            self.win.apply_on_top()
            self.set_look()
            self.save()
        confirm(self.win, "Reset settings", "Reset every setting and profile? Your sounds and history stay.", do, ok="Reset")

    def check_updates(self, manual=True):
        if manual:
            self.say("Checking…")

        def work():
            try:
                info = updates.check()
                self.run_ui.emit(lambda: self._update_result(info, manual))
            except OSError as e:
                msg = str(e)
                log.info("Update check failed: %s", msg)
                self.run_ui.emit(lambda: self.say(f"Couldn't check: {msg}", "warn") if manual else self._check_later())
        threading.Thread(target=work, daemon=True).start()

    def _check_later(self):
        """Opened together with Windows, Clickwave is often faster than the network."""
        self._update_tries += 1
        if self._update_tries <= 3:
            QTimer.singleShot(self._update_tries ** 2 * 60_000,
                              lambda: self.settings["check_updates"] and self.check_updates(manual=False))

    def _update_result(self, info, manual):
        if info.newer:
            self.update_info = info
            self.changed.emit("update")
        if manual or info.newer:
            self.say(f"Clickwave {info.latest} is out" if info.newer else "You're up to date", "ok")

    def diagnostics(self, log_lines=15):
        """A short, privacy-friendly summary for bug reports."""
        import platform
        s, e, a = self.settings, self.engine, self.audio
        outs = [f"{a.name_of(k) or k} [{'you' if k == e.cue_key else 'stream'}]" for k in self.output_keys]
        pack = s.p("pack")
        lines = [
            f"Clickwave {APP_VERSION} ({'exe' if getattr(sys, 'frozen', False) else 'source'})",
            f"Windows {platform.version()} ({platform.machine()})",
            f"Audio: {a.backend}, {self.latency_text() or 'latency unknown'} | routing: {s['stream_mode']} | "
            f"outputs: {', '.join(outs) or 'none'} | {len(a.devices)} devices found",
            f"Listening: {'yes' if e.running else 'no'} | inputs: {len(s.p('inputs'))} | sound: "
            f"{pack if pack in sounds.BUILTIN else 'custom'} | dynamics: {'on' if s.p('dynamics') else 'off'} | "
            f"app filter: {'on' if s.p('app_filter') else 'off'} | auto-switch: {'on' if s['auto_switch'] else 'off'}",
            f"Overlay: {'on' if s['overlay'] else 'off'} | tray: {'on' if s['tray'] else 'off'} | "
            f"ignored simulated presses: {e.injected_ignored}",
        ]
        try:
            with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
                tail = f.readlines()[-log_lines:] if log_lines else []
            if tail:
                lines += ["Recent log:"] + [ln.rstrip()[:220] for ln in tail]
        except OSError:
            pass
        report = "\n".join(lines).replace(os.path.expanduser("~"), "%USERPROFILE%")
        for secret in (s["overlay_token"], s["dock_token"]):         # older logs hold the overlay's private link
            if secret:
                report = report.replace(secret, "...")
        return re.sub(r"(http://127\.0\.0\.\d+:\d+/)[\w-]{16,}", r"\1...", report)

    def report_problem(self):
        from urllib.parse import quote
        for n in (15, 10, 5, 0):
            diag = self.diagnostics(n)
            url = f"{ISSUES_URL}/new?template=bug_report.yml&diagnostics={quote(diag)}"
            if len(url) < 7000:
                break
        QGuiApplication.clipboard().setText(diag)
        winutil.open_path(url)
        self.say("Opened a report form in your browser", "ok")

    def open_log(self):
        winutil.open_path(LOG_PATH if os.path.exists(LOG_PATH) else APPDATA_DIR)

    # ============================================================
    # Tray, startup, quitting
    # ============================================================
    def setup_tray(self):
        want = self.settings["tray"] and QSystemTrayIcon.isSystemTrayAvailable()
        if want and self.tray is None:
            self.tray = QSystemTrayIcon(QIcon(ICON_PATH), self)
            self.tray.activated.connect(self._tray_clicked)
            self.tray.show()
            self.update_tray()
        elif not want and self.tray is not None:
            self.tray.hide()
            self.tray.deleteLater()
            self.tray = None
            if self.win:
                self.win.show_front()

    def update_tray(self):
        if self.tray:
            self.tray.setToolTip(f"Clickwave - {'listening' if self.engine.running else 'stopped'}")

    def _tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.win.show_front()
        elif reason == QSystemTrayIcon.Context:
            s = self.settings
            items = [("Open Clickwave", self.win.show_front),
                     ("Stop" if self.engine.running else "Start", self.toggle_running), None]
            if len(s.profile_names()) > 1:
                items += [(n, lambda n=n: self.switch_profile(n, tell=True), {"checked": n == s.profile_name})
                          for n in s.profile_names()] + [None]
            m = menu(None, items + [("Quit", self.quit)])
            m.setStyleSheet(style_sheet())
            from PySide6.QtGui import QCursor
            m.activateWindow()
            m.popup(QCursor.pos())
            self._tray_menu = m

    def sync_autostart(self):
        winutil.remove_legacy_autostart()
        want, current = self.settings["launch_on_startup"], winutil.get_autostart()
        if want and current != winutil.launch_command():
            winutil.set_autostart(True)
        elif not want and current:
            winutil.set_autostart(False)

    def _slow_tick(self):
        try:
            self._slow_n = n = self._slow_n + 1
            if self.show_requests.pending():
                self.win.show_front()
            self._watch_games()
            if self.engine.running and self.engine.app_filter is not None:
                self.changed.emit("stats")
            self._check_hook()
            self._mend_outputs()
            if n % 2 == 0:
                self.engine.tidy()
                if self.settings["stats_files"]:
                    st = self.stats()
                    write_stat_files(st["cps"], st["peak"], st["session"], st["lifetime"], self.settings["best_cps"])
            if n % 4 == 0 and self.audio.changed():
                log.info("Audio devices changed - reconnecting")
                self.audio.refresh()
                self.devices_polled()
            if n % 4 == 0 and self.tray is None and self.settings["tray"]:
                self.setup_tray()                # opened with Windows, before the taskbar was ready
            if n % 10 == 0 and self.audio.recovered():
                log.info("Windows audio is up - switching to low latency")
                self.audio.set_backend(self.settings["backend"])
                self.devices_changed()
            if n % 60 == 0:
                self.save_all()
        except Exception:
            log.exception("Background tick failed")

    def save_all(self):
        self.save()
        if self.engine.running:
            self.history.save()

    def _check_hook(self):
        for name in self.engine.check_hooks():
            log.warning("Windows dropped the %s hook - hooked again", {"kb": "keyboard"}.get(name, name))
        kb = self.engine._kb_listener
        if kb is None or kb.is_alive():
            return
        if "hook retry" not in self._warned:
            self._warned.add("hook retry")
            log.warning("Keyboard hook stopped - starting it again")
            self.engine.restart_listeners(("kb",))
        elif "hook" not in self._warned:
            self._warned.add("hook")
            log.error("Keyboard hook stopped")
            show_message(self.win, "Clicks stopped working", "Windows stopped sending key presses to Clickwave.",
                         "Restart Clickwave. If it keeps happening, security or anti-cheat software may be blocking it. "
                         "If your game runs as administrator, run Clickwave as administrator too.")

    def quit(self):
        if self.quitting:
            return
        self.quitting = True
        self._fast.stop()
        self._slow.stop()
        if self.engine.running:
            self.history.finish()
        if self.win:
            self.settings["window"] = self.win.geometry_to_save()
        self.save()
        try:
            self.engine.shutdown()
        except Exception:
            log.exception("Engine shutdown failed")
        if self.tray:
            self.tray.hide()
        self.overlay.stop()
        self.dock.stop()
        self.toast.close()
        if self.win:
            self.win.close()
        QApplication.quit()


class Window(QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        app.win = self
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(780, 560)
        self.pages = {}
        app.changed.connect(self.on_changed)
        app.status.connect(self.say)
        self._quiet = QTimer(self, singleShot=True, interval=4200)
        self._quiet.timeout.connect(lambda: self.status.setText(""))
        self.rebuild()

    # ---------------- building ----------------
    def rebuild(self):
        from .page_games import GamesPage
        from .page_history import HistoryPage
        from .page_play import PlayPage
        from .page_settings import SettingsPage
        from .page_sounds import SoundsPage
        from .page_stream import StreamPage
        app = self.app
        QApplication.instance().setStyleSheet(style_sheet())
        old = self.centralWidget()
        self.pages = {}
        root = QWidget()
        root.setObjectName("window")
        root.setFocusPolicy(Qt.ClickFocus)       # clicking empty space lets go of whatever had focus
        line = QHBoxLayout(root)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(0)

        rail = QWidget()
        rail.setObjectName("rail")
        rail.setAttribute(Qt.WA_StyledBackground)
        side = QVBoxLayout(rail)
        side.setContentsMargins(0, 14, 0, 8)
        side.setSpacing(2)
        logo = QLabel()
        pm = QPixmap(LOGO_PATH)
        pm.setDevicePixelRatio(2.0)
        logo.setPixmap(pm)
        logo.setAlignment(Qt.AlignCenter)
        side.addWidget(logo)
        side.addSpacing(10)
        self.nav = {}
        for key, label, icon_name in PAGES:
            if key == "settings":
                side.addStretch(1)
            b = NavButton(icon_name, label)
            b.clicked.connect(lambda _=False, k=key: self.show_page(k))
            side.addWidget(b)
            self.nav[key] = b
        line.addWidget(rail)

        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        head = self.head = QHBoxLayout()
        head.setContentsMargins(20, 14, 20, 10)
        head.setSpacing(8)
        self.title = text("", "title")
        head.addWidget(self.title)
        head.addSpacing(8)
        self.status = text("")
        self.status.setAccessibleName("Status")
        head.addWidget(self.status, 1)
        self.profile = Select(width=170, on_change=app.switch_profile)
        self.profile.setAccessibleName("Profile")
        self.profile.setToolTip("Profile: keys, sound and games that go together")
        head.addWidget(self.profile)
        more = button("", None, "more", "icon", "Profile options")
        more.clicked.connect(lambda *_: drop_menu(more, app.profile_menu(app.settings.profile_name), right=True))
        head.addWidget(more)
        self.start = button("Start", app.toggle_running, "play", "primary")
        self.start.setMinimumWidth(104)
        head.addWidget(self.start)
        main.addLayout(head)

        self.stack = QStackedWidget()
        for key, cls in (("play", PlayPage), ("sounds", SoundsPage), ("games", GamesPage), ("stream", StreamPage),
                         ("history", HistoryPage), ("settings", SettingsPage)):
            self.pages[key] = cls(app)
            self.stack.addWidget(self.pages[key])
        main.addWidget(self.stack, 1)
        line.addLayout(main, 1)
        self.setCentralWidget(root)
        self.fit_head()
        if old is not None:
            old.deleteLater()
        self.refresh_profiles()
        self.refresh_running()
        self.on_changed("update")
        self.show_page(PAGES[app.settings["tab"]][0])
        root.setFocus()
        if self.isVisible():
            paint_title_bar(self)

    def show_page(self, key):
        i = [k for k, _, _ in PAGES].index(key)
        if self.app.capture:
            self.app.cancel_capture()
        self.app.settings["tab"] = i
        self.nav[key].setChecked(True)
        self.title.setText(PAGES[i][1])
        self.stack.setCurrentIndex(i)
        page = self.pages[key]
        if hasattr(page, "shown"):
            page.shown()
        self.app.save_soon()

    # ---------------- state ----------------
    def on_changed(self, topic):
        if topic == "running":
            self.refresh_running()
            self.app.update_tray()
        elif topic in ("profile", "games"):
            self.refresh_profiles()
        elif topic == "update":
            self.nav["settings"].dot = T.ok if self.app.update_info else None
            self.nav["settings"].update()
        for page in self.pages.values():
            page.on_changed(topic)

    def refresh_profiles(self):
        s = self.app.settings
        self.profile.set(s.profile_name, [(n, n) for n in s.profile_names()])

    def refresh_running(self):
        from .icons import icon
        on = self.app.engine.running
        self.start.setText(" Stop" if on else " Start")
        set_kind(self.start, None if on else "primary")
        self.start.setIcon(icon("stop" if on else "play", T.text if on else T.on_accent, 15))
        self.start.setIconSize(QSize(15, 15))
        hk = self.app.settings["hotkeys"].get("toggle")
        self.start.setToolTip(f"Hotkey: {input_label(hk)}" if hk else "")

    def say(self, message, kind):
        recolor(self.status, {"ok": T.ok, "warn": T.warn, "bad": T.bad}.get(kind, T.muted))
        self.status.setText(self.status.fontMetrics().elidedText(message, Qt.ElideRight, max(120, self.status.width())))
        self.status.setToolTip(message)
        self._quiet.start()

    def on_capture_cap(self):
        """Is the pointer on the cap that says 'Press a key'?"""
        plus = self.pages["play"].plus
        return plus is not None and plus.isVisible() and plus.underMouse()

    # ---------------- window ----------------
    def geometry_to_save(self):
        g = self.normalGeometry() if self.isMaximized() or self.isMinimized() else self.geometry()
        return [g.x(), g.y(), g.width(), g.height()]

    def restore(self):
        geom = self.app.settings["window"]
        area = QGuiApplication.primaryScreen().availableGeometry()
        w, h = min(920, area.width() - 40), min(660, area.height() - 60)
        x, y = area.x() + (area.width() - w) // 2, area.y() + (area.height() - h) // 2
        if isinstance(geom, list) and len(geom) == 4 and all(isinstance(v, int) for v in geom):
            screen = QGuiApplication.screenAt(self.geometry().center().__class__(geom[0] + 60, geom[1] + 20))
            if screen:
                x, y, w, h = geom
        self.setGeometry(x, y, max(780, w), max(560, h))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit_head()

    def fit_head(self):
        side = side_margin(self.stack.width())
        self.head.setContentsMargins(side, 14, side, 10)

    def apply_on_top(self):
        on = self.app.settings["always_on_top"]
        if bool(self.windowFlags() & Qt.WindowStaysOnTopHint) != on:
            seen = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
            if seen:
                self.show()

    def show_front(self):
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, e):
        super().showEvent(e)
        paint_title_bar(self)
        self.centralWidget().setFocus()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange and self.isMinimized() and not self.app.quitting:
            if self.app.settings["minimize_to_tray"] and self.app.tray and not self.app.must_stay_visible():
                QTimer.singleShot(0, self.hide)

    def closeEvent(self, e):
        if self.app.quitting:
            e.accept()
        elif self.app.settings["close_to_tray"] and self.app.tray:
            e.ignore()
            if self.app.must_stay_visible():
                self.showMinimized()
            else:
                self.hide()
        else:
            e.ignore()
            QTimer.singleShot(0, self.app.quit)


def make_qt():
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    qt = QApplication.instance() or QApplication(sys.argv[:1])
    qt.setApplicationName(APP_NAME)
    qt.setQuitOnLastWindowClosed(False)
    qt.setStyle("Fusion")
    qt.setWindowIcon(QIcon(ICON_PATH))
    init_fonts(qt)
    return qt


def selftest():
    """Headless launch check for CI (`Clickwave.exe --selftest`): builds the whole UI without showing it,
    visits every page in both themes, quits. Run it with APPDATA pointing at a throwaway folder."""
    problems = []
    sys.excepthook = lambda *exc: (problems.append(exc), log.error("Selftest", exc_info=exc))
    qt = make_qt()
    app = App()
    win = Window(app)
    for theme in ("light", "dark"):
        app.set_look(theme)
        qt.processEvents()
        for key, _, _ in PAGES:
            win.show_page(key)
            qt.processEvents()
    for mode in ("cable", "app"):
        app.set_stream_mode(mode)
        qt.processEvents()
    app.set_dock(True)
    if not app.dock.running:
        problems.append("dock didn't start")
    qt.processEvents()
    app.set_running(True, feedback=False)
    qt.processEvents()
    app.quit()
    return 1 if problems else 0


def main():
    if "--read-clip" in sys.argv:            # the sync test's helper process, see synctest.py
        from ..synctest import read_clip
        os._exit(read_clip(*sys.argv[sys.argv.index("--read-clip") + 1:][:2]))
    setup_logging()
    if sys.platform != "win32":
        print("Clickwave only runs on Windows.")
        return
    if "--selftest" in sys.argv:
        try:
            code = selftest()
        except Exception:
            log.exception("Selftest failed")
            code = 1
        log.info("Selftest: %s", "OK" if code == 0 else "FAILED")
        os._exit(code)
    sys.setswitchinterval(0.0005)            # a key press never waits long for whatever else is being worked out
    mutex = winutil.acquire_single_instance()
    if mutex is None:
        return
    winutil.remove_legacy_autostart()
    if winutil.old_version_running():
        winutil.ask_old_version_to_show()
        winutil.message_box("GD Click (the old version of this app) is still running.\n\nQuit it from its tray icon, "
                            "then open Clickwave again. Your settings and sounds come along.")
        return
    migrate_from_gd_click()
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Clickwave.App")
    except Exception:
        pass
    qt = make_qt()
    try:
        app = App()
        win = Window(app)
    except Exception:
        log.exception("Startup failed")
        winutil.message_box(f"Clickwave couldn't start.\n\nDetails are in:\n{LOG_PATH}")
        raise
    qt.commitDataRequest.connect(lambda *_: app.save_all())      # Windows is shutting down or signing out
    win.restore()
    win.apply_on_top()
    if app.first_run or not app.settings["start_minimized"]:
        win.show()
        app.set_global("seen_version", APP_VERSION)
    elif not app.tray or app.must_stay_visible():
        win.showMinimized()
    qt.exec()
    del mutex
