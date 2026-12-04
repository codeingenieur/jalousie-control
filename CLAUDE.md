# Rollladen-Steuerung: Hinweise für Claude

Nobily-Funkrollläden (Dooya, 433,92 MHz) über eine Website steuern. ESP32-Firmware in `src/`, Raspberry-Pi-Dienst in `pi/`,
gemeinsame Oberfläche `web/index.html`. Sprache für Nutzer, UI und Doku: Deutsch. Commit-Nachrichten: Englisch, ausführlicher Text.

## Den Pi bedienen

Der Nutzer will den Pi **nicht selbst per SSH bedienen**. Alles läuft über `pi/pi.sh` und `pi/install.sh`. Beide fragen nie nach
etwas; Ziel steht in `.pi-target` (nicht im Repo, schreibt `pi/make_sd.sh`). Voraussetzung: Mac im selben Netz wie der Pi.

| Auftrag | Befehl |
|---|---|
| Wie geht's dem Pi? | `./pi/pi.sh status` |
| Update aufspielen (nach Commit) | `./pi/pi.sh update` (Optionen wie `--redetect`, `--tx-pin N --rx-pin N`) |
| Nach dem ersten Einschalten warten | `./pi/pi.sh wait 20` (im Hintergrund starten) |
| Fehlersuche | `./pi/pi.sh logs 100`, `./pi/pi.sh hardware`, `./pi/pi.sh run 'BEFEHL'` |
| Neustart | `./pi/pi.sh restart` (Dienst) / `./pi/pi.sh reboot` (Pi) |
| Rollladen fahren | `./pi/pi.sh send up\|stop\|down [GERAET]` |

Vor `update`, `reboot`, `send` und Änderungen auf dem Pi kurz sagen, was passiert. `send` bewegt echte Rollläden bei Papa.

## Neue SD-Karte

`./pi/make_sd.sh --user NAME --ssid "WLAN" [--disk /dev/diskN] [--ort "lat, lon"]` im Terminal-Panel der App starten
(`run_in_terminal`), nicht über Bash: Der Nutzer tippt dort selbst das WLAN-Passwort, `ja` und das Mac-Admin-Passwort.
Diese Eingaben nie selbst machen. Die Karte wird komplett gelöscht: Disk vorher mit `diskutil list external physical` prüfen.
Danach Pi-Zugang nur per SSH-Schlüssel `~/.ssh/id_ed25519` dieses Macs, `sudo` ohne Passwort.

## Entwicklung

- Tests: `python3 -m unittest discover -s pi/tests`
- Lokal ohne Hardware: `echo '{"backend":"dummy"}' > /tmp/hw.json` und
  `PYTHONPATH=pi ROLLLADEN_PORT=8099 ROLLLADEN_HW=/tmp/hw.json ROLLLADEN_STATE=/tmp/rl ROLLLADEN_WEB=web python3 -m rollladen`
- `web/index.html` muss für ESP32 und Pi funktionieren (Pi-Extras nur bei `S.platform==='pi'`).
  Nach Änderungen `python3 tools/embed_html.py` (erzeugt `src/web_ui.h`, nicht im Repo).
- Senden/Anlernen auf echter Hardware ist noch ungetestet (Stand Dez. 2026).
