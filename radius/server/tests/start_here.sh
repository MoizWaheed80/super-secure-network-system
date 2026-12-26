#!/bin/bash
# Starts the services by hand, for a test machine that has no systemd.
pg_ctlcluster 16 main start 2>/dev/null; pkill -x freeradius; pkill -f superradius/panel.py; sleep 1
freeradius -f -l /tmp/fr.log & nginx -s reload 2>/dev/null || nginx
setpriv --reuid srpanel --regid srpanel --clear-groups python3.12 -B /usr/local/lib/superradius/panel.py >/tmp/panel.log 2>&1 &
sleep 1.5
