"""Session history: what you played, how fast, on which keys.

A session runs from Start to Stop. Stopping and starting again within two
minutes continues the same one. Everything stays on this PC, in
%APPDATA%\\Clickwave\\history.json.
"""

import json
import os
import threading
import time

from .common import HISTORY_PATH, log

MERGE_SECONDS = 120        # a restart this soon continues the session
MIN_CLICKS = 5             # shorter ones aren't worth keeping
MAX_SESSIONS = 1000
MAX_POINTS = 240           # CPS samples kept per session


def _clean(s):
    try:
        return {
            "start": float(s["start"]), "end": float(s["end"]), "active": max(0.0, float(s["active"])),
            "clicks": max(0, int(s["clicks"])), "peak": max(0, int(s["peak"])), "profile": str(s.get("profile", "")),
            "keys": {str(k): int(v) for k, v in dict(s.get("keys", {})).items()},
            "step": max(1, int(s.get("step", 1))), "cps": [max(0, int(v)) for v in s.get("cps", [])][:MAX_POINTS],
        }
    except (KeyError, TypeError, ValueError):
        return None


class History:
    def __init__(self, path=HISTORY_PATH):
        self.path = path
        self.sessions = []         # oldest first, finished
        self.current = None
        self._started = None       # wall time listening last began, None while stopped
        self._pending = 0          # highest CPS inside the current step
        self._tick = 0
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.sessions = [c for c in map(_clean, data.get("sessions", [])) if c][-MAX_SESSIONS:]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as e:
            log.warning("History unreadable, starting fresh (old file kept as history.json.bad): %s", e)
            try:
                os.replace(self.path, self.path + ".bad")
            except OSError:
                pass

    # --- recording (UI thread) ---
    def begin(self, profile, now=None):
        now = now or time.time()
        if self.current is None and self.sessions:
            last = self.sessions[-1]
            if last["profile"] == profile and 0 <= now - last["end"] < MERGE_SECONDS:
                self.current = self.sessions.pop()
        if self.current is None:
            self.current = {"start": now, "end": now, "active": 0.0, "clicks": 0, "peak": 0, "profile": profile,
                            "keys": {}, "step": 1, "cps": []}
        self._started = now
        self._tick = self._pending = 0

    def click(self, ident):
        c = self.current
        if c is not None:
            c["clicks"] += 1
            c["keys"][ident] = c["keys"].get(ident, 0) + 1

    def second(self, cps, now=None):
        """Call once a second while listening."""
        c = self.current
        if c is None or self._started is None:
            return
        now = now or time.time()
        c["active"] += max(0.0, min(5.0, now - c["end"])) if now > c["end"] else 0.0
        c["end"] = now
        c["peak"] = max(c["peak"], cps)
        self._pending = max(self._pending, cps)
        self._tick += 1
        if self._tick >= c["step"]:
            c["cps"].append(self._pending)
            self._tick = self._pending = 0
            if len(c["cps"]) > MAX_POINTS:       # long session: halve the detail, keep the peaks
                pts = c["cps"]
                c["cps"] = [max(pts[i:i + 2]) for i in range(0, len(pts), 2)]
                c["step"] *= 2

    def finish(self, now=None):
        c, self.current = self.current, None
        self._started = None
        if c is None:
            return
        c["end"] = max(c["end"], now or time.time())
        if c["clicks"] >= MIN_CLICKS:
            self.sessions.append(c)
            self.sessions = self.sessions[-MAX_SESSIONS:]
        self.save()

    # --- reading ---
    def all(self):
        """Newest first, the running one included."""
        out = list(reversed(self.sessions))
        if self.current is not None and self.current["clicks"]:
            out.insert(0, self.current)
        return out

    def daily(self, days=14, now=None):
        """[(date struct, clicks)] for the last `days` days, oldest first (local time)."""
        now = now or time.time()
        t = time.localtime(now)
        out = []
        for back in range(days - 1, -1, -1):
            a = time.mktime((t.tm_year, t.tm_mon, t.tm_mday - back, 0, 0, 0, 0, 0, -1))
            b = time.mktime((t.tm_year, t.tm_mon, t.tm_mday - back + 1, 0, 0, 0, 0, 0, -1))
            out.append((time.localtime(a), sum(s["clicks"] for s in self.all() if a <= s["start"] < b)))
        return out

    def remove(self, session):
        self.sessions = [s for s in self.sessions if s is not session]
        self.save()

    def clear(self):
        self.sessions = []
        self.save()

    def save(self):
        keep = self.sessions + ([self.current] if self.current and self.current["clicks"] >= MIN_CLICKS else [])
        with self._lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"version": 1, "sessions": keep}, f, separators=(",", ":"))
                os.replace(tmp, self.path)
            except OSError as e:
                log.warning("Could not save history: %s", e)


def average_cps(s):
    """Clicks per second while actually clicking: pauses between attempts don't count."""
    busy = sum(1 for v in s["cps"] if v) * s["step"]
    return s["clicks"] / busy if busy else 0.0


def duration_text(seconds):
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if h else (f"{m} min" if m else f"{s} s")
