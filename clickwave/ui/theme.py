"""Colors, fonts and the application style sheet."""

from PySide6.QtGui import QFont, QFontDatabase

# name -> (on dark, on light, on the stream overlay)
ACCENTS = {
    "violet": ("#a59dff", "#5a4fe0", "#7b6cff"),
    "blue": ("#7ab8ff", "#2265d8", "#3b82f6"),
    "cyan": ("#63d5e4", "#0b7a8f", "#06b6d4"),
    "green": ("#74db9c", "#177a45", "#22c55e"),
    "yellow": ("#ffd866", "#8a6100", "#eab308"),
    "orange": ("#ffb070", "#b84a0c", "#f97316"),
    "pink": ("#ff94c4", "#c2246f", "#ec4899"),
    "red": ("#ff8d8d", "#c8323a", "#ef4444"),
}

_PALETTES = {
    "dark": dict(
        bg="#17171c", rail="#111115", card="#1f1f26", raised="#2a2a34", hover="#343440", well="#0f0f13",
        line="#30303b", text="#ececf2", muted="#a6a5b7", faint="#85849a", track="#34343f",
        ok="#74db9c", warn="#ffcf6b", bad="#ff8d8d", cap="#33333f", cap_side="#0c0c10", on_accent="#121217",
    ),
    "light": dict(
        bg="#f0eff5", rail="#e4e3ec", card="#fbfbfe", raised="#e9e8f0", hover="#dddce7", well="#e4e3ec",
        line="#d8d7e2", text="#1b1b22", muted="#565567", faint="#6b6a7d", track="#d4d3df",
        ok="#177a45", warn="#8a6100", bad="#c8323a", cap="#ffffff", cap_side="#bdbbca", on_accent="#ffffff",
    ),
}


class T:
    """Current colors (class attributes, swapped by apply_theme)."""
    dark = True


def apply_theme(theme="dark", accent="violet"):
    for key, value in _PALETTES.get(theme, _PALETTES["dark"]).items():
        setattr(T, key, value)
    T.dark = theme != "light"
    on_dark, on_light, stream = ACCENTS.get(accent, ACCENTS["violet"])
    T.accent = on_dark if T.dark else on_light
    T.stream_accent = stream
    T.accent_soft = blend(T.card, T.accent, 0.16)


def blend(c1, c2, t):
    """Mix two #rrggbb colors; t=0 -> c1, t=1 -> c2."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{int(x + (y - x) * t):02x}" for x, y in zip(a, b))


apply_theme()
_family = ["Segoe UI"]


def init_fonts(app):
    families = set(QFontDatabase.families())
    for name in ("Segoe UI Variable Text", "Segoe UI", "Open Sans"):
        if name in families:
            _family[0] = name
            break
    app.setFont(font(13))


def font(px, weight=400):
    f = QFont(_family[0])
    f.setPixelSize(px)
    f.setWeight(QFont.Weight(weight))
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def style_sheet():
    t = T
    return f"""
    QWidget {{ color: {t.text}; font-family: "{_family[0]}"; font-size: 13px; }}
    #window, QDialog {{ background: {t.bg}; }}
    #rail {{ background: {t.rail}; }}
    #page, #page_view, QScrollArea {{ background: transparent; border: 0; }}
    #card {{ background: {t.card}; border-radius: 12px; }}
    #note {{ background: {t.accent_soft}; border-radius: 12px; }}
    QLabel {{ background: transparent; }}
    QLabel[role="title"] {{ font-size: 20px; font-weight: 600; }}
    QLabel[role="head"] {{ font-size: 15px; font-weight: 600; }}
    QLabel[role="big"] {{ font-size: 24px; font-weight: 600; }}
    QLabel[role="muted"] {{ color: {t.muted}; }}
    QLabel[role="value"] {{ color: {t.muted}; font-weight: 600; }}
    QPushButton {{ background: {t.raised}; border: 0; border-radius: 8px; padding: 0 14px; min-height: 34px;
        font-weight: 600; }}
    QPushButton:hover {{ background: {t.hover}; }}
    QPushButton:pressed {{ background: {t.line}; }}
    QPushButton:disabled {{ color: {t.faint}; }}
    QPushButton:focus {{ border: 2px solid {t.accent}; padding: 0 12px; }}
    QPushButton[kind="primary"] {{ background: {t.accent}; color: {t.on_accent}; }}
    QPushButton[kind="primary"]:hover {{ background: {blend(t.accent, t.text, 0.18)}; }}
    QPushButton[kind="primary"]:disabled {{ background: {t.raised}; color: {t.faint}; }}
    QPushButton[kind="danger"] {{ color: {t.bad}; }}
    QPushButton[kind="flat"] {{ background: transparent; color: {t.muted}; padding: 0 8px; }}
    QPushButton[kind="flat"]:hover {{ color: {t.text}; background: {t.raised}; }}
    QPushButton[kind="icon"] {{ padding: 0; min-width: 34px; max-width: 34px; }}
    QPushButton[kind="iconflat"] {{ padding: 0; min-width: 30px; max-width: 30px; min-height: 30px;
        background: transparent; }}
    QPushButton[kind="iconflat"]:hover {{ background: {t.hover}; }}
    QPushButton::menu-indicator {{ image: none; width: 0; }}
    QLineEdit {{ background: {t.well}; border: 1px solid {t.line}; border-radius: 8px; padding: 0 10px;
        min-height: 34px; selection-background-color: {t.accent}; selection-color: {t.on_accent}; }}
    QLineEdit:focus {{ border: 1px solid {t.accent}; }}
    QComboBox {{ background: {t.raised}; border: 2px solid transparent; border-radius: 8px; padding: 0 10px;
        min-height: 30px; font-weight: 600; }}
    QComboBox:hover {{ background: {t.hover}; }}
    QComboBox:focus {{ border-color: {t.accent}; }}
    QComboBox::drop-down {{ border: 0; width: 24px; }}
    QComboBox::down-arrow {{ image: none; }}
    QComboBox QAbstractItemView {{ background: {t.card}; border: 1px solid {t.line}; padding: 4px; outline: 0;
        selection-background-color: {t.accent_soft}; selection-color: {t.text}; }}
    QComboBox QAbstractItemView::item {{ min-height: 30px; padding: 0 8px; border-radius: 6px; }}
    QMenu {{ background: {t.card}; border: 1px solid {t.line}; border-radius: 8px; padding: 5px; }}
    QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {t.raised}; }}
    QMenu::item:disabled {{ color: {t.faint}; }}
    QMenu::separator {{ height: 1px; background: {t.line}; margin: 5px 6px; }}
    QMenu::indicator {{ width: 0; }}
    QToolTip {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.line}; padding: 6px 8px; }}
    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {t.hover}; border-radius: 4px; min-height: 36px; }}
    QScrollBar::handle:vertical:hover {{ background: {t.faint}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none;
        height: 0; }}
    """
