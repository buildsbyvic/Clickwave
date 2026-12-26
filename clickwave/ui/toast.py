"""Small on-screen message for hotkeys: shows over the game, never takes focus or clicks."""

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from .theme import T, font


class Toast(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._text, self._color = "", None
        self._timer = QTimer(self, singleShot=True, interval=1300)
        self._timer.timeout.connect(self.hide)

    def show_text(self, message, color=None, where="top"):
        self._text, self._color = message, color or T.accent
        w = QFontMetrics(font(16, 600)).horizontalAdvance(message) + 62
        self.resize(w, 48)
        area = QGuiApplication.primaryScreen().availableGeometry()
        x = area.right() - w - 24 if where.endswith("right") else area.center().x() - w // 2
        y = area.bottom() - 48 - 60 if where.startswith("bottom") else area.top() + 40
        self.move(x, y)
        self.show()
        self.raise_()
        self.update()
        self._timer.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.rail))
        p.drawRoundedRect(QRectF(self.rect()), 14, 14)
        p.setBrush(QColor(self._color))
        p.drawEllipse(QRectF(18, 19, 10, 10))
        p.setPen(QColor(T.text))
        p.setFont(font(16, 600))
        p.drawText(QRectF(38, 0, self.width() - 48, 48), Qt.AlignVCenter | Qt.AlignLeft, self._text)
