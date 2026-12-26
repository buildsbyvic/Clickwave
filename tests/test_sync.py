"""The sync test's math, and how it finds the clip and the OBS source."""

import json
import os
import random
import tempfile
import unittest

from tests import _env  # must come before any clickwave import

assert _env.ROOT

from clickwave import obs, synctest as S  # noqa: E402


def recording(taps, delay, react, seconds=20, start=4000, noise=0.0, fps=120, lands=None):
    """A made-up clip: (sound level per ms, picture movement per frame). taps in ms from the first one."""
    rnd = random.Random(5)
    env = [rnd.random() * 0.002 + (rnd.random() * noise if (t // 400) % 3 == 0 else 0) for t in range(seconds * 1000)]
    for t in taps:
        at = int(start + t + delay)
        for i in range(60):
            for off, loud in ((0, 0.3), (90, 0.12)):              # press, then the softer release
                env[at + off + i] = max(env[at + off + i], loud * (1 - i / 60))
    motion, frame = [], 1000.0 / fps
    for n in range(int(seconds * fps)):
        t, v = n * frame, 0.05
        for tap in taps:
            for begin in (react, *( [react + lands] if lands else [])):
                if start + tap + begin <= t < start + tap + begin + 70:
                    v = 20.0
        motion.append((t, v))
    return env, motion, frame


def slow_taps(n=10):
    rnd = random.Random(2)
    out, t = [], 0.0
    for _ in range(n):
        out.append(t)
        t += 900 + rnd.random() * 250
    return out


class MathTests(unittest.TestCase):
    def run_test(self, **kw):
        taps = slow_taps()
        env, motion, frame = recording(taps, **kw)
        found = S.find_taps(env, taps, 0, len(env))
        self.assertIsNotNone(found)
        self.assertGreater(found[1], found[2])
        return S.measure(motion, S.click_times(env, taps, found[0]), frame)

    def test_late_early_and_in_sync(self):
        for delay, react in ((100, 30), (30, 30), (0, 60)):
            got = self.run_test(delay=delay, react=react)
            self.assertAlmostEqual(got["late"], delay - react, delta=9, msg=(delay, react))     # one frame
            self.assertEqual(got["taps"], 10)

    def test_landing_is_not_mistaken_for_the_jump(self):
        self.assertAlmostEqual(self.run_test(delay=100, react=30, lands=330)["late"], 70, delta=9)

    def test_works_with_a_voice_on_top(self):
        self.assertAlmostEqual(self.run_test(delay=70, react=20, noise=0.15)["late"], 50, delta=9)

    def test_nothing_to_find(self):
        taps = slow_taps()
        env, motion, frame = recording(taps, delay=50, react=20)
        still = [(t, 0.05) for t, _ in motion]
        clicks = S.click_times(env, taps, S.find_taps(env, taps, 0, len(env))[0])
        with self.assertRaises(S.SyncError):
            S.measure(still, clicks, frame)
        self.assertIsNone(S.find_taps([0.001] * 20000, taps, 0, 20000))

    def test_advice(self):
        self.assertEqual(S.advice(30.4, -75), (-105, "Your clicks are 30 ms late"))
        self.assertEqual(S.advice(-20, -75), (-55, "Your clicks are 20 ms early"))
        self.assertIsNone(S.advice(4, -75)[0])
        self.assertEqual(S.advice(3000, 0)[0], -S.OBS_LIMIT)
        for key in ("no OBS", "too fast", "no taps", "no clicks", "no reaction", "failed"):
            self.assertIn(key, S.MESSAGES)


class FindingTests(unittest.TestCase):
    def test_latest_clip_comes_from_the_newest_log(self):
        with tempfile.TemporaryDirectory() as d:
            clips = [os.path.join(d, n) for n in ("a.mkv", "b.mkv", "gone.mkv")]
            for i, p in enumerate(clips[:2]):
                open(p, "wb").close()
                os.utime(p, (1000 + i * 100,) * 2)
            logs = os.path.join(d, "logs")
            os.mkdir(logs)
            with open(os.path.join(logs, "1.txt"), "w", encoding="utf-8") as f:
                f.write(f"x: [ffmpeg muxer: 'adv_file_output'] Writing file '{clips[0]}'...\n"
                        f"x: [ffmpeg muxer: 'Replay Buffer'] Wrote replay buffer to '{clips[1]}'\n"
                        f"x: [ffmpeg muxer: 'Replay Buffer'] Wrote replay buffer to '{clips[2]}'\n")
            self.assertEqual(S.latest_clip(logs, 0), os.path.normpath(clips[1]))
            self.assertIsNone(S.latest_clip(logs, 2000))
            self.assertIsNone(S.latest_clip(os.path.join(d, "nope"), 0))

    def test_source_and_its_offset(self):
        def src(id, name, settings, sync=0, muted=False):
            return {"id": id, "name": name, "settings": settings, "sync": sync, "muted": muted, "volume": 1.0}
        data = {"sources": [src(obs.DEVICE_CAPTURE, "Webcam", {"device_id": "{b}"}),
                            src(obs.DEVICE_CAPTURE, "Clicks", {"device_id": "{a}", "use_device_timing": True}, -75000000),
                            src(obs.APP_CAPTURE, "Old", {"window": "Clickwave:Qt:Clickwave.exe"}, muted=True)]}
        names = {"{a}": "CABLE Output (VB-Audio Virtual Cable)", "{b}": "Microphone (C920)"}
        real = obs.scene_file
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            obs.scene_file = lambda folder=None: path
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                self.assertEqual(obs.click_source("cable", "CABLE Input (VB-Audio Virtual Cable)", names),
                                 {"name": "Clicks", "sync": -75, "device_time": True})
                self.assertEqual(obs.click_source("app")["name"], "Old")
                self.assertFalse(obs.app_captured())              # muted: OBS doesn't use it, the tray is fine
                data["sources"][2]["muted"] = False
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                self.assertTrue(obs.app_captured())
                self.assertIsNone(obs.click_source("cable", None, {}))
            finally:
                obs.scene_file = real


if __name__ == "__main__":
    unittest.main()
