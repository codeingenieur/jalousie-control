"""Findet heraus, welcher Pi und welcher 433-MHz-Transceiver angeschlossen ist.

  sudo python3 -m rollladen.detect               Bericht anzeigen
  sudo python3 -m rollladen.detect --write FILE  zusaetzlich hardware.json schreiben

Es wird nichts gesendet. Geprueft werden:
  - Pi-Modell, HAT-EEPROM
  - USB-Geraete und serielle Schnittstellen (SIGNALduino / nanoCUL / RTL-SDR)
  - CC1101 an allen /dev/spidev*  (Chip-Version), danach wird der GDO0-Pin gesucht,
    indem der CC1101 GDO0 abwechselnd fest auf 0/1 schaltet
  - ohne CC1101: welche GPIOs "rauschen" (typisch fuer den Datenausgang eines Empfaengers)
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

# GPIOs auf der 40-Pin-Leiste ohne SPI0 (7-11) und I2C/UART (0-3, 14, 15 bleiben aussen vor)
CANDIDATES = [4, 5, 6, 12, 13, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27]
HEADER_PIN = {2: 3, 3: 5, 4: 7, 5: 29, 6: 31, 7: 26, 8: 24, 9: 21, 10: 19, 11: 23, 12: 32, 13: 33, 14: 8, 15: 10,
              16: 36, 17: 11, 18: 12, 19: 35, 20: 38, 21: 40, 22: 15, 23: 16, 24: 18, 25: 22, 26: 37, 27: 13}

KNOWN_USB = {
    "0bda:2838": "RTL-SDR-Stick (nur Empfang, kann nicht senden)",
    "0bda:2832": "RTL-SDR-Stick (nur Empfang, kann nicht senden)",
    "1a86:7523": "CH340 USB-Seriell (typisch fuer Arduino-Nano-Nachbauten / SIGNALduino / nanoCUL)",
    "0403:6001": "FTDI USB-Seriell (typisch fuer nanoCUL / SIGNALduino)",
    "2341:0043": "Arduino Uno",
    "2341:0001": "Arduino Uno",
    "10c4:ea60": "CP210x USB-Seriell (SIGNALduino-ESP o.ae., aber auch Zigbee-Sticks)",
    "03eb:204b": "CUL/CUN (busware, culfw)",
    "1d50:6029": "CUL (culfw)",
}


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace").strip("\x00\n ")
    except OSError:
        return None


def pi_model():
    return read("/proc/device-tree/model") or "unbekannt"


def hat_info():
    p = read("/proc/device-tree/hat/product")
    if not p:
        return None
    return "%s (%s)" % (p, read("/proc/device-tree/hat/vendor") or "?")


def usb_devices():
    out = []
    try:
        res = subprocess.run(["lsusb"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return out
    for line in res.splitlines():
        m = re.search(r"ID ([0-9a-f]{4}:[0-9a-f]{4})\s*(.*)", line)
        if not m or m.group(1).endswith(":0002") or m.group(1).endswith(":0003") or "hub" in line.lower():
            continue
        out.append({"id": m.group(1), "desc": m.group(2), "hint": KNOWN_USB.get(m.group(1))})
    return out


def serial_ports():
    ports = sorted(glob.glob("/dev/serial/by-id/*"))
    seen = {os.path.realpath(p) for p in ports}
    ports += [p for p in sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*")) if p not in seen]
    return ports


def probe_serial(port):
    """Fragt mit 'V' nach der Firmware-Version (harmlos, sendet nichts per Funk)."""
    try:
        import serial
    except ImportError:
        return None
    for baud in (57600, 38400, 115200, 9600):
        try:
            with serial.Serial(port, baud, timeout=0.3) as s:
                time.sleep(2.5)  # Arduino startet beim Oeffnen neu
                s.reset_input_buffer()
                s.write(b"V\n")
                end = time.time() + 2
                buf = b""
                while time.time() < end:
                    buf += s.read(200)
                    if b"\n" in buf:
                        break
                text = buf.decode("latin-1").strip("\r\n\x02\x03 ")
                if text:
                    return {"baud": baud, "reply": text[:120]}
        except Exception:
            continue
    return None


def classify_serial(reply):
    r = (reply or "").upper()
    if "SIGNAL" in r:
        return "signalduino"
    if "CUL" in r or "CSM" in r or r.startswith("V 1."):
        return "culfw"
    return None


def find_cc1101():
    try:
        from .cc1101 import CC1101, GDO_HW0, IOCFG0, IOCFG2
    except Exception:
        return None, "spidev fehlt"
    devs = sorted(glob.glob("/dev/spidev*"))
    if not devs:
        return None, "SPI ist nicht aktiviert (/dev/spidev* fehlt)"
    for path in devs:
        m = re.search(r"spidev(\d+)\.(\d+)", path)
        try:
            cc = CC1101(int(m.group(1)), int(m.group(2)))
        except Exception:
            continue
        try:
            cc.reset()
            part, ver = cc.version()
            if ver in (0x00, 0xFF) or part == 0xFF:
                continue
            res = {"spidev": path, "partnum": part, "version": ver}
            res["gdo0"] = find_gdo_pin(cc, IOCFG0, GDO_HW0)
            res["gdo2"] = find_gdo_pin(cc, IOCFG2, GDO_HW0)
            return res, None
        finally:
            cc.close()
    return None, "kein CC1101 an %s" % ", ".join(devs)


def _gpio_handle():
    try:
        import lgpio
        from .radio import open_gpiochip
        return lgpio, open_gpiochip()
    except Exception:
        return None, None


def find_gdo_pin(cc, reg, hw0):
    """Laesst den CC1101 den GDO-Ausgang fest auf 0 / 1 legen und sucht den GPIO, der folgt."""
    lg, h = _gpio_handle()
    if not h:
        return None
    claimed = []
    try:
        for g in CANDIDATES:
            try:
                lg.gpio_claim_input(h, g)
                claimed.append(g)
            except Exception:
                pass
        hits = {g: 0 for g in claimed}
        for i in range(6):
            want = i % 2
            cc.write(reg, hw0 | (0x40 if want else 0))  # Bit 6 = invertiert
            time.sleep(0.003)
            for g in claimed:
                if lg.gpio_read(h, g) == want:
                    hits[g] += 1
        good = [g for g, n in hits.items() if n == 6]
        return good[0] if len(good) == 1 else None
    finally:
        cc.write(reg, 0x2E)  # wieder hochohmig
        for g in claimed:
            try:
                lg.gpio_free(h, g)
            except Exception:
                pass
        lg.gpiochip_close(h)


def gpio_activity(seconds=3.0, pins=None):
    """Zaehlt Flanken je GPIO. Datenausgaenge von 433-MHz-Empfaengern rauschen staendig."""
    lg, h = _gpio_handle()
    if not h:
        return {}
    counts = {}
    cbs = []
    try:
        for g in pins or CANDIDATES:
            try:
                lg.gpio_claim_alert(h, g, lg.BOTH_EDGES)
                counts[g] = 0

                def cb(chip, gpio, level, ts):
                    counts[gpio] = counts.get(gpio, 0) + 1
                cbs.append(lg.callback(h, g, lg.BOTH_EDGES, cb))
            except Exception:
                pass
        time.sleep(seconds)
    finally:
        for c in cbs:
            c.cancel()
        for g in counts:
            try:
                lg.gpio_free(h, g)
            except Exception:
                pass
        lg.gpiochip_close(h)
    return counts


def detect():
    r = {"model": pi_model(), "hat": hat_info(), "usb": usb_devices(), "serial": [], "cc1101": None}
    for p in serial_ports():
        info = probe_serial(p) or {}
        info["port"] = p
        info["type"] = classify_serial(info.get("reply"))
        r["serial"].append(info)
    r["cc1101"], r["cc1101_note"] = find_cc1101()
    if not r["cc1101"]:
        r["gpio_activity"] = gpio_activity()

    # Empfehlung
    hw = {"backend": "none"}
    sd = [s for s in r["serial"] if s["type"] == "signalduino"]
    cc = r["cc1101"]
    if cc and cc.get("gdo0") is not None:
        hw = {"backend": "cc1101", "spidev": cc["spidev"], "gdo0": cc["gdo0"]}
    elif sd:
        hw = {"backend": "signalduino", "port": sd[0]["port"], "baud": sd[0].get("baud", 57600)}
    else:
        noisy = [g for g, n in (r.get("gpio_activity") or {}).items() if n > 30]
        if len(noisy) == 1:
            hw = {"backend": "gpio", "tx": None, "rx": noisy[0]}
    r["recommended"] = hw
    return r


def report(r):
    out = []
    p = out.append
    p("Raspberry Pi:  %s" % r["model"])
    if r["hat"]:
        p("HAT:           %s" % r["hat"])
    p("")
    p("USB-Geraete:")
    for u in r["usb"] or []:
        p("  %s  %s%s" % (u["id"], u["desc"], ("\n               -> " + u["hint"]) if u["hint"] else ""))
    if not r["usb"]:
        p("  keine")
    p("Serielle Schnittstellen:")
    for s in r["serial"]:
        p("  %s\n     Antwort: %s%s" % (s["port"], s.get("reply") or "keine",
                                     "  [%s]" % s["type"] if s["type"] else ""))
    if not r["serial"]:
        p("  keine")
    p("")
    cc = r["cc1101"]
    if cc:
        p("CC1101 gefunden an %s (PARTNUM 0x%02X, VERSION 0x%02X)" % (cc["spidev"], cc["partnum"], cc["version"]))
        for k in ("gdo0", "gdo2"):
            g = cc.get(k)
            p("  %s -> %s" % (k.upper(), "GPIO %d (Pin %d)" % (g, HEADER_PIN.get(g, 0)) if g is not None
                              else "nicht an einem der geprueften GPIOs"))
    else:
        p("CC1101: %s" % r.get("cc1101_note"))
        act = r.get("gpio_activity") or {}
        busy = {g: n for g, n in act.items() if n}
        if busy:
            p("Aktivitaet an GPIOs (3 s): " + ", ".join("GPIO %d: %d Flanken" % (g, n) for g, n in sorted(busy.items())))
        else:
            p("Keine Aktivitaet an den GPIOs gemessen.")
    for s in r["serial"]:
        if s["type"] == "culfw":
            p("\nHinweis: %s laeuft mit culfw. Fuer Dooya bitte auf SIGNALduino-Firmware flashen." % s["port"])
    p("")
    hw = r["recommended"]
    b = hw["backend"]
    if b == "cc1101":
        p("=> Verwende CC1101 ueber SPI, Daten an GPIO %d." % hw["gdo0"])
    elif b == "signalduino":
        p("=> Verwende SIGNALduino an %s." % hw["port"])
    elif b == "gpio":
        p("=> Vermutlich einfacher Empfaenger an GPIO %d. Den Sende-Pin bitte angeben:" % hw["rx"])
        p("   ./pi/install.sh --tx-pin <GPIO> --rx-pin %d <host>" % hw["rx"])
    else:
        p("=> Kein Transceiver erkannt. Bitte Modul/Foto pruefen, ggf. Pins von Hand angeben:")
        p("   ./pi/install.sh --tx-pin <GPIO> --rx-pin <GPIO> <host>")
    return "\n".join(out)


def main():
    r = detect()
    print(report(r))
    if "--json" in sys.argv:
        print(json.dumps(r, indent=1))
    if "--write" in sys.argv:
        path = sys.argv[sys.argv.index("--write") + 1]
        hw = r["recommended"]
        if hw["backend"] == "gpio" and hw.get("tx") is None:
            print("\nhardware.json nicht geschrieben (Sende-Pin unbekannt).")
            sys.exit(3)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(hw, f, indent=1)
        print("\n%s geschrieben: %s" % (path, json.dumps(hw)))
        if hw["backend"] == "none":
            sys.exit(3)


if __name__ == "__main__":
    main()
