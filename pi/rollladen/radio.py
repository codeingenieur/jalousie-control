"""Funk-Backends. Welches genutzt wird, steht in /etc/rollladen/hardware.json
(wird bei der Installation von detect.py erzeugt).

  {"backend": "cc1101", "spidev": "/dev/spidev0.0", "gdo0": 25}
  {"backend": "gpio", "tx": 17, "rx": 27}          einfache Module (FS1000A + RXB6 o.ae.)
  {"backend": "signalduino", "port": "/dev/serial/by-id/..."}
  {"backend": "dummy"}                              zum Testen ohne Hardware
"""
import json
import logging
import os
import re
import threading
import time

from . import dooya

log = logging.getLogger("rollladen.radio")
HW_FILE = os.environ.get("ROLLLADEN_HW", "/etc/rollladen/hardware.json")


class Radio:
    name = "kein Funkmodul"
    ok = False
    msg = "Kein Funkmodul eingerichtet. Installation mit Erkennung erneut ausführen."
    can_rx = False

    def send(self, frames, timing):
        """frames: Liste von (code, wiederholungen)."""
        return False

    def start_rx(self, on_pulse):
        """on_pulse(dauer_us, pegel) wird fuer jeden beendeten Puls aufgerufen."""
        return False

    def stop_rx(self):
        pass

    def close(self):
        pass


class DummyRadio(Radio):
    name = "Testmodus (ohne Funk)"
    ok = True
    msg = ""
    can_rx = True

    def __init__(self):
        self.sent = []
        self.on_pulse = None

    def send(self, frames, timing):
        for code, reps in frames:
            self.sent.append((code, reps))
            log.info("DUMMY senden %s x%d", dooya.code_to_hex(code), reps)
        return True

    def start_rx(self, on_pulse):
        self.on_pulse = on_pulse
        return True

    def stop_rx(self):
        self.on_pulse = None

    def inject(self, code, timing, reps=4):
        """Simuliert die Original-Fernbedienung (fuer Tests)."""
        for _ in range(reps):
            for lvl, d in dooya.frame_pulses(code, timing) + [(0, 8000)]:
                if self.on_pulse:
                    self.on_pulse(d, lvl)


# ---------------------------------------------------------------- GPIO (lgpio)
def open_gpiochip():
    """Oeffnet den Haupt-GPIO-Chip (Pi 1-4: bcm2835/2711, Pi 5: rp1)."""
    import lgpio
    for n in range(16):
        try:
            h = lgpio.gpiochip_open(n)
        except Exception:
            continue
        try:
            label = lgpio.gpio_get_chip_info(h)[3]
        except Exception:
            label = ""
        if str(label).startswith("pinctrl-"):
            return h
        lgpio.gpiochip_close(h)
    raise RuntimeError("GPIO-Chip nicht gefunden")


class GpioRadio(Radio):
    """Senden/Empfangen per GPIO mit lgpio. Mit cc1101=CC1101(...) wird das Modul
    zusaetzlich per SPI zwischen Senden/Empfangen/Ruhe umgeschaltet (tx == rx == GDO0)."""
    can_rx = True

    def __init__(self, tx, rx=None, cc=None):
        import lgpio
        self.lg = lgpio
        self.tx, self.rx, self.cc = tx, rx, cc
        self.lock = threading.Lock()
        self.cb = None
        self.h = open_gpiochip()
        if cc:
            cc.setup()
            self.name = "CC1101 (SPI, GDO0 = GPIO %d)" % tx
        else:
            self.name = "433-MHz-Modul an GPIO (Senden %d%s)" % (tx, ", Empfang %d" % rx if rx is not None else "")
        if rx is None:
            self.can_rx = False
        if not cc or tx != rx:
            lgpio.gpio_claim_output(self.h, tx, 0)
        self.ok = True
        self.msg = ""

    def _release(self, pin):
        try:
            self.lg.gpio_free(self.h, pin)
        except Exception:
            pass

    def send(self, frames, timing):
        lg = self.lg
        with self.lock:
            rx_was_on = self.cb is not None
            if rx_was_on:
                self._stop_rx_locked()
            try:
                if self.cc:
                    self.cc.tx()
                    lg.gpio_claim_output(self.h, self.tx, 0)
                for code, reps in frames:
                    one = dooya.frame_pulses(code, timing)
                    pulses = [lg.pulse(lvl, 1, d) for lvl, d in one * reps]
                    lg.tx_wave(self.h, self.tx, pulses)
                    deadline = time.monotonic() + 5
                    while lg.tx_busy(self.h, self.tx, lg.TX_WAVE) and time.monotonic() < deadline:
                        time.sleep(0.002)
                    time.sleep(0.03)
                lg.gpio_write(self.h, self.tx, 0)
            finally:
                if self.cc:
                    self._release(self.tx)
                    self.cc.idle()
        return True

    def start_rx(self, on_pulse):
        if self.rx is None:
            return False
        lg = self.lg
        with self.lock:
            self._stop_rx_locked()
            if self.cc:
                self._release(self.rx)
                self.cc.rx()
            lg.gpio_claim_alert(self.h, self.rx, lg.BOTH_EDGES)
            state = {"t": None}

            def edge(chip, gpio, level, ts):
                if level > 1:
                    return
                last = state["t"]
                state["t"] = ts
                if last is not None:
                    # level = neuer Pegel, der beendete Puls hatte den Gegenpegel
                    on_pulse((ts - last) // 1000, 1 - level)

            self.cb = lg.callback(self.h, self.rx, lg.BOTH_EDGES, edge)
        return True

    def _stop_rx_locked(self):
        if self.cb is not None:
            try:
                self.cb.cancel()
            except Exception:
                pass
            self.cb = None
            self._release(self.rx)
            if self.cc:
                self.cc.idle()
            elif self.rx == self.tx:
                self.lg.gpio_claim_output(self.h, self.tx, 0)

    def stop_rx(self):
        with self.lock:
            self._stop_rx_locked()

    def close(self):
        self.stop_rx()
        try:
            self.lg.gpiochip_close(self.h)
        except Exception:
            pass
        if self.cc:
            self.cc.close()


# ---------------------------------------------------------------- SIGNALduino (USB)
class SignalduinoRadio(Radio):
    """SIGNALduino-Firmware (Arduino Nano/nanoCUL mit CC1101 oder einfachen Modulen).
    Senden mit SR-Befehl (Rohpulse), Empfangen ueber MU/MS-Meldungen."""
    can_rx = True

    def __init__(self, port, baud=57600):
        import serial
        self.ser = serial.Serial(port, baud, timeout=0.2)
        time.sleep(2.5)  # Nano startet beim Oeffnen neu
        self.ser.reset_input_buffer()
        self.lock = threading.Lock()
        self.on_pulse = None
        self.reply = None
        self.reply_ev = threading.Event()
        threading.Thread(target=self._reader, daemon=True).start()
        ver = self._cmd("V", 3.0) or ""
        if "SIGNAL" not in ver.upper():
            raise RuntimeError("Keine SIGNALduino-Antwort an %s (%r)" % (port, ver))
        self._cmd("CDR")  # unkomprimierte Meldungen
        self._cmd("CEU")  # MU-Meldungen (Rohpulse) an
        self.name = "SIGNALduino (%s)" % ver.strip()[:40]
        self.ok = True
        self.msg = ""

    def _reader(self):
        buf = b""
        while True:
            try:
                buf += self.ser.read(256)
            except Exception as e:
                log.error("SIGNALduino-Lesefehler: %s", e)
                self.ok = False
                self.msg = "SIGNALduino getrennt"
                return
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode("latin-1").strip("\r\x02\x03 ")
                if not text:
                    continue
                if text.startswith(("MU;", "MS;", "MC;")):
                    if self.on_pulse:
                        self._feed(text)
                else:
                    self.reply = text
                    self.reply_ev.set()

    def _cmd(self, c, wait=1.0):
        with self.lock:
            self.reply_ev.clear()
            self.reply = None
            self.ser.write((c + "\n").encode())
            self.reply_ev.wait(wait)
            return self.reply

    def _feed(self, msg):
        parts = dict(p.split("=", 1) for p in msg.split(";") if "=" in p)
        pulses = {k[1:]: int(v) for k, v in parts.items() if re.fullmatch(r"P\d", k) and re.fullmatch(r"-?\d+", v)}
        data = parts.get("D", "")
        for ch in data:
            v = pulses.get(ch)
            if v:
                self.on_pulse(abs(v), 1 if v > 0 else 0)
        self.on_pulse(20000, 0)  # Meldungsende = Pause

    def send(self, frames, timing):
        t = timing
        for code, reps in frames:
            bits = "".join("45" if (code >> i) & 1 else "23" for i in range(39, -1, -1))
            cmd = "SR;R=%d;P0=%d;P1=-%d;P2=%d;P3=-%d;P4=%d;P5=-%d;P6=-%d;D=01%s6;" % (
                reps, t.hh, t.hl, t.s, t.l, t.l, t.s, max(t.gap, 1000), bits)
            self._cmd(cmd, 0.2 + reps * 0.06)
            time.sleep(0.03)
        return True

    def start_rx(self, on_pulse):
        self.on_pulse = on_pulse
        return True

    def stop_rx(self):
        self.on_pulse = None

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


# ---------------------------------------------------------------- Auswahl
def load_hw():
    try:
        with open(HW_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"backend": "none"}
    except Exception as e:
        log.error("%s unlesbar: %s", HW_FILE, e)
        return {"backend": "none"}


def create(hw=None) -> Radio:
    hw = hw or load_hw()
    b = hw.get("backend", "none")
    try:
        if b == "dummy":
            return DummyRadio()
        if b == "cc1101":
            from .cc1101 import CC1101
            m = re.search(r"spidev(\d+)\.(\d+)", hw.get("spidev", "/dev/spidev0.0"))
            cc = CC1101(int(m.group(1)), int(m.group(2)))
            if not cc.present():
                cc.close()
                raise RuntimeError("CC1101 antwortet nicht auf SPI")
            pin = int(hw["gdo0"])
            return GpioRadio(pin, pin, cc)
        if b == "gpio":
            rx = hw.get("rx")
            return GpioRadio(int(hw["tx"]), int(rx) if rx is not None else None)
        if b == "signalduino":
            return SignalduinoRadio(hw["port"], int(hw.get("baud", 57600)))
    except Exception as e:
        log.exception("Funkmodul-Start fehlgeschlagen")
        r = Radio()
        r.msg = "Funkmodul-Fehler: %s" % e
        return r
    return Radio()
