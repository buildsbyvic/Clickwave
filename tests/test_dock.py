"""The OBS dock's server: who may talk to it, and what it accepts."""

import http.client
import json
import unittest

from tests import _env  # must come before any clickwave import

assert _env.ROOT

from clickwave import dock  # noqa: E402


class CommandTests(unittest.TestCase):
    def test_only_known_commands_with_the_right_type(self):
        ok = dock.clean_command
        self.assertEqual(ok({"do": "volume", "value": 40}), ("volume", 40))
        self.assertEqual(ok({"do": "running", "value": True}), ("running", True))
        for bad in (None, [], {}, {"do": "quit", "value": True}, {"do": ["volume"], "value": 1}, {"do": "volume", "value": True},
                    {"do": "volume", "value": "9"}, {"do": "running", "value": 1}, {"do": "pack", "value": "x" * 999}):
            self.assertIsNone(ok(bad), bad)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.got = []
        self.state = {"volume": 1}
        self.d = dock.DockServer(lambda *c: self.got.append(c), lambda: self.state)
        self.d.token = "secret-token"
        self.assertTrue(self.d.start(24790))
        self.origin = f"http://{dock.HOST}:{self.d.port}"

    def tearDown(self):
        self.d.stop()

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection(dock.HOST, self.d.port, timeout=5)
        c.request(method, path, body, headers)
        r = c.getresponse()
        data = r.read() if not path.endswith("events") or r.status != 200 else b""
        c.close()
        return r.status, data

    def post(self, body='{"do": "volume", "value": 5}', path="/secret-token/do", **headers):
        h = {"Content-Type": "application/json", "Origin": self.origin, **headers}
        return self.ask("POST", path, body, **{k: v for k, v in h.items() if v is not None})[0]

    def test_page_needs_the_secret_and_our_host(self):
        self.assertEqual(self.ask("GET", "/secret-token/")[0], 200)
        self.assertIn(dock.APP_VERSION.encode(), self.ask("GET", "/secret-token/")[1])
        self.assertEqual(self.ask("GET", "/secret-token/sw.js")[0], 200)
        for path in ("/", "/wrong/", "/wrong/events", "/secret-token", "/secret-token/x", "/%C3%A9/", "/secret-token//"):
            self.assertEqual(self.ask("GET", path)[0], 404, path)
        self.assertEqual(self.ask("GET", "/secret-token/", Host="evil.example")[0], 404)

    def test_a_new_dock_gets_the_current_numbers(self):
        self.state = {"stats": {"lifetime": 1}}
        self.d.refresh()
        self.d.stats({"lifetime": 99}, ["", ""])           # nobody connected yet
        c = http.client.HTTPConnection(dock.HOST, self.d.port, timeout=5)
        c.request("GET", "/secret-token/events")
        r = c.getresponse()
        lines = [r.fp.readline() for _ in range(4)]
        c.close()
        self.assertEqual(json.loads(lines[2][6:])["stats"]["lifetime"], 99)

    def test_commands_are_locked_down(self):
        self.assertEqual(self.post(), 204)
        self.assertEqual(self.got, [("volume", 5)])
        self.assertEqual(self.post(path="/wrong/do"), 403)
        self.assertEqual(self.post(Origin="https://evil.example"), 403)
        self.assertEqual(self.post(Origin=None), 403)
        self.assertEqual(self.post(**{"Content-Type": "text/plain"}), 403)
        self.assertEqual(self.post(body="{" + " " * 5000 + "}"), 403)
        self.assertEqual(self.post(body="nope"), 400)
        self.assertEqual(self.post(body='{"do": "quit", "value": true}'), 400)
        self.assertEqual(len(self.got), 1)

    def test_events_start_with_the_state_and_follow_changes(self):
        c = http.client.HTTPConnection(dock.HOST, self.d.port, timeout=5)
        c.request("GET", "/secret-token/events")
        r = c.getresponse()
        first = json.loads(r.readline().decode()[6:])
        self.assertEqual((first["type"], first["volume"]), ("state", 1))
        r.readline()
        self.state = {"volume": 2}
        self.d.refresh()
        self.assertEqual(json.loads(r.readline().decode()[6:])["volume"], 2)
        c.close()

    def test_stop_and_start_again(self):
        self.d.stop()
        self.assertEqual(self.d.url, "")
        self.assertTrue(self.d.start(24790))
        self.origin = f"http://{dock.HOST}:{self.d.port}"
        self.assertEqual(self.post(), 204)


if __name__ == "__main__":
    unittest.main()
