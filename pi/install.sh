#!/bin/bash
# Spielt die Rollladen-Steuerung vom Mac aus auf den Raspberry Pi.
#
#   ./pi/install.sh                                   aktualisieren (Ziel aus .pi-target)
#   ./pi/install.sh pi@raspberrypi.local              installieren / aktualisieren
#   ./pi/install.sh --detect-only pi@raspberrypi.local nur nachsehen, welche Hardware dran ist
#   ./pi/install.sh --redetect pi@rollladen.local      Funkmodul neu erkennen
#   ./pi/install.sh --tx-pin 17 --rx-pin 27 pi@...     einfache GPIO-Module, Pins von Hand
#   ./pi/install.sh --keep-hostname pi@...             Hostnamen nicht auf "rollladen" aendern
#
# Mit Schluessel-Login und sudo ohne Passwort (make_sd.sh) laeuft es ohne jede Rueckfrage.
# Ohne Terminal (z.B. von Claude gestartet) wird nie nach einem Passwort gefragt.
set -euo pipefail
cd "$(dirname "$0")/.."

ARGS=() TARGET=""
while [ $# -gt 0 ]; do
  case "$1" in
    --tx-pin|--rx-pin) ARGS+=("$1" "$2"); shift ;;
    --*) ARGS+=("$1") ;;
    *) TARGET="$1" ;;
  esac
  shift
done
[ -z "$TARGET" ] && [ -s .pi-target ] && TARGET=$(head -1 .pi-target)
if [ -z "$TARGET" ]; then
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
HOSTPART="${TARGET#*@}"

# Eine SSH-Verbindung fuer alle Schritte (Passwort nur einmal)
CM="$HOME/.ssh/cm-rollladen-%r@%h:%p"
SSH=(ssh -o ControlMaster=auto -o "ControlPath=$CM" -o ControlPersist=120 -o ConnectTimeout=10
     -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR)
TTY=()
if [ -t 0 ] && [ -t 1 ]; then TTY=(-t); else SSH+=(-o BatchMode=yes); fi

echo "Verbinde mit $TARGET ..."
"${SSH[@]}" "$TARGET" true

upload() {
  echo "Lade Dateien hoch ..."
  COPYFILE_DISABLE=1 tar -czf - --exclude __pycache__ --exclude '._*' --exclude tests \
      pi/rollladen pi/setup_pi.sh pi/rollladen.service web/index.html |
    "${SSH[@]}" "$TARGET" 'rm -rf /tmp/rollladen-install && mkdir -p /tmp/rollladen-install && tar -xzf - -C /tmp/rollladen-install'
}

run_setup() {
  set +e
  "${SSH[@]}" ${TTY[@]+"${TTY[@]}"} "$TARGET" sudo bash /tmp/rollladen-install/pi/setup_pi.sh ${ARGS[@]+"${ARGS[@]}"}
  local rc=$?
  set -e
  return $rc
}

upload
if run_setup; then rc=0; else rc=$?; fi

if [ $rc = 10 ]; then
  echo
  echo "Pi startet neu (SPI eingeschaltet) ..."
  "${SSH[@]}" "$TARGET" sudo reboot || true
  "${SSH[@]}" -O exit "$TARGET" 2>/dev/null || true
  sleep 20
  for i in $(seq 1 40); do
    "${SSH[@]}" -o ConnectTimeout=5 "$TARGET" true 2>/dev/null && break
    sleep 5
  done
  upload
  if run_setup; then rc=0; else rc=$?; fi
fi
"${SSH[@]}" -O exit "$TARGET" 2>/dev/null || true

if [ $rc != 0 ]; then
  echo "Installation fehlgeschlagen (Code $rc)."
  exit $rc
fi
case " ${ARGS[*]-} " in
  *" --detect-only "*) ;;
  *)
    echo
    echo "Fertig. Im Browser öffnen: http://rollladen.local"
    case " ${ARGS[*]-} " in *" --keep-hostname "*) echo "(bzw. http://$HOSTPART)";; *)
      echo "SSH ab jetzt: ssh ${TARGET%@*}@rollladen.local (nach dem nächsten Neustart des Pi sicher)";; esac
    ;;
esac
