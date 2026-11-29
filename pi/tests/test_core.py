"""Tests ohne Hardware:  python3 -m unittest discover -s pi/tests"""
import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["ROLLLADEN_STATE"] = tempfile.mkdtemp()
os.environ["ROLLLADEN_WEB"] = os.path.join(os.path.dirname(__file__), "..", "..", "web")

from rollladen import app, dooya, radio  # noqa: E402

UP = 0x12345678_11
T = dooya.Timing()


class DooyaTest(unittest.TestCase):
    def test_roundtrip_with_jitter(self):
        got = []
        dec = dooya.Decoder(lambda c, f: got.append((c, f)))
        rnd = random.Random(1)
        # Rauschen davor, dann 3 Telegramme mit +-80 us Jitter
        for _ in range(200):
            dec.pulse(rnd.randint(20, 3000), rnd.randint(0, 1))
        for _ in range(3):
            for lvl, d in dooya.frame_pulses(UP, T) + [(0, 9000)]:
                dec.pulse(d + rnd.randint(-80, 80), lvl)
        self.assertEqual([c for c, _ in got], [UP] * 3)
        st = dooya.LearnStats()
        for c, f in got:
            st.add(c, f)
        self.assertEqual(st.codes(), [UP])
        t = st.timing(T)
        self.assertAlmostEqual(t.s, 350, delta=20)
        self.assertAlmostEqual(t.l, 750, delta=20)
        self.assertAlmostEqual(t.hh, 4800, delta=60)

    def test_hex(self):
        self.assertEqual(dooya.code_to_hex(UP), "1234567811")
        self.assertEqual(dooya.hex_to_code("1234567811"), UP)
        self.assertIsNone(dooya.hex_to_code("XYZ"))
        self.assertIsNone(dooya.hex_to_code("12345678111"))

    def test_signalduino_parse(self):
        r = radio.SignalduinoRadio.__new__(radio.SignalduinoRadio)
        got = []
        dec = dooya.Decoder(lambda c, f: got.append(c))
        r.on_pulse = dec.pulse
        bits = "".join("45" if (UP >> i) & 1 else "23" for i in range(39, -1, -1))
        msg = "MU;P0=4790;P1=-1510;P2=340;P3=-760;P4=740;P5=-360;P6=-8000;D=01%s601%s6;CP=2;R=40;" % (bits, bits)
        r._feed(msg)
        self.assertEqual(got, [UP, UP])


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rf = radio.DummyRadio()
        cls.ctl = app.Controller(cls.rf)
        app.Handler.ctl = cls.ctl
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        threading.Thread(target=cls.ctl.scheduler_loop, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def post(self, path, data=None, js=None):
        body = json.dumps(js).encode() if js is not None else urlencode(data or {}).encode()
        req = urllib.request.Request(self.base + path, body, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def state(self):
        return json.load(urllib.request.urlopen(self.base + "/api/state"))

    def test_flow(self):
        html = urllib.request.urlopen(self.base + "/").read().decode()
        self.assertIn("Rollläden", html)
        s = self.state()
        self.assertEqual(s["platform"], "pi")
        self.assertEqual(len(s["devices"]), 1)
        # ohne Code -> 409
        self.assertEqual(self.post("/api/cmd", {"dev": 0, "act": "up"})[0], 409)
        self.assertEqual(self.post("/api/cmd", {"dev": 0, "act": "foo"})[0], 400)

        # Anlernen mit simulierter Fernbedienung (andere Pulslaengen als Standard)
        self.assertEqual(self.post("/api/learn", {"dev": 0, "btn": "up"})[0], 200)
        self.assertTrue(self.state()["learn"]["active"])
        remote = dooya.Timing(5000, 1400, 380, 720, 0)
        self.rf.inject(UP, remote, reps=5)
        for _ in range(30):
            time.sleep(0.1)
            le = self.state()["learn"]
            if not le["active"]:
                break
        self.assertTrue(le["ok"], le)
        s = self.state()
        self.assertEqual(s["devices"][0]["up"], ["1234567811"])
        self.assertAlmostEqual(s["cfg"]["timing"]["s"], 380, delta=5)

        # Senden
        self.assertEqual(self.post("/api/cmd", {"dev": 0, "act": "up"}), (200, "OK"))
        self.assertEqual(self.rf.sent[-1], (UP, 6))

        # Konfiguration wie die Weboberflaeche sie schickt
        cfg = {"lat": 53.53, "lon": 8.11, "repeats": 8, "timing": s["cfg"]["timing"],
               "devices": [{"name": "Wohnzimmer", "up": ["1234567811"], "stop": ["1234567855"], "down": ["1234567833"]}],
               "schedules": [{"en": True, "days": 31, "type": 1, "time": 420, "off": 10, "minT": 420, "maxT": -1,
                              "act": 0, "dev": -1}]}
        self.assertEqual(self.post("/api/config", js=cfg)[0], 200)
        s = self.state()
        self.assertEqual(s["devices"][0]["name"], "Wohnzimmer")
        self.assertEqual(s["cfg"]["repeats"], 8)
        self.assertEqual(len(s["schedules"]), 1)
        if s["timeOk"]:
            self.assertTrue(s["schedules"][0]["next"])
        saved = json.load(open(app.CONFIG_FILE))
        self.assertEqual(saved["devices"][0]["down"], ["1234567833"])

        # Alle -> alle Codes
        self.rf.sent.clear()
        self.post("/api/cmd", {"dev": -1, "act": "down"})
        self.assertEqual(self.rf.sent, [(0x1234567833, 8)])

        self.assertEqual(self.post("/api/pause", {"paused": 1})[0], 200)
        self.assertTrue(self.state()["paused"])
        self.assertEqual(self.post("/api/config", js=[1])[0], 400)

    def test_scheduler_fires(self):
        ctl = self.ctl
        ctl.cfg.paused = False
        ctl.cfg.devs[0].codes[2] = [0xABCDEF0133]
        lt = time.localtime()
        cur = lt.tm_hour * 60 + lt.tm_min
        ctl.cfg.sch = [app.Schedule(type=app.ST_TIME, time=max(0, cur - 1), act=2, dev=0)]
        self.rf.sent.clear()
        ctl.run_schedules(lt, cur)
        self.assertEqual(self.rf.sent[0][0], 0xABCDEF0133)
        self.rf.sent.clear()
        ctl.run_schedules(lt, cur)  # nur einmal pro Tag
        self.assertEqual(self.rf.sent, [])


if __name__ == "__main__":
    unittest.main()
