#!/bin/bash
# Wird von der Ersteinrichtung des Imagers aufgerufen (cloud-init runcmd oder firstrun.sh)
# und meldet nur den eigentlichen Installationsdienst an.
#   --start   sofort starten (cloud-init: laeuft spaet im ersten Start, ohne Neustart danach)
for d in /boot/firmware /boot; do
  if [ -f "$d/rollladen/firstboot.sh" ]; then
    sed "s#@DIR@#$d/rollladen#" "$d/rollladen/rollladen-firstboot.service" \
      > /etc/systemd/system/rollladen-firstboot.service
    systemctl daemon-reload 2>/dev/null || true
    systemctl enable rollladen-firstboot.service
    if [ "${1:-}" = "--start" ]; then
      systemctl start --no-block rollladen-firstboot.service
    fi
    echo "rollladen-firstboot angemeldet ($d/rollladen)"
    exit 0
  fi
done
echo "rollladen: Installationsdateien nicht gefunden" >&2
exit 0
