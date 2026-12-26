"""Sounds: pick one, then tune it."""

import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from .. import sounds, winutil
from ..decode import DecodeError, decode_any
from ..tuner import TUNE_DEFAULTS, envelope, is_flat
from .theme import T, blend
from .widgets import (
    Card, Clickable, Outline, Page, Slider, Toggle, button, clear_layout, drop_menu, text,
)

_outlines = {}


def outline_of(pack):
    """The picture on a sound card: its first press click."""
    paths = pack.files().get(("press", "normal")) or []
    if not paths:
        return []
    path = paths[0]
    try:
        key = (path, os.path.getmtime(path))
        if key not in _outlines:
            s, n, r = decode_any(path, max_seconds=0.6)
            _outlines[key] = envelope(sounds.align_start(s, n, r), n, 40)
        return _outlines[key]
    except (DecodeError, OSError, EOFError, ValueError):
        return []


class SoundCard(Clickable):
    def __init__(self, page, pack, selected):
        super().__init__()
        self.selected = selected
        app = page.app
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 8, 10)
        box.setSpacing(1)
        head = QHBoxLayout()
        name = text(pack.title, "head")
        name.setToolTip(pack.title)
        name.setMinimumWidth(20)
        head.addWidget(name, 1)
        more = button("", None, "more", "iconflat", f"Options for {pack.title}")
        more.clicked.connect(lambda *_: drop_menu(more, page.pack_menu(pack), right=True))
        head.addWidget(more)
        box.addLayout(head)
        blurb = text(pack.blurb, "muted")
        blurb.setMinimumWidth(20)
        box.addWidget(blurb)
        box.addSpacing(5)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 6, 0)
        row.addWidget(Outline(outline_of(pack), T.accent if selected else T.faint))
        box.addLayout(row)
        self.setAccessibleName(pack.title)
        self.clicked.connect(lambda: app.select_pack(pack.name))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        hot = self.underMouse()
        p.setBrush(QColor(T.accent_soft if self.selected else (blend(T.card, T.raised, 0.7) if hot else T.card)))
        ring = T.text if self.hasFocus() else (T.accent if self.selected else None)
        p.setPen(QPen(QColor(ring), 2) if ring else Qt.NoPen)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)


class SoundsPage(Page):
    def __init__(self, app):
        super().__init__()
        self.app = app
        line = QHBoxLayout()
        line.setSpacing(16)
        self.col.addLayout(line)
        self.col.addStretch(1)
        left = QVBoxLayout()
        left.setSpacing(8)
        line.addLayout(left, 1)
        self.grid_box = QWidget()
        self.grid = QGridLayout(self.grid_box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        left.addWidget(self.grid_box)
        left.addStretch(1)
        self.cols = 0
        self.side = QVBoxLayout()
        self.side.setSpacing(12)
        line.addLayout(self.side)
        self.build_packs()
        self.build_side()

    # ---------------- cards ----------------
    def build_packs(self):
        clear_layout(self.grid)
        current = self.app.settings.p("pack")
        packs = sounds.list_packs()
        cols = self.cols = self.columns()
        for c in range(6):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        row = 0

        def section(title, items, extra=None):
            nonlocal row
            head = QHBoxLayout()
            head.addWidget(text(title, "head"))
            head.addStretch(1)
            if extra:
                head.addWidget(extra)
            box = QWidget()
            box.setLayout(head)
            head.setContentsMargins(0, 0 if not row else 8, 0, 0)
            box.setMinimumHeight(36)
            self.grid.addWidget(box, row, 0, 1, cols)
            row += 1
            for i, pack in enumerate(items):
                self.grid.addWidget(SoundCard(self, pack, pack.name == current), row + i // cols, i % cols)
            row += (len(items) + cols - 1) // cols

        add = button("Add sound", None, "add")
        add.clicked.connect(lambda *_: drop_menu(add, [
            ("Record your own keyboard", self.app.import_recording),
            ("Import a pack (.zip)", self.app.import_zip),
            ("Import a pack folder", self.app.import_folder),
            ("Use audio files", self.app.import_files), None,
            ("Open the sounds folder", self.app.open_packs_folder)], right=True))
        section("Built in", [p for p in packs if p.builtin], add)
        mine = [p for p in packs if not p.builtin]
        if mine:
            section("Yours", mine)

    def columns(self):
        return max(2, min(4, (self.viewport().width() - 34 - 266 - 16) // 162))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.columns() != self.cols:
            self.build_packs()

    def pack_menu(self, pack):
        app = self.app
        items = [("See its clips" if pack.builtin else "Edit clips", lambda: app.edit_pack(pack.name)),
                 ("Copy", lambda: app.duplicate_pack(pack.name)), ("Export as .zip", lambda: app.export_pack(pack.name))]
        if not pack.builtin:
            items += [("Open folder", lambda: winutil.open_path(pack.path)),
                      ("Rename", lambda: app.rename_pack(pack.name)), None, ("Delete", lambda: app.delete_pack(pack.name))]
        return items

    # ---------------- tuner ----------------
    def build_side(self):
        clear_layout(self.side)
        app, s = self.app, self.app.settings
        tune = dict(s.p("tune"))
        card = Card("Tune")
        card.setFixedWidth(266)
        self.reset = button("Reset", self.reset_tune, kind="flat")
        card.head.addWidget(self.reset)

        def slider(key, name, lo, hi, ends, fmt, center=None):
            def moved(v):
                now = dict(app.settings.p("tune"))
                now[key] = v
                app.set_tune(now)
                self.refresh_tune()
            card.box.addWidget(Slider(name, lo, hi, tune[key], default=TUNE_DEFAULTS[key], center=center, fmt=fmt,
                                      ends=ends, on_change=moved))
        signed = "{:+d}".format
        slider("depth", "Thock", -100, 100, ("Thin", "Deep"), lambda v: signed(v) if v else "0", center=0)
        slider("soft", "Softness", 0, 100, ("Crisp", "Muted"), "{}")
        slider("length", "Length", 20, 100, ("Tight", "Full"), "{}%")
        slider("pitch", "Pitch", -6, 6, ("Lower", "Higher"), lambda v: signed(v) if v else "0", center=0)
        self.save = button("Save as new sound", app.save_tuned, "save")
        card.box.addWidget(self.save)
        self.side.addWidget(card)

        feel = Card("Feel")
        feel.setFixedWidth(266)
        feel.row("Soft and hard clicks", Toggle(s.p("dynamics"), self.set_dynamics),
                 "Fast taps sound lighter, and a press after a pause sounds fuller, like a real switch.")
        self.speed = Slider("Counts as spam", 40, 250, s.p("soft_ms"), default=120, fmt="under {} ms",
                            on_change=lambda v: app.set_profile_option("soft_ms", v))
        feel.box.addWidget(self.speed)
        self.speed.setVisible(s.p("dynamics"))      # only once it has a parent, or it opens as a window
        feel.row("Each key sounds different", Toggle(s.p("key_tones"), lambda v: app.set_profile_option("key_tones", v)),
                 "Every key gets its own slight tone, like on a real keyboard. Your first key stays as it is.")
        feel.row("Vary the pitch", Toggle(s.p("pitch_variation"), lambda v: app.set_profile_option("pitch_variation", v)),
                 "Tiny random changes, so fast clicks don't sound copied and pasted.")
        feel.row("Vary the loudness", Toggle(s.p("humanize"), lambda v: app.set_profile_option("humanize", v)))
        self.side.addWidget(feel)
        self.side.addStretch(1)
        self.refresh_tune()

    def set_dynamics(self, on):
        self.speed.setVisible(on)
        self.app.set_profile_option("dynamics", on)

    def refresh_tune(self):
        flat = is_flat(self.app.settings.p("tune"))
        self.reset.setEnabled(not flat)
        self.save.setEnabled(not flat)

    def reset_tune(self):
        self.app.set_tune(dict(TUNE_DEFAULTS))
        self.build_side()

    def on_changed(self, topic):
        if topic in ("packs", "pack", "profile"):
            self.build_packs()
        if topic in ("packs", "profile"):
            self.build_side()


