"""Games: open one and its profile takes over."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .widgets import Card, Chip, FlowLayout, Page, Toggle, button, clear_layout, drop_menu, text


class GamesPage(Page):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.build()

    def build(self):
        clear_layout(self.col)
        app, s = self.app, self.app.settings
        card = Card("Auto-switch")
        self.auto = Toggle(s["auto_switch"], self.set_auto)
        self.auto.setAccessibleName("Auto-switch")
        card.head.addWidget(self.auto)
        card.box.addWidget(text("Open a game and Clickwave picks its profile and starts.", "muted", wrap=True))
        self.stop = Toggle(s["auto_stop"], lambda v: app.set_global("auto_stop", v))
        self.stop.setEnabled(s["auto_switch"])
        card.row("Stop when the game closes", self.stop)
        self.col.addWidget(card)

        for name in s.profile_names():
            prof = s.data["profiles"][name]
            card = Card(name)
            if name == s.profile_name:
                card.head.insertWidget(1, text("in use", "muted"))
            more = button("", None, "more", "iconflat", f"Options for {name}")
            more.clicked.connect(lambda _=False, b=more, n=name: drop_menu(b, app.profile_menu(n), right=True))
            card.head.addWidget(more)
            holder = QWidget()
            flow = FlowLayout(holder, 8)
            for exe in prof["apps"]:
                flow.addWidget(Chip(exe, lambda n=name, x=exe: app.remove_game(n, x), f"Remove {exe}"))
            add = button("Add game", None, "add")
            add.clicked.connect(lambda _=False, b=add, n=name: drop_menu(b, app.game_menu(n)))
            flow.addWidget(add)
            card.box.addWidget(holder)
            if prof["apps"]:
                card.row("Only click inside these games",
                         Toggle(prof["app_filter"], lambda v, n=name: app.set_only_in_game(n, v)),
                         "Keeps Clickwave silent while you type in Discord or anywhere else.")
            self.col.addWidget(card)
        line = QHBoxLayout()
        line.addWidget(button("New profile", app.new_profile, "add"), 0, Qt.AlignLeft)
        self.col.addLayout(line)
        self.col.addStretch(1)

    def set_auto(self, on):
        self.stop.setEnabled(on)
        self.app.set_global("auto_switch", on)

    def on_changed(self, topic):
        if topic in ("profile", "games"):
            self.build()
