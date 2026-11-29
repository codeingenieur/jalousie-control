"""Rollladen-Steuerung fuer Raspberry Pi: Port der ESP32-Firmware (src/main.cpp).

Gleiche Weboberflaeche (web/index.html), gleiche API, gleiches Konfigurationsformat.
"""
import json
import logging
import os
import socket
import threading
import time
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List
from urllib.parse import parse_qs

from . import dooya, radio, sun
from .dooya import Timing

VERSION = "2.0-pi"
log = logging.getLogger("rollladen")

STATE_DIR = os.environ.get("ROLLLADEN_STATE", "/var/lib/rollladen")
CONFIG_FILE = os.path.join(STATE_DIR, "config.json")
HW_REPORT = os.environ.get("ROLLLADEN_HWREPORT", "/etc/rollladen/hardware-report.txt")
WEB_DIR = os.environ.get("ROLLLADEN_WEB", os.path.join(os.path.dirname(__file__), "..", "..", "web"))

BTN_KEYS = ["up", "stop", "down"]
BTN_NAMES = ["Hoch", "Stopp", "Runter"]
ST_TIME, ST_SUNRISE, ST_SUNSET, ST_DAWN, ST_DUSK = range(5)
TYPE_NAMES = ["Uhrzeit", "Sonnenaufgang", "Sonnenuntergang", "Morgendaemmerung", "Abenddaemmerung"]
WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
LEARN_TIMEOUT = 15.0


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _int(o, k, default):
    v = o.get(k)
    return int(v) if _num(v) else default


def _bool(o, k, default):
    v = o.get(k)
    return v if isinstance(v, bool) else default


@dataclass
class Device:
    name: str = "Rollladen"
    codes: List[List[int]] = field(default_factory=lambda: [[], [], []])


@dataclass
class Schedule:
    en: bool = True
    days: int = 0x7F   # Bit0 = Montag ... Bit6 = Sonntag
    type: int = ST_TIME
    time: int = 420    # Minuten seit Mitternacht (nur ST_TIME)
    off: int = 0       # Versatz in Minuten (nur Sonne)
    minT: int = -1
    maxT: int = -1
    act: int = 0
    dev: int = -1      # -1 = alle
    lastDay: int = -1  # nicht gespeichert

    def public(self):
        d = asdict(self)
        d.pop("lastDay")
        return d


@dataclass
class Config:
    lat: float = 51.16
    lon: float = 10.45
    repeats: int = 6
    paused: bool = False
    tm: Timing = field(default_factory=Timing)
    devs: List[Device] = field(default_factory=list)
    sch: List[Schedule] = field(default_factory=list)


# ---------------------------------------------------------------- Zeit
def time_valid():
    if time.time() < 1700000000:
        return False
    # Ohne Echtzeituhr startet der Pi mit der zuletzt gespeicherten Zeit (fake-hwclock).
    # timesyncd legt diese Datei an, sobald die Zeit per NTP stimmt.
    marker = "/run/systemd/timesync/synchronized"
    if os.path.isdir("/run/systemd/timesync"):
        return os.path.exists(marker) or _ntp_synced()
    return True


def _ntp_synced():
    try:
        import subprocess
        out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                             capture_output=True, text=True, timeout=2).stdout
        return out.strip() == "yes"
    except Exception:
        return False


def min_to_str(m):
    return "--:--" if m < 0 else "%02d:%02d" % (m // 60, m % 60)


def day_key(lt):
    return lt.tm_year * 1000 + lt.tm_yday


class Controller:
    def __init__(self, rf: radio.Radio):
        self.rf = rf
        self.cfg = Config()
        self.lock = threading.RLock()
        self.log_lines: List[str] = []
        self.learn = {"active": False, "ok": False, "msg": "", "dev": 0, "btn": 0, "start": 0.0, "last": 0.0}
        self.stats = dooya.LearnStats()
        self.decoder = dooya.Decoder(self._on_frame)
        self._time_ok_cache = (0.0, False)
        self.load()

    # ------------------------------------------------ Log
    def add_log(self, msg):
        line = (time.strftime("%d.%m. %H:%M") if self.time_ok() else "--") + "  " + msg
        log.info(msg)
        with self.lock:
            self.log_lines.insert(0, line)
            del self.log_lines[25:]

    def time_ok(self):
        now = time.monotonic()
        t, ok = self._time_ok_cache
        if now - t > (30 if ok else 2):
            ok = time_valid()
            self._time_ok_cache = (now, ok)
        return ok

    # ------------------------------------------------ Speichern / Laden
    def to_json(self):
        c = self.cfg
        return {
            "lat": c.lat, "lon": c.lon, "repeats": c.repeats, "paused": c.paused,
            "timing": asdict(c.tm),
            "devices": [self._dev_json(d) for d in c.devs],
            "schedules": [s.public() for s in c.sch],
        }

    @staticmethod
    def _dev_json(d):
        o = {"name": d.name}
        for b, k in enumerate(BTN_KEYS):
            o[k] = [dooya.code_to_hex(x) for x in d.codes[b]]
        return o

    def save(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.to_json(), f, indent=1)
        os.replace(tmp, CONFIG_FILE)

    def load(self):
        d = {}
        try:
            with open(CONFIG_FILE) as f:
                d = json.load(f)
        except FileNotFoundError:
            pass
        except Exception as e:
            log.error("Konfigurationsfehler: %s", e)
        self.apply(d)

    def apply(self, d):
        """Uebernimmt Konfiguration (Datei oder Web). Fehlende Felder bleiben unveraendert."""
        c = self.cfg
        with self.lock:
            if _num(d.get("lat")):
                c.lat = float(d["lat"])
            if _num(d.get("lon")):
                c.lon = float(d["lon"])
            if _num(d.get("repeats")):
                c.repeats = clamp(int(d["repeats"]), 1, 20)
            c.paused = _bool(d, "paused", c.paused)
            t = d.get("timing")
            if isinstance(t, dict):
                c.tm = Timing(clamp(_int(t, "hh", c.tm.hh), 1000, 12000), clamp(_int(t, "hl", c.tm.hl), 300, 5000),
                              clamp(_int(t, "s", c.tm.s), 100, 1500), clamp(_int(t, "l", c.tm.l), 200, 3000),
                              clamp(_int(t, "gap", c.tm.gap), 0, 20000))
            if isinstance(d.get("devices"), list):
                c.devs = []
                for o in d["devices"]:
                    if not isinstance(o, dict):
                        continue
                    dv = Device(name=str(o.get("name") or "Rollladen")[:40])
                    for b, k in enumerate(BTN_KEYS):
                        for v in o.get(k) or []:
                            code = dooya.hex_to_code(v)
                            if code is not None:
                                dv.codes[b].append(code)
                    c.devs.append(dv)
            if isinstance(d.get("schedules"), list):
                c.sch = []
                for o in d["schedules"]:
                    if not isinstance(o, dict):
                        continue
                    c.sch.append(Schedule(
                        en=_bool(o, "en", True), days=_int(o, "days", 0x7F) & 0x7F,
                        type=clamp(_int(o, "type", 0), 0, 4), time=clamp(_int(o, "time", 420), 0, 1439),
                        off=clamp(_int(o, "off", 0), -240, 240), minT=clamp(_int(o, "minT", -1), -1, 1439),
                        maxT=clamp(_int(o, "maxT", -1), -1, 1439), act=clamp(_int(o, "act", 0), 0, 2),
                        dev=_int(o, "dev", -1)))
            if not c.devs:
                c.devs.append(Device())

    # ------------------------------------------------ Zeitplan-Berechnung
    def sun_minutes(self, typ, y, m, d):
        c = self.cfg
        if typ == ST_SUNRISE:
            return sun.local_minutes(y, m, d, c.lat, c.lon, True, sun.ZENITH_OFFICIAL)
        if typ == ST_SUNSET:
            return sun.local_minutes(y, m, d, c.lat, c.lon, False, sun.ZENITH_OFFICIAL)
        if typ == ST_DAWN:
            return sun.local_minutes(y, m, d, c.lat, c.lon, True, sun.ZENITH_CIVIL)
        if typ == ST_DUSK:
            return sun.local_minutes(y, m, d, c.lat, c.lon, False, sun.ZENITH_CIVIL)
        return -1

    def trigger_minute(self, s, y, m, d):
        if s.type == ST_TIME:
            t = s.time
        else:
            base = self.sun_minutes(s.type, y, m, d)
            if base < 0:
                return -1
            t = base + s.off
            if s.minT >= 0 and t < s.minT:
                t = s.minT
            if s.maxT >= 0 and t > s.maxT:
                t = s.maxT
        return clamp(t, 0, 1439)

    def next_run(self, s):
        """("Heute 07:12", Sortierschluessel) oder ("", -1)."""
        if not s.en or not self.time_ok():
            return "", -1
        now = time.time()
        lt = time.localtime(now)
        cur = lt.tm_hour * 60 + lt.tm_min
        base = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1))
        for off in range(8):
            dt = time.localtime(base + off * 86400)
            if not (s.days & (1 << dt.tm_wday)):
                continue
            m = self.trigger_minute(s, dt.tm_year, dt.tm_mon, dt.tm_mday)
            if m < 0:
                continue
            if off == 0 and (m < cur or s.lastDay == day_key(lt)):
                continue
            prefix = "Heute" if off == 0 else "Morgen" if off == 1 else WD[dt.tm_wday]
            return prefix + " " + min_to_str(m), off * 1440 + m
        return "", -1

    def mark_past_as_done(self):
        if not self.time_ok():
            return
        lt = time.localtime()
        cur = lt.tm_hour * 60 + lt.tm_min
        for s in self.cfg.sch:
            m = self.trigger_minute(s, lt.tm_year, lt.tm_mon, lt.tm_mday)
            if 0 <= m < cur:
                s.lastDay = day_key(lt)

    # ------------------------------------------------ Senden
    def send_button(self, dev, btn):
        if not self.rf.ok or not 0 <= btn <= 2:
            return False
        with self.lock:
            frames = []
            for i, d in enumerate(self.cfg.devs):
                if dev >= 0 and dev != i:
                    continue
                for k, code in enumerate(d.codes[btn]):
                    frames.append((code, self.cfg.repeats if k == 0 else min(self.cfg.repeats, 4)))
            timing = self.cfg.tm
        if not frames:
            return False
        try:
            return self.rf.send(frames, timing)
        except Exception as e:
            log.exception("Senden fehlgeschlagen")
            self.add_log("Sendefehler: %s" % e)
            return False

    def who(self, dev):
        return "Alle" if dev < 0 or dev >= len(self.cfg.devs) else self.cfg.devs[dev].name

    # ------------------------------------------------ Anlernen
    def _on_frame(self, code, f):
        self.learn["last"] = time.monotonic()
        self.stats.add(code, f)

    def _on_pulse(self, d, lvl):
        if self.learn["active"]:
            self.decoder.pulse(d, lvl)

    def start_learn(self, dev, btn):
        self.stats = dooya.LearnStats()
        self.decoder.reset()
        self.learn.update(active=True, ok=False, dev=dev, btn=btn, start=time.monotonic(), last=0.0,
                          msg="Warte auf Signal...")
        if not self.rf.start_rx(self._on_pulse):
            self.learn.update(active=False, msg="Dieses Funkmodul kann nicht empfangen. Codes bitte von Hand eingeben.")

    def cancel_learn(self):
        if self.learn["active"]:
            self.rf.stop_rx()
            self.learn.update(active=False, msg="Abgebrochen")

    def check_learn(self):
        L = self.learn
        if not L["active"]:
            return
        now = time.monotonic()
        if (self.stats.seen and now - L["last"] > 1.5) or now - L["start"] > LEARN_TIMEOUT:
            self.finish_learn()

    def finish_learn(self):
        self.rf.stop_rx()
        L = self.learn
        L["active"] = False
        codes = self.stats.codes()
        if not codes:
            L["ok"] = False
            L["msg"] = ("Kein Signal empfangen. Naeher ran und Taste etwas laenger druecken." if not self.stats.seen
                        else "Signal nur unvollstaendig empfangen. Bitte nochmal versuchen.")
            self.add_log("Anlernen fehlgeschlagen")
            return
        with self.lock:
            dev, btn = L["dev"], L["btn"]
            if 0 <= dev < len(self.cfg.devs):
                self.cfg.devs[dev].codes[btn] = codes
            self.cfg.tm = self.stats.timing(self.cfg.tm)
            self.save()
        lst = ", ".join(dooya.code_to_hex(c) for c in codes)
        L["ok"] = True
        L["msg"] = "Gespeichert: " + lst
        self.add_log("Angelernt: %s %s = %s" % (self.cfg.devs[dev].name, BTN_NAMES[btn], lst))

    # ------------------------------------------------ Zeitplan ausfuehren
    def scheduler_loop(self):
        last_min = None
        was_ok = False
        while True:
            try:
                self.check_learn()
                if self.time_ok():
                    if not was_ok:
                        was_ok = True
                        self.add_log("Uhrzeit synchronisiert")
                    lt = time.localtime()
                    cur = lt.tm_hour * 60 + lt.tm_min
                    if cur != last_min:
                        last_min = cur
                        self.run_schedules(lt, cur)
            except Exception:
                log.exception("Fehler im Zeitplan")
            time.sleep(0.2)

    def run_schedules(self, lt, cur):
        if self.cfg.paused or self.learn["active"]:
            return
        dk = day_key(lt)
        for s in list(self.cfg.sch):
            if not s.en or not (s.days & (1 << lt.tm_wday)) or s.lastDay == dk:
                continue
            m = self.trigger_minute(s, lt.tm_year, lt.tm_mon, lt.tm_mday)
            # bis zu 2 Minuten nachholen (z.B. nach Zeitsynchronisierung)
            if m >= 0 and 0 <= cur - m <= 2:
                s.lastDay = dk
                self.send_button(s.dev, s.act)
                self.add_log("%s (%s, Zeitplan: %s)" % (BTN_NAMES[s.act], self.who(s.dev), TYPE_NAMES[s.type]))
                time.sleep(0.05)

    # ------------------------------------------------ Status
    def state(self):
        c = self.cfg
        ok = self.time_ok()
        d = {
            "version": VERSION, "platform": "pi", "radioOk": self.rf.ok, "radioName": self.rf.name,
            "radioMsg": self.rf.msg, "timeOk": ok, "ip": local_ip(), "rssi": wifi_rssi(),
            "host": socket.gethostname().split(".")[0], "paused": c.paused,
        }
        if ok:
            lt = time.localtime()
            d.update(time=time.strftime("%H:%M", lt), date=time.strftime("%d.%m.%Y", lt),
                     minute=lt.tm_hour * 60 + lt.tm_min, weekday=lt.tm_wday)
            y, m, dd = lt.tm_year, lt.tm_mon, lt.tm_mday
            d["sun"] = {"sunrise": self.sun_minutes(ST_SUNRISE, y, m, dd), "sunset": self.sun_minutes(ST_SUNSET, y, m, dd),
                        "dawn": self.sun_minutes(ST_DAWN, y, m, dd), "dusk": self.sun_minutes(ST_DUSK, y, m, dd)}
        with self.lock:
            d["cfg"] = {"lat": c.lat, "lon": c.lon, "repeats": c.repeats, "timing": asdict(c.tm)}
            d["devices"] = [self._dev_json(x) for x in c.devs]
            sch = []
            for s in c.sch:
                o = s.public()
                o["next"], o["nextKey"] = self.next_run(s)
                sch.append(o)
            d["schedules"] = sch
            d["log"] = list(self.log_lines)
        L = self.learn
        rem = int(max(0.0, LEARN_TIMEOUT - (time.monotonic() - L["start"]))) if L["active"] else 0
        d["learn"] = {"active": L["active"], "ok": L["ok"], "msg": L["msg"], "remaining": rem}
        return d


# ---------------------------------------------------------------- Netzwerk-Infos
def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # es wird nichts gesendet
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "?"


def wifi_rssi():
    """Signalstaerke in dBm oder None (Kabel/unbekannt)."""
    try:
        with open("/proc/net/wireless") as f:
            for line in f.readlines()[2:]:
                p = line.split()
                if len(p) > 3:
                    return int(float(p[3]))
    except Exception:
        pass
    return None


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    ctl: Controller = None
    server_version = "Rollladen/" + VERSION

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def _send(self, code, body, ctype="text/plain; charset=utf-8", cache="no-store"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            try:
                with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8", "no-cache")
            except OSError:
                return self._send(500, "index.html fehlt")
        if path == "/hardware":
            try:
                with open(HW_REPORT, "rb") as f:
                    return self._send(200, f.read())
            except OSError:
                return self._send(404, "Kein Bericht vorhanden (Hardware-Erkennung lief noch nicht).")
        if path == "/api/state":
            return self._send(200, json.dumps(self.ctl.state()), "application/json")
        self._send(404, "Nicht gefunden")

    def do_POST(self):
        path = self.path.split("?")[0]
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n > 0 else b""
        args = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
        fn = {"/api/cmd": self.api_cmd, "/api/config": self.api_config, "/api/pause": self.api_pause,
              "/api/learn": self.api_learn, "/api/restart": self.api_restart}.get(path)
        if not fn:
            return self._send(404, "Nicht gefunden")
        try:
            fn(args, raw)
        except Exception as e:
            log.exception("API-Fehler")
            self._send(500, "Fehler: %s" % e)

    @staticmethod
    def _toint(v, default):
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    def api_cmd(self, a, raw):
        ctl = self.ctl
        dev = self._toint(a.get("dev"), -1)
        btn = BTN_KEYS.index(a["act"]) if a.get("act") in BTN_KEYS else -1
        if btn < 0:
            return self._send(400, "Unbekannte Aktion")
        if ctl.learn["active"]:
            return self._send(409, "Anlernen laeuft gerade")
        if not ctl.send_button(dev, btn):
            return self._send(409, "Fuer diese Taste ist noch kein Code angelernt" if ctl.rf.ok
                              else (ctl.rf.msg or "Funkmodul nicht gefunden"))
        ctl.add_log("%s (%s, Hand)" % (BTN_NAMES[btn], ctl.who(dev)))
        self._send(200, "OK")

    def api_config(self, a, raw):
        try:
            d = json.loads(raw.decode("utf-8"))
            if not isinstance(d, dict):
                raise ValueError("Objekt erwartet")
        except ValueError as e:
            return self._send(400, "JSON-Fehler: %s" % e)
        with self.ctl.lock:
            self.ctl.apply(d)
            self.ctl.mark_past_as_done()
            self.ctl.save()
        self._send(200, "OK")

    def api_pause(self, a, raw):
        ctl = self.ctl
        with ctl.lock:
            ctl.cfg.paused = a.get("paused") == "1"
            ctl.save()
        ctl.add_log("Automatik pausiert" if ctl.cfg.paused else "Automatik aktiv")
        self._send(200, "OK")

    def api_learn(self, a, raw):
        ctl = self.ctl
        if "cancel" in a:
            ctl.cancel_learn()
            return self._send(200, "OK")
        dev = self._toint(a.get("dev"), -1)
        btn = BTN_KEYS.index(a["btn"]) if a.get("btn") in BTN_KEYS else -1
        if not ctl.rf.ok:
            return self._send(409, ctl.rf.msg or "Funkmodul nicht gefunden")
        if not ctl.rf.can_rx:
            return self._send(409, "Dieses Funkmodul kann nicht empfangen. Codes bitte von Hand eingeben.")
        if btn < 0 or not 0 <= dev < len(ctl.cfg.devs):
            return self._send(400, "Ungueltig")
        ctl.start_learn(dev, btn)
        self._send(200, "OK")

    def api_restart(self, a, raw):
        self._send(200, "OK")
        self.ctl.add_log("Neustart")
        # systemd (Restart=always) startet den Dienst wieder
        threading.Timer(0.5, lambda: os._exit(0)).start()


def main():
    logging.basicConfig(level=os.environ.get("ROLLLADEN_LOGLEVEL", "INFO"),
                        format="%(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("ROLLLADEN_PORT", "80"))
    rf = radio.create()
    ctl = Controller(rf)
    log.info("Rollladen-Steuerung %s, Funk: %s %s", VERSION, rf.name, rf.msg)
    Handler.ctl = ctl
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.allow_reuse_address = True
    httpd = ThreadingHTTPServer(("", port), Handler)
    threading.Thread(target=ctl.scheduler_loop, daemon=True).start()
    ctl.add_log("Gestartet")
    try:
        httpd.serve_forever()
    finally:
        rf.close()
