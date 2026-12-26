#!/bin/bash
# Changes our server's own address without losing contact. Runs inside the server, called by move-server.ps1.
#   readdress.sh add OLD NEW      answer at both addresses
#   readdress.sh finish OLD NEW   only the new one; goes back by itself after 2 minutes unless "keep" follows
#   readdress.sh keep OLD NEW
set -euo pipefail
WHAT=$1 OLD=$2 NEW=$3; F=/etc/netplan/60-superradius.yaml; SAFE=/etc/superradius/network-before.yaml
[[ $OLD$NEW =~ ^[0-9.]+$ ]] || exit 1
write() {   # addresses, then the way out
  local dns; dns=$(cat /etc/netplan/*.yaml | python3 -c 'import sys,re; t=sys.stdin.read(); print(", ".join(dict.fromkeys(re.findall(r"\d+\.\d+\.\d+\.\d+", " ".join(re.findall(r"nameservers:(.*?)(?:routes:|dhcp4:|match:|$)", t, re.S))))) or "8.8.8.8")')
  (umask 077; cat > $F.new <<N
network:
  version: 2
  ethernets:
    main:
      match: {name: "e*"}
      dhcp4: false
      addresses: [$1]
      routes: [{to: default, via: $2}]
      nameservers: {addresses: [$dns]}
N
  )
  echo 'network: {config: disabled}' > /etc/cloud/cloud.cfg.d/99-superradius-network.cfg   # Ubuntu's first-start tool must not put the old address back
  rm -f /etc/netplan/50-cloud-init.yaml; mv $F.new $F; netplan apply
}
case $WHAT in
  add) write "$OLD.2/24, $NEW.2/24" "$OLD.1" ;;
  finish)
    cp $F $SAFE; systemctl stop readdress-back.timer 2>/dev/null || true
    systemd-run -q --collect --unit=readdress-back --on-active=120 /bin/sh -c "cp $SAFE $F; chmod 600 $F; netplan apply"
    write "$NEW.2/24" "$NEW.1" ;;
  keep) systemctl stop readdress-back.timer 2>/dev/null || true; grep -q "\[$NEW.2/24\]" $F ;;
esac
ip -4 -o addr show scope global | awk '{print $4}'
