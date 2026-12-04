#!/bin/bash
# Fernsteuerung des Rollladen-Pi vom Mac aus. Fragt nie nach etwas (fuer Claude gedacht):
# Anmeldung per SSH-Schluessel, sudo ohne Passwort (so richtet make_sd.sh den Pi ein).
#
#   ./pi/pi.sh status              erreichbar? Dienst, Funkmodul, Uhrzeit, Erstinstallation
#   ./pi/pi.sh wait [MIN]          warten, bis die Website laeuft (nach dem ersten Einschalten)
#   ./pi/pi.sh update [OPTIONEN]   aktuellen Stand aufspielen (Optionen wie install.sh, z.B. --redetect)
#   ./pi/pi.sh logs [N]            letzte N Logzeilen (Dienst + Erstinstallation)
#   ./pi/pi.sh hardware            Bericht der Funkmodul-Erkennung
#   ./pi/pi.sh restart | reboot    Dienst bzw. ganzen Pi neu starten
#   ./pi/pi.sh send up|stop|down [GERAET]   Rollladen fahren (-1 = alle)
#   ./pi/pi.sh run 'BEFEHL'        beliebigen Befehl auf dem Pi ausfuehren
#
# Ziel: --target BENUTZER@HOST, sonst $PI_TARGET, sonst die Datei .pi-target im Repo
# (schreibt make_sd.sh), sonst BENUTZER@rollladen.local mit dem Mac-Benutzernamen.
set -euo pipefail
cd "$(dirname "$0")/.."

TARGET="${PI_TARGET:-}"
if [ "${1:-}" = --target ]; then TARGET="$2"; shift 2; fi
[ -z "$TARGET" ] && [ -s .pi-target ] && TARGET=$(head -1 .pi-target)
[ -z "$TARGET" ] && TARGET="$USER@rollladen.local"
HOST="${TARGET#*@}"
URL="http://$HOST"

SSH=(ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=8
     -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -o LogLevel=ERROR)

die() { echo "FEHLER: $*" >&2; exit 1; }

resolves() { python3 -I -c 'import socket, sys; socket.getaddrinfo(sys.argv[1], 22)' "$HOST" 2>/dev/null; }

need_ssh() {
  resolves || die "$HOST nicht gefunden. Ist der Pi an und der Mac im selben WLAN?"
  local err
  if ! err=$("${SSH[@]}" "$TARGET" true 2>&1); then
    case "$err" in
      *"Permission denied"*) die "Pi laesst $TARGET nicht per Schluessel rein ($err). Benutzer/Schluessel pruefen." ;;
      *"HOST IDENTIFICATION HAS CHANGED"*|*"Host key verification failed"*)
        die "Neuer Host-Schluessel (Karte neu geschrieben?). Beheben mit: ssh-keygen -R $HOST" ;;
      *) die "SSH zu $TARGET klappt nicht: $err" ;;
    esac
  fi
}

remote() { "${SSH[@]}" "$TARGET" "$@"; }

state_json() { curl -fsS --max-time 5 "$URL/api/state"; }

print_state() {
  python3 -I -c '
import json, sys
s = json.load(sys.stdin)
print("Website:     OK (Version %s)" % s.get("version"))
print("Funkmodul:   %s%s" % (s.get("radioName"), "" if s.get("radioOk") else "  -> " + (s.get("radioMsg") or "FEHLER")))
print("Uhrzeit:     %s" % ((s.get("date", "") + " " + s.get("time", "")) if s.get("timeOk") else "noch nicht synchron"))
print("Adresse:     http://%s  (WLAN %s)" % (s.get("ip"), "%s dBm" % s["rssi"] if s.get("rssi") is not None else "Kabel/?"))
for i, d in enumerate(s.get("devices", [])):
    n = sum(1 for k in ("up", "stop", "down") if d.get(k))
    print("Rollladen %d: %s  (%d/3 Tasten angelernt)" % (i, d.get("name"), n))
print("Zeitplan:    %d Eintraege%s" % (len(s.get("schedules", [])), ", PAUSIERT" if s.get("paused") else ""))
'
}

cmd="${1:-status}"; shift || true
case "$cmd" in
  status)
    echo "Ziel:        $TARGET"
    if ! resolves; then echo "Pi:          nicht im Netz gefunden ($HOST)"; exit 1; fi
    if J=$(state_json 2>/dev/null); then print_state <<<"$J"; else echo "Website:     antwortet nicht"; fi
    if "${SSH[@]}" "$TARGET" true 2>/dev/null; then
      remote 'echo "SSH:         OK, $(tr -d "\0" </proc/device-tree/model 2>/dev/null), $(uptime -p)"
        echo "Dienst:      $(systemctl is-active rollladen 2>/dev/null)"
        if [ -f /etc/rollladen/installed ]; then echo "Einrichtung: fertig seit $(cat /etc/rollladen/installed)"
        else echo "Einrichtung: $(systemctl is-active rollladen-firstboot 2>/dev/null) (laeuft noch oder fehlgeschlagen)"; fi
        command -v vcgencmd >/dev/null && echo "Temperatur:  $(vcgencmd measure_temp | cut -d= -f2)"
        echo "Speicher:    $(df -h / | awk "NR==2{print \$4\" frei\"}")"'
    else
      echo "SSH:         nicht moeglich (laeuft die Erstinstallation noch? sonst Schluessel pruefen)"
    fi
    ;;
  wait)
    MIN="${1:-20}"
    echo "Warte bis zu $MIN Minuten auf $URL ..."
    end=$(( $(date +%s) + MIN * 60 ))
    while [ "$(date +%s)" -lt "$end" ]; do
      if J=$(state_json 2>/dev/null); then echo "Laeuft."; print_state <<<"$J"; exit 0; fi
      sleep 15
    done
    die "Nach $MIN Minuten keine Antwort. './pi/pi.sh logs' zeigt, woran es haengt (sofern SSH geht)."
    ;;
  update)
    need_ssh
    exec ./pi/install.sh "$@" "$TARGET"
    ;;
  logs)
    need_ssh
    N="${1:-60}"
    remote "echo '--- Erstinstallation:'; tail -n 25 /boot/firmware/rollladen/installation-log.txt 2>/dev/null || echo '(kein Log)';
            echo '--- Dienst rollladen:'; sudo journalctl -u rollladen -n $N --no-pager"
    ;;
  hardware)
    curl -fsS --max-time 5 "$URL/hardware" 2>/dev/null || { need_ssh; remote 'cat /etc/rollladen/hardware-report.txt'; }
    ;;
  restart)
    need_ssh
    remote 'sudo systemctl restart rollladen'
    exec "$0" --target "$TARGET" wait 1
    ;;
  reboot)
    need_ssh
    remote 'sudo systemctl reboot' || true
    echo "Pi startet neu ..."
    sleep 20
    exec "$0" --target "$TARGET" wait 5
    ;;
  send)
    act="${1:-}"; dev="${2:--1}"
    case "$act" in up|stop|down) ;; *) die "send up|stop|down [GERAET]" ;; esac
    curl -sS --max-time 15 -X POST --data-urlencode "act=$act" --data-urlencode "dev=$dev" "$URL/api/cmd"; echo
    ;;
  run)
    need_ssh
    remote "$@"
    ;;
  -h|--help|help)
    sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
    ;;
  *)
    die "Unbekannter Befehl: $cmd (./pi/pi.sh help)"
    ;;
esac
