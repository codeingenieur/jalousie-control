# Rollladen-Steuerung (Nobily / Dooya 433 MHz)

> **Raspberry Pi statt ESP32?** Siehe [pi/README.md](pi/README.md). SD-Karte erstellen mit `./pi/make_sd.sh`, dann in den Pi stecken und fertig.

Kleine Website, die direkt auf einem ESP32 läuft. Damit lassen sich die Nobily-Funkrollläden
vom Handy aus steuern, ohne Cloud, Server oder App. Mit dabei ist eine Zeitschaltuhr
(feste Uhrzeit, Sonnenauf-/-untergang oder Dämmerung, jeweils ± Minuten, mit „frühestens/spätestens“).

## Einkaufsliste (~10–15 €)

| Teil | Hinweis |
|---|---|
| ESP32 DevKit V1 (ESP-WROOM-32) | jedes Standard-ESP32-Board geht |
| CC1101-Modul **433 MHz** | z.B. das grüne 8-Pin-Modul mit Federantenne, auf **433** achten (nicht 868) |
| 7 Dupont-Kabel (Buchse–Buchse) | |
| USB-Netzteil 5 V + Kabel | |

## Verkabelung

| CC1101 | ESP32 |
|---|---|
| VCC | **3V3** (nicht 5 V!) |
| GND | GND |
| SCK | GPIO 18 |
| MISO (SO) | GPIO 19 |
| MOSI (SI) | GPIO 23 |
| CSN (CS) | GPIO 5 |
| GDO0 | GPIO 4 |
| GDO2 | bleibt frei |

Die Pinbelegung der CC1101-Module unterscheidet sich je nach Hersteller, also nach der Beschriftung auf dem Modul gehen.
Die Antenne möglichst senkrecht ausrichten. Der Standort sollte zentral liegen und nicht im Metallschrank.

## Flashen

1. [VS Code](https://code.visualstudio.com/) mit der Erweiterung **PlatformIO** installieren
2. Diesen Ordner öffnen, den ESP32 per USB anschließen
3. Unten in der Leiste auf **→ (Upload)** klicken, die Bibliotheken werden dabei automatisch geladen

Spätere Updates gehen auch über WLAN, siehe `platformio.ini` (`upload_port = rollladen.local`).

## Einrichten

1. **WLAN:** Nach dem ersten Start öffnet der ESP das WLAN **„Rollladen-Setup“**. Mit dem Handy verbinden,
   das Heim-WLAN auswählen und das Passwort eingeben.
2. **Website öffnen:** `http://rollladen.local` (klappt auf iPhone und Mac) oder über die IP-Adresse,
   die im Router steht.
   Danach im Browser **„Zum Home-Bildschirm“** wählen. So hat Papa ein App-Icon.
3. **Standort:** Unter *Einstellungen → Standort* die Koordinaten des Hauses eintragen
   (Google Maps: lange auf das Haus tippen und die Zahlen kopieren).
4. **Anlernen:** Unter *Einstellungen → Rollläden* bei **Hoch** auf „Anlernen“ tippen. Dann innerhalb von
   15 Sekunden auf der Original-Fernbedienung ▲ kurz drücken, in 1–3 m Abstand zum ESP.
   Das Gleiche für Stopp und Runter wiederholen.
   (Der Rollladen fährt dabei natürlich mit. Das ist normal.)
5. Mit **Test** prüfen, ob alles klappt.
6. **Zeitplan** anlegen, z.B.:
   - Hoch: Sonnenaufgang, frühestens 07:00, Mo–Fr
   - Hoch: Sonnenaufgang, frühestens 08:30, Sa+So
   - Runter: Sonnenuntergang +15 Min, täglich

## Wichtig: Timer der Original-Fernbedienung

Die Nobily-Fernbedienung hat selbst eine Zeitschaltuhr. Steht im Display **„auto“**, ist sie aktiv.
Wenn die Zeitplanung jetzt die Website übernimmt, den Handsender auf **manuell** umstellen
(siehe Anleitung der Fernbedienung). Sonst fahren die Rollläden zu beiden Zeitplänen.

## Wie es funktioniert

- Nobily-Motoren nutzen das **Dooya-Protokoll**: 433,92 MHz, OOK, 40 Bit
  (24 Bit ID · 8 Bit Kanal · 4 Bit Taste · 4 Bit Prüfwert) mit festem Code.
- Beim Anlernen nimmt der ESP die Telegramme der Original-Fernbedienung auf und speichert sie.
  Auch die genauen Pulslängen dieser Fernbedienung werden übernommen. Später sendet der ESP genau das Gleiche.
- Manche Dooya-Fernbedienungen senden pro Taste zwei verschiedene Telegramme (Drücken/Loslassen).
  Beides wird erkannt und nacheinander gesendet.
- Die Uhrzeit kommt per Internet (NTP). Sommer- und Winterzeit werden automatisch umgestellt.
- Die Sonnenzeiten werden auf dem ESP berechnet (Genauigkeit etwa ±2 Minuten).
- Unter *Bedienen → Automatik* lässt sich der Zeitplan pausieren, z.B. im Urlaub.

## Fehlersuche

| Problem | Lösung |
|---|---|
| „Funkmodul nicht gefunden“ | Verkabelung prüfen, besonders 3V3, MISO und CSN |
| Anlernen: „Kein Signal empfangen“ | Näher ran, Taste ~1 s halten, Batterie der Fernbedienung prüfen |
| Code angelernt, Motor reagiert nicht | *Funk (Experten)* → Wiederholungen auf 10 erhöhen, ESP näher am Rollladen aufstellen |
| Zeitplan läuft nicht | Uhrzeit unter *Einstellungen → System* prüfen (braucht Internet) |
| Seite nicht erreichbar | IP im Router nachsehen. Bei Android klappt `rollladen.local` nicht immer |

Serielle Ausgabe zum Debuggen: `pio device monitor` (115200 Baud).

## Projektaufbau

```
platformio.ini        Build-Konfiguration und Bibliotheken
src/main.cpp          Firmware: Funk, Zeitplan, Web-API
src/sun.h             Sonnenauf-/-untergangsberechnung
web/index.html        Weboberfläche (wird beim Build automatisch in src/web_ui.h eingebettet)
tools/embed_html.py   Build-Skript dafür
```

API (falls du das später in Home Assistant o.ä. einbinden willst):
`POST /api/cmd` mit `dev=0&act=up|stop|down` (`dev=-1` = alle), `GET /api/state`.
