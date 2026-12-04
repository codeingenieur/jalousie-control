# Rollladen-Steuerung auf dem Raspberry Pi

Gleiche Website, gleiche API und gleiches Konfigurationsformat wie die ESP32-Version.
Hier läuft sie aber als Python-Dienst auf einem Raspberry Pi (Port 80, erreichbar unter `http://rollladen.local`).
Zusätzliche Python-Pakete aus dem Internet sind nicht nötig. Alles kommt aus Raspberry Pi OS (`python3-lgpio`, `python3-spidev`, `python3-serial`).

## Variante A: fertige SD-Karte (empfohlen)

Zu Hause vorbereiten. Vor Ort nur die Karte einstecken und den Strom einschalten.

**Zu Hause (ein Schritt):**

Eine **neue microSD-Karte** (≥ 8 GB) in den Mac stecken. Die alte Karte im Pi bleibt so als Reserve unangetastet. Dann:

```bash
./pi/make_sd.sh --ort "53.5300, 8.1100"
```

Die Koordinaten von Papas Haus kommen aus Google Maps. `--ort` kann man auch weglassen und den Standort später in der Website eintragen.
Das Skript fragt im Terminal nach der Karte, dem Benutzernamen, dem WLAN-Namen und dem WLAN-Passwort und zeigt eine Zusammenfassung.
Erst nach der Eingabe von `ja` schreibt es. Dann:

- lädt es das aktuelle **Raspberry Pi OS Lite (64-bit)** herunter (läuft auf Pi 3, 4, 5 und Zero 2) und schreibt es mit dem Raspberry Pi Imager auf die Karte, inklusive Prüfung
- stellt es Hostname **rollladen**, Zeitzone, Tastatur und WLAN ein
- schaltet es SSH ein, aber **nur mit dem SSH-Schlüssel dieses Macs**, ohne Passwort. Fehlt der Schlüssel, legt es ihn nach Rückfrage an.
- legt es die Rollladen-Steuerung dazu, schaltet SPI ein und wirft die Karte aus

Zum Schreiben fragt macOS einmal nach dem Admin-Passwort des Macs. Mit `--dry-run` zeigt das Skript nur, was es tun würde.

*Alternativ von Hand:* Im Imager schreiben (Hostname, Benutzer, WLAN, SSH bei „Anpassen“ eintragen), die Karte wieder einstecken und
`./pi/prepare_sd.sh --ort "…"` ausführen.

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

## Fernsteuerung vom Mac

Im selben Netz wie der Pi, ohne Passwort-Eingaben (Ziel steht nach `make_sd.sh` in `.pi-target`):

```bash
./pi/pi.sh status          # Website, Funkmodul, Dienst, Erstinstallation
./pi/pi.sh wait            # nach dem ersten Einschalten warten, bis alles läuft
./pi/pi.sh update          # aktuellen Stand aufspielen; Codes, Zeitplan, Funkmodul bleiben
./pi/pi.sh logs            # Log von Dienst und Erstinstallation
./pi/pi.sh hardware        # Bericht der Funkmodul-Erkennung
./pi/pi.sh restart         # Dienst neu starten (reboot: ganzer Pi)
./pi/pi.sh send down       # Rollläden fahren (up/stop/down, optional Gerätenummer)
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
pi/make_sd.sh          SD-Karte in einem Schritt erstellen (Variante A)
pi/pi.sh               Fernsteuerung: Status, Update, Logs, Neustart
pi/prepare_sd.sh       Rollladen-Dateien auf eine geflashte Karte legen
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
