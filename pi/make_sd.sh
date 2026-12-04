#!/bin/bash
# Macht in einem Durchgang eine fertige SD-Karte fuer den Rollladen-Pi:
# Raspberry Pi OS Lite (64-bit) herunterladen und schreiben, Benutzer/WLAN/SSH einrichten,
# Rollladen-Steuerung dazulegen, Karte auswerfen. Karte nur einmal einstecken.
#
#   ./pi/make_sd.sh
#   ./pi/make_sd.sh --ort "53.5300, 8.1100"          Standort gleich mit eintragen
#   ./pi/make_sd.sh --tx-pin 17 --rx-pin 27          einfache GPIO-Module, Pins von Hand
#   ./pi/make_sd.sh --dry-run                        nur zeigen, was passieren wuerde
#   ./pi/make_sd.sh --user papa --ssid "WLAN" --disk /dev/disk4   Angaben vorgeben
#
# Gefragt wird im Terminal nur, was nicht vorgegeben ist. Immer selbst eingeben:
# WLAN-Passwort, Bestaetigung 'ja' und das Admin-Passwort des Macs.
# Anmeldung am Pi nur per SSH-Schluessel dieses Macs (wird bei Bedarf angelegt).
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGER="/Applications/Raspberry Pi Imager.app/Contents/MacOS/rpi-imager"
OSLIST="https://downloads.raspberrypi.com/os_list_imagingutility_v4.json"
HOSTNAME_PI=rollladen
DRY=0 PREP_ARGS=() OPT_USER="" OPT_SSID="" OPT_DISK=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --user) OPT_USER="$2"; shift ;;
    --ssid) OPT_SSID="$2"; shift ;;
    --disk) OPT_DISK="$2"; shift ;;
    --ort|--tx-pin|--rx-pin) PREP_ARGS+=("$1" "$2"); shift ;;
    --dummy|--keep-hostname) PREP_ARGS+=("$1") ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unbekannte Option: $1"; exit 2 ;;
  esac
  shift
done

say() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mFehler: %s\033[0m\n' "$*" >&2; exit 1; }
ask() { local a; read -r -p "$1" a; printf '%s' "$a"; }

[ -x "$IMAGER" ] || die "Raspberry Pi Imager fehlt (brew install --cask raspberry-pi-imager)"

WORK=$(mktemp -d "${TMPDIR:-/tmp}/rollladen-sd.XXXXXX")
chmod 700 "$WORK"
trap 'rm -rf "$WORK"' EXIT

# ------------------------------------------------------------ 1. Image aus der offiziellen Liste
say "Aktuelles Raspberry Pi OS Lite (64-bit) suchen"
curl -fsSL --max-time 60 -o "$WORK/oslist.json" "$OSLIST" || die "OS-Liste nicht ladbar (Internet?)"
read -r IMG_URL IMG_SHA IMG_DATE < <(python3 -I - "$WORK/oslist.json" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1]))
def walk(items):
    for it in items:
        if "subitems" in it:
            r = walk(it["subitems"])
            if r: return r
        elif "/raspios_lite_arm64/" in it.get("url", ""):
            return it
r = walk(d["os_list"])
if not r: sys.exit("nicht gefunden")
print(r["url"], r.get("extract_sha256", "-"), r.get("release_date", "?"))
EOF
)
[ -n "${IMG_URL:-}" ] || die "Raspberry Pi OS Lite nicht in der Liste gefunden"
echo "Image: $(basename "$IMG_URL")  (vom $IMG_DATE, laeuft auf Pi 3, 4, 5 und Zero 2)"

# ------------------------------------------------------------ 2. SD-Karte waehlen
say "SD-Karte suchen"
DISKS=()
BOOTDISK=$(diskutil info / 2>/dev/null | sed -n 's/^ *Part of Whole: *//p')
while read -r dev; do
  [ -n "$dev" ] || continue
  [ "$dev" = "/dev/$BOOTDISK" ] && continue
  info=$(diskutil info "$dev")
  # extern (USB-Kartenleser) oder eingebauter SD-Kartenleser; nie die interne SSD
  if grep -q -E 'Device Location: *Internal|Internal: *Yes' <<<"$info"; then
    grep -q -E 'Protocol: *(Secure Digital|SD)' <<<"$info" || continue
  fi
  bytes=$(sed -n 's/.*Disk Size:.*(\([0-9]*\) Bytes).*/\1/p' <<<"$info")
  [ -n "$bytes" ] && [ "$bytes" -gt 3000000000 ] && [ "$bytes" -lt 300000000000 ] || continue
  name=$(sed -n 's/^ *Media Name: *//p' <<<"$info")
  DISKS+=("$dev|$((bytes / 1000000000)) GB|$name")
done < <(diskutil list physical 2>/dev/null | sed -n 's#^\(/dev/disk[0-9]*\) .*#\1#p')

if [ ${#DISKS[@]} -eq 0 ]; then
  [ $DRY = 1 ] && { echo "(Probelauf: keine Karte gefunden, nehme /dev/diskX)"; DISKS=("/dev/diskX|32 GB|Probelauf"); } \
    || die "Keine SD-Karte gefunden. Karte einstecken (Kartenleser/Adapter) und erneut starten."
fi
for i in "${!DISKS[@]}"; do
  IFS='|' read -r d s n <<<"${DISKS[$i]}"
  echo "  [$((i + 1))] $d  $s  $n"
  { diskutil list "$d" 2>/dev/null | sed -n 's/^ *[0-9]*: *\([^ ].*\)$/        \1/p' | head -4; } || true
done
CHOICE=""
if [ -n "$OPT_DISK" ]; then
  for i in "${!DISKS[@]}"; do [ "${DISKS[$i]%%|*}" = "$OPT_DISK" ] && CHOICE=$((i + 1)); done
  [ -n "$CHOICE" ] || die "$OPT_DISK ist keine gefundene SD-Karte"
elif [ ${#DISKS[@]} -eq 1 ]; then CHOICE=1
else CHOICE=$(ask "Welche Karte? Nummer: "); fi
[[ "$CHOICE" =~ ^[0-9]+$ ]] && [ "$CHOICE" -ge 1 ] && [ "$CHOICE" -le ${#DISKS[@]} ] || die "Ungueltige Auswahl"
IFS='|' read -r DEV DSIZE DNAME <<<"${DISKS[$((CHOICE - 1))]}"

# ------------------------------------------------------------ 3. Angaben
say "Einstellungen fuer den Pi"
PI_USER="$OPT_USER"
[ -n "$PI_USER" ] || { PI_USER=$(ask "Benutzername auf dem Pi [$USER]: "); PI_USER=${PI_USER:-$USER}; }
PI_USER=$(tr 'A-Z' 'a-z' <<<"$PI_USER")
[[ "$PI_USER" =~ ^[a-z][a-z0-9_-]{0,30}$ ]] && [ "$PI_USER" != root ] || die "Benutzername nur Kleinbuchstaben/Ziffern, z.B. papa"

CUR_SSID=$(networksetup -getairportnetwork en0 2>/dev/null | sed -n 's/^Current Wi-Fi Network: //p' || true)
SSID="$OPT_SSID"
[ -n "$SSID" ] || { SSID=$(ask "WLAN-Name${CUR_SSID:+ [$CUR_SSID]}: "); SSID=${SSID:-$CUR_SSID}; }
[ -n "$SSID" ] || die "WLAN-Name fehlt"
while :; do
  read -r -s -p "WLAN-Passwort (wird nicht angezeigt): " WIFI_PW; echo
  [ ${#WIFI_PW} -ge 8 ] && [ ${#WIFI_PW} -le 63 ] && break
  echo "WPA-Passwoerter haben 8 bis 63 Zeichen. Nochmal:"
done

KEY="$HOME/.ssh/id_ed25519"
if [ ! -f "$KEY.pub" ]; then
  echo
  echo "Dieser Mac hat noch keinen SSH-Schluessel. Damit meldet man sich spaeter am Pi an (ohne Passwort)."
  a=$(ask "Schluessel jetzt anlegen ($KEY)? [J/n] ")
  case "$a" in n|N|nein) die "Ohne Schluessel ist kein Zugang zum Pi moeglich." ;; esac
  if [ $DRY = 0 ]; then
    mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
    ssh-keygen -q -t ed25519 -N "" -C "$USER@$(scutil --get LocalHostName 2>/dev/null || hostname) rollladen" -f "$KEY"
    echo "Angelegt: $KEY.pub"
  else
    echo "(Probelauf: wuerde $KEY anlegen)"
  fi
fi
PUBKEY=$( [ -f "$KEY.pub" ] && cat "$KEY.pub" || echo "ssh-ed25519 AAAA-PROBELAUF probelauf")

# ------------------------------------------------------------ 4. cloud-init-Dateien
WIFI_PW="$WIFI_PW" python3 -I - "$WORK" "$PI_USER" "$HOSTNAME_PI" "$PUBKEY" "$SSID" <<'EOF'
import json, os, sys
work, user, host, key, ssid = sys.argv[1:6]
pw = os.environ["WIFI_PW"]
def q(s):  # JSON-Strings sind gueltiges YAML und sicher gequotet
    return json.dumps(s, ensure_ascii=False)
ud = f"""#cloud-config
hostname: {host}
manage_etc_hosts: true
timezone: Europe/Berlin
keyboard:
  model: pc105
  layout: de
users:
- name: {q(user)}
  groups: users,adm,dialout,audio,netdev,video,plugdev,cdrom,games,input,gpio,spi,i2c,render,sudo
  shell: /bin/bash
  lock_passwd: true
  sudo: ALL=(ALL) NOPASSWD:ALL
  ssh_authorized_keys:
  - {q(key)}
enable_ssh: true
ssh_pwauth: false
runcmd:
- [ rfkill, unblock, wifi ]
"""
nc = f"""network:
  version: 2
  wifis:
    renderer: NetworkManager
    wlan0:
      dhcp4: true
      optional: true
      regulatory-domain: "DE"
      access-points:
        {q(ssid)}:
          password: {q(pw)}
"""
for name, text in (("user-data", ud), ("network-config", nc)):
    p = os.path.join(work, name)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
EOF
unset WIFI_PW

# ------------------------------------------------------------ 5. Zusammenfassung
say "Zusammenfassung"
cat <<EOF
  Karte:      $DEV  ($DSIZE, $DNAME)  -> wird KOMPLETT GELOESCHT
  System:     Raspberry Pi OS Lite 64-bit vom $IMG_DATE
  Hostname:   $HOSTNAME_PI   (http://$HOSTNAME_PI.local)
  Benutzer:   $PI_USER  (Anmeldung nur mit SSH-Schluessel dieses Macs)
  WLAN:       $SSID
  Extras:     ${PREP_ARGS[*]-keine}
EOF
if [ $DRY = 1 ]; then
  echo; echo "Probelauf: es wurde nichts geschrieben. Erzeugte Einstellungen:"
  sed 's/^/    /' "$WORK/user-data"
  sed -E 's/(password: ).*/\1"********"/; s/^/    /' "$WORK/network-config"
  exit 0
fi
a=$(ask "Karte jetzt beschreiben? Zum Bestaetigen 'ja' tippen: ")
[ "$a" = ja ] || die "Abgebrochen, nichts geschrieben."

# ------------------------------------------------------------ 6. Schreiben
say "Schreiben (Download ca. 500 MB, dauert einige Minuten; danach Admin-Passwort des Macs)"
diskutil unmountDisk "$DEV" >/dev/null 2>&1 || true
SHAOPT=(); [ "$IMG_SHA" != "-" ] && SHAOPT=(--sha256 "$IMG_SHA")
set +e
sudo "$IMAGER" --cli --disable-eject ${SHAOPT[@]+"${SHAOPT[@]}"} \
  --cloudinit-userdata "$WORK/user-data" --cloudinit-networkconfig "$WORK/network-config" \
  "$IMG_URL" "$DEV" 2>&1 | grep --line-buffered -v -E 'initialized|Optimal async|log callback|background|Text scale|Font engine'
RC=${PIPESTATUS[0]}
set -e
[ "$RC" = 0 ] || die "Schreiben fehlgeschlagen (Code $RC, siehe oben)."
rm -f "$WORK/network-config"

# ------------------------------------------------------------ 7. Rollladen-Dateien dazulegen
say "Boot-Partition einbinden"
VOL=""
for i in $(seq 1 20); do
  diskutil mountDisk "$DEV" >/dev/null 2>&1 || true
  VOL=$(diskutil info "${DEV}s1" 2>/dev/null | sed -n 's/^ *Mount Point: *//p')
  [ -n "$VOL" ] && [ -f "$VOL/cmdline.txt" ] && break
  sleep 1
done
[ -n "$VOL" ] && [ -f "$VOL/cmdline.txt" ] || die "Boot-Partition nicht gefunden. Karte neu einstecken und ./pi/prepare_sd.sh ausfuehren."
[ -f "$VOL/user-data" ] || die "Einstellungen fehlen auf der Karte ($VOL/user-data)."
./pi/prepare_sd.sh --volume "$VOL" ${PREP_ARGS[@]+"${PREP_ARGS[@]}"}

# Fuer pi.sh / install.sh merken; alten Host-Schluessel vergessen (neue Karte = neuer Schluessel)
echo "$PI_USER@$HOSTNAME_PI.local" > .pi-target
ssh-keygen -R "$HOSTNAME_PI.local" >/dev/null 2>&1 || true

cat <<EOF

Karte in den Pi, Strom an. Status/Updates danach ohne Rueckfragen:
  ./pi/pi.sh wait      ./pi/pi.sh status      ./pi/pi.sh update
EOF
