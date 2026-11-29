# Rollladen-Steuerung auf dem Raspberry Pi

Gleiche Website, gleiche API und gleiches Konfigurationsformat wie die ESP32-Version.
Hier läuft sie aber als Python-Dienst auf einem Raspberry Pi (Port 80, erreichbar unter `http://rollladen.local`).
Zusätzliche Python-Pakete aus dem Internet sind nicht nötig. Alles kommt aus Raspberry Pi OS (`python3-lgpio`, `python3-spidev`, `python3-serial`).

## Variante A: fertige SD-Karte (empfohlen)

Zu Hause vorbereiten. Vor Ort nur die Karte einstecken und den Strom einschalten.

**Zu Hause:**

1. Eine **neue microSD-Karte** (≥ 8 GB) nehmen. Die alte Karte im Pi bleibt so als Reserve unangetastet.
2. [Raspberry Pi Imager](https://www.raspberrypi.com/software/) öffnen:
   - Gerät: das Pi-Modell (steht auf der Platine). Falls unbekannt: Raspberry Pi 4.
   - Betriebssystem: **Raspberry Pi OS Lite (64-bit)**. Nur Pi 1, Pi 2 und der erste Pi Zero brauchen die 32-bit-Version.
   - Bei den Einstellungen bzw. „Anpassen“ eintragen:
     - Hostname **rollladen**
     - Benutzername und Passwort (frei wählbar, aufschreiben)
     - **WLAN-Name und -Passwort von Papas WLAN**, Land DE
     - Zeitzone Europe/Berlin
     - **SSH** einschalten (mit Passwort)
3. Schreiben lassen. Danach die Karte **wieder in den Mac stecken**; sie erscheint als `bootfs`. Dann:
   ```bash
   ./pi/prepare_sd.sh --ort "53.5300, 8.1100"
   ```
   (Koordinaten von Papas Haus aus Google Maps; `--ort` kann man auch weglassen und später in der Website eintragen.)
   Das Skript kopiert alles auf die Karte, schaltet SPI ein und wirft die Karte aus.

**Vor Ort:**

1. Karte in den Pi, Strom an. **5–15 Minuten warten.** Beim ersten Start lädt er Pakete aus dem Internet,
   erkennt das Funkmodul und richtet den Dienst ein.
2. Handy im selben WLAN: **http://rollladen.local**, danach „Zum Home-Bildschirm“.
3. Unter *Einstellungen → System → Funkmodul* steht, was erkannt wurde. Der ausführliche Bericht steht unter
   **http://rollladen.local/hardware**.
4. Anlernen, Zeitplan anlegen, Handsender auf **manuell** stellen (siehe Haupt-README).

Kommt die Seite nach 20 Minuten nicht: Karte in den Mac, `bootfs/rollladen/installation-log.txt` lesen.
Steht dort nichts, hat der Pi das WLAN nicht gefunden (Name/Passwort prüfen, notfalls LAN-Kabel).

**Mac trotzdem mitnehmen.** Ist der Transceiver ein einfaches Modul (Platine mit 3–4 Pins, ohne SPI), lässt sich der
Sende-Pin nicht automatisch erkennen. Dann vor Ort die Pins nachtragen, der Bericht unter `/hardware` nennt den Befehl:
```bash
./pi/install.sh --tx-pin 17 --rx-pin 27 BENUTZER@rollladen.local
```

## Variante B: Installation vom Mac auf einen laufenden Pi

Der Mac muss im selben Netz wie der Pi sein, auf dem Pi muss SSH eingeschaltet sein.

```bash
# 1. Nur nachsehen, welcher Pi und welcher Transceiver dran ist (ändert sonst nichts)
./pi/install.sh --detect-only pi@raspberrypi.local

# 2. Installieren
./pi/install.sh pi@raspberrypi.local
```

`pi` durch den Benutzernamen auf dem Pi ersetzen. Das Skript fragt ggf. nach dem SSH- und dem sudo-Passwort.
Es macht Folgendes:

1. Pakete installieren, **SPI einschalten**. Falls SPI vorher aus war, startet der Pi einmal neu und das Skript macht danach automatisch weiter.
2. Funkmodul erkennen und in `/etc/rollladen/hardware.json` eintragen (siehe unten)
3. Dienst `rollladen` einrichten (eigener Benutzer, startet automatisch, Port 80)
4. Zeitzone Europe/Berlin, Hostname **rollladen**. Danach ist der Pi unter `rollladen.local` erreichbar, auch per SSH.
   Mit `--keep-hostname` bleibt der alte Name.

Updates: einfach dasselbe Kommando nochmal (`./pi/install.sh pi@rollladen.local`). Angelernte Codes und Zeitplan bleiben erhalten
(`/var/lib/rollladen/config.json`).

## Unterstützte Transceiver

| Hardware | Erkennung | Senden | Anlernen |
|---|---|---|---|
| **CC1101** an SPI (CSN an CE0 oder CE1) | automatisch, auch der GDO0-Pin | ✓ | ✓ |
| **SIGNALduino** per USB (Nano/nanoCUL/Maple mit SIGNALduino-Firmware) | automatisch | ✓ | ✓ |
| **Einfache Module** (FS1000A/XY-FST + RXB6/XY-MK-5V/SRX882) | Empfänger-Pin wird vermutet, Sende-Pin von Hand | ✓ | ✓ mit Empfänger |
| nanoCUL mit **culfw** | wird erkannt | – | – |
| RTL-SDR-Stick | wird erkannt | – | – |

Für einfache Module die Pins (BCM-Nummern) angeben:

```bash
./pi/install.sh --tx-pin 17 --rx-pin 27 pi@raspberrypi.local
```

Einen nanoCUL mit culfw auf SIGNALduino-Firmware umflashen. Ein RTL-SDR-Stick kann nur empfangen, nicht senden.

Neu erkennen (z.B. nach Umbau): `./pi/install.sh --redetect pi@rollladen.local`

## Unterschiede zur ESP32-Version

- WLAN richtet Raspberry Pi OS ein, deshalb fehlt „WLAN zurücksetzen“. „Neu starten“ startet nur den Dienst neu.
- Die Uhrzeit kommt vom System (NTP). Bis zur ersten Synchronisierung pausiert die Zeitschaltuhr, wie beim ESP.
- Das Funk-Timing macht `lgpio` (Pi 1–5). Es ist etwas ungenauer als auf dem ESP (± einige 10 µs).
  Das reicht für Dooya (Schwelle zwischen kurz/lang liegt bei 550 µs). Wenn der Motor schlecht reagiert:
  *Einstellungen → Funk (Experten) → Wiederholungen* erhöhen.

## Fehlersuche auf dem Pi

```bash
systemctl status rollladen          # läuft der Dienst?
journalctl -u rollladen -f          # Log live
sudo PYTHONPATH=/opt/rollladen python3 -m rollladen.detect   # Hardware-Bericht
cat /etc/rollladen/hardware.json    # verwendetes Funkmodul
```

## Entwicklung ohne Pi

```bash
python3 -m unittest discover -s pi/tests            # Tests (Protokoll, Anlernen, API, Zeitplan)
echo '{"backend":"dummy"}' > /tmp/hw.json
PYTHONPATH=pi ROLLLADEN_PORT=8099 ROLLLADEN_HW=/tmp/hw.json ROLLLADEN_STATE=/tmp/rl ROLLLADEN_WEB=web python3 -m rollladen
```

## Aufbau

```
pi/prepare_sd.sh       SD-Karte vorbereiten (Variante A)
pi/firstboot/          Erststart-Installation auf der Karte
pi/install.sh          vom Mac auf laufenden Pi spielen (Variante B)
pi/setup_pi.sh         läuft auf dem Pi (Pakete, SPI, Erkennung, Dienst)
pi/rollladen.service   systemd-Dienst
pi/rollladen/app.py    Web-API, Zeitplan, Anlernen (Port von src/main.cpp)
pi/rollladen/radio.py  Funk-Backends: CC1101/GPIO (lgpio), SIGNALduino, Testmodus
pi/rollladen/cc1101.py CC1101-Register über SPI
pi/rollladen/dooya.py  Protokoll: Kodierung, Dekoder, Timing-Statistik
pi/rollladen/sun.py    Sonnenzeiten (identische Ergebnisse wie src/sun.h)
pi/rollladen/detect.py Hardware-Erkennung
web/index.html         gemeinsame Weboberfläche (ESP32 und Pi)
```
