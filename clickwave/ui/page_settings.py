"""Settings: output, hotkeys, window, look, about."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

from .. import winutil
from ..common import APP_VERSION, APPDATA_DIR, REPO_URL
from ..inputs import input_label
from ..settings import HOTKEY_ACTIONS
from .theme import ACCENTS, T
from .widgets import (
    Card, Page, Select, Slider, Swatches, Toggle, button, clear_layout, recolor, text,
)


class SettingsPage(Page):
    def __init__(self, app):
        super().__init__()
        self.app = app
        s = app.settings
        line = QHBoxLayout()
        line.setSpacing(12)
        left, right = QVBoxLayout(), QVBoxLayout()
        for side in (left, right):
            side.setSpacing(12)
            line.addLayout(side, 1)
        self.col.addLayout(line)
        self.col.addStretch(1)

        self.audio_box = QVBoxLayout()
        left.addLayout(self.audio_box)
        self.build_audio()
        self.keys_box = QVBoxLayout()
        left.addLayout(self.keys_box)
        self.build_hotkeys()

        card = Card("Pop-ups")
        card.row("Show over the game", Toggle(s["toast"], lambda v: app.set_global("toast", v)),
                 "A small message when you use a hotkey.")
        card.row("Where", Select([("top", "Top"), ("top-right", "Top right"), ("bottom", "Bottom"),
                                  ("bottom-right", "Bottom right")], s["toast_position"], self.set_toast, width=140))
        card.row("Sound on start and stop", Toggle(s["cue_sound"], lambda v: app.set_global("cue_sound", v)))
        left.addWidget(card)
        left.addStretch(1)

        card = Card("Look")
        card.row("Theme", Select([("dark", "Dark"), ("light", "Light")], s["theme"],
                                 lambda v: app.set_look(theme=v), width=120))
        colors = [(n, c[0] if T.dark else c[1]) for n, c in ACCENTS.items()]
        card.row("Color", Swatches(colors, s["accent"], lambda n: app.set_look(accent=n)))
        right.addWidget(card)

        card = Card("Window")
        card.row("Open with Windows", Toggle(s["launch_on_startup"],
                                             lambda v: (app.set_global("launch_on_startup", v), app.sync_autostart())))
        card.row("Open minimized", Toggle(s["start_minimized"], lambda v: app.set_global("start_minimized", v)))
        card.row("Start listening right away", Toggle(s["start_on_launch"], lambda v: app.set_global("start_on_launch", v)))
        card.row("Always on top", Toggle(s["always_on_top"], self.set_top))
        self.tray_toggles = [Toggle(s["minimize_to_tray"], lambda v: app.set_global("minimize_to_tray", v)),
                             Toggle(s["close_to_tray"], lambda v: app.set_global("close_to_tray", v))]
        card.row("Tray icon", Toggle(s["tray"], self.set_tray),
                 "While OBS captures Clickwave directly, it stays on the taskbar instead. OBS can't hear a hidden window.")
        card.row("Minimize to tray", self.tray_toggles[0])
        card.row("Close to tray", self.tray_toggles[1], "Quit from the tray icon instead.")
        for t in self.tray_toggles:
            t.setEnabled(s["tray"])
        right.addWidget(card)

        self.about_box = QVBoxLayout()
        right.addLayout(self.about_box)
        self.build_about()
        right.addStretch(1)

    # ---------------- output ----------------
    def build_audio(self):
        clear_layout(self.audio_box)
        app, s, a = self.app, self.app.settings, self.app.audio
        card = Card("Output")
        self.latency = text(app.latency_text(), "muted")
        self.latency.setToolTip("Clickwave's own delay. Your headphones and OBS add theirs.")
        card.head.addWidget(self.latency)
        card.head.addWidget(button("", app.refresh_devices, "refresh", "iconflat", "Look for devices again"))
        default = a.name_of(a.default_key) if a.backend == "wasapi" else None
        row = QHBoxLayout()
        row.setSpacing(8)
        dev = Select([(None, f"Default ({default})" if default else "Default")] + [(n, n) for _, n in a.devices],
                     None, self.set_device)
        dev.set(s["monitor_device"], missing=f"{s['monitor_device']} (not connected)")
        dev.setAccessibleName("Output device")
        row.addWidget(dev, 1)
        row.addWidget(button("", lambda: app.test_device("monitor"), "play", "icon", "Play a test click"))
        card.box.addLayout(row)
        card.box.addWidget(Slider("Device volume", 0, 150, s["monitor_level"], default=100, on_change=self.set_level))
        card.row("Engine", Select([("auto", "Low latency"), ("legacy", "Compatibility")],
                                  "legacy" if s["backend"] == "legacy" else "auto", app.set_backend, width=150),
                 "Use Compatibility only if Low latency crackles or stays silent.")
        self.note = text("", wrap=True)
        card.box.addWidget(self.note)
        self.audio_box.addWidget(card)
        self.refresh_note()

    def refresh_note(self):
        message, kind = self.app.output_note
        recolor(self.note, {"warn": T.warn, "bad": T.bad}.get(kind, T.muted))
        self.note.setText(message)
        self.note.setVisible(bool(message))
        self.latency.setText(self.app.latency_text())

    def set_device(self, value):
        self.app.settings["monitor_device"] = value
        self.app.devices_changed()

    def set_level(self, value):
        self.app.settings["monitor_level"] = value
        self.app.apply_devices()
        self.app.rebuild_soon()
        self.app.save_soon()

    # ---------------- hotkeys ----------------
    def build_hotkeys(self):
        clear_layout(self.keys_box)
        app, s = self.app, self.app.settings
        names = {"toggle": "Start or stop", "vol_up": "Volume up", "vol_down": "Volume down",
                 "next_profile": "Next profile", "mute_self": "Mute for me only"}
        card = Card("Hotkeys", spacing=8)
        for action, _ in HOTKEY_ACTIONS:
            if action == "mute_self" and s["stream_mode"] == "app":
                continue             # one shared sound: muting yourself would mute the stream
            combo = s["hotkeys"].get(action)
            waiting = app.capture == ("hotkey", action)
            line = QHBoxLayout()
            line.setSpacing(4)
            line.addWidget(text(names[action]))
            line.addStretch(1)
            b = button("Press keys…" if waiting else (input_label(combo) if combo else "Set"),
                       lambda a=action: app.begin_capture(("hotkey", a)), kind="primary" if waiting else None)
            b.setAccessibleName(f"{names[action]} hotkey")
            line.addWidget(b)
            clear = button("", lambda a=action: app.set_hotkey(a, None), "close", "iconflat", "Clear")
            keep = clear.sizePolicy()
            keep.setRetainSizeWhenHidden(True)
            clear.setSizePolicy(keep)
            line.addWidget(clear)
            if not combo or waiting:
                clear.hide()
            card.box.addLayout(line)
        self.keys_box.addWidget(card)

    # ---------------- about ----------------
    def build_about(self):
        clear_layout(self.about_box)
        app, s = self.app, self.app.settings
        card = Card("Clickwave " + APP_VERSION)
        if app.update_info:
            card.head.addWidget(button(f"Get {app.update_info.latest}", lambda: winutil.open_path(app.update_info.url),
                                       "save", "primary"))
        else:
            card.head.addWidget(button("Check for updates", app.check_updates, kind="flat"))
        card.row("Check when it opens", Toggle(s["check_updates"], lambda v: app.set_global("check_updates", v)))
        card.row("Real presses only", None, "Clicks play for keys you physically press, right when you press them. Macros, bots "
                 "and AutoHotkey are ignored, sounds can't add a delay, and previews never reach the stream device.")
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(button("Report a problem", app.report_problem))
        row.addWidget(button("GitHub", lambda: winutil.open_path(REPO_URL)))
        row.addStretch(1)
        card.box.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addWidget(button("Data folder", lambda: winutil.open_path(APPDATA_DIR), kind="flat"))
        row.addWidget(button("Log", app.open_log, kind="flat"))
        row.addStretch(1)
        row.addWidget(button("Reset settings", app.reset_settings, kind="flat"))
        card.box.addLayout(row)
        self.about_box.addWidget(card)

    # ---------------- changes ----------------
    def set_toast(self, where):
        self.app.set_global("toast_position", where)
        self.app.toast.show_text("Pop-ups show here", T.accent, where)

    def set_top(self, on):
        self.app.set_global("always_on_top", on)
        self.app.win.apply_on_top()

    def set_tray(self, on):
        self.app.set_global("tray", on)
        self.app.setup_tray()
        for t in self.tray_toggles:
            t.setEnabled(on)

    def on_changed(self, topic):
        if topic == "devices":
            QTimer.singleShot(0, self.build_audio)
        elif topic == "output":
            self.refresh_note()
        elif topic in ("capture", "hotkeys", "stream_mode"):
            QTimer.singleShot(0, self.build_hotkeys)
        elif topic == "update":
            self.build_about()
