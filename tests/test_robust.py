"""Things that go wrong on a real PC: devices that vanish, hooks that Windows drops, files that are locked or cut short."""

import array
import json
import os
import queue
import socket
import tempfile
import types
import unittest
from unittest import mock

from tests import _env  # must come before any clickwave import

assert _env.ROOT

from clickwave import audio as audio_mod  # noqa: E402
from clickwave import common, engine as engine_mod, games, history, inputs, obs, overlay, settings, updates, wasapi  # noqa: E402
from clickwave.com import COMError  # noqa: E402


class FakeDevice:
    backend = "wasapi"
    fmt = (2, 48000, "f32")
    latency_ms = 10.0
    room = 4800

    def __init__(self, key="wasapi:a", ok=True):
        self.key, self.ok, self.dead, self.played = key, ok, False, []

    def play(self, buf):
        self.played.append(buf)


def fake_audio(**more):
    return types.SimpleNamespace(**{"open": lambda k: None, "close_unused": lambda k: None, "close_all": lambda: None,
                                    "tidy": lambda: None, "set_warm": lambda w: None, **more})


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.events = queue.Queue()
        self.e = engine_mod.ClickEngine(self.events, fake_audio())
        self.e.watched = frozenset(["vk:87"])
        self.e.set_running(True)
        self.played = []
        self.e._play = lambda ident, kind, tier="normal": self.played.append((ident, kind))

    def tearDown(self):
        self.e.shutdown()

    def seen(self, kind):
        out = []
        while not self.events.empty():
            ev = self.events.get_nowait()
            if ev[0] == kind:
                out.append(ev)
        return out

    def test_a_key_held_while_it_is_added_does_not_click(self):
        self.e.capture_target = "input"
        self.e._handle("vk:81", True)
        self.e.watched = frozenset(["vk:87", "vk:81"])         # the window adds it at once
        for _ in range(4):
            self.e._handle("vk:81", True)                      # Windows repeats it: still held
        self.e._handle("vk:81", False)
        self.assertEqual(self.played, [])
        self.e._handle("vk:81", True)
        self.assertEqual(self.played, [("vk:81", "press")])

    def test_a_hotkey_held_while_it_is_set_does_not_fire(self):
        self.e.capture_target = "hotkey"
        self.e._handle("key:f9", True)
        self.e.hotkeys = {"key:f9": "toggle"}
        self.e._handle("key:f9", True)
        self.e._handle("key:f9", False)
        self.assertEqual(self.seen("hotkey"), [])
        self.e._handle("key:f9", True)
        self.assertEqual(self.seen("hotkey"), [("hotkey", "toggle")])

    def test_a_lost_key_up_after_a_capture_does_not_eat_a_click(self):
        self.e.capture_target = "input"
        self.e._handle("vk:87", True)
        self.e._seen["vk:87"] -= 5
        self.e._handle("vk:87", True)
        self.assertEqual(self.played, [("vk:87", "press")])

    def test_key_up_is_always_reported(self):
        for change in (lambda: setattr(self.e, "watched", frozenset()), lambda: setattr(self.e, "capture_target", "input")):
            self.e.watched, self.e.capture_target = frozenset(["vk:87"]), None
            self.e._handle("vk:87", True)
            change()
            self.e._handle("vk:87", False)
            self.assertEqual([ev[2] for ev in self.seen("hit")], [True, False])
            self.assertEqual(self.e._held, {})


class HookTests(unittest.TestCase):
    def setUp(self):
        self.e = engine_mod.ClickEngine(queue.Queue(), fake_audio())
        self.e.watched, self.e.hotkeys = frozenset(["vk:87", "key:up"]), {"ctrl+key:f8": "toggle"}
        self.e._kb_listener = types.SimpleNamespace(stop=lambda: None)
        self.keys = {}
        self.asked = set()
        self.restarts = []
        self.e.start_listeners = lambda: self.restarts.append(1)

        def state(vk):
            self.asked.add(vk)
            return self.keys.pop(vk, 0)
        patch = mock.patch.object(engine_mod, "_user32", types.SimpleNamespace(GetAsyncKeyState=state))
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.e.shutdown()

    def test_quiet_or_working_hooks_are_left_alone(self):
        for i in range(10):
            if i % 2:
                self.keys[0x57] = 1
                self.e._kb_filter(0, types.SimpleNamespace(flags=0))
            self.assertEqual(self.e.check_hooks(), [])
        self.assertEqual(self.asked, {0x57, 0x26, 0x77})
        self.assertEqual(self.restarts, [])

    def test_a_dropped_hook_comes_back(self):
        self.keys[0x57] = 1
        self.assertEqual(self.e.check_hooks(), [])          # pressed before we started looking
        self.keys[0x57] = -32767                            # down now, and pressed since
        self.assertEqual(self.e.check_hooks(), [])
        self.assertEqual(self.e.check_hooks(), [])
        self.keys[0x26] = 1
        self.assertEqual(self.e.check_hooks(), ["kb"])
        self.assertEqual(self.restarts, [1])


class OutputTests(unittest.TestCase):
    def device(self):
        d = wasapi.WasapiDevice.__new__(wasapi.WasapiDevice)
        d.name, d.ok, d.dead, d.warm, d.block = "Cable", True, False, True, 8
        d._voices = [wasapi._Voice(None, None, 100)]
        d._lock = wasapi.threading.Lock()
        return d

    def test_any_failure_marks_the_device_for_reopening(self):
        for code in (0x88890004, 0x88890010, 0x88890026, 0x800706BA):       # invalidated, service stopped, lost, RPC
            d = self.device()
            with mock.patch.object(wasapi, "vcall", side_effect=COMError(code)), self.assertLogs(common.log, "WARNING"):
                d.play(engine_mod.render_buffer(array.array("h", [0] * 8), 1.0, "f32"))
            self.assertTrue(d.dead, hex(code))

    def test_a_lost_device_is_noticed_without_a_click(self):
        d = self.device()
        with mock.patch.object(wasapi, "vcall", side_effect=COMError(0x88890004)), self.assertLogs(common.log, "WARNING"):
            d.tidy()
        self.assertTrue(d.dead)

    def test_mend_renders_only_when_the_output_is_back(self):
        there = []
        e = engine_mod.ClickEngine(queue.Queue(), fake_audio(open=lambda k: there[0] if there else None))
        self.addCleanup(e.shutdown)
        e._do_rebuild = mock.Mock()
        e.mend(["wasapi:a"])
        with self.assertRaises(queue.Empty):
            e.events.get(timeout=0.3)
        there.append(FakeDevice())
        e.mend(["wasapi:a"])
        self.assertEqual(e.events.get(timeout=3), ("rebuilt",))
        e._do_rebuild.assert_called_once()

    def test_low_latency_comes_back_when_windows_audio_starts_late(self):
        with mock.patch.object(wasapi, "list_devices", return_value=[]), self.assertLogs(common.log, "WARNING"):
            a = audio_mod.AudioManager("auto")
            self.assertEqual(a.backend, "legacy")
            self.assertFalse(a.recovered())
        with mock.patch.object(wasapi, "list_devices", return_value=[("a", "Speakers")]):
            self.assertTrue(a.recovered())
            a.preference = "legacy"                 # chosen by hand: leave it
            self.assertFalse(a.recovered())

    def test_broken(self):
        a = audio_mod.AudioManager.__new__(audio_mod.AudioManager)
        a._lock = audio_mod.threading.Lock()
        a._open = {"good": FakeDevice(), "silent": FakeDevice(ok=False)}
        self.assertEqual(a.broken(["good", "silent", "gone"]), ["silent", "gone"])

    def test_long_clips_fade_out_and_short_ones_are_untouched(self):
        short, long = array.array("h", [9000] * 200), array.array("h", [9000] * 2000)
        self.assertIs(engine_mod.fit_clip(short, 2, 100), short)
        self.assertIs(engine_mod.fit_clip(long, 2, None), long)
        out = engine_mod.fit_clip(long, 2, 500)
        self.assertEqual(len(out), 1000)
        self.assertEqual(out[100], 9000)
        self.assertLess(abs(out[-1]), 400)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(dir=os.environ["APPDATA"]), "settings.json")

    def test_a_cut_short_file_falls_back_to_the_last_good_one(self):
        s = settings.Settings(self.path)
        s.pset("volume", 42)
        s.save()
        settings.Settings(self.path)                      # opens fine, so it's kept
        with open(self.path, "wb") as f:
            f.write(b"\0" * 900)                          # what a power cut leaves behind
        with self.assertLogs(common.log, "WARNING"):
            again = settings.Settings(self.path)
        self.assertEqual(again.p("volume"), 42)
        self.assertTrue(os.path.exists(self.path + ".bad"))

    def test_a_locked_file_is_waited_for(self):
        s = settings.Settings(self.path)
        s.pset("volume", 42)
        s.save()
        real, calls = open, []

        def busy(path, *a, **k):
            if path == self.path and len(calls) < 2:
                calls.append(1)
                raise PermissionError(13, "in use")
            return real(path, *a, **k)
        with mock.patch("builtins.open", busy), mock.patch.object(common.time, "sleep"):
            self.assertEqual(settings.Settings(self.path).p("volume"), 42)
        self.assertEqual(len(calls), 2)

    def test_history_survives_saving_in_pieces(self):
        path = os.path.join(os.path.dirname(self.path), "history.json")
        h = history.History(path)

        def play(at, clicks, profile="A"):
            h.begin(profile, at)
            for _ in range(clicks):
                h.click("vk:87")
            h.second(3, at + 1)
            h.save()
        play(1000, 6)
        h.finish(1001)
        play(1050, 7)                                     # soon after: the same session goes on
        h.finish(1051)
        play(9000, 8, "B")
        with open(path, encoding="utf-8") as f:
            self.assertEqual([s["clicks"] for s in json.load(f)["sessions"]], [13, 8])
        h.finish(9001)
        h.remove(h.sessions[0])
        self.assertEqual([s["clicks"] for s in history.History(path).sessions], [8])


class SmallThingsTests(unittest.TestCase):
    def test_vk_of(self):
        self.assertEqual([inputs.vk_of(i) for i in ("vk:82", "key:up", "ctrl+shift+key:f8", "mouse:x1", "char:x", "key:nope", "")],
                         [82, 0x26, 0x77, 5, None, None, None])

    def test_overlay_does_not_share_a_taken_port_and_keeps_its_secret_out_of_the_log(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            server = overlay.OverlayServer()
            with self.assertLogs(common.log, "INFO") as logged:
                self.assertTrue(server.start(port, token="verysecrettoken"))
            self.addCleanup(server.stop)
            self.assertNotEqual(server.port, port)
        self.assertNotIn("verysecrettoken", "".join(logged.output))

    def test_adding_a_game_keeps_auto_stop(self):
        w, profiles = games.GameWatcher(), {"P": {"apps": ["gd.exe"]}}
        self.assertEqual(w.update(1, "gd.exe", profiles, "P", False, lambda *a: True), [("start", "gd.exe")])
        profiles["P"]["apps"].append("other.exe")
        w.look_again()
        self.assertEqual(w.update(1, "gd.exe", profiles, "P", True, lambda *a: True), [])
        self.assertEqual(w.update(2, None, profiles, "P", True, lambda *a: False), [("stop", "gd.exe")])

    def test_scene_file_is_only_read_again_after_a_change(self):
        path = os.path.join(tempfile.mkdtemp(dir=os.environ["APPDATA"]), "a.json")

        def write(names):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"sources": [{"id": "x", "name": n} for n in names]}, f)
        write(["one"])
        with mock.patch.object(obs, "_read_sources", wraps=obs._read_sources) as reads:
            for _ in range(3):
                self.assertEqual([s["name"] for s in obs.read_sources(path)], ["one"])
            self.assertEqual(reads.call_count, 1)
            write(["one", "two"])
            self.assertEqual(len(obs.read_sources(path)), 2)
        self.assertEqual(obs.read_sources(path + ".gone"), [])

    def test_a_strange_update_answer_is_a_readable_error(self):
        answer = mock.MagicMock()
        answer.__enter__.return_value.read.return_value = b"[]"
        with mock.patch.object(updates.urllib.request, "urlopen", return_value=answer), self.assertRaises(OSError):
            updates.check()


if __name__ == "__main__":
    unittest.main()
