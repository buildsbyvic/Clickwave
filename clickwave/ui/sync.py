"""The sync test window: tap, save a clip, click your character, get the number for OBS."""

import os
import threading
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import obs, synctest
from ..common import log
from ..inputs import input_label
from .icons import pixmap
from .theme import T
from .widgets import Dialog, button, clear_layout, recolor, text

VIDEOS = "Recordings (*.mkv *.mp4 *.mov *.flv *.ts);;All files (*)"


class Dots(QWidget):
    """One dot per tap."""

    def __init__(self, total):
        super().__init__()
        self.total, self.done = total, 0
        self.setFixedSize(total * 20, 16)
        self.set(0)

    def set(self, done):
        self.done = done
        self.setAccessibleName(f"{min(done, self.total)} of {self.total} taps")
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for i in range(self.total):
            p.setBrush(QColor(T.accent if i < self.done else T.track))
            p.drawEllipse(QRectF(i * 20 + 2, 2, 12, 12))


class Picture(QWidget):
    """A frame of the clip. Click the thing that moves."""
    picked = Signal(float, float)

    def __init__(self, image):
        super().__init__()
        self.image, self.at, self.mouse = image, None, None
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setAccessibleName("A frame of your clip. Click your character.")
        w = 760
        self.setFixedSize(w, max(120, min(520, round(image.height() * w / image.width()))))

    def area(self):
        iw, ih = self.image.width(), self.image.height()
        k = min(self.width() / iw, self.height() / ih)
        return QRectF((self.width() - iw * k) / 2, (self.height() - ih * k) / 2, iw * k, ih * k)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        box = self.area()
        p.drawImage(box, self.image)
        spot = self.at or self.mouse
        if spot:
            side = box.height() * 0.11
            p.setPen(QPen(QColor(0, 0, 0, 170), 5))
            p.drawRect(QRectF(spot.x() - side / 2, spot.y() - side / 2, side, side))
            p.setPen(QPen(QColor(T.accent), 2.4))
            p.drawRect(QRectF(spot.x() - side / 2, spot.y() - side / 2, side, side))

    def mouseMoveEvent(self, e):
        if self.at is None:
            self.mouse = e.position()
            self.update()

    def leaveEvent(self, e):
        self.mouse = None
        self.update()

    def mousePressEvent(self, e):
        box = self.area()
        if self.at is None and e.button() == Qt.LeftButton and box.contains(e.position()):
            self.at = QPointF(e.position())
            self.update()
            self.picked.emit((self.at.x() - box.x()) / box.width(), (self.at.y() - box.y()) / box.height())


class SyncDialog(Dialog):
    def __init__(self, app):
        super().__init__(app.win, "Sync test", 540)
        self.app = app
        self.reader = synctest.Reader()
        self.clip = self.found = None
        self.last_size = None
        self.source = {}
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        self.box.addLayout(self.body)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.look_for_clip)
        self.finished.connect(self.stop)
        if not app.engine.running:
            app.set_running(True, feedback=False)
        app.changed.connect(self.on_changed)
        self.background(self.find_source, self.start)

    # ---------------- plumbing ----------------
    def background(self, work, then):
        """Run work() off the UI thread, then then(result) on it, unless the window was closed."""
        def go():
            try:
                out = work()
            except Exception:
                log.exception("Sync test")
                out = {"error": "failed"}
            self.app.run_ui.emit(lambda: None if self.reader.stopped else then(out))
        threading.Thread(target=go, daemon=True).start()

    def stop(self):
        self.timer.stop()
        try:
            self.app.changed.disconnect(self.on_changed)
        except (RuntimeError, TypeError):
            pass
        self.reader.close()

    def page(self, headline):
        clear_layout(self.body)
        self.dots = self.count = self.wait = None
        self.body.addWidget(text(headline, "head", wrap=True))

    def foot(self, *right, left=()):
        line = QHBoxLayout()
        line.setSpacing(8)
        for w in left:
            line.addWidget(w)
        line.addStretch(1)
        for w in right:
            line.addWidget(w)
        self.body.addSpacing(4)
        self.body.addLayout(line)
        QTimer.singleShot(0, self.fit)

    def fit(self):
        """The steps differ a lot in size: stay centered on the app, and on the screen."""
        if self.reader.stopped:
            return
        self.adjustSize()
        if not self.isVisible():
            return
        size = self.frameGeometry()
        size.moveCenter(self.app.win.frameGeometry().center())
        screen = self.app.win.screen().availableGeometry()
        self.move(max(screen.left(), min(size.left(), screen.right() - size.width())),
                  max(screen.top(), min(size.top(), screen.bottom() - size.height())))

    def find_source(self):
        s = self.app.settings
        names = self.app.capture_names() if s["stream_mode"] == "cable" else None
        return obs.click_source(s["stream_mode"], self.app.cable_name(), names) or {}

    # ---------------- 1: tap and save a clip ----------------
    def start(self, source=None):
        if source is not None:
            self.source = {} if "error" in source else source
        self.clip = self.found = self.last_size = None
        self.since = time.time()
        self.page("Record 10 slow taps")
        key = next(iter(self.app.settings.p("inputs")), None)
        steps = ["In OBS, start recording or the replay buffer.",
                 f"In an empty level, tap {input_label(key) if key else 'your key'} 10 times, about once a second.",
                 "Stop recording, or save the replay."]
        if self.source.get("device_time") is False:
            steps.insert(0, f"In OBS, open '{self.source['name']}' and tick Use Device Timestamps. It keeps the delay "
                            "from changing.")
        for i, step in enumerate(steps, 1):
            line = QHBoxLayout()
            line.setSpacing(10)
            n = text(str(i), "value")
            n.setFixedWidth(14)
            n.setAlignment(Qt.AlignTop | Qt.AlignRight)
            line.addWidget(n)
            step = text(step, wrap=True)
            step.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            line.addWidget(step, 1)
            self.body.addLayout(line)
        self.dots = Dots(synctest.GOOD_TAPS)
        self.body.addSpacing(4)
        self.body.addWidget(self.dots)
        self.wait = text("Waiting for your taps", "muted")
        self.body.addWidget(self.wait)
        self.pick = button("Choose a clip", self.choose, "folder")
        self.pick.setEnabled(False)
        self.foot(button("Cancel", self.reject), left=(self.pick,))
        self.show_taps()
        self.timer.start()

    def taps(self):
        return [t for t in list(self.app.engine.tap_log) if t >= self.since][-60:]

    def on_changed(self, topic):
        if topic == "stats" and self.dots is not None:
            self.show_taps()

    def show_taps(self):
        n = len(self.taps())
        if n == self.dots.done and n:
            return
        self.dots.set(n)
        ready = n >= synctest.MIN_TAPS
        self.pick.setEnabled(ready)
        self.wait.setText("Waiting for your taps" if not n else f"{n} of {synctest.GOOD_TAPS} taps" if n < synctest.GOOD_TAPS
                          else "Got them. Now save the clip, it opens here by itself.")

    def look_for_clip(self):
        taps = self.taps()
        if len(taps) < synctest.MIN_TAPS or self.dots is None:
            return
        path = synctest.latest_clip(os.path.join(obs.obs_dir(), "logs"), taps[synctest.MIN_TAPS - 1])
        try:
            size = (path, os.path.getsize(path)) if path else None
        except OSError:
            size = None
        if size and size[1] and size == self.last_size:      # OBS has stopped writing it
            self.open_clip(path)
        self.last_size = size

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose the clip with your taps", "", VIDEOS)
        if path:
            self.open_clip(path)

    # ---------------- 2: click your character ----------------
    def open_clip(self, path):
        self.timer.stop()
        self.clip, taps = path, self.taps()
        self.page("Finding your taps")
        name = text(os.path.basename(path), "muted", wrap=True)
        self.body.addWidget(name)
        self.foot(button("Cancel", self.reject))
        self.background(lambda: self.reader.run(do="look", clip=path, taps=taps, saved=os.path.getmtime(path)), self.show_picture)

    def show_picture(self, found):
        if "error" in found:
            return self.show_error(found["error"])
        self.found = found
        w, h = found["size"]
        try:
            with open(self.reader.picture, "rb") as f:
                data = f.read()
        except OSError:
            data = b""
        if len(data) != w * h * 3:
            return self.show_error("failed")
        self.image = QImage(data, w, h, w * 3, QImage.Format_RGB888).copy()
        self.pick_spot()

    def pick_spot(self):
        self.page("Click your character")
        pic = Picture(self.image)
        pic.picked.connect(self.compare)
        self.body.addWidget(pic, 0, Qt.AlignHCenter)
        self.wait = text("Or anything else that moves the moment you press.", "muted")
        self.body.addWidget(self.wait)
        self.foot(button("Cancel", self.reject))

    def compare(self, x, y):
        self.wait.setText("Comparing. This can take a few seconds.")
        job = {"do": "measure", "clip": self.clip, "clicks": self.found["clicks"], "spot": [x, y]}
        self.background(lambda: self.reader.run(**job), self.show_result)

    # ---------------- 3: the answer ----------------
    def show_result(self, out):
        if "error" in out:
            return self.show_error(out["error"])
        current = self.source.get("sync")
        new, headline = synctest.advice(out["late"], current or 0)
        log.info("Sync test: %.1f ms late, spread %.1f, %d of %d taps, offset now %s", out["late"], out["spread"], out["taps"],
                 out["of"], current)
        self.page("Result")
        line = QHBoxLayout()
        line.setSpacing(12)
        mark = QLabel()
        mark.setPixmap(pixmap("check" if new is None else "warn", T.ok if new is None else T.warn, 26, 2.0, 2.4))
        line.addWidget(mark)
        line.addWidget(text(headline, "big"), 1)
        self.body.addLayout(line)
        if new is None:
            self.body.addWidget(text("Leave OBS as it is.", "muted"))
        else:
            name = self.source.get("name") or "your Clickwave source"
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(text(f"Sync Offset for '{name}'" if self.source.get("name") else "Sync Offset", wrap=True), 1)
            value = text(f"{current} ms  \u2192  {new} ms" if current else f"{new} ms", "big")
            recolor(value, T.accent)
            row.addWidget(value)
            row.addWidget(button("", lambda: self.copy(new), "copy", "icon", "Copy the number"))
            self.body.addLayout(row)
            self.wait = text("In OBS: the gears icon under the Audio Mixer. Then close OBS and open it again.", "muted", wrap=True)
            self.body.addWidget(self.wait)
            if current is None:
                self.body.addWidget(text(f"This is for an offset of 0. If you have one already, add {new} to it.", "muted", wrap=True))
        self.body.addWidget(text(f"{out['taps']} of {out['of']} taps matched", "muted"))
        self.foot(button("Test again", lambda: self.start()), button("Done", self.accept, kind="primary"),
                  left=(button("Pick another spot", self.pick_spot, kind="flat"),))

    def copy(self, new):
        QGuiApplication.clipboard().setText(str(new))
        self.wait.setText("Copied. In OBS: the gears icon under the Audio Mixer. Then close OBS and open it again.")

    def show_error(self, key):
        title, fix = synctest.MESSAGES.get(key, synctest.MESSAGES["failed"])
        self.page(title)
        self.body.addWidget(text(fix, "muted", wrap=True))
        again = button("Try again", self.pick_spot if key == "no reaction" else lambda: self.start(), kind="primary")
        self.foot(button("Close", self.reject), again)
