"""Clip editor: hear, relabel and remove the clips inside a sound."""

import os
import threading

from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QWidget

from .. import sounds, winutil
from ..common import log
from ..decode import AUDIO_EXTENSIONS, DecodeError, decode_any
from .theme import T
from .widgets import Dialog, Page, Select, button, clear_layout, recolor, text

TAGS = [
    (("press", "normal"), "Press"), (("release", "normal"), "Key-up"),
    (("press", "soft"), "Soft press"), (("release", "soft"), "Soft key-up"),
    (("press", "hard"), "Hard press"), (("release", "hard"), "Hard key-up"),
    (("press", "micro"), "Tiny press"), (("release", "micro"), "Tiny key-up"),
]


class PackEditor(Dialog):
    def __init__(self, app, name):
        self.pack = sounds.get_pack(name)
        super().__init__(app.win, f"Clips in {self.pack.title}", 520)
        self.app = app
        self.resize(540, 560)
        self.page = Page()
        self.page.col.setContentsMargins(0, 0, 6, 0)
        self.page.col.setSpacing(4)
        self.box.addWidget(self.page, 1)
        self.note = text("")
        self.box.addWidget(self.note)
        left = [button("Open folder", lambda: winutil.open_path(self.pack.path), "folder")]
        if self.pack.builtin:
            self.note.setText("Built-in sounds can't be edited. Make a copy to change one.")
        else:
            left.insert(0, button("Add clips", self.add_files, "add"))
        self.buttons(button("Done", self.accept, kind="primary"), left=left)
        self.refresh()

    def refresh(self):
        y = self.page.verticalScrollBar().value()
        clear_layout(self.page.col)
        files = self.pack.files()
        if not files:
            self.page.col.addWidget(text("No clips yet", "muted"))
        for key, title in TAGS:
            paths = files.get(key)
            if not paths:
                continue
            head = text(f"{title} ({len(paths)})", "head")
            head.setContentsMargins(0, 8, 0, 2)
            self.page.col.addWidget(head)
            for path in paths:
                self.page.col.addWidget(self.row(path, key))
        self.page.col.addStretch(1)
        self.page.verticalScrollBar().setValue(y)

    def row(self, path, key):
        w = QWidget()
        line = QHBoxLayout(w)
        line.setContentsMargins(0, 0, 0, 0)
        name = os.path.basename(path)
        line.addWidget(button("", lambda: self.play(path), "play", "icon", f"Play {name}"))
        lab = text(name)
        lab.setMinimumWidth(40)
        line.addWidget(lab, 1)
        if not self.pack.builtin:
            line.addWidget(Select(TAGS, key, lambda new: self.retag(path, new), width=140))
            line.addWidget(button("", lambda: self.remove(path), "trash", "iconflat", f"Remove {name}"))
        return w

    def say(self, message, ok=True):
        recolor(self.note, T.ok if ok else T.bad)
        self.note.setText(message)

    def play(self, path):
        def work():
            try:
                s, n, r = decode_any(path, max_seconds=sounds.MAX_CLIP_SECONDS)
                self.app.engine.play_samples(s, n, r, volume=max(0.3, self.app.engine.volume))
            except (DecodeError, OSError, EOFError, ValueError) as e:
                log.warning("Preview failed: %s", e)
                self.app.run_ui.emit(lambda: self.say("That clip can't be read", ok=False))
        threading.Thread(target=work, daemon=True).start()

    def done_editing(self, message):
        self.say(message)
        self.refresh()
        self.app.packs_changed(self.pack.name)

    def retag(self, path, key):
        if sounds.classify(path) == tuple(key):
            return
        try:
            sounds.retag_clip(path, *key)
        except OSError as e:
            self.say(f"Couldn't change it: {e}", ok=False)
            return
        self.app.later("retag", 0, lambda: self.done_editing(f"Now a {dict(TAGS)[tuple(key)].lower()}"))

    def remove(self, path):
        if winutil.recycle(path):
            self.done_editing("Removed. It's in the Recycle Bin.")
        else:
            self.say("Couldn't remove that file", ok=False)

    def add_files(self):
        exts = " ".join("*" + e for e in AUDIO_EXTENSIONS)
        paths, _ = QFileDialog.getOpenFileNames(self, "Add clips", "", f"Audio ({exts});;All files (*)")
        if not paths:
            return

        def work():
            added, errors = sounds.add_clips(self.pack.name, paths)
            msg = f"Added {added}" + (f", {len(errors)} couldn't be read" if errors else "")
            self.app.run_ui.emit(lambda: self.done_editing(msg))
        threading.Thread(target=work, daemon=True).start()


