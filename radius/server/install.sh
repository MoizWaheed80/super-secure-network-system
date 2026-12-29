#!/bin/bash
# Installs Super Radius on Ubuntu 24.04. Safe to run again: customers and secrets are kept.
# Usage: sudo bash install.sh ROUTER_IP
set -euo pipefail
ROUTER_IP=${1:-}
cd "$(dirname "$(readlink -f "$0")")"
fail() { echo "STOPPED: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || fail "run it with sudo"
. /etc/os-release; [ "$ID $VERSION_ID" = "ubuntu 24.04" ] || fail "this needs Ubuntu 24.04, and this machine has $PRETTY_NAME"
[[ $ROUTER_IP =~ ^[0-9]+(\.[0-9]+){3}$ ]] || fail "add the router's address, for example: sudo bash install.sh 192.168.56.2"
R=/etc/freeradius/3.0
if [ -d $R/sites-enabled ] && [ ! -f /etc/superradius/config.ini ]; then fail "FreeRADIUS is already in use on this machine. Use a clean server."; fi
command -v ss >/dev/null && command -v ip >/dev/null || fail "the ss and ip programs are missing: sudo apt install iproute2"
# Never land on a machine that already does another job, such as the running RADIUS system.
if [ ! -f /etc/superradius/config.ini ]; then
  BUSY=$(ss -Hlntu | awk '{print $5}' | sed 's/.*://' | grep -xE '80|443|1812|1813|3306|5432' | sort -un | paste -sd' ' || true)
  [ -z "$BUSY" ] || fail "this machine already runs other services (ports $BUSY). Nothing was changed. Use a clean Ubuntu machine."
fi
ip -4 -o addr show | grep -qF " $ROUTER_IP/" && fail "$ROUTER_IP is this machine's own address. Give the router's address."

echo "1/5 Installing programs"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q >/dev/null
mkdir -p /etc/superradius; chmod 700 /etc/superradius
new_secret() { openssl rand -hex 16; }
if [ ! -f /etc/superradius/config.ini ]; then
  (umask 077; printf '[db]\nadmin_password=%s\nradius_password=%s\npanel_password=%s\n[local]\nsecret=%s\n' "$(new_secret)" "$(new_secret)" "$(new_secret)" "$(new_secret)" > /etc/superradius/config.ini)
fi
apt-get install -y -q freeradius freeradius-postgresql freeradius-utils postgresql python3-psycopg2 cron nginx-light openssl curl xz-utils >/dev/null
conf() { sed -n "s/^$1=//p" /etc/superradius/config.ini; }

echo "2/5 Setting up the database"
pg_ctlcluster 16 main start 2>/dev/null || true
for i in $(seq 30); do pg_isready -q && break; sleep 1; done
sql() { runuser -u postgres -- psql -qv ON_ERROR_STOP=1 "$@"; }
for role in superradius:admin_password freeradius:radius_password srpanel:panel_password; do
  r=${role%%:*}; sql -tc "SELECT 1 FROM pg_roles WHERE rolname='$r'" | grep -q 1 || sql -c "CREATE ROLE $r LOGIN"
  echo "ALTER ROLE $r PASSWORD '$(conf "${role##*:}")'" | sql
done
sql -tc "SELECT 1 FROM pg_database WHERE datname='superradius'" | grep -q 1 || sql -c "CREATE DATABASE superradius OWNER superradius"
sql -c "ALTER DATABASE superradius SET timezone TO 'Asia/Karachi'"
PGOPTIONS='-c client_min_messages=warning' PGPASSWORD=$(conf admin_password) psql -h 127.0.0.1 -U superradius -1 -qv ON_ERROR_STOP=1 superradius < schema.sql
L=/usr/local/lib/superradius
mkdir -p $L; rm -rf $L/web; cp -r lib/*.py web schema.sql $L/; chmod -R u=rwX,go=rX $L; chmod 755 $L/superradius.py
ln -sf $L/superradius.py /usr/local/sbin/superradius

echo "3/5 Setting up RADIUS"
rm -f $R/sites-enabled/* $R/mods-enabled/eap
(umask 027
 sed "s/@DB_PASSWORD@/$(conf radius_password)/" freeradius/sql > $R/mods-available/superradius-sql
 cp freeradius/site $R/sites-available/superradius
 printf 'client localhost {\n\tipaddr = 127.0.0.1\n\tsecret = %s\n}\n' "$(conf secret)" > $R/clients.conf)
chgrp freerad $R/mods-available/superradius-sql $R/sites-available/superradius $R/clients.conf
chmod 640 $R/mods-available/superradius-sql $R/clients.conf
ln -sf ../mods-available/superradius-sql $R/mods-enabled/sql
ln -sf ../sites-available/superradius $R/sites-enabled/default
superradius router ensure "$ROUTER_IP" --name main
freeradius -CX > /etc/superradius/check.log 2>&1 || fail "RADIUS settings did not pass the check. Send the last lines of /etc/superradius/check.log"
mkdir -p /etc/systemd/system/freeradius.service.d
printf '[Unit]\nAfter=postgresql.service\n[Service]\nRestart=always\nRestartSec=3\n' > /etc/systemd/system/freeradius.service.d/superradius.conf
cat > /etc/cron.d/superradius <<'C'
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
*/5 * * * * root superradius maintain
* * * * * root superradius apply
30 3 * * * root superradius backup >/dev/null
C

echo "4/5 Setting up the web panel"
id srpanel >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin srpanel
(umask 077; printf '[db]\npanel_password=%s\n[local]\nsecret=%s\n' "$(conf panel_password)" "$(conf secret)" > /etc/superradius-panel.ini)
chown srpanel: /etc/superradius-panel.ini
if [ ! -f /etc/superradius/panel.key ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 1825 -subj "/CN=super-radius" -keyout /etc/superradius/panel.key -out /etc/superradius/panel.crt 2>/dev/null
fi
cp panel.service /etc/systemd/system/superradius-panel.service
cp nginx.conf /etc/nginx/sites-available/superradius
rm -f /etc/nginx/sites-enabled/default; ln -sf ../sites-available/superradius /etc/nginx/sites-enabled/superradius
nginx -t -q || fail "the web server settings did not pass the check"

# The WhatsApp part is not in the public copy.

echo "5/5 Starting"
if [ -d /run/systemd/system ]; then systemctl daemon-reload; systemctl enable -q freeradius postgresql nginx superradius-panel; systemctl restart freeradius superradius-panel nginx; sleep 2; superradius status; fi
echo; echo "Done. Next, make your sign-in for the panel: sudo superradius panel-user add NAME"
echo "To see the secret to type into the router: sudo superradius router secret $ROUTER_IP"
