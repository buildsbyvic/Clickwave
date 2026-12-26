"""Play: the waveform, your keys, and how they sound."""


from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import sounds
from ..common import APP_VERSION
from ..inputs import input_label

from .widgets import (
    Card, FlowLayout, Keycap, Page, Select, Slider, Wave, button, clear_layout, text,
)


def short_label(ident):
    """Keycap text: just the arrow for arrow keys."""
    label = input_label(ident)
    return label.split(" ")[0] if label[:1] in "↑↓←→" else label


def compact(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    return f"{n / 1000:.1f}k" if n >= 10_000 else f"{n:,}"


def pack_options(first=None):
    opts = [first] if first else []
    return opts + [(p.name, p.title) for p in sounds.list_packs()]


class PlayPage(Page):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.selected = None          # None = all keys
        self.caps, self.plus = {}, None
        self.news = QVBoxLayout()
        self.col.addLayout(self.news)

        # waveform + numbers
        card = Card(margin=12)
        self.wave = Wave()
        card.box.addWidget(self.wave)
        line = QHBoxLayout()
        line.setContentsMargins(6, 0, 4, 0)
        line.setSpacing(26)
        self.numbers = {}
        for key, name in (("cps", "CPS"), ("peak", "Peak"), ("session", "Session"), ("lifetime", "All time")):
            cell = QVBoxLayout()
            cell.setSpacing(0)
            v = text("0", "big")
            v.setMinimumWidth(62)
            cell.addWidget(v)
            cell.addWidget(text(name, "muted"))
            line.addLayout(cell)
            self.numbers[key] = v
        line.addStretch(1)
        self.test = button("CPS test", app.start_cps_test, "bolt")
        line.addWidget(self.test)
        line.addWidget(button("", app.reset_stats, "reset", "icon", "Reset peak and session"))
        card.box.addLayout(line)
        self.col.addWidget(card, 1)

        # keys
        holder = QWidget()
        self.flow = FlowLayout(holder, 10)
        self.col.addWidget(holder)

        self.detail = Card()
        self.col.addWidget(self.detail)
        self.col.addStretch(0)

        app.wave.connect(self.wave.push)
        app.hit.connect(self.on_hit)
        self.build_news()
        self.build_keys()
        self.refresh_stats()

    # ---------------- keys ----------------
    def build_keys(self):
        s = self.app.settings
        inputs = s.p("inputs")
        if self.selected not in inputs:
            self.selected = None
        clear_layout(self.flow)
        self.caps = {}
        self.all = Keycap("All keys")
        self.all.clicked.connect(lambda *_: self.select(None))
        self.flow.addWidget(self.all)
        for ident in inputs:
            cap = Keycap(short_label(ident), marked=ident in s.p("overrides"))
            cap.clicked.connect(lambda _=False, i=ident: self.select(i))
            self.flow.addWidget(cap)
            self.caps[ident] = cap
        waiting = self.app.capture == "input"
        self.plus = Keycap("Press a key…" if waiting else "", plus=True)
        self.plus.listening = waiting
        if waiting:
            self.plus.setFixedWidth(120)
        self.plus.setToolTip("Esc cancels" if waiting else "Add a key or mouse button")
        self.plus.clicked.connect(lambda *_: self.app.begin_capture("input"))
        self.flow.addWidget(self.plus)
        self.select(self.selected)

    def select(self, ident):
        self.selected = ident
        self.all.setChecked(ident is None)
        for i, cap in self.caps.items():
            cap.setChecked(i == ident)
        self.build_detail()

    def build_detail(self):
        app, s, ident = self.app, self.app.settings, self.selected
        card = Card(input_label(ident) if ident else "All keys")
        body = QHBoxLayout()
        body.setSpacing(28)
        self.volume = self.release = None
        if ident is None:
            self.sound = Select(pack_options(), s.p("pack"), app.select_pack)
            card.head.addWidget(self.sound)
            card.head.addWidget(button("", app.preview, "play", "icon", "Hear it"))
            self.volume = Slider("Volume", 0, 200, s.p("volume"), default=100, on_change=app.set_volume)
            self.release = Slider("Key-up click", 0, 100, s.p("release_volume"), default=60, on_change=app.set_release,
                                  fmt=lambda v: f"{v}%" if v else "Off", help="How loud the click is when you let go.")
            body.addWidget(self.volume, 1)
            body.addWidget(self.release, 1)
        else:
            ov = app.override(ident)
            self.sound = Select(pack_options((None, "Same as all keys")), ov["pack"],
                                lambda v: app.set_override(ident, pack=v))
            card.head.addWidget(self.sound)
            card.head.addWidget(button("", lambda: app.preview(ident), "play", "icon", "Hear it"))
            card.head.addWidget(button("", lambda: app.remove_input(ident), "trash", "icon", "Remove this key"))
            body.addWidget(Slider("Loudness", 0, 200, 100 if ov["volume"] is None else ov["volume"], default=100,
                                  on_change=lambda v: app.set_override(ident, volume=v),
                                  help="Compared with your other keys."), 1)
            body.addWidget(Slider("Side", -100, 100, ov["pan"], default=0, center=0,
                                  fmt=lambda v: "Center" if not v else f"{'Left' if v < 0 else 'Right'} {abs(v)}%",
                                  on_change=lambda v: app.set_override(ident, pan=v),
                                  help="Which ear hears it. Good for two players."), 1)
        self.sound.setMinimumWidth(190)
        self.sound.setAccessibleName("Sound")
        card.box.addLayout(body)
        old, self.detail = self.detail, card
        self.col.replaceWidget(old, card)
        old.hide()
        old.deleteLater()

    def on_hit(self, ident, down):
        cap = self.caps.get(ident)
        if cap is not None:
            cap.set_down(down)

    # ---------------- news ----------------
    def build_news(self):
        clear_layout(self.news)
        app, news = self.app, self.app.settings["whats_new"]
        if not news:
            return
        card = Card(name="note", margin=14, spacing=10)
        line = QHBoxLayout()
        line.setSpacing(8)
        if news == "welcome":
            line.addWidget(text("Press Start, then play. Streaming?"), 1)
            line.addWidget(button("Set up OBS", lambda: (app.dismiss_news(), app.win.show_page("stream"))))
        else:
            line.addWidget(text(f"New in {APP_VERSION.rsplit('.', 1)[0]}: real soft and hard clicks, and a sync test for OBS."), 1)
            line.addWidget(button("Hear them", lambda: (app.dismiss_news(), app.win.show_page("sounds")), kind="primary"))
        line.addWidget(button("", app.dismiss_news, "close", "iconflat", "Close"))
        card.box.addLayout(line)
        self.news.addWidget(card)

    # ---------------- numbers ----------------
    def refresh_stats(self):
        st = self.app.stats()
        for key, lab in self.numbers.items():
            value = compact(st[key])
            if lab.text() != value:
                lab.setText(value)
        self.wave.say(*self.app.center_message())
        self.test.setText(" Cancel test" if self.app.cps_test else " CPS test")
        best = self.app.settings["best_test"]
        self.test.setToolTip(f"Your best: {best:.1f}" if best else "Ten seconds, as fast as you can")

    def on_changed(self, topic):
        if topic in ("stats", "running", "hotkeys"):
            if self.isVisible() or topic == "running":
                self.refresh_stats()
        elif topic in ("profile", "inputs", "capture"):
            if topic == "profile":
                self.selected = None
            self.build_keys()
            self.refresh_stats()
        elif topic == "overrides":
            for ident, cap in self.caps.items():
                cap.marked = ident in self.app.settings.p("overrides")
                cap.update()
        elif topic in ("pack", "packs"):
            self.build_detail()
        elif topic == "volume" and self.volume is not None:
            self.volume.set(self.app.settings.p("volume"))
            self.release.set(self.app.settings.p("release_volume"))
        elif topic == "news":
            self.build_news()

    def shown(self):
        self.refresh_stats()


