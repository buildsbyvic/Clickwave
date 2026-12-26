"""History: every session, how fast, on which keys."""

import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..history import average_cps, duration_text
from ..inputs import input_label
from .theme import T, blend
from .widgets import Bars, Card, Clickable, Graph, Page, button, clear_layout, confirm, drop_menu, text

SHOWN = 40


def when(ts):
    t, now = time.localtime(ts), time.localtime()
    clock = time.strftime("%I:%M %p", t).lstrip("0")
    days = (time.mktime(now[:3] + (12, 0, 0, 0, 0, -1)) - time.mktime(t[:3] + (12, 0, 0, 0, 0, -1))) / 86400
    if round(days) == 0:
        return f"Today, {clock}"
    if round(days) == 1:
        return f"Yesterday, {clock}"
    return time.strftime("%b ", t) + f"{t.tm_mday}, {clock}"


class SessionRow(Clickable):
    def __init__(self, s, selected):
        super().__init__()
        self.selected = selected
        self.setFixedHeight(52)
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 4, 12, 4)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(text(when(s["start"])))
        words.addWidget(text(f"{duration_text(s['active'])}, {s['profile']}", "muted"))
        line.addLayout(words, 1)
        line.addWidget(text(f"{s['clicks']:,}", "value"))
        self.setAccessibleName(f"{when(s['start'])}, {s['clicks']} clicks")

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.selected or self.underMouse() or self.hasFocus():
            p.setPen(QPen(QColor(T.accent), 2) if self.hasFocus() else Qt.NoPen)
            p.setBrush(QColor(T.accent_soft if self.selected else T.raised))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)


class KeyBars(QWidget):
    """Clicks per key in one session."""

    def __init__(self, keys):
        super().__init__()
        self.rows = sorted(keys.items(), key=lambda kv: -kv[1])[:8]
        self.setFixedHeight(28 * len(self.rows))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        top = max((v for _, v in self.rows), default=1)
        total = sum(v for _, v in self.rows) or 1
        w = self.width()
        for i, (ident, v) in enumerate(self.rows):
            y = i * 28
            p.setPen(QColor(T.text))
            p.drawText(QRectF(0, y, 84, 24), Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(input_label(ident), Qt.ElideRight, 82))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(blend(T.card, T.accent, 0.75)))
            p.drawRoundedRect(QRectF(90, y + 5, max(4, (w - 210) * v / top), 14), 4, 4)
            p.setPen(QColor(T.muted))
            p.drawText(QRectF(w - 116, y, 116, 24), Qt.AlignVCenter | Qt.AlignRight, f"{v:,}  ({v * 100 / total:.0f}%)")


class HistoryPage(Page):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.pick = None            # start time of the selected session
        self.stale = True

    def shown(self):
        self.build()

    def build(self):
        self.stale = False
        clear_layout(self.col)
        app, h = self.app, self.app.history
        sessions = h.all()
        if not sessions:
            self.col.addStretch(1)
            msg = text("No sessions yet", "head")
            msg.setAlignment(Qt.AlignCenter)
            self.col.addWidget(msg)
            sub = text("Press Start and play. Your first one shows up here when you stop.", "muted")
            sub.setAlignment(Qt.AlignCenter)
            self.col.addWidget(sub)
            self.col.addStretch(2)
            return

        days = h.daily(14)
        top = Card()
        line = QHBoxLayout()
        line.setSpacing(28)
        figures = QVBoxLayout()
        figures.setSpacing(6)
        best = max(sessions, key=lambda s: s["peak"])
        for value, name in ((f"{days[-1][1]:,}", "clicks today"),
                            (f"{max(best['peak'], app.settings['best_cps'])}", "best CPS")):
            cell = QVBoxLayout()
            cell.setSpacing(0)
            cell.addWidget(text(value, "big"))
            cell.addWidget(text(name, "muted"))
            figures.addLayout(cell)
        figures.addStretch(1)
        line.addLayout(figures)
        right = QVBoxLayout()
        right.addWidget(text("Last 14 days", "muted"))
        bars = Bars()
        bars.set(days)
        right.addWidget(bars)
        line.addLayout(right, 1)
        top.box.addLayout(line)
        self.col.addWidget(top)

        body = QHBoxLayout()
        body.setSpacing(12)
        listing = Card("Sessions", spacing=2)
        listing.setFixedWidth(280)
        more = button("", None, "more", "iconflat", "History options")
        more.clicked.connect(lambda *_: drop_menu(more, [("Delete all history", self.clear_all)], right=True))
        listing.head.addWidget(more)
        chosen = next((s for s in sessions if s["start"] == self.pick), sessions[0])
        for s in sessions[:SHOWN]:
            row = SessionRow(s, s is chosen)
            row.clicked.connect(lambda s=s: self.choose(s))
            listing.box.addWidget(row)
        listing.box.addStretch(1)
        body.addWidget(listing, 0, Qt.AlignTop)
        body.addWidget(self.detail(chosen), 1, Qt.AlignTop)
        self.col.addLayout(body)
        self.col.addStretch(1)

    def detail(self, s):
        card = Card(when(s["start"]))
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        if s is not self.app.history.current:
            card.head.addWidget(button("", lambda: self.delete(s), "trash", "iconflat", "Delete this session"))
        line = QHBoxLayout()
        for value, name in ((f"{s['clicks']:,}", "clicks"), (str(s["peak"]), "peak CPS"),
                            (f"{average_cps(s):.1f}", "usual CPS"), (duration_text(s["active"]), "listening")):
            cell = QVBoxLayout()
            cell.setSpacing(0)
            cell.addWidget(text(value, "head"))
            cell.addWidget(text(name, "muted"))
            line.addLayout(cell, 1)
        card.box.addLayout(line)
        g = Graph()
        g.set(s["cps"], max(s["step"], s["active"] / max(1, len(s["cps"]))))
        card.box.addWidget(g)
        card.box.addWidget(KeyBars(s["keys"]))
        return card

    def choose(self, s):
        self.pick = s["start"]
        self.keep_scroll()

    def keep_scroll(self):
        y = self.verticalScrollBar().value()
        self.build()
        self.widget().adjustSize()
        self.verticalScrollBar().setValue(y)

    def delete(self, s):
        self.app.history.remove(s)
        self.keep_scroll()

    def clear_all(self):
        confirm(self.app.win, "Delete all history", "Delete every saved session? This can't be undone. "
                                                    "Your all-time click count stays.",
                lambda: (self.app.history.clear(), self.build()))

    def on_changed(self, topic):
        if topic == "history" and self.isVisible():
            self.build()
