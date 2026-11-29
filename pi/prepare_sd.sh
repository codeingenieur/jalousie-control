#!/bin/bash
# Bereitet eine frisch mit dem Raspberry Pi Imager geflashte SD-Karte vor.
# Beim ersten Einschalten installiert sich die Rollladen-Steuerung dann von selbst.
#
#   ./pi/prepare_sd.sh                                  Karte unter /Volumes/bootfs
#   ./pi/prepare_sd.sh --ort "53.5300, 8.1100"          Standort gleich mit eintragen
#   ./pi/prepare_sd.sh --tx-pin 17 --rx-pin 27          einfache GPIO-Module, Pins von Hand
#   ./pi/prepare_sd.sh --volume /Volumes/boot           anderer Pfad der Boot-Partition
#   ./pi/prepare_sd.sh --no-eject                       Karte nicht auswerfen
set -euo pipefail
cd "$(dirname "$0")/.."

VOL=/Volumes/bootfs ORT="" EJECT=1 OPTS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --volume) VOL="$2"; shift ;;
    --ort) ORT="$2"; shift ;;
    --no-eject) EJECT=0 ;;
    --tx-pin|--rx-pin) OPTS+=("$1" "$2"); shift ;;
    --dummy|--keep-hostname) OPTS+=("$1") ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unbekannte Option: $1"; exit 2 ;;
  esac
  shift
done

if [ ! -f "$VOL/cmdline.txt" ] || [ ! -f "$VOL/config.txt" ]; then
  echo "Keine Raspberry-Pi-Boot-Partition unter $VOL gefunden."
  echo "SD-Karte nach dem Flashen wieder einstecken (oder --volume angeben)."
  ls -d /Volumes/* 2>/dev/null | sed 's/^/  gefunden: /'
  exit 1
fi

if [ -f "$VOL/user-data" ]; then MODE=cloudinit
elif [ -f "$VOL/firstrun.sh" ]; then MODE=firstrun
else
  echo "Auf der Karte fehlen die Imager-Einstellungen (Benutzer, WLAN, SSH)."
  echo "Im Raspberry Pi Imager vor dem Schreiben unter 'Einstellungen bearbeiten' / 'Anpassen'"
  echo "Hostname, Benutzer, WLAN und SSH setzen und die Karte neu flashen."
  exit 1
fi
echo "Boot-Partition: $VOL  (Imager-Einrichtung: $MODE)"

# Dateien kopieren (ohne macOS-Metadaten)
DEST="$VOL/rollladen"
rm -rf "$DEST"
mkdir -p "$DEST/bundle/pi" "$DEST/bundle/web"
cp -RX pi/rollladen "$DEST/bundle/pi/"
cp -X pi/setup_pi.sh pi/rollladen.service "$DEST/bundle/pi/"
cp -X web/index.html "$DEST/bundle/web/"
cp -X pi/firstboot/firstboot.sh pi/firstboot/hook.sh pi/firstboot/rollladen-firstboot.service "$DEST/"
find "$DEST" \( -name __pycache__ -o -name '._*' -o -name .DS_Store \) -prune -exec rm -rf {} +
printf '%s\n' "${OPTS[*]-}" > "$DEST/options"

# Startkonfiguration (Standort)
if [ -n "$ORT" ]; then
  python3 - "$ORT" "$DEST/config.json" <<'EOF'
import json, re, sys
m = re.match(r"\s*(-?\d+(?:[.,]\d+)?)\s*[,; ]\s*(-?\d+(?:[.,]\d+)?)\s*$", sys.argv[1])
if not m:
    sys.exit("--ort bitte als \"53.5300, 8.1100\" angeben")
lat, lon = (float(x.replace(",", ".")) for x in m.groups())
if abs(lat) > 90 or abs(lon) > 180:
    sys.exit("Ungueltige Koordinaten")
json.dump({"lat": lat, "lon": lon}, open(sys.argv[2], "w"))
print("Standort: %.4f, %.4f" % (lat, lon))
EOF
fi

# SPI einschalten (spart einen Neustart beim ersten Start)
if ! grep -q '^dtparam=spi=on' "$VOL/config.txt"; then
  printf '\n# Rollladen-Steuerung (CC1101)\ndtparam=spi=on\n' >> "$VOL/config.txt"
  echo "SPI eingeschaltet"
fi

# Erststart-Aufruf in die Imager-Einrichtung einhaengen
python3 - "$MODE" "$VOL" <<'EOF'
import re, sys
mode, vol = sys.argv[1], sys.argv[2]
hook = "for d in /boot/firmware /boot; do [ -f $d/rollladen/hook.sh ] && bash $d/rollladen/hook.sh {arg} && break; done"
mark = "rollladen/hook.sh"

if mode == "cloudinit":
    p = vol + "/user-data"
    s = open(p, encoding="utf-8").read()
    if mark in s:
        print("user-data: schon eingetragen")
        sys.exit(0)
    item = "- [ sh, -c, '%s' ]" % hook.format(arg="--start")
    lines = s.split("\n")
    idx = next((i for i, l in enumerate(lines) if re.match(r"^runcmd:\s*$", l)), None)
    if idx is None:
        if not s.endswith("\n"):
            s += "\n"
        s += "runcmd:\n  %s\n" % item
    else:
        # Einrueckung der vorhandenen Eintraege uebernehmen
        nxt = next((l for l in lines[idx + 1:] if l.strip()), "")
        ind = re.match(r"^(\s*)-", nxt).group(1) if re.match(r"^\s*-", nxt) else "  "
        lines.insert(idx + 1, ind + item)
        s = "\n".join(lines)
    open(p, "w", encoding="utf-8").write(s)
    print("user-data: runcmd ergaenzt")
else:
    p = vol + "/firstrun.sh"
    s = open(p, encoding="utf-8").read()
    if mark in s:
        print("firstrun.sh: schon eingetragen")
        sys.exit(0)
    lines = s.split("\n")
    call = hook.format(arg="")
    idx = next((i for i, l in enumerate(lines) if re.match(r"^\s*rm -f .*firstrun\.sh", l)), None)
    if idx is None:
        idx = max(i for i, l in enumerate(lines) if l.strip().startswith("exit 0")) if any(
            l.strip().startswith("exit 0") for l in lines) else len(lines)
    lines.insert(idx, call)
    open(p, "w", encoding="utf-8").write("\n".join(lines))
    print("firstrun.sh: Aufruf ergaenzt")
EOF

# Plausibilitaet: Hostname und WLAN
HOSTSET=$(grep -h -E '^hostname:|set_hostname|CURRENT_HOSTNAME' "$VOL/user-data" "$VOL/firstrun.sh" 2>/dev/null | head -1 || true)
[ -n "$HOSTSET" ] && echo "Hostname laut Imager: $(echo "$HOSTSET" | tr -s ' ' | cut -c1-60)"
if ! grep -q -i -E 'ssid|access-points|wifis|set_wlan|wpa' "$VOL/network-config" "$VOL/firstrun.sh" "$VOL/user-data" 2>/dev/null; then
  echo "HINWEIS: Kein WLAN in den Imager-Einstellungen gefunden. Dann muss der Pi per LAN-Kabel ans Netz."
fi

sync
echo
echo "Karte ist fertig vorbereitet."
if [ $EJECT = 1 ]; then
  diskutil eject "$VOL" >/dev/null && echo "Karte ausgeworfen. Kann jetzt in den Pi."
fi
cat <<'EOF'

Vor Ort:
  1. Karte in den Pi, Strom an.
  2. 5-15 Minuten warten (Pakete werden aus dem Internet geladen).
  3. Am Handy/Mac im selben WLAN: http://rollladen.local
     Funkmodul-Erkennung: http://rollladen.local/hardware
  Falls die Seite nicht kommt: Karte in den Mac, Datei rollladen/installation-log.txt lesen.
EOF
