#!/bin/bash
# Laeuft beim ersten Start des Pi (rollladen-firstboot.service) und installiert alles.
# Liegt auf der Boot-Partition; das Protokoll landet daneben in installation-log.txt
# (am Mac lesbar, wenn man die Karte wieder einsteckt).
DIR="$(cd "$(dirname "$0")" && pwd)"
LOG="$DIR/installation-log.txt"
exec > >(tee -a "$LOG") 2>&1

echo
echo "=== $(date '+%d.%m.%Y %H:%M:%S') Rollladen-Ersteinrichtung"

echo "Warte auf Internet ..."
for i in $(seq 1 180); do
  getent hosts deb.debian.org >/dev/null 2>&1 && break
  sleep 5
done
getent hosts deb.debian.org >/dev/null 2>&1 || echo "WARNUNG: kein Internet - versuche es trotzdem"

OPTS=()
[ -s "$DIR/options" ] && read -r -a OPTS < "$DIR/options"
[ -f "$DIR/config.json" ] && OPTS+=(--config "$DIR/config.json")

rc=1
for try in 1 2 3; do
  bash "$DIR/bundle/pi/setup_pi.sh" ${OPTS[@]+"${OPTS[@]}"}
  rc=$?
  [ $rc = 0 ] && break
  if [ $rc = 10 ]; then
    echo "Neustart wegen SPI, danach geht es automatisch weiter"
    sync
    systemctl reboot
    exit 0
  fi
  echo "Versuch $try fehlgeschlagen (Code $rc), neuer Versuch in 60 s"
  sleep 60
done

cp /etc/rollladen/hardware-report.txt "$DIR/" 2>/dev/null || true
if [ $rc = 0 ]; then
  mkdir -p /etc/rollladen
  date > /etc/rollladen/installed
  systemctl disable rollladen-firstboot.service
  echo "=== FERTIG: http://rollladen.local"
else
  echo "=== FEHLER (Code $rc). Beim naechsten Einschalten wird es erneut versucht."
fi
sync
