"""Sync test: how far apart are the clicks and the picture in a real recording?

Clickwave remembers when you tapped (times only, in memory). Those gaps are
a fingerprint: sliding them along a recording finds the clicks in the sound,
even with a game and a voice on top. Around each click it then looks for the
moment the spot you pointed at starts to move. The median gap between the two
is what OBS's Sync Offset has to undo.

The reading happens in a second Clickwave process (`--read-clip`), so clicks
stay on time while it works.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import traceback

from .common import log

MIN_TAPS, GOOD_TAPS = 6, 10
IN_SYNC = 8.0                   # ms: about one frame at 120 fps
BEFORE, AFTER = 350, 350        # ms around a click in which the picture may react
CALM = 480                      # ms between taps that a jump needs to finish
OBS_LIMIT = 950                 # OBS drops a source that is moved further ahead than this


class SyncError(Exception):
    """str(e) is a key of MESSAGES."""


MESSAGES = {
    "no OBS": ("Couldn't find OBS", "The test reads your clip with OBS's own video files, so OBS has to be installed."),
    "open": ("Couldn't open that clip", "Pick a recording that OBS has finished saving."),
    "no picture": ("That clip has no video", "Pick a recording of your game."),
    "no sound": ("That clip has no sound", "Check that OBS records your clicks."),
    "no taps": ("Your taps aren't in that clip", "Record the taps and save the clip right after."),
    "no clicks": ("Couldn't hear your clicks in that clip", "Check the list at the top of the Stream page, then record again."),
    "too fast": ("Your taps were too close together", "Tap about once a second and try again."),
    "no reaction": ("That spot didn't move with your taps", "Click right on your character. An empty level works best."),
    "failed": ("The test didn't finish", "Details are in the log."),
}


# ---------------- math (no Windows, no FFmpeg) ----------------
def onsets(env):
    """How suddenly each millisecond gets louder. Loud and quiet clicks count about the same."""
    n = len(env)
    out = [0.0] * n
    for t in range(12, n - 4):
        now = env[t]
        if now < 0.004:
            continue
        rise = max(env[t:t + 4]) - max(env[t - 12:t - 2])
        if rise > 0:
            out[t] = rise / (rise + 0.03)
    return out


def spread(v, r):
    """Largest value within r on both sides."""
    out = list(v)
    for d in range(1, r + 1):
        out = [a if a > b else b for a, b in zip(out, v[d:] + [0.0] * d)]
        out = [a if a > b else b for a, b in zip(out, [0.0] * d + v[:-d])]
    return out


def find_taps(env, taps, first, last):
    """Where in the sound (ms) are these taps? taps: ms from the first tap. The first one is looked for between
    `first` and `last`. Returns (start, score 0..1) of the best fit, or None."""
    soft = spread(onsets(env), 9)
    n, best = len(soft), (0.0, None)
    scores = []
    rel = [int(round(t)) for t in taps]
    for s in range(max(0, int(first)), min(n, int(last)), 3):
        total = seen = 0
        for r in rel:
            i = s + r
            if i < n:
                seen += 1
                total += soft[i]
        score = total / len(rel) if seen >= max(MIN_TAPS, 0.7 * len(rel)) else 0.0
        scores.append((score, s))
        if score > best[0]:
            best = (score, s)
    if best[1] is None or best[0] < 0.3:
        return None
    other = max((v for v, s in scores if abs(s - best[1]) > 60), default=0.0)
    return best[1], best[0], other


def click_times(env, taps, start):
    """The exact ms each click begins, or None where it can't be heard."""
    out = []
    for t in taps:
        at = int(start + t)
        a, b = max(0, at - 40), min(len(env), at + 60)
        part = env[a:b]
        if len(part) < 20 or max(part) < 0.004:
            out.append(None)
            continue
        level, quiet = max(part), sorted(part[:20])[10]
        need = max(0.15 * level, 3 * quiet)
        hit = next((i for i, v in enumerate(part) if v >= need), None)
        out.append(float(a + hit) if hit is not None and need < level else None)
    return out


def reactions(motion, clicks):
    """motion: [(ms, change since the last frame)]. For every click, the moments near it when things start to move."""
    values = sorted(v for _, v in motion)
    if not values:
        return []
    floor = values[len(values) // 10]
    peaks = sorted(max((v for t, v in motion if c - BEFORE <= t <= c + AFTER), default=0.0) for c in clicks)
    high = peaks[len(peaks) // 2] if peaks else 0.0
    if high - floor < 0.25:
        return []
    line = floor + max(0.12, 0.08 * (high - floor))
    starts, quiet_since = [], motion[0][0]
    for t, v in motion:
        if v > line:
            if quiet_since is not None and t - quiet_since >= 45:
                starts.append(t)
            quiet_since = None
        elif quiet_since is None:
            quiet_since = t
    return [[t - c for t in starts if -BEFORE <= t - c <= AFTER] for c in clicks]


def measure(motion, clicks, frame_ms):
    """ms the clicks come after the picture (negative: too early). Raises SyncError."""
    clicks = [c for c in clicks if c is not None]
    if len(clicks) < MIN_TAPS:
        raise SyncError("no clicks")
    lags = reactions(motion, clicks)
    width = max(12.0, 1.6 * frame_ms)
    groups = []
    for center in sorted(v for row in lags for v in row):         # lags that many taps agree on
        groups.append([min(near, key=lambda v: abs(v - center)) for near in
                       ([v for v in row if abs(v - center) <= width] for row in lags) if near])
    most = max(map(len, groups), default=0)
    if most < max(5, 0.6 * len(clicks)):
        raise SyncError("no reaction")
    # A jump also lands at much the same moment every time. The start is the one closer to the click.
    best = min((g for g in groups if len(g) >= 0.8 * most), key=lambda g: (abs(median(g)), -len(g)))
    middle = median(best)
    off = median([abs(v - middle) for v in best])
    return {"late": -middle, "spread": off, "taps": len(best), "of": len(clicks)}


def median(v):
    v = sorted(v)
    n = len(v)
    return (v[n // 2] + v[(n - 1) // 2]) / 2 if n else 0.0


def advice(late, current):
    """(new OBS offset or None when it's fine, headline)"""
    if abs(late) <= IN_SYNC:
        return None, "Your clicks are in sync"
    ms = int(round(abs(late)))
    return max(-OBS_LIMIT, int(round(current - late))), f"Your clicks are {ms} ms {'late' if late > 0 else 'early'}"


# ---------------- finding the clip ----------------
WROTE = re.compile(r"(?:Wrote replay buffer to|Writing file) '(.+?)'")


def latest_clip(logs, since):
    """Newest file OBS says it saved after `since` (epoch seconds), or None. Looks in OBS's newest log."""
    try:
        names = [os.path.join(logs, n) for n in os.listdir(logs) if n.endswith(".txt")]
        with open(max(names, key=os.path.getmtime), encoding="utf-8", errors="replace") as f:
            found = [m.group(1) for m in map(WROTE.search, f) if m]
    except (OSError, ValueError):
        return None
    best = None
    for path in dict.fromkeys(reversed(found[-30:])):
        path = os.path.normpath(path)
        try:
            when = os.path.getmtime(path)
        except OSError:                       # moved or renamed since
            continue
        if when >= since and (best is None or when > best[0]):
            best = (when, path)
    return best[1] if best else None


# ---------------- the reading process ----------------
def _read_look(job, clip):
    """Find the taps in the clip and take a picture for the window."""
    taps = job["taps"]                        # epoch seconds
    length = clip.length()
    # The file was finished at `saved`, so its start is about length before that. Saving takes a moment.
    guess = (taps[0] - job["saved"]) * 1000 + length
    rel = [(t - taps[0]) * 1000 for t in taps]
    if guess + rel[-1] < -2000 or guess > length + 3000:
        raise SyncError("no taps")
    first = next((i for i, r in enumerate(rel) if guess + r >= -1500), 0)      # taps from before the clip began
    if first:
        guess += rel[first]
        rel = [r - rel[first] for r in rel[first:]]
    begin = max(0.0, guess - 4000)
    end = min(length, guess + rel[-1] + 25000)
    envs = clip.envelopes(begin, end)
    fits = []
    for i, env in envs.items():
        fit = find_taps(env, rel, 0, len(env))
        if fit:
            fits.append((fit[1], -i, i, fit[0]))
    if not fits:
        raise SyncError("no clicks")
    _, _, track, start = max(fits)
    clicks = click_times(envs[track], rel, start)
    good = [c for c in clicks if c is not None]
    if len(good) < MIN_TAPS:
        raise SyncError("no clicks")
    # Only taps with some calm before them: in the middle of a jump there is no clear start.
    calm = [c for i, c in enumerate(clicks) if c is not None and (i == 0 or rel[i] - rel[i - 1] >= CALM)]
    clicks = [c + begin for c in calm]
    if len(clicks) < MIN_TAPS:
        raise SyncError("too fast")
    at = clicks[len(clicks) // 2] - 120       # just before a tap, so the character is where it reacts
    for f in clip.frames(at, at + 400):
        if f.t >= at:
            w, h, data = f.rgb(job.get("width", 960))
            with open(job["picture"], "wb") as out:
                out.write(data)
            return {"clicks": clicks, "size": [w, h], "score": round(max(fits)[0], 2)}
    raise SyncError("no picture")


def _read_measure(job, clip):
    """Watch the chosen spot and compare it with the clicks."""
    clicks, (fx, fy) = job["clicks"], job["spot"]
    motion, last, box, times = [], None, None, []
    for f in clip.frames(clicks[0] - 700, clicks[-1] + 500):
        if box is None:
            side = max(24, int(f.h * 0.11))
            x = min(max(0, int(fx * f.w) - side // 2), f.w - side)
            y = min(max(0, int(fy * f.h) - side // 2), f.h - side)
            box = (x, y, side, side, max(1, side // 48))
        now = f.luma(*box)
        times.append(f.t)
        if last is not None:
            motion.append((f.t, sum(abs(a - b) for a, b in zip(now, last)) / len(now)))
        last = now
    if len(motion) < 30:
        raise SyncError("no picture")
    frame = median([b - a for a, b in zip(times, times[1:])])
    return {**measure(motion, clicks, frame), "frame": frame}


def read_clip(job_path, out_path):
    """`Clickwave.exe --read-clip job.json out.json`"""
    from .media import Clip, FFmpeg, MediaError
    out, clip = {}, None
    try:
        with open(job_path, encoding="utf-8") as f:
            job = json.load(f)
        clip = Clip(job["clip"], FFmpeg(job.get("libs")))
        out = _read_look(job, clip) if job["do"] == "look" else _read_measure(job, clip)
    except (SyncError, MediaError) as e:
        out = {"error": str(e)}
    except Exception:
        out = {"error": "failed", "detail": traceback.format_exc()}      # the app writes it to its log
    if clip is not None:
        clip.close()
    with open(out_path + ".part", "w", encoding="utf-8") as f:
        json.dump(out, f)
    os.replace(out_path + ".part", out_path)
    return 0 if "error" not in out else 2


class Reader:
    """Runs read_clip in its own process. Blocking: call from a worker thread."""

    def __init__(self):
        self.folder = tempfile.mkdtemp(prefix="clickwave-sync-")
        self.picture = os.path.join(self.folder, "picture.rgb")
        self.proc = None
        self.stopped = False

    def run(self, **job):
        job_path, out_path = os.path.join(self.folder, "job.json"), os.path.join(self.folder, "out.json")
        with open(job_path, "w", encoding="utf-8") as f:
            json.dump({"picture": self.picture, **job}, f)
        if os.path.exists(out_path):
            os.remove(out_path)
        cmd = [sys.executable] if getattr(sys, "frozen", False) else \
            [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "clickwave.py")]
        flags = 0x08000000 | 0x00004000 if sys.platform == "win32" else 0       # no console, below normal priority
        self.proc = subprocess.Popen(cmd + ["--read-clip", job_path, out_path], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        try:
            self.proc.wait(timeout=180)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        try:
            with open(out_path, encoding="utf-8") as f:
                out = json.load(f)
        except (OSError, ValueError):
            log.warning("Clip reader ended with %s", self.proc.returncode)
            out = {"error": "failed"}
        if "detail" in out:
            log.error("Reading a clip failed\n%s", out.pop("detail"))
        return out

    def close(self):
        self.stopped = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(5)
        for name in ("job.json", "out.json", "out.json.part", "picture.rgb"):
            try:
                os.remove(os.path.join(self.folder, name))
            except OSError:
                pass
        try:
            os.rmdir(self.folder)
        except OSError:
            pass
