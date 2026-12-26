"""Reusable controls, drawn to match the theme."""

import math
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QToolTip, QVBoxLayout, QWidget,
)

from .icons import icon, pixmap
from .theme import T, blend, font


def text(value="", role=None, wrap=False):
    lab = QLabel(value)
    lab.setTextFormat(Qt.PlainText)
    if role:
        lab.setProperty("role", role)
    lab.setWordWrap(wrap)
    return lab


def recolor(label, color):
    label.setStyleSheet(f"color: {color};" if color else "")


def button(label="", on_click=None, icon_name=None, kind=None, tip=None):
    b = QPushButton(f" {label}" if icon_name and label else label)
    b.setCursor(Qt.PointingHandCursor)
    # Tab reaches it, but a click never leaves focus behind: the keys you play with must not press it.
    b.setFocusPolicy(Qt.TabFocus)
    b.setAutoDefault(False)
    if kind:
        b.setProperty("kind", kind)
    if icon_name:
        b.setIcon(icon(icon_name, T.on_accent if kind == "primary" else (T.bad if kind == "danger" else T.text), 16))
        b.setIconSize(QSize(16, 16))
    if tip:
        b.setToolTip(tip)
        b.setAccessibleName(tip)
    if on_click:
        b.clicked.connect(lambda *_: on_click())
    return b


def set_kind(b, kind):
    if b.property("kind") != kind:
        b.setProperty("kind", kind)
        b.style().unpolish(b)
        b.style().polish(b)


class Help(QLabel):
    """A small ? that explains a setting only when you ask."""

    def __init__(self, tip):
        super().__init__()
        self.setPixmap(pixmap("help", T.faint, 15, 2.0))
        self.setToolTip(f"<div style='max-width:260px'>{tip}</div>")
        self.setAccessibleName(tip)

    def mousePressEvent(self, e):
        QToolTip.showText(e.globalPosition().toPoint(), self.toolTip(), self)


class Card(QFrame):
    def __init__(self, title=None, name="card", margin=16, spacing=12):
        super().__init__()
        self.setObjectName(name)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(margin, margin - 2, margin, margin)
        self.box.setSpacing(spacing)
        self.head = None
        if title is not None:
            self.head = QHBoxLayout()
            self.head.setSpacing(8)
            self.title = text(title, "head")
            self.head.addWidget(self.title)
            self.head.addStretch(1)
            self.box.addLayout(self.head)

    def row(self, label, control=None, help=None):
        line = QHBoxLayout()
        line.setSpacing(6)
        lab = text(label)
        line.addWidget(lab)
        if help:
            line.addWidget(Help(help))
        line.addStretch(1)
        if control is not None:
            if hasattr(control, "setAccessibleName") and not control.accessibleName():
                control.setAccessibleName(label)
            line.addWidget(control)
        self.box.addLayout(line)
        return lab


PAGE_WIDTH = 1120                # past this, a switch ends up too far from its label


def side_margin(width):
    return max(20, (width - PAGE_WIDTH) // 2)


class Page(QScrollArea):
    """A scrolling page. Its content lives in self.col."""

    def __init__(self):
        super().__init__()
        self.setObjectName("page_view")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        body = QWidget()
        body.setObjectName("page")
        self.col = QVBoxLayout(body)
        self.col.setContentsMargins(20, 4, 14, 20)
        self.col.setSpacing(12)
        self.setWidget(body)
        self.viewport().setAutoFillBackground(False)

    def resizeEvent(self, e):
        side = side_margin(self.width())
        self.col.setContentsMargins(side, 4, side if side > 20 else 14, 20)
        super().resizeEvent(e)


class Toggle(QAbstractButton):
    def __init__(self, on=False, changed=None):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(on)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self._pos = float(on)
        self._anim = QVariantAnimation(self, duration=110)
        self._anim.valueChanged.connect(self._step)
        self.toggled.connect(self._slide)
        if changed:
            self.clicked.connect(lambda v: changed(v))

    def sizeHint(self):
        return QSize(42, 24)

    def _slide(self, on):
        if not self.isVisible():
            self._pos = float(on)
            return
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(float(on))
        self._anim.start()

    def _step(self, v):
        self._pos = v
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 2, 40, 20)
        p.setPen(QPen(QColor(T.text), 2) if self.hasFocus() else Qt.NoPen)
        p.setBrush(QColor(blend(T.track, T.accent, self._pos)))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(blend(T.text if T.dark else "#ffffff", T.on_accent, self._pos)))
        p.drawEllipse(QPointF(11 + 20 * self._pos, 12), 7, 7)


class Slider(QWidget):
    """Label, value and track in one. Double-click goes back to the default; the wheel is left to the page."""
    changed = Signal(int)

    def __init__(self, label, lo, hi, value, default=None, fmt="{}%", on_change=None, center=None, help=None, ends=None):
        super().__init__()
        self.label, self.lo, self.hi, self.default = label, lo, hi, default
        self.fmt = fmt if callable(fmt) else fmt.format
        self.center = center          # where the fill starts from (None = the left end)
        self.ends = ends              # optional (left, right) captions
        self._v = max(lo, min(hi, value))
        self._drag = False
        self.setMinimumWidth(150)
        self.setFixedHeight(56 if ends else 44)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(label)
        self.setMouseTracking(True)
        if help:
            self.setToolTip(f"<div style='max-width:260px'>{help}</div>")
        if on_change:
            self.changed.connect(on_change)

    def value(self):
        return self._v

    def set(self, v):
        v = max(self.lo, min(self.hi, int(v)))
        if v != self._v:
            self._v = v
            self.update()

    def _user(self, v):
        v = max(self.lo, min(self.hi, int(round(v))))
        if v != self._v:
            self._v = v
            self.update()
            self.changed.emit(v)

    def _x(self, v):
        return 8 + (self.width() - 16) * (v - self.lo) / (self.hi - self.lo)

    def _from_x(self, x):
        v = self.lo + (x - 8) / max(1, self.width() - 16) * (self.hi - self.lo)
        for stop in (self.default, self.center):          # gentle detents
            if stop is not None and abs(self._x(stop) - x) < 6:
                return stop
        return v

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() > 18:
            self._drag = True
            self._user(self._from_x(e.position().x()))

    def mouseMoveEvent(self, e):
        if self._drag:
            self._user(self._from_x(e.position().x()))

    def mouseReleaseEvent(self, e):
        self._drag = False

    def mouseDoubleClickEvent(self, e):
        if self.default is not None:
            self._drag = False
            self._user(self.default)

    def wheelEvent(self, e):
        e.ignore()

    def keyPressEvent(self, e):
        step = max(1, (self.hi - self.lo) // 40)
        moves = {Qt.Key_Left: -step, Qt.Key_Down: -step, Qt.Key_Right: step, Qt.Key_Up: step,
                 Qt.Key_PageDown: -step * 5, Qt.Key_PageUp: step * 5}
        if e.key() in moves:
            self._user(self._v + moves[e.key()])
        elif e.key() == Qt.Key_Home:
            self._user(self.lo)
        elif e.key() == Qt.Key_End:
            self._user(self.hi)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        dim = not self.isEnabled()
        p.setFont(font(13))
        p.setPen(QColor(T.faint if dim else T.text))
        p.drawText(QRectF(1, 0, w - 2, 20), Qt.AlignLeft | Qt.AlignVCenter, self.label)
        p.setFont(font(13, 600))
        p.setPen(QColor(T.faint if dim else T.muted))
        p.drawText(QRectF(0, 0, w - 1, 20), Qt.AlignRight | Qt.AlignVCenter, self.fmt(self._v))
        y = 32
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.track))
        p.drawRoundedRect(QRectF(1, y - 3, w - 2, 6), 3, 3)
        a, b = sorted((self._x(self.lo if self.center is None else self.center), self._x(self._v)))
        if self.center is None:
            a = 1
        p.setBrush(QColor(T.track if dim else T.accent))
        if b - a > 1:
            p.drawRoundedRect(QRectF(a, y - 3, b - a, 6), 3, 3)
        if self.center is not None:
            p.setBrush(QColor(T.faint))
            p.drawRoundedRect(QRectF(self._x(self.center) - 1, y - 6, 2, 12), 1, 1)
        x = self._x(self._v)
        p.setBrush(QColor(T.card))
        p.setPen(QPen(QColor(T.text if self.hasFocus() else (T.faint if dim else T.accent)), 3))
        p.drawEllipse(QPointF(x, y), 6.5, 6.5)
        if self.ends:
            p.setFont(font(12))
            p.setPen(QColor(T.faint))
            p.drawText(QRectF(1, 40, w - 2, 16), Qt.AlignLeft | Qt.AlignVCenter, self.ends[0])
            p.drawText(QRectF(1, 40, w - 2, 16), Qt.AlignRight | Qt.AlignVCenter, self.ends[1])


class Select(QComboBox):
    """Dropdown of (value, label). The wheel never changes it by accident."""

    def __init__(self, options=(), value=None, on_change=None, width=None):
        super().__init__()
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)
        self.setMaxVisibleItems(16)
        self.view().setTextElideMode(Qt.ElideRight)
        if width:
            self.setFixedWidth(width)
        self._on_change = on_change
        self.set(value, options)
        self.activated.connect(lambda i: self._on_change and self._on_change(self.itemData(i)[0]))

    def set(self, value, options=None, missing=None):
        if options is not None:
            self.clear()
            for v, label in options:
                self.addItem(label, (v,))          # boxed, so None is a normal value
        for i in range(self.count()):
            if self.itemData(i)[0] == value:
                self.setCurrentIndex(i)
                return
        if missing:
            self.insertItem(0, missing, (value,))
            self.setCurrentIndex(0)

    def showPopup(self):
        widest = max((self.fontMetrics().horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        self.view().setMinimumWidth(min(460, max(self.width(), widest + 48)))
        super().showPopup()

    def wheelEvent(self, e):
        e.ignore()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.drawPixmap(self.width() - 25, (self.height() - 14) // 2, pixmap("down", T.muted, 14, 2.0))


class FlowLayout(QLayout):
    """Left-to-right, wrapping."""

    def __init__(self, parent=None, gap=8):
        super().__init__(parent)
        self._items, self._gap = [], gap
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._place(w, None)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect.width(), rect)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        return size

    def _place(self, width, rect):
        x = y = row = 0
        for it in self._items:
            hint = it.sizeHint()
            if x and x + hint.width() > width:
                x, y, row = 0, y + row + self._gap, 0
            if rect is not None:
                it.setGeometry(QRectF(rect.x() + x, rect.y() + y, min(hint.width(), width), hint.height()).toRect())
            x += hint.width() + self._gap
            row = max(row, hint.height())
        return y + row


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


class Chip(QFrame):
    """A name with an x."""

    def __init__(self, label, on_remove=None, tip="Remove"):
        super().__init__()
        self.setObjectName("chip")
        self.setStyleSheet(f"#chip {{ background: {T.raised}; border-radius: 8px; }}")
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 2, 4 if on_remove else 12, 2)
        line.setSpacing(4)
        line.addWidget(text(label))
        if on_remove:
            line.addWidget(button("", on_remove, "close", "iconflat", tip))
        else:
            self.setMinimumHeight(34)


class Keycap(QAbstractButton):
    """A real-looking key: sinks and lights up while the key is held."""

    def __init__(self, label, wide=False, plus=False, marked=False):
        super().__init__()
        self.label, self.plus, self.marked = label, plus, marked
        self.down = False
        self.listening = False
        self.setCheckable(not plus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName("Add a key" if plus else label)
        w = QFontMetrics(font(17, 600)).horizontalAdvance(label) + 34
        self.setFixedSize(max(66, w), 66)

    def set_down(self, down):
        if down != self.down:
            self.down = down
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        r = QRectF(2, 2, w - 4, h - 4)
        if self.plus:
            hot = self.listening or self.underMouse()
            p.setPen(QPen(QColor(T.accent if hot else T.faint), 1.5, Qt.DashLine))
            p.setBrush(QColor(T.accent_soft) if self.listening else Qt.NoBrush)
            p.drawRoundedRect(r, 12, 12)
            if self.listening:
                p.setFont(font(13, 600))
                p.setPen(QColor(T.accent))
                p.drawText(r, Qt.AlignCenter, self.label)
            else:
                p.drawPixmap(int(w / 2 - 10), int(h / 2 - 10), pixmap("add", T.accent if hot else T.muted, 20, 2.0))
            return
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.cap_side))
        p.drawRoundedRect(r, 12, 12)
        top = QRectF(r.x(), r.y() + (4 if self.down else 0), r.width(), r.height() - 6)
        face = T.accent if self.down else (blend(T.cap, T.text, 0.06) if self.underMouse() else T.cap)
        p.setBrush(QColor(face))
        p.drawRoundedRect(top, 11, 11)
        if self.isChecked() or self.hasFocus():
            p.setPen(QPen(QColor(T.accent if self.isChecked() else T.text), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(top.adjusted(1, 1, -1, -1), 10, 10)
        p.setFont(font(17, 600))
        p.setPen(QColor(T.on_accent if self.down else T.text))
        p.drawText(top, Qt.AlignCenter, self.label)
        if self.marked and not self.down:            # has its own sound, level or side
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.accent))
            p.drawEllipse(QPointF(top.right() - 11, top.top() + 11), 3, 3)


class Wave(QWidget):
    """Live waveform: every click you make, drawn as it plays. Only animates while something is moving."""
    SPAN = 2.4

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(132)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._clips = []
        self.message = None          # (big, small) shown in the middle
        self.live = False
        self._timer = QTimer(self, interval=16)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._frame)

    def push(self, outline, gain, at):
        self._clips.append((at, outline, gain))
        if len(self._clips) > 160:
            del self._clips[:40]
        if self.isVisible() and not self._timer.isActive():
            self._timer.start()

    def _frame(self):
        now = time.perf_counter()
        self._clips = [c for c in self._clips if now - c[0] < self.SPAN + 0.2]
        if not self._clips or not self.isVisible():
            self._timer.stop()
        self.update()

    def say(self, big=None, small=""):
        msg = (big, small) if big else None
        if msg != self.message:
            self.message = msg
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.well))
        p.drawRoundedRect(QRectF(0, 0, w, h), 10, 10)
        now, mid = time.perf_counter(), h / 2
        step, n = 5, int((w - 24) / 5)
        levels = [0.0] * n
        per = self.SPAN / n
        for at, outline, gain in self._clips:
            first = n - 1 - int((now - at) / per)
            k = max(1, len(outline))
            # one click is a few bars wide: a tall one and its ring
            for j in range(4):
                i = first + j
                if 0 <= i < n:
                    seg = outline[int(k * j / 4):max(int(k * j / 4) + 1, int(k * (j + 1) / 4))]
                    levels[i] = max(levels[i], (max(seg) if seg else 0.0) * gain)
        quiet, loud = QColor(T.track), QColor(T.accent)
        for i, v in enumerate(levels):
            x = 12 + i * step
            if v <= 0.002:
                p.setBrush(quiet)
                p.drawRoundedRect(QRectF(x, mid - 1.5, 3, 3), 1.5, 1.5)
            else:
                y = max(3.0, min(1.0, v ** 0.6 * 1.05) * (h / 2 - 12))
                p.setBrush(loud)
                p.drawRoundedRect(QRectF(x, mid - y, 3, 2 * y), 1.5, 1.5)
        if self.message:
            veil = QColor(T.well)
            veil.setAlpha(205)
            p.setBrush(veil)
            p.drawRoundedRect(QRectF(0, 0, w, h), 10, 10)
            big, small = self.message
            p.setPen(QColor(T.text))
            p.setFont(font(22, 600))
            p.drawText(QRectF(0, 0, w, h - (26 if small else 0)), Qt.AlignCenter, big)
            if small:
                p.setFont(font(13))
                p.setPen(QColor(T.muted))
                p.drawText(QRectF(0, mid + 8, w, 24), Qt.AlignCenter, small)


class Outline(QWidget):
    """Tiny still waveform on a sound card."""

    def __init__(self, points, color):
        super().__init__()
        self.points, self.color = points, color
        self.setFixedHeight(30)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, _):
        if not self.points:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.color))
        n = max(1, (self.width() + 2) // 5)
        top = max(self.points) or 1
        for i in range(n):
            a = int(i * len(self.points) / n)
            v = max(self.points[a:max(a + 1, int((i + 1) * len(self.points) / n))] or [0]) / top
            y = max(1.5, v ** 0.6 * 14)
            p.drawRoundedRect(QRectF(i * 5, 15 - y, 3, 2 * y), 1.5, 1.5)


class NavButton(QAbstractButton):
    def __init__(self, icon_name, label):
        super().__init__()
        self.icon_name, self.label = icon_name, label
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(label)
        self.setFixedSize(76, 62)
        self.dot = None

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        if on or self.underMouse() or self.hasFocus():
            p.setPen(QPen(QColor(T.accent), 2) if self.hasFocus() else Qt.NoPen)
            p.setBrush(QColor(T.accent_soft if on else T.raised))
            p.drawRoundedRect(QRectF(7, 3, 62, 56), 11, 11)
        color = T.accent if on else T.muted
        p.drawPixmap(28, 11, pixmap(self.icon_name, color, 20, self.devicePixelRatioF()))
        p.setFont(font(12, 600 if on else 400))
        p.setPen(QColor(T.text if on else T.muted))
        p.drawText(QRectF(0, 34, 76, 20), Qt.AlignCenter, self.label)
        if self.dot:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self.dot))
            p.drawEllipse(QPointF(54, 13), 4, 4)


class Swatches(QWidget):
    def __init__(self, colors, value, on_pick):
        super().__init__()
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        for name, color in colors:
            b = QPushButton()
            b.setFocusPolicy(Qt.TabFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setAccessibleName(name)
            b.setToolTip(name.title())
            ring = T.text if name == value else color
            b.setStyleSheet(f"QPushButton {{ background: {color}; border: 3px solid {ring}; border-radius: 12px; padding: 0;"
                            f" min-width: 18px; max-width: 18px; min-height: 18px; max-height: 18px; }}")
            b.clicked.connect(lambda _=False, n=name: on_pick(n))
            line.addWidget(b)


class Graph(QWidget):
    """CPS over one session. Hover for the value."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(140)
        self.setMouseTracking(True)
        self.points, self.step, self._hover = [], 1, None

    def set(self, points, step):
        self.points, self.step, self._hover = list(points), step, None
        self.update()

    def mouseMoveEvent(self, e):
        self._hover = e.position().x()
        self.update()

    def leaveEvent(self, e):
        self._hover = None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pts = self.points
        w, h = self.width(), self.height()
        left, base, top = 26, h - 20, 10
        if len(pts) < 2:
            p.setPen(QColor(T.muted))
            p.drawText(self.rect(), Qt.AlignCenter, "Too short to graph")
            return
        hi = max(4, max(pts))
        tick = next(t for t in (2, 5, 10, 20, 50, 100, 200, 1000) if hi / t <= 4)
        hi = math.ceil(hi / tick) * tick
        p.setFont(font(12))
        for v in range(0, hi + 1, tick):
            y = base - (base - top) * v / hi
            p.setPen(QPen(QColor(T.line), 1))
            p.drawLine(QPointF(left, y), QPointF(w, y))
            p.setPen(QColor(T.faint))
            p.drawText(QRectF(0, y - 9, left - 6, 18), Qt.AlignRight | Qt.AlignVCenter, str(v))

        def at(i):
            return QPointF(left + (w - left - 2) * i / (len(pts) - 1), base - (base - top) * pts[i] / hi)
        path = QPainterPath(at(0))
        for i in range(1, len(pts)):
            path.lineTo(at(i))
        area = QPainterPath(path)
        area.lineTo(w - 2, base)
        area.lineTo(left, base)
        grad = QLinearGradient(0, top, 0, base)
        c = QColor(T.accent)
        c.setAlpha(90)
        grad.setColorAt(0, c)
        c.setAlpha(5)
        grad.setColorAt(1, c)
        p.fillPath(area, grad)
        p.setPen(QPen(QColor(T.accent), 2))
        p.drawPath(path)
        total = round(len(pts) * self.step)
        p.setPen(QColor(T.faint))
        p.drawText(QRectF(left, h - 17, 80, 17), Qt.AlignLeft, "0:00")
        p.drawText(QRectF(w - 82, h - 17, 80, 17), Qt.AlignRight, f"{total // 60}:{total % 60:02d}")
        if self._hover is not None and self._hover >= left:
            i = max(0, min(len(pts) - 1, round((self._hover - left) / max(1, w - left - 2) * (len(pts) - 1))))
            q = at(i)
            p.setBrush(QColor(T.text))
            p.setPen(Qt.NoPen)
            p.drawEllipse(q, 4, 4)
            sec = round(i * self.step)
            label = f"{pts[i]} CPS at {sec // 60}:{sec % 60:02d}"
            tw = p.fontMetrics().horizontalAdvance(label) + 14
            x = max(left, min(w - tw, q.x() - tw / 2))
            y = q.y() - 30 if q.y() > 40 else q.y() + 10
            p.setBrush(QColor(T.raised))
            p.drawRoundedRect(QRectF(x, y, tw, 22), 6, 6)
            p.setPen(QColor(T.text))
            p.drawText(QRectF(x, y, tw, 22), Qt.AlignCenter, label)


class Bars(QWidget):
    """Clicks per day."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(120)
        self.setMouseTracking(True)
        self.data, self._hover = [], None

    def set(self, data):
        self.data = data
        self.update()

    def mouseMoveEvent(self, e):
        i = int(e.position().x() / max(1, self.width()) * len(self.data)) if self.data else None
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = None
        self.update()

    def paintEvent(self, _):
        if not self.data:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n, w, base = len(self.data), self.width(), self.height() - 20
        top = max((v for _, v in self.data), default=0) or 1
        slot = w / n
        p.setFont(font(12))
        for i, (day, v) in enumerate(self.data):
            x = i * slot
            bh = (base - 20) * v / top
            hot = i == self._hover or i == n - 1
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.accent if v and hot else (blend(T.card, T.accent, 0.55) if v else T.track)))
            p.drawRoundedRect(QRectF(x + slot * 0.18, base - max(3, bh), slot * 0.64, max(3, bh)), 3, 3)
            p.setPen(QColor(T.text if hot else T.faint))
            p.drawText(QRectF(x, base + 3, slot, 17), Qt.AlignCenter, "MTWTFSS"[day.tm_wday])
            if v and hot:
                p.drawText(QRectF(x - 30, base - bh - 19, slot + 60, 17), Qt.AlignCenter, f"{v:,}")


# ============================================================
# Menus and dialogs
# ============================================================

def menu(parent, items):
    """items: None = separator, or (label, function, {enabled, checked})."""
    m = QMenu(parent)
    for it in items:
        if it is None:
            m.addSeparator()
            continue
        label, fn, *rest = it
        opt = rest[0] if rest else {}
        act = m.addAction(label.replace("&", "&&"))
        act.setEnabled(opt.get("enabled", True) and fn is not None)
        if opt.get("checked"):
            act.setIcon(icon("check", T.accent, 16))
        if fn:
            act.triggered.connect(lambda _=False, f=fn: f())
    m.aboutToHide.connect(m.deleteLater)
    return m


def drop_menu(anchor, items, right=False):
    m = menu(anchor, items)
    at = anchor.mapToGlobal(anchor.rect().bottomRight() if right else anchor.rect().bottomLeft())
    if right:
        at.setX(at.x() - m.sizeHint().width())
    m.popup(at)
    return m


class Dialog(QDialog):
    def __init__(self, parent, title, width=420):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMinimumWidth(width)
        self.setFocusPolicy(Qt.ClickFocus)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(20, 18, 20, 18)
        self.box.setSpacing(12)

    def showEvent(self, e):
        super().showEvent(e)
        paint_title_bar(self)
        self.setFocus()             # not on the first button, which would look pre-selected

    def buttons(self, *widgets, left=()):
        line = QHBoxLayout()
        line.setSpacing(8)
        for w in left:
            line.addWidget(w)
        line.addStretch(1)
        for w in widgets:
            line.addWidget(w)
        self.box.addLayout(line)

    def present(self):
        self.open()
        return self


def paint_title_bar(window):
    try:
        from ..winutil import style_title_bar
        style_title_bar(int(window.winId()), T.dark, T.rail, T.text)
    except (ImportError, AttributeError, OSError):
        pass


def ask_name(parent, title, initial, on_ok, validate=None, ok="Save", hint=None):
    d = Dialog(parent, title, 380)
    if hint:
        d.box.addWidget(text(hint, "muted", wrap=True))
    edit = QLineEdit(initial)
    edit.setAccessibleName(title)
    d.box.addWidget(edit)
    problem = text("")
    recolor(problem, T.bad)
    problem.hide()
    d.box.addWidget(problem)
    go = button(ok, None, kind="primary")

    def check():
        msg = validate(edit.text().strip()) if validate else (None if edit.text().strip() else "Give it a name")
        go.setEnabled(not msg)
        problem.setText(msg or "")
        problem.setVisible(bool(msg))
        return not msg

    def accept():
        if check():
            value = edit.text().strip()
            d.accept()
            on_ok(value)
    edit.textChanged.connect(lambda _: check())
    edit.returnPressed.connect(accept)
    go.clicked.connect(lambda *_: accept())
    d.buttons(button("Cancel", d.reject), go)
    check()
    edit.selectAll()
    d.present()
    edit.setFocus()
    return d


def confirm(parent, title, message, on_ok, ok="Delete", danger=True):
    d = Dialog(parent, title, 380)
    d.box.addWidget(text(message, wrap=True))
    go = button(ok, lambda: (d.accept(), on_ok()), kind="danger" if danger else "primary")
    d.buttons(button("Cancel", d.reject), go)
    return d.present()


def show_message(parent, title, message, fix="", link=None):
    """link: (label, function)"""
    d = Dialog(parent, title, 420)
    d.box.addWidget(text(message, wrap=True))
    if fix:
        d.box.addWidget(text(fix, "muted", wrap=True))
    left = (button(link[0], link[1], "open"),) if link else ()
    d.buttons(button("OK", d.accept, kind="primary"), left=left)
    return d.present()


class Clickable(QFrame):
    """A card you can click anywhere on."""
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit()
        else:
            super().keyPressEvent(e)

    def event(self, e):
        if e.type() in (QEvent.Enter, QEvent.Leave, QEvent.FocusIn, QEvent.FocusOut):
            self.update()
        return super().event(e)
