"""Stream: can OBS hear you, and the key overlay."""

import threading
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout

from .. import obs, winutil
from ..common import log
from .icons import pixmap
from .theme import T
from .widgets import Card, Page, Select, Slider, Toggle, button, clear_layout, recolor, text

LOOK = {obs.OK: ("check", "ok"), obs.WARN: ("warn", "warn"), obs.BAD: ("bad", "bad"), obs.WAIT: ("wait", "faint")}


class StreamPage(Page):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.rows = None
        self.busy = False
        card = Card("Can OBS hear you?")
        card.head.addWidget(button("", self.check, "refresh", "iconflat", "Check again"))
        self.list = QVBoxLayout()
        self.list.setSpacing(10)
        card.box.addLayout(self.list)
        self.col.addWidget(card)
        self.route_box = QVBoxLayout()
        self.col.addLayout(self.route_box)
        card = Card()
        card.row("Do your clicks match the video?", button("Sync test", app.sync_test, "wait"),
                 "Reads a clip you record and tells you the exact Sync Offset for OBS.")
        self.col.addWidget(card)
        self.dock_box = QVBoxLayout()
        self.col.addLayout(self.dock_box)
        self.overlay_box = QVBoxLayout()
        self.col.addLayout(self.overlay_box)
        self.col.addStretch(1)
        self.timer = QTimer(self, interval=2000)
        self.timer.timeout.connect(self.check)
        self.build_route()
        self.build_dock()
        self.build_overlay()

    # ---------------- check ----------------
    def shown(self):
        self.check()
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start()

    def check(self):
        if self.busy:
            return
        self.busy = True
        app = self.app
        age = None if app.last_click is None else time.time() - app.last_click
        args = (app.settings["stream_mode"], app.engine.running, app.device_name(), age, app.cable_name())
        by_name = app.settings["stream_mode"] == "cable"

        def work():
            try:
                rows = obs.check(*args, app.capture_names() if by_name else None)
            except Exception:
                log.exception("OBS check failed")
                rows = [(obs.WARN, "The check didn't finish", "Details are in the log.")]
            app.run_ui.emit(lambda: self.show_rows(rows))
        threading.Thread(target=work, daemon=True).start()

    def show_rows(self, rows):
        self.busy = False
        if rows == self.rows:
            return
        try:
            clear_layout(self.list)
        except RuntimeError:              # the page was rebuilt while the check ran
            return
        self.rows = rows
        for state, title, detail in rows:
            name, color = LOOK[state]
            line = QHBoxLayout()
            line.setSpacing(12)
            mark = QLabel()
            mark.setPixmap(pixmap(name, getattr(T, color), 20, 2.0, 2.4))
            mark.setFixedWidth(22)
            line.addWidget(mark)
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(text(title))
            if detail:
                words.addWidget(text(detail, "muted", wrap=True))
            line.addLayout(words, 1)
            self.list.addLayout(line)

    # ---------------- routing ----------------
    def build_route(self):
        clear_layout(self.route_box)
        app, s, a = self.app, self.app.settings, self.app.audio
        card = Card("How clicks reach OBS")
        mode = Select([("app", "App capture (easiest)"), ("cable", "Virtual cable")], s["stream_mode"],
                      app.set_stream_mode, width=220)
        mode.setAccessibleName("How clicks reach OBS")
        card.head.addWidget(mode)
        if s["stream_mode"] == "app":
            card.row("In OBS: Sources, +, Application Audio Capture, then pick Clickwave.exe.", None,
                     "If OBS loses it after an update, set Window Match Priority to 'find window of same executable'.")
        else:
            cable = a.name_of(a.find_cable()) if a.find_cable() else None
            row = QHBoxLayout()
            dev = Select([("auto", f"Automatic ({cable or 'none found'})"), (None, "Off")]
                         + [(n, n) for _, n in a.devices], None, self.set_stream_device)
            dev.set(s["stream_device"], missing=f"{s['stream_device']} (not connected)")
            dev.setAccessibleName("Stream device")
            row.addWidget(dev, 1)
            row.addWidget(button("", lambda: app.test_device("stream"), "play", "icon", "Play a test click on it"))
            card.box.addLayout(row)
            card.box.addWidget(Slider("Stream volume", 0, 150, s["stream_level"], default=100,
                                      on_change=lambda v: self.set_level("stream_level", v)))
            card.row("Send clicks to the stream", Toggle(s["send_to_stream"], lambda v: self.set_dev("send_to_stream", v)))
            card.row("I hear them too", Toggle(s["hear_myself"], lambda v: self.set_dev("hear_myself", v)))
        self.route_box.addWidget(card)

    def set_stream_device(self, value):
        self.set_dev("stream_device", value)

    def set_dev(self, key, value):
        self.app.settings[key] = value
        self.app.devices_changed()

    def set_level(self, key, value):
        self.app.settings[key] = value
        self.app.apply_devices()
        self.app.rebuild_soon()
        self.app.save_soon()

    # ---------------- dock ----------------
    def build_dock(self):
        clear_layout(self.dock_box)
        app, s = self.app, self.app.settings
        card = Card("OBS dock")
        sw = Toggle(s["dock"], app.set_dock)
        sw.setAccessibleName("OBS dock")
        card.head.addWidget(sw)
        if not s["dock"]:
            card.box.addWidget(text("Put Clickwave's controls inside OBS.", "muted"))
        elif not app.dock.running:
            warn = text("Couldn't start it. Another program is using the same ports. Restart your PC and try again.", wrap=True)
            recolor(warn, T.warn)
            card.box.addWidget(warn)
        else:
            row = QHBoxLayout()
            row.setSpacing(8)
            url = QLineEdit(app.dock.url)
            url.setReadOnly(True)
            url.setAccessibleName("Dock link")
            url.setCursorPosition(0)
            row.addWidget(url, 1)
            row.addWidget(button("Copy link", app.copy_dock_url, "copy", "primary"))
            card.box.addLayout(row)
            card.row("In OBS: Docks, Custom Browser Docks. Name it, paste the link, Apply.", None,
                     "Then drag it by its title to where you want it. Keep the link to yourself: anyone using this PC with "
                     "the link can control Clickwave.")
        self.dock_box.addWidget(card)

    # ---------------- overlay ----------------
    def build_overlay(self):
        clear_layout(self.overlay_box)
        app, s = self.app, self.app.settings
        card = Card("Key overlay")
        sw = Toggle(s["overlay"], app.set_overlay)
        sw.setAccessibleName("Key overlay")
        card.head.addWidget(sw)
        if not s["overlay"]:
            card.box.addWidget(text("Show your keys and CPS on stream.", "muted"))
        elif not app.overlay.running:
            warn = text("Couldn't start it. Another program is using the same ports. Restart your PC and try again.", wrap=True)
            recolor(warn, T.warn)
            card.box.addWidget(warn)
        else:
            if s["overlay_url_notice"]:
                note = text("The link changed. Copy it into OBS again, once.", wrap=True)
                recolor(note, T.warn)
                card.box.addWidget(note)
            row = QHBoxLayout()
            row.setSpacing(8)
            url = QLineEdit(app.overlay.url)
            url.setReadOnly(True)
            url.setAccessibleName("Overlay link")
            url.setCursorPosition(0)
            row.addWidget(url, 1)
            row.addWidget(button("Copy link", app.copy_overlay_url, "copy"))
            row.addWidget(button("", lambda: winutil.open_path(app.overlay.url), "open", "icon", "Open in your browser"))
            card.box.addLayout(row)
            row = QHBoxLayout()
            row.addWidget(text("In OBS: Sources, +, Browser, then paste the link.", "muted"), 1)
            row.addWidget(button("Customize", app.edit_overlay, "edit", "primary"))
            card.box.addLayout(row)
        files = card.row("Save stats as text files", Toggle(s["stats_files"], self.set_files),
                         "CPS, peak and clicks as .txt files, for OBS text sources.")
        files.setObjectName("stats_files")
        if s["stats_files"]:
            row = QHBoxLayout()
            row.addWidget(button("Open the folder", app.open_stats_folder, "folder"))
            row.addStretch(1)
            card.box.addLayout(row)
        self.overlay_box.addWidget(card)

    def set_files(self, on):
        self.app.set_global("stats_files", on)
        QTimer.singleShot(0, self.build_overlay)

    def on_changed(self, topic):
        if topic == "dock":
            QTimer.singleShot(0, self.build_dock)
        elif topic == "overlay":
            QTimer.singleShot(0, self.build_overlay)
        elif topic in ("stream_mode", "devices"):
            QTimer.singleShot(0, self.build_route)
        if topic in ("running", "devices", "stream_mode") and self.isVisible():
            self.check()
