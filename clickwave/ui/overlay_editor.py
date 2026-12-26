"""Overlay designer: arrange and style the OBS key overlay, live."""

import copy

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QColorDialog, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .. import overlay as ov
from .. import winutil
from ..inputs import input_label
from .theme import T, blend, font
from .widgets import Dialog, Page, Select, Slider, Toggle, ask_name, button, clear_layout, menu, text

PREVIEW_BG = "#2b2e36"          # stands in for the game behind the overlay
SNAP = 0.5


class Canvas(QWidget):
    def __init__(self, dlg):
        super().__init__()
        self.dlg = dlg
        self.setMinimumSize(380, 330)
        self.setMouseTracking(True)
        self.rects = []
        self.hover = None
        self.drag = None            # [ident, x0, y0, start position or None]
        self.frozen = None          # (scale, x, y) held still while a key is dragged
        self.scale, self.origin = 1.0, (0.0, 0.0)

    def content(self, normalize):
        """Layout in overlay pixels, the same math the OBS page uses."""
        st = self.dlg.style_
        size, gap = st["key_size"], st["gap"]
        keys = ov.compute_layout(self.dlg.keys(), st, normalize)
        kw = max([k["x"] * (size + gap) + k["w"] * size + (k["w"] - 1) * gap for k in keys] or [0])
        kh = max([k["y"] * (size + gap) + size for k in keys] or [0])
        stats = st["stats"] if st["stats_pos"] != "hidden" else []
        bw, bh, n = size * 1.1, size * 0.95, len(stats)
        if st["stats_pos"] in ("left", "right"):
            sw, sh = (bw if n else 0), n * bh + max(0, n - 1) * gap
        else:
            sw, sh = n * bw + max(0, n - 1) * gap, (bh if n else 0)
        return keys, kw, kh, stats, bw, bh, sw, sh

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(PREVIEW_BG))
        p.drawRoundedRect(QRectF(0, 0, W, H), 10, 10)
        st = self.dlg.style_
        size, gap = st["key_size"], st["gap"]
        dragging = bool(self.drag and self.drag[3] is not None and self.frozen)
        keys, kw, kh, stats, bw, bh, sw, sh = self.content(not dragging)
        pos, between = st["stats_pos"], gap if (stats and keys) else 0
        side = pos in ("left", "right")
        cw = (kw + between + sw if side else max(kw, sw)) + 2 * gap
        ch = (max(kh, sh) if side else kh + between + sh) + 2 * gap
        self.dlg.note_size(cw, ch)
        if dragging:
            scale, ox, oy = self.frozen       # nothing may shift under the pointer mid-drag
        else:
            scale = min((W - 40) / max(1, cw), (H - 40) / max(1, ch), 2.0)
            ox, oy = (W - cw * scale) / 2 + gap * scale, (H - ch * scale) / 2 + gap * scale
            self.frozen = (scale, ox, oy)
        kx, ky, sx, sy = ox, oy, ox, oy
        if pos == "above":
            ky += (sh + between) * scale
        elif pos == "below":
            sy += (kh + between) * scale
        elif pos == "left":
            kx += (sw + between) * scale
        elif pos == "right":
            sx += (kw + between) * scale
        if pos in ("above", "below"):
            f = {"left": 0.0, "right": 1.0}.get(st["align"], 0.5)
            kx += (max(kw, sw) - kw) * f * scale
            sx += (max(kw, sw) - sw) * f * scale
        self.scale, self.origin = scale, (kx, ky)

        face = blend(PREVIEW_BG, st["key_color"], st["key_opacity"] / 100)
        lit = st["pressed_color"] or T.stream_accent
        edge = QPen(QColor(blend(face, "#ffffff", 0.14)), max(1, scale)) if st["border"] else Qt.NoPen
        radius = min(st["radius"], size / 2) * scale
        px = max(6, int(size * 0.27 * st["font"] / 100 * scale))
        grabbed = self.drag[0] if self.drag else None
        self.rects = []
        for k in sorted(keys, key=lambda k: k["id"] == grabbed):     # the dragged key goes on top
            r = QRectF(kx + k["x"] * (size + gap) * scale, ky + k["y"] * (size + gap) * scale,
                       (k["w"] * size + (k["w"] - 1) * gap) * scale, size * scale)
            down = k["id"] in (self.hover, grabbed)
            p.setPen(Qt.NoPen if down else edge)
            p.setBrush(QColor(lit if down else face))
            p.drawRoundedRect(r, radius, radius)
            p.setPen(QColor("#ffffff" if down else st["text_color"]))
            p.setFont(font(px, 600))
            p.drawText(r, Qt.AlignCenter, k["label"])
            self.rects.append((r, k["id"]))
        names = dict(ov.STATS)
        for i, key in enumerate(stats):
            r = QRectF(sx + (0 if side else i * (bw + gap) * scale), sy + (i * (bh + gap) * scale if side else 0),
                       bw * scale, bh * scale)
            p.setPen(edge)
            p.setBrush(QColor(face))
            p.drawRoundedRect(r, radius, radius)
            p.setPen(QColor(st["text_color"]))
            p.setFont(font(max(6, int(px * 1.3)), 600))
            p.drawText(QRectF(r.x(), r.y(), r.width(), r.height() * 0.76), Qt.AlignCenter, "0")
            p.setPen(QColor(blend(st["text_color"], PREVIEW_BG, 0.3)))
            p.setFont(font(max(5, int(px * 0.62))))
            p.drawText(QRectF(r.x(), r.y() + r.height() * 0.6, r.width(), r.height() * 0.34), Qt.AlignCenter, names[key].upper())
        if not keys:
            p.setPen(QColor("#c9cad3"))
            p.setFont(font(14))
            p.drawText(self.rect(), Qt.AlignCenter, "Add keys on the Play page first")

    def at(self, pt):
        return next((i for r, i in reversed(self.rects) if r.contains(pt)), None)

    def mousePressEvent(self, e):
        ident = self.at(e.position())
        if ident and e.button() == Qt.LeftButton:
            self.drag = [ident, e.position().x(), e.position().y(), None]
        elif ident and e.button() == Qt.RightButton:
            self.dlg.key_menu(ident, e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        x, y = e.position().x(), e.position().y()
        if not self.drag:
            h = self.at(e.position())
            if h != self.hover:
                self.hover = h
                self.setCursor(Qt.OpenHandCursor if h else Qt.ArrowCursor)
                self.update()
            return
        ident, x0, y0, start = self.drag
        st = self.dlg.style_
        if start is None:
            if abs(x - x0) + abs(y - y0) < 4:
                return
            now = {k["id"]: [k["x"], k["y"]] for k in ov.compute_layout(self.dlg.keys(), st)}
            if st["layout"] != "custom" or ident not in st["positions"]:
                st["positions"], st["layout"] = now, "custom"
                self.dlg.layout_pick.set("custom")
            start = self.drag[3] = list(st["positions"][ident])
        unit = (st["key_size"] + st["gap"]) * self.scale
        spot = [round((start[0] + (x - x0) / unit) / SNAP) * SNAP, round((start[1] + (y - y0) / unit) / SNAP) * SNAP]
        if spot != st["positions"].get(ident):
            st["positions"][ident] = spot
            self.update()

    def mouseReleaseEvent(self, e):
        moved = bool(self.drag and self.drag[3] is not None)
        self.drag = None
        if moved:
            pos = self.dlg.style_["positions"]
            mx, my = min(p[0] for p in pos.values()), min(p[1] for p in pos.values())
            self.dlg.style_["positions"] = {k: [p[0] - mx, p[1] - my] for k, p in pos.items()}
            self.dlg.commit()
        self.update()

    def leaveEvent(self, e):
        self.hover = None
        self.update()


class OverlayEditor(Dialog):
    def __init__(self, app):
        super().__init__(app.win, "Key overlay", 780)
        self.app = app
        self.style_ = ov.merge_style(app.settings["overlay_style"])
        self.resize(800, 600)
        body = QHBoxLayout()
        body.setSpacing(16)
        left = QVBoxLayout()
        self.canvas = Canvas(self)
        left.addWidget(self.canvas, 1)
        self.hint = text("Drag keys to move them. Right-click one to rename or widen it.", "muted")
        left.addWidget(self.hint)
        self.size_text = text("", "muted")
        left.addWidget(self.size_text)
        body.addLayout(left, 1)
        self.panel = Page()
        self.panel.setFixedWidth(272)
        self.panel.col.setContentsMargins(0, 0, 8, 0)
        self.panel.col.setSpacing(8)
        body.addWidget(self.panel)
        self.box.addLayout(body, 1)
        extra = [button("Reset", self.reset, "reset")]
        if app.overlay.running:
            extra.append(button("Open in browser", lambda: winutil.open_path(app.overlay.url), "open"))
        self.buttons(button("Done", self.accept, kind="primary"), left=extra)
        self.build()

    def keys(self):
        return [(i, input_label(i)) for i in self.app.settings.p("inputs")]

    def build(self):
        col, st = self.panel.col, self.style_
        clear_layout(col)

        def row(name, control):
            line = QHBoxLayout()
            line.addWidget(text(name))
            line.addStretch(1)
            control.setAccessibleName(name)
            line.addWidget(control)
            col.addLayout(line)
            return control

        def slide(name, key, lo, hi, fmt):
            s = Slider(name, lo, hi, st[key], default=ov.DEFAULT_STYLE[key], fmt=fmt, on_change=lambda v: self.set(key, v))
            col.addWidget(s)
            return s
        self.layout_pick = row("Layout", Select([("row", "Row"), ("column", "Column"), ("grid", "Grid"), ("custom", "My own")],
                                                st["layout"], lambda v: self.set("layout", v), width=140))
        self.columns = slide("Columns", "columns", 1, 8, "{}")
        self.columns.setVisible(st["layout"] == "grid")
        row("Line up", Select([("left", "Left"), ("center", "Center"), ("right", "Right")], st["align"],
                              lambda v: self.set("align", v), width=140))
        slide("Key size", "key_size", 32, 160, "{} px")
        slide("Spacing", "gap", 0, 40, "{} px")
        slide("Roundness", "radius", 0, 50, "{} px")
        slide("Text size", "font", 60, 200, "{}%")
        slide("Key opacity", "key_opacity", 0, 100, "{}%")
        for key, name in (("key_color", "Key color"), ("pressed_color", "Pressed color"), ("text_color", "Text color")):
            b = QPushButton()
            color = st[key] or T.stream_accent
            b.setFocusPolicy(Qt.TabFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(f"QPushButton {{ background: {color}; border: 2px solid {T.line}; border-radius: 8px;"
                            " min-width: 44px; max-width: 44px; min-height: 24px; max-height: 24px; padding: 0; }")
            b.clicked.connect(lambda _=False, k=key: self.pick_color(k))
            row(name, b)
        row("Key border", Toggle(st["border"], lambda v: self.set("border", v)))
        for key, name in ov.STATS:
            row(f"Show {name if name == 'CPS' else name.lower()}", Toggle(key in st["stats"], lambda v, k=key: self.set_stat(k, v)))
        row("Numbers go", Select([("below", "Below"), ("above", "Above"), ("left", "Left"), ("right", "Right"), ("hidden", "Hidden")],
                                 st["stats_pos"], lambda v: self.set("stats_pos", v), width=140))
        row("Fill the OBS source", Toggle(st["fit"], lambda v: self.set("fit", v)))
        col.addStretch(1)

    def set(self, key, value):
        self.style_[key] = value
        if key == "layout":
            self.columns.setVisible(value == "grid")
        if key == "align" and self.style_["layout"] == "custom":
            items = ov.compute_layout(self.keys(), self.style_)
            ov.align_rows(items, value)
            self.style_["positions"] = {k["id"]: [k["x"], k["y"]] for k in items}
        self.commit()

    def set_stat(self, key, on):
        self.style_["stats"] = [k for k, _ in ov.STATS if (k == key and on) or (k != key and k in self.style_["stats"])]
        self.commit()

    def commit(self):
        self.app.set_overlay_style(copy.deepcopy(self.style_))
        self.canvas.update()

    def note_size(self, w, h):
        msg = (f"Set the OBS source to {round(w * 2)} x {round(h * 2)} for a sharp picture." if self.style_["fit"]
               else f"Draws at {round(w)} x {round(h)}.")
        if self.size_text.text() != msg:
            self.size_text.setText(msg)

    def pick_color(self, key):
        c = QColorDialog.getColor(QColor(self.style_[key] or T.stream_accent), self, "Pick a color")
        if c.isValid():
            self.style_[key] = c.name()
            self.commit()
            self.build()

    def reset(self):
        self.style_ = ov.merge_style({})
        self.build()
        self.commit()

    def key_menu(self, ident, at):
        cur = self.style_["keys"].get(ident) or {}
        w = ov.key_width(self.style_, ident)
        items = [("Rename", lambda: ask_name(self, "Rename key", cur.get("label") or input_label(ident),
                                             lambda v: self.set_key(ident, label=v or None),
                                             lambda v: "Keep it under 16 characters" if len(v) > 16 else None))]
        if cur.get("label"):
            items.append(("Use its real name", lambda: self.set_key(ident, label=None)))
        items.append(None)
        items += [(f"{v:g} key{'' if v == 1 else 's'} wide", lambda v=v: self.set_key(ident, w=v), {"checked": w == v})
                  for v in (1, 1.5, 2, 3, 4)]
        self._menu = menu(self, items)
        self._menu.popup(at)

    def set_key(self, ident, **changes):
        cur = {**(self.style_["keys"].get(ident) or {}), **changes}
        if not cur.get("label") and cur.get("w", 1) == 1:
            self.style_["keys"].pop(ident, None)
        else:
            self.style_["keys"][ident] = cur
        self.commit()
