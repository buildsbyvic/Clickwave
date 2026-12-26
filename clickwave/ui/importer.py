"""Record your own keyboard: turns one recording of key presses into a sound.

Detection is automatic (see clickwave/slicer.py) and everything can be
adjusted: click a clip to hear it, right-click it for options, drag its
edges to trim, Shift+drag empty space to add one, wheel to zoom, drag to
move along.
"""

import os
import threading

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QGridLayout, QHBoxLayout, QLineEdit, QSizePolicy, QWidget

from .. import slicer, sounds
from ..common import log
from ..decode import AUDIO_EXTENSIONS, DecodeError, decode_any
from .theme import T, font
from .widgets import Dialog, Help, Select, Slider, Toggle, button, menu, recolor, text

MAX_SECONDS = 600
EDGE = 5


class Clips(QWidget):
    def __init__(self, dialog):
        super().__init__()
        self.dlg = dialog
        self.analysis = None
        self.view = (0.0, 1.0)
        self.hover = self.drag = self.selected = None
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)

    def load(self, analysis):
        self.analysis = analysis
        self.view = (0.0, float(max(1, analysis.frames)))
        self.selected = None
        self.update()

    # ---- frames <-> pixels ----
    def _x(self, f):
        a, b = self.view
        return (f - a) / max(1e-6, b - a) * self.width()

    def _f(self, x):
        a, b = self.view
        return a + x / max(1, self.width()) * (b - a)

    def locate(self, x):
        if self.analysis is None:
            return None
        win = self.analysis.win
        for i, h in enumerate(self.dlg.hits):
            a, b = self._x(h.start / win), self._x(h.end / win)
            if abs(x - a) <= EDGE:
                return i, "start"
            if abs(x - b) <= EDGE:
                return i, "end"
            if a <= x <= b:
                return i, "body"
        return None

    def mousePressEvent(self, e):
        x = e.position().x()
        at = self.locate(x)
        if e.button() == Qt.RightButton:
            if at:
                self.selected = at[0]
                self.update()
                self.dlg.clip_menu(at[0], e.globalPosition().toPoint())
        elif e.button() == Qt.LeftButton and self.analysis:
            if e.modifiers() & Qt.ShiftModifier and (at is None or at[1] == "body"):
                self.drag = ["add", self._f(x), self._f(x)]
            elif at and at[1] != "body":
                self.drag = ["edge", self.dlg.hits[at[0]], at[1]]
            else:
                self.drag = ["pan", x, self.view, False, at]

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if not self.drag:
            at = self.locate(x)
            if at != self.hover:
                self.hover = at
                self.setCursor(Qt.ArrowCursor if not at else
                               (Qt.PointingHandCursor if at[1] == "body" else Qt.SizeHorCursor))
                self.update()
            return
        win, kind = self.analysis.win, self.drag[0]
        if kind == "edge":
            _, h, part = self.drag
            f = max(0, min(self.analysis.frames, self._f(x)))
            if part == "start":
                h.start = int(min(f * win, h.end - 4 * win))
            else:
                h.end = int(max(f * win, h.start + 4 * win))
            h.manual = True
        elif kind == "add":
            self.drag[2] = self._f(x)
        elif abs(x - self.drag[1]) > 3 or self.drag[3]:
            a, b = self.drag[2]
            span = b - a
            start = max(0.0, min(self.analysis.frames - span, a + (self.drag[1] - x) / max(1, self.width()) * span))
            self.view = (start, start + span)
            self.drag[3] = True
        self.update()

    def mouseReleaseEvent(self, e):
        drag, self.drag = self.drag, None
        if not drag:
            return
        if drag[0] == "edge":
            self.dlg.edited(drag[1])
        elif drag[0] == "add":
            a, b = sorted(drag[1:3])
            if b - a >= 4:
                self.dlg.add_clip(int(max(0, a)), int(min(self.analysis.frames, b)))
        elif not drag[3] and drag[4]:
            self.selected = drag[4][0]
            self.dlg.preview(drag[4][0])
        self.update()

    def wheelEvent(self, e):
        e.accept()
        if self.analysis is None:
            return
        a, b = self.view
        at = self._f(e.position().x())
        span = max(60.0, min(float(self.analysis.frames), (b - a) * (0.8 if e.angleDelta().y() > 0 else 1.25)))
        start = max(0.0, min(self.analysis.frames - span, at - (at - a) * span / (b - a)))
        self.view = (start, start + span)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h, mid = self.width(), self.height(), self.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.well))
        p.drawRoundedRect(QRectF(0, 0, w, h), 10, 10)
        an = self.analysis
        if an is None:
            p.setPen(QColor(T.muted))
            p.setFont(font(14))
            p.drawText(self.rect().adjusted(40, 0, -40, 0), Qt.AlignCenter | Qt.TextWordWrap, self.dlg.empty_text())
            return
        for i, hit in enumerate(self.dlg.hits):
            a, b = self._x(hit.start / an.win), self._x(hit.end / an.win)
            if b < 0 or a > w:
                continue
            c = QColor((T.accent if hit.kind == "press" else T.ok) if hit.enabled else T.faint)
            hot = i == self.selected or (self.hover and self.hover[0] == i)
            p.setPen(QPen(c, 2 if i == self.selected else 1))
            fill = QColor(c)
            fill.setAlpha(90 if hot else 45)
            p.setBrush(fill if hit.enabled else Qt.NoBrush)
            p.drawRoundedRect(QRectF(a, 6, max(3, b - a), h - 12), 4, 4)
        if self.drag and self.drag[0] == "add":
            a, b = sorted((self._x(self.drag[1]), self._x(self.drag[2])))
            p.setPen(QPen(QColor(T.accent), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(a, 6, b - a, h - 12))
        a, b = self.view
        per, top = (b - a) / max(1, w), max(1, max(an.env, default=1))
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(QColor(T.text))
        for x in range(w):
            lo = int(a + x * per)
            seg = an.env[lo:max(lo + 1, int(a + (x + 1) * per))]
            y = max(seg, default=0) / top * (mid - 12)
            if y >= 1:
                p.drawLine(x, int(mid - y), x, int(mid + y))


class ImportRecording(Dialog):
    def __init__(self, app):
        super().__init__(app.win, "Record your own keyboard", 680)
        self.app = app
        self.analysis, self.hits = None, []
        self.opts = slicer.DetectOptions()
        self.even, self.fade_ms = True, 20
        self.loading = False

        row = QHBoxLayout()
        self.file = text("", "muted")
        row.addWidget(button("Choose recording", self.choose, "folder", "primary"))
        row.addWidget(self.file, 1)
        row.addWidget(Help("Click a clip to hear it. Right-click for options. Drag its edges to trim. Shift and drag "
                           "to add one. Scroll to zoom."))
        self.box.addLayout(row)
        self.view = Clips(self)
        self.box.addWidget(self.view, 1)
        self.found = text("")
        self.box.addWidget(self.found)
        self.quality = text("", "muted", wrap=True)
        self.box.addWidget(self.quality)

        self.tools = QWidget()
        grid = QGridLayout(self.tools)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        self.sens = Slider("Sensitivity", 0, 100, 60, default=60, fmt="{}", ends=("Fewer clicks", "More clicks"),
                           on_change=lambda v: self.set_opt("sensitivity", v))
        grid.addWidget(self.sens, 0, 0)
        side = QHBoxLayout()
        side.addWidget(text("Find"))
        side.addWidget(Select([("auto", "Automatic"), ("pairs", "Press and key-up"), ("press", "Presses only")], "auto",
                              lambda v: self.set_opt("mode", v), width=160))
        side.addSpacing(14)
        side.addWidget(text("Even loudness"))
        even = Toggle(True, lambda v: setattr(self, "even", v))
        even.setAccessibleName("Even loudness")
        side.addWidget(even)
        side.addStretch(1)
        grid.addLayout(side, 0, 1)
        self.box.addWidget(self.tools)

        self.fine_btn = button("Fine tune", self.toggle_fine, "tuner", "flat")
        line = QHBoxLayout()
        line.addWidget(self.fine_btn)
        line.addStretch(1)
        self.play_p = button("Play presses", lambda: self.play_all("press"), "play")
        self.play_r = button("Play key-ups", lambda: self.play_all("release"), "play")
        line.addWidget(self.play_p)
        line.addWidget(self.play_r)
        self.box.addLayout(line)
        self.fine = QWidget()
        grid = QGridLayout(self.fine)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        for i, (key, name, lo, hi, default, fmt, tip) in enumerate((
            ("group_ms", "Join sounds closer than", 0, 80, 30, "{} ms", "One keystroke can be several small sounds. Lower this for very fast spam."),
            ("tail_db", "Cut the tail at", 2, 20, 6, "+{} dB", "Lower lets clips ring out. Higher makes them tighter."),
            ("max_len_ms", "Longest clip", 80, 800, 350, "{} ms", ""),
            ("preroll_ms", "Keep before the hit", 0, 15, 3, "{} ms", ""),
            ("pair_window_ms", "Key-up comes within", 60, 400, 180, "{} ms", "A sound this soon after a press counts as letting go."),
            ("fade_ms", "Fade out", 5, 50, 20, "{} ms", ""),
        )):
            grid.addWidget(Slider(name, lo, hi, default, default=default, fmt=fmt, help=tip or None,
                                  on_change=lambda v, k=key: self.set_opt(k, v)), i // 2, i % 2)
        self.fine.hide()
        self.box.addWidget(self.fine)

        self.name = QLineEdit()
        self.name.setPlaceholderText("Name this sound")
        self.name.setAccessibleName("Name")
        self.create_btn = button("Create sound", self.create, kind="primary")
        row = QHBoxLayout()
        row.addWidget(self.name, 1)
        row.addWidget(button("Cancel", self.reject))
        row.addWidget(self.create_btn)
        self.box.addLayout(row)
        self._detect = QTimer(self, singleShot=True, interval=40)
        self._detect.timeout.connect(self.detect)
        self._queue = []
        self._player = QTimer(self, interval=260)
        self._player.timeout.connect(self._play_next)
        self.finished.connect(lambda *_: self._player.stop())
        self.refresh()

    def empty_text(self):
        if self.loading:
            return "Reading it…"
        return "Record 10 to 20 presses of one key with short pauses (your phone is fine), then choose the file."

    def toggle_fine(self):
        self.fine.setVisible(not self.fine.isVisible())
        QTimer.singleShot(0, self.adjustSize)

    def set_opt(self, key, value):
        if key == "fade_ms":
            self.fade_ms = value
        else:
            setattr(self.opts, key, value)
            self._detect.start()

    # ---------------- loading ----------------
    def choose(self):
        exts = " ".join("*" + e for e in AUDIO_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(self, "Choose a recording", self.app._start_dir(),
                                              f"Audio and video ({exts});;All files (*)")
        if path:
            self.load(path)

    def load(self, path):
        self.loading = True
        self.analysis, self.hits = None, []
        self.view.analysis = None
        self.refresh()

        def work():
            try:
                an = slicer.Analysis(*decode_any(path, max_seconds=MAX_SECONDS))
                self.app.run_ui.emit(lambda: self.loaded(path, an, None))
            except MemoryError:
                self.app.run_ui.emit(lambda: self.loaded(path, None, "the file is too large to load"))
            except Exception as e:
                if not isinstance(e, (DecodeError, OSError, EOFError, ValueError)):
                    log.exception("Recording import failed")
                err = e
                self.app.run_ui.emit(lambda: self.loaded(path, None, err))
        threading.Thread(target=work, daemon=True).start()

    def loaded(self, path, analysis, error):
        try:
            self.loading = False
            self.view.update()
        except RuntimeError:               # closed while reading
            return
        if error is not None:
            self.app.show_error(error, "Couldn't read that file", parent=self)
            return
        self.analysis = analysis
        base = os.path.basename(path)
        self.file.setText(f"{base}, {analysis.seconds:.1f} s")
        if not self.name.text():
            self.name.setText(sounds.unique_pack_name(os.path.splitext(base)[0]))
        self.view.load(analysis)
        self.detect()

    # ---------------- clips ----------------
    def detect(self):
        if self.analysis is None:
            return
        mine = [h for h in self.hits if h.manual]
        auto = [h for h in self.analysis.detect(self.opts)
                if not any(h.start < m.end and m.start < h.end for m in mine)]
        self.hits = sorted(auto + mine, key=lambda h: h.start)
        slicer.classify(self.hits, self.analysis.rate, self.opts)
        self.view.selected = None
        self.refresh()

    def refresh(self):
        have = self.analysis is not None
        n = {k: sum(1 for h in self.hits if h.enabled and h.kind == k) for k in ("press", "release")}
        self.tools.setEnabled(have)
        self.fine_btn.setEnabled(have)
        self.create_btn.setEnabled(n["press"] > 0)
        self.play_p.setEnabled(n["press"] > 0)
        self.play_r.setEnabled(n["release"] > 0)
        self.found.setVisible(have)
        if have:
            self.found.setText(f"Found {n['press']} presses and {n['release']} key-ups" if self.hits
                               else "No clicks found. Raise the sensitivity.")
        message = self.judge() if have else ""
        recolor(self.quality, T.warn if message else None)
        self.quality.setText(message)
        self.quality.setVisible(bool(message))
        self.view.update()

    def judge(self):
        a = self.analysis
        room = a.top_db - a.noise_db
        if a.env and max(a.env) >= 32700:
            return "This recording is too loud, so it will sound distorted. Lower the mic volume and record again."
        if room < 18:
            return "This recording is noisy. Get closer to the keys and turn noise suppression off."
        if a.top_db < -45:
            return "This recording is very quiet, so boosting it will add hiss. Record closer to the keys."
        if self.hits and a.seconds / len(self.hits) < 0.04:
            return "That's a lot of clicks, probably noise. Lower the sensitivity."
        return ""

    def clip_menu(self, i, at):
        h = self.hits[i]

        def change(**kw):
            for k, v in kw.items():
                setattr(h, k, v)
            h.manual = True
            self.refresh()
        self._menu = menu(self, [
            ("Play", lambda: self.preview(i)), None,
            ("Press", lambda: change(kind="press"), {"checked": h.kind == "press"}),
            ("Key-up", lambda: change(kind="release"), {"checked": h.kind == "release"}), None,
            ("Skip" if h.enabled else "Use again", lambda: change(enabled=not h.enabled)),
            ("Delete", lambda: self.delete(h))])
        self._menu.popup(at)

    def delete(self, h):
        self.hits = [x for x in self.hits if x is not h]
        self.view.selected = None
        self.refresh()

    def edited(self, h):
        self.hits.sort(key=lambda x: x.start)
        self.refresh()
        self.preview(self.hits.index(h))

    def add_clip(self, a, b):
        win = self.analysis.win
        h = slicer.Hit(a * win, b * win, max(self.analysis.db[a:b + 1] or [-120.0]), kind="press", manual=True)
        self.hits.append(h)
        self.edited(h)

    # ---------------- listening ----------------
    def preview(self, i):
        if not 0 <= i < len(self.hits):
            return
        h = self.hits[i]
        was, h.enabled = h.enabled, True
        try:
            p, r = slicer.extract(self.analysis, [h], normalize=self.even, fade_out_ms=self.fade_ms)
        finally:
            h.enabled = was
        clip = (p or r or [None])[0]
        if clip is not None:
            self.app.engine.play_samples(clip, self.analysis.nch, self.analysis.rate, volume=max(0.3, self.app.engine.volume))

    def play_all(self, kind):
        self._queue = [i for i, h in enumerate(self.hits) if h.enabled and h.kind == kind]
        self._play_next()
        self._player.start()

    def _play_next(self):
        if not self._queue:
            self._player.stop()
            return
        i = self._queue.pop(0)
        self.view.selected = i
        self.view.update()
        self.preview(i)

    def create(self):
        name = sounds.unique_pack_name(sounds.safe_pack_name(self.name.text()) or "My keyboard")
        press, release = slicer.extract(self.analysis, self.hits, normalize=self.even, fade_out_ms=self.fade_ms)
        if not press:
            return
        try:
            sounds.save_pack(name, press, release, self.analysis.nch, self.analysis.rate)
        except OSError as e:
            self.app.show_error(e, "Couldn't save the sound", parent=self)
            return
        self.accept()
        self.app.recording_saved(name)
