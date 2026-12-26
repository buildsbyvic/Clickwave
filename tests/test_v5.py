"""Tests for what came with version 5: tuner, matched loudness, history, OBS check, per-game switching, upgrades."""

import array
import json
import math
import os
import queue
import tempfile
import time
import types
import unittest

from tests import _env  # must come before any clickwave import

assert _env.ROOT

from clickwave import engine as engine_mod  # noqa: E402
from clickwave import games, history, obs, settings, sounds, tuner  # noqa: E402

RATE = 48000


def tone(freq=300, ms=80, level=12000, tau=0.02):
    n = int(RATE * ms / 1000)
    return array.array("h", [int(level * math.exp(-i / RATE / tau) * math.sin(2 * math.pi * freq * i / RATE)) for i in range(n)])


def energy(x):
    return math.sqrt(sum(v * v for v in x))


class TunerTests(unittest.TestCase):
    def test_flat_changes_nothing(self):
        x = tone()
        self.assertIs(tuner.apply_tune(x, 1, RATE, dict(tuner.TUNE_DEFAULTS)), x)
        self.assertIs(tuner.apply_tune(x, 1, RATE, None), x)

    def test_soft_removes_treble_and_keeps_bass(self):
        t = {"soft": 100}
        low, high = tone(200), tone(6000)
        both = array.array("h", [(a + b) // 2 for a, b in zip(low, high)])

        def treble(x):
            return energy([b - a for a, b in zip(x, x[1:])]) / energy(x)
        self.assertLess(treble(tuner.apply_tune(both, 1, RATE, t)), 0.4 * treble(both))

    def test_depth_moves_the_low_end_both_ways(self):
        both = array.array("h", [(a + b) // 2 for a, b in zip(tone(150), tone(2500))])

        def lows(x):
            y, acc = 0.0, 0.0
            for v in x:
                y += 0.03 * (v - y)
                acc += y * y
            return math.sqrt(acc) / energy(x)
        self.assertGreater(lows(tuner.apply_tune(both, 1, RATE, {"depth": 100})), lows(both) * 1.1)
        self.assertLess(lows(tuner.apply_tune(both, 1, RATE, {"depth": -100})), lows(both) * 0.8)

    def test_length_shortens_and_pitch_resamples(self):
        x = tone(tau=0.05)
        self.assertLess(len(tuner.apply_tune(x, 1, RATE, {"length": 20})), len(x) * 0.8)
        up = tuner.apply_tune(x, 1, RATE, {"pitch": 6})
        self.assertAlmostEqual(len(up) / len(x), 2 ** -0.5, places=2)

    def test_never_clips_and_survives_extremes(self):
        for t in ({"soft": 100, "depth": 100, "length": 20, "pitch": 6}, {"depth": 100}, {"soft": -5, "pitch": 99}):
            for x in (tone(level=32000), array.array("h", []), array.array("h", [0] * 500), array.array("h", [5])):
                out = tuner.apply_tune(x, 1, RATE, t)
                self.assertTrue(all(-32768 <= v <= 32767 for v in out))

    def test_clean_tune(self):
        self.assertEqual(tuner.clean_tune({"soft": 500, "depth": "x", "length": 1, "pitch": True}),
                         {"soft": 100, "depth": 0, "length": 20, "pitch": 0})
        self.assertEqual(tuner.clean_tune("junk"), tuner.TUNE_DEFAULTS)


class SoundTests(unittest.TestCase):
    def test_every_builtin_sound_is_complete_and_equally_loud(self):
        packs = [p for p in sounds.list_packs() if p.builtin]
        self.assertEqual([p.name for p in packs], list(sounds.BUILTIN))
        levels = []
        for pack in packs:
            bank = sounds.SoundBank(pack)
            bank.load(False)
            self.assertEqual(bank.errors, [], pack.name)
            self.assertTrue(bank.has("press") and bank.has("release"), pack.name)
            clips = bank.clips[("press", "normal")]
            lv = sorted(tuner.loudness(*c) for c in clips)
            levels.append(lv[len(lv) // 2])
            self.assertEqual(len(bank.envelopes[("press", "normal")]), len(clips))
            for s, n, r in clips:                        # the attack is right at the start (fair play)
                pk = max(max(s), -min(s))
                first = next(i for i, v in enumerate(s) if abs(v) > pk * 0.2)
                self.assertLess(first / n / r, 0.006, pack.name)
        self.assertLess(20 * math.log10(max(levels) / min(levels)), 1.0)

    def test_soft_and_hard_are_real_clicks(self):
        for name in list(sounds.BUILTIN)[:-1]:
            bank = sounds.SoundBank(sounds.get_pack(name))
            bank.load(False)
            self.assertFalse(bank.auto_soft, name)

            def level(tier, kind="press"):
                clips = bank.clips[(kind, tier)]
                return sum(tuner.loudness(*c) for c in clips) / len(clips)
            for kind in ("press", "release"):
                self.assertLess(level("soft", kind), 0.75 * level("normal", kind), name)
                self.assertGreater(level("hard", kind), 1.02 * level("normal", kind), name)
                self.assertLess(level("hard", kind), 1.5 * level("normal", kind), name)

    def test_key_tones(self):
        tones = tuner.key_tones(["a", "b", "c"])
        self.assertEqual(tones["a"], 0.0)
        self.assertEqual(len(set(tones.values())), 3)
        bank = sounds.SoundBank(sounds.get_pack("Thock"))
        bank.load(False)
        base = bank.converted("press", "normal", 2, RATE)[0]
        up = bank.converted("press", "normal", 2, RATE, 1.2)[0]
        self.assertAlmostEqual(len(up) / len(base), 2 ** (-1.2 / 12), places=2)

    def test_bake_and_duplicate(self):
        name = sounds.bake_pack("Butter", "Baked", {"soft": 40, "pitch": -2})
        n_press, n_release, _ = sounds.get_pack(name).summary()
        self.assertEqual((n_press, n_release), (19, 15))   # 8 normal, plus the soft and hard ones
        self.assertEqual(sounds.duplicate_pack("Default"), "Classic copy")

    def test_own_pack_beats_builtin_with_the_same_name(self):
        sounds.bake_pack("Butter", "Silk", {})
        try:
            silk = [p for p in sounds.list_packs() if p.name == "Silk"]
            self.assertEqual([p.builtin for p in silk], [False])
        finally:
            import shutil
            shutil.rmtree(silk[0].path)


class UpgradeTests(unittest.TestCase):
    def load(self, data):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "settings.json")
        with open(path, "w") as f:
            json.dump(data, f)
        return settings.Settings(path)

    def test_v4_settings_keep_their_sound_and_stay_unsurprising(self):
        s = self.load({"version": 3, "profiles": {"GD": {"volume": 75, "apps": ["geometrydash.exe"]}},
                       "active_profile": "GD", "onboarded": True, "stream_mode": "app"})
        self.assertEqual(s.upgraded_from, 3)
        self.assertEqual((s.p("pack"), s.p("release_volume")), ("Default", 0))
        self.assertFalse(s["auto_switch"])
        self.assertEqual(s["version"], 5)
        s.backup()
        self.assertTrue(any(n.endswith(".bak") for n in os.listdir(os.path.dirname(s.path))))

    def test_v5_settings_are_not_upgraded_again(self):
        s = self.load({"version": 5, "profiles": {"A": {"tune": {"soft": 30}}}, "active_profile": "A"})
        self.assertIsNone(s.upgraded_from)
        self.assertEqual(s.p("tune")["soft"], 30)

    def test_new_options_are_off_for_existing_setups(self):
        s = self.load({"version": 5, "profiles": {"A": {"key_tones": "yes"}, "B": {}}, "active_profile": "A"})
        self.assertIs(type(s.p("key_tones")), bool)
        self.assertFalse(s.data["profiles"]["B"]["key_tones"])
        self.assertEqual(s["seen_version"], "")

    def test_fresh_install(self):
        s = settings.Settings(os.path.join(tempfile.mkdtemp(), "none.json"))
        self.assertIsNone(s.upgraded_from)
        self.assertEqual(s.p("pack"), sounds.STARTER_PACK)
        self.assertTrue(s["auto_switch"])

    def test_converted_volume_sounds_the_same(self):
        gain = sounds.pack_level("Default")
        self.assertGreater(gain, 1.5)              # the original click is quiet
        self.assertAlmostEqual(round(75 / gain) * gain, 75, delta=gain)


class HistoryTests(unittest.TestCase):
    def new(self):
        return history.History(os.path.join(tempfile.mkdtemp(), "h.json"))

    def play(self, h, start, seconds, profile="A", cps=5):
        h.begin(profile, start)
        for i in range(seconds):
            for _ in range(cps):
                h.click("vk:87")
            h.second(cps, start + i + 1)
        h.finish(start + seconds)

    def test_session_is_saved_and_reloaded(self):
        h = self.new()
        self.play(h, 1000.0, 10)
        again = history.History(h.path)
        s = again.all()[0]
        self.assertEqual((s["clicks"], s["peak"], s["keys"]), (50, 5, {"vk:87": 50}))
        self.assertAlmostEqual(s["active"], 10, delta=0.1)
        self.assertAlmostEqual(history.average_cps(s), 5, delta=0.2)

    def test_quick_restart_continues_but_long_break_does_not(self):
        h = self.new()
        self.play(h, 1000.0, 5)
        self.play(h, 1030.0, 5)
        self.assertEqual(len(h.sessions), 1)
        self.assertEqual(h.sessions[0]["clicks"], 50)
        self.assertLess(h.sessions[0]["active"], 40)
        self.play(h, 5000.0, 5)
        self.play(h, 5010.0, 5, profile="B")
        self.assertEqual(len(h.sessions), 3)

    def test_tiny_sessions_are_dropped(self):
        h = self.new()
        h.begin("A", 1.0)
        h.click("x")
        h.finish(2.0)
        self.assertEqual(h.all(), [])

    def test_long_session_keeps_its_peak_in_few_points(self):
        h = self.new()
        h.begin("A", 0.5)
        for i in range(4000):
            h.click("x")
            h.second(22 if i == 1234 else 3, i + 1.0)
        h.finish(4001.0)
        s = h.sessions[0]
        self.assertLessEqual(len(s["cps"]), history.MAX_POINTS)
        self.assertEqual(max(s["cps"]), 22)
        self.assertAlmostEqual(len(s["cps"]) * s["step"], 4000, delta=s["step"] * 2)

    def test_broken_file_is_kept(self):
        h = self.new()
        with open(h.path, "w") as f:
            f.write("{nope")
        self.assertEqual(history.History(h.path).all(), [])
        self.assertTrue(os.path.exists(h.path + ".bad"))

    def test_daily(self):
        h = self.new()
        now = time.time()
        self.play(h, now - 20, 10)
        days = h.daily(14, now)
        self.assertEqual(len(days), 14)
        self.assertEqual(sum(v for _, v in days), 50)


class ObsTests(unittest.TestCase):
    def src(self, id_, window=None, muted=False, volume=1.0, name="x"):
        return {"id": id_, "name": name, "muted": muted, "volume": volume, "settings": {"window": window} if window else {}}

    def test_judgements(self):
        good = self.src(obs.APP_CAPTURE, "Clickwave:Qt683QWindowIcon:Clickwave.exe")
        J = obs.judge
        self.assertEqual(J([good], "app")[0], obs.OK)
        self.assertEqual(J([], "app")[0], obs.BAD)
        state, msg, _ = J([self.src(obs.APP_CAPTURE, "Spotify:X:Spotify.exe")], "app")
        self.assertEqual(state, obs.BAD)
        self.assertIn("Spotify.exe", msg)
        self.assertEqual(J([{**good, "muted": True}], "app")[0], obs.BAD)
        self.assertEqual(J([{**good, "volume": 0.0}], "app")[0], obs.BAD)
        self.assertIn("twice", J([good, good], "app")[1])
        self.assertIn("doubled", J([good, self.src(obs.DESKTOP_CAPTURE)], "app")[1])
        self.assertEqual(J([good, self.src(obs.DESKTOP_CAPTURE, muted=True)], "app")[0], obs.OK)
        self.assertEqual(J([], "cable")[0], obs.WARN)
        names = {"{a}": "CABLE Output (VB-Audio Virtual Cable)", "{b}": "Microphone (C920)", "{c}": "Voicemeeter Out B2 (VB-Audio)"}

        def dev(i, **kw):
            return {**self.src(obs.DEVICE_CAPTURE, **kw), "settings": {"device_id": i}}

        def C(found, cable="CABLE Input (VB-Audio Virtual Cable)"):
            return J(found, "cable", cable=cable, names=names)
        self.assertEqual(C([dev("{b}"), dev("{a}")])[0], obs.OK)
        self.assertIn("isn't listening", C([dev("{b}")])[1])
        self.assertIn("C920", C([dev("{b}")])[2])
        self.assertEqual(C([dev("{c}")])[0], obs.BAD)                      # a different cable
        self.assertEqual(C([dev("{c}")], "Voicemeeter Input (VB-Audio Voicemeeter VAIO)")[0], obs.OK)
        self.assertIn("muted", C([dev("{a}", muted=True)])[1])
        self.assertIn("twice", C([dev("{a}"), dev("{a}")])[1])
        self.assertEqual(C([])[0], obs.BAD)
        self.assertEqual(C([dev("default")])[0], obs.WARN)
        old = self.src(obs.APP_CAPTURE, "Clickwave:TkTopLevel:Clickwave.exe")
        self.assertIn("old Clickwave", J([old], "app")[1])
        old["settings"]["priority"] = obs.MATCH_EXE
        self.assertEqual(J([old], "app")[0], obs.OK)

    def test_reads_the_active_collection(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "basic", "scenes"))
        for name in ("One", "Two"):
            with open(os.path.join(d, "basic", "scenes", name + ".json"), "w") as f:
                json.dump({"name": name, "DesktopAudioDevice1": {"id": obs.DESKTOP_CAPTURE, "name": "Desktop Audio"},
                           "sources": [{"id": obs.APP_CAPTURE, "name": name, "settings": None}, "junk"]}, f)
        with open(os.path.join(d, "global.ini"), "w", encoding="utf-8-sig") as f:
            f.write("[General]\nx=1\n[Basic]\nSceneCollection=One\nSceneCollectionFile=One\n")
        path = obs.scene_file(d)
        self.assertTrue(path.endswith("One.json"))
        self.assertEqual([s["name"] for s in obs.read_sources(path)], ["One", "Desktop Audio"])

    def test_missing_or_broken_files(self):
        self.assertIsNone(obs.scene_file(tempfile.mkdtemp()))
        self.assertEqual(obs.read_sources("nope.json"), [])

    def test_check_runs(self):
        rows = obs.check("app", False, "Speakers", None)
        self.assertTrue(all(len(r) == 3 for r in rows))
        self.assertIn(os.path.basename(__import__("sys").executable).lower(), obs.processes())


class GameTests(unittest.TestCase):
    P = {"GD": {"apps": ["geometrydash.exe"]}, "OW": {"apps": ["overwatch.exe"]}, "None": {"apps": []}}

    def test_open_play_close(self):
        w, alive = games.GameWatcher(), {7}

        def up(pid, exe, active, running):
            return w.update(pid, exe, self.P, active, running, lambda p, x: p in alive)
        self.assertEqual(up(1, "discord.exe", "None", False), [])
        self.assertEqual(up(7, "geometrydash.exe", "None", False), [("switch", "GD"), ("start", "geometrydash.exe")])
        self.assertEqual(up(1, "discord.exe", "GD", True), [])          # alt-tabbing is fine
        self.assertEqual(up(7, "geometrydash.exe", "GD", False), [])    # stopped by hand: stays stopped
        alive.clear()
        self.assertEqual(up(1, "discord.exe", "GD", True), [("stop", "geometrydash.exe")])

    def test_does_not_stop_what_it_did_not_start(self):
        w, alive = games.GameWatcher(), {7}
        self.assertEqual(w.update(7, "geometrydash.exe", self.P, "GD", True, lambda p, x: p in alive), [])
        alive.clear()
        self.assertEqual(w.update(1, "x.exe", self.P, "GD", True, lambda p, x: p in alive), [])

    def test_active_profile_wins_a_tie(self):
        p = {"A": {"apps": ["g.exe"]}, "B": {"apps": ["g.exe"]}}
        self.assertEqual(games.GameWatcher.profile_for("g.exe", p, "B"), "B")


class EngineTests(unittest.TestCase):
    def setUp(self):
        audio = types.SimpleNamespace(open=lambda k: None, close_unused=lambda k: None, close_all=lambda: None,
                                      tidy=lambda: None, set_warm=lambda w: None)
        self.e = engine_mod.ClickEngine(queue.Queue(), audio)
        self.e.watched = frozenset(["vk:87"])
        self.e.set_running(True)
        self.played = []
        self.e._play = lambda ident, kind, tier="normal": self.played.append(kind)

    def tearDown(self):
        self.e.shutdown()

    def test_key_repeat_is_silent(self):
        for _ in range(5):
            self.e._handle("vk:87", True)
        self.assertEqual(self.played, ["press"])

    def test_lost_key_up_does_not_eat_the_next_click(self):
        self.e._handle("vk:87", True)
        self.e._seen["vk:87"] -= 5                 # five seconds without a repeat or a key-up
        self.e._handle("vk:87", True)
        self.assertEqual(self.played, ["press", "press"])


if __name__ == "__main__":
    unittest.main()
