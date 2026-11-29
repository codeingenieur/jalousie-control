#!/bin/bash
# Laeuft AUF dem Pi (wird von install.sh hochgeladen und mit sudo gestartet).
#   --detect-only     nur Abhaengigkeiten installieren und Hardware-Bericht zeigen
#   --redetect        Hardware neu erkennen, auch wenn hardware.json schon existiert
#   --keep-hostname   Hostnamen nicht auf "rollladen" aendern
#   --tx-pin N / --rx-pin N   einfache GPIO-Module, Pins von Hand
#   --dummy           Testmodus ohne Funk
#   --config FILE     Startkonfiguration (Standort usw.), nur wenn noch keine existiert
# Exit 10 = Neustart noetig (SPI wurde eingeschaltet), danach erneut ausfuehren.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/rollladen
ETC=/etc/rollladen
HW=$ETC/hardware.json
HOST=rollladen

DETECT_ONLY=0 REDETECT=0 KEEP_HOST=0 TX="" RX="" DUMMY=0 INITCFG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --detect-only) DETECT_ONLY=1 ;;
    --redetect) REDETECT=1 ;;
    --keep-hostname) KEEP_HOST=1 ;;
    --tx-pin) TX="$2"; shift ;;
    --rx-pin) RX="$2"; shift ;;
    --dummy) DUMMY=1 ;;
    --config) INITCFG="$2"; shift ;;
    *) echo "Unbekannte Option: $1"; exit 2 ;;
  esac
  shift
done

say() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
[ "$(id -u)" = 0 ] || { echo "Bitte mit sudo ausfuehren"; exit 1; }

say "Pakete installieren"
export DEBIAN_FRONTEND=noninteractive
NEED=""
for p in python3 python3-lgpio python3-spidev python3-serial avahi-daemon usbutils; do
  dpkg -s "$p" >/dev/null 2>&1 || NEED="$NEED $p"
done
if [ -n "$NEED" ]; then
  dpkg --configure -a || true   # falls eine fruehere Installation unterbrochen wurde
  apt-get update -q
  apt-get install -y -q $NEED
else
  echo "alles schon da"
fi

say "SPI pruefen"
if ! ls /dev/spidev* >/dev/null 2>&1; then
  if command -v raspi-config >/dev/null; then
    raspi-config nonint do_spi 0 || true
  else
    grep -q '^dtparam=spi=on' /boot/firmware/config.txt 2>/dev/null || echo 'dtparam=spi=on' >> /boot/firmware/config.txt
  fi
  dtparam spi=on 2>/dev/null || true
  sleep 1
  if ! ls /dev/spidev* >/dev/null 2>&1; then
    echo "SPI wurde eingeschaltet, der Pi muss einmal neu starten."
    exit 10
  fi
fi
ls /dev/spidev*

say "Programm nach $APP kopieren"
mkdir -p "$APP/web" "$ETC"
rm -rf "$APP/rollladen"
cp -r "$SRC/pi/rollladen" "$APP/"
cp "$SRC/web/index.html" "$APP/web/"
find "$APP" -name __pycache__ -prune -exec rm -rf {} +

if [ $DETECT_ONLY = 1 ]; then
  say "Hardware-Erkennung"
  PYTHONPATH=$APP python3 -m rollladen.detect
  exit 0
fi

say "Hardware einrichten"
if [ $DUMMY = 1 ]; then
  echo '{"backend": "dummy"}' > "$HW"
elif [ -n "$TX" ]; then
  if [ -n "$RX" ]; then echo "{\"backend\": \"gpio\", \"tx\": $TX, \"rx\": $RX}" > "$HW"
  else echo "{\"backend\": \"gpio\", \"tx\": $TX}" > "$HW"; fi
elif [ $REDETECT = 1 ] || [ ! -s "$HW" ] || grep -q '"none"' "$HW"; then
  systemctl stop rollladen 2>/dev/null || true   # GPIOs freigeben
  set +e
  PYTHONPATH=$APP python3 -m rollladen.detect --write "$HW" | tee "$ETC/hardware-report.txt"
  set -e
else
  echo "Behalte $HW (neu erkennen mit --redetect)"
fi
cat "$HW" 2>/dev/null || echo '{"backend": "none"}' > "$HW"

say "Benutzer und Dienst"
for g in gpio spi dialout; do getent group $g >/dev/null || groupadd --system $g; done
id rollladen >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin rollladen
usermod -aG gpio,spi,dialout rollladen
timedatectl set-timezone Europe/Berlin || true
mkdir -p /var/lib/rollladen
if [ -n "$INITCFG" ] && [ -f "$INITCFG" ] && [ ! -f /var/lib/rollladen/config.json ]; then
  cp "$INITCFG" /var/lib/rollladen/config.json
  echo "Startkonfiguration uebernommen"
fi
chown -R rollladen:rollladen /var/lib/rollladen
timedatectl set-ntp true || true

# Port 80 frei?
systemctl stop rollladen 2>/dev/null || true
if ss -ltnH 'sport = :80' | grep -q .; then
  echo "WARNUNG: Port 80 ist schon belegt:"
  ss -ltnp 'sport = :80'
  echo "Bitte den anderen Webserver stoppen (z.B. 'sudo systemctl disable --now lighttpd')."
fi

cp "$SRC/pi/rollladen.service" /etc/systemd/system/rollladen.service
systemctl daemon-reload
systemctl enable rollladen >/dev/null
systemctl restart --no-block rollladen

if [ $KEEP_HOST = 0 ] && [ "$(hostname)" != "$HOST" ]; then
  say "Hostname -> $HOST (erreichbar als $HOST.local)"
  if command -v raspi-config >/dev/null; then
    raspi-config nonint do_hostname "$HOST"
  else
    hostnamectl set-hostname "$HOST"
    sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t$HOST/" /etc/hosts
  fi
  systemctl restart avahi-daemon || true
fi

say "Test"
ok=0
for i in $(seq 1 40); do
  if python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1/api/state',timeout=2).status==200 else 1)" 2>/dev/null; then ok=1; break; fi
  sleep 1
done
if [ $ok = 1 ]; then
  python3 - <<'EOF'
import json, urllib.request
s = json.load(urllib.request.urlopen("http://127.0.0.1/api/state"))
print("Funk:   ", s["radioName"], "OK" if s["radioOk"] else "-> " + s["radioMsg"])
print("Uhrzeit:", (s.get("date", "") + " " + s.get("time", "")) if s["timeOk"] else "noch nicht synchron")
print("Adresse: http://%s  /  http://%s.local" % (s["ip"], s["host"]))
EOF
else
  echo "Dienst antwortet nicht. Log:"
  journalctl -u rollladen -n 30 --no-pager
  exit 1
fi
