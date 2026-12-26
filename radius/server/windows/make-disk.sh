#!/bin/bash
# Makes the disk and the first-start settings for the always-on server. Runs inside Ubuntu on Windows, called by make-server.ps1.
# Usage: make-disk.sh OUT_FOLDER ZIP PUBLIC_KEY_FILE DNS[,DNS...] RANGE, for example 10.213.77
set -euo pipefail
OUT=$1 ZIP=$2 KEY=$3 DNS=$4 NET=$5
[ -s "$ZIP" ] && [ -s "$KEY" ] || { echo "STOPPED: the server files or the key are missing." >&2; exit 1; }
DATE=20261213 SUM=ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2
K=/var/lib/superradius-disk; mkdir -p $K; cd $K
export DEBIAN_FRONTEND=noninteractive
for i in 1 2 3; do apt-get update -q >/dev/null && break; sleep 5; done; apt-get install -y -q --no-install-recommends qemu-utils genisoimage curl ca-certificates >/dev/null
if ! echo "$SUM  ubuntu.img" | sha256sum -c --status 2>/dev/null; then
  echo "   Downloading Ubuntu (about 600 MB)"
  curl -fL --retry 5 -C - -sS -o ubuntu.part "https://cloud-images.ubuntu.com/releases/noble/release-$DATE/ubuntu-24.04-server-cloudimg-amd64.img"
  echo "$SUM  ubuntu.part" | sha256sum -c --status || { rm -f ubuntu.part; echo "STOPPED: the Ubuntu download is damaged. Run this again." >&2; exit 1; }
  mv ubuntu.part ubuntu.img
fi
echo "   Making the server's disk"
# A fixed VHD is the plain disk with a short footer. Hyper-V turns it into its own format: it refuses VHDX files that qemu-img made.
rm -f server.vhd; qemu-img convert -O vpc -o subformat=fixed,force_size=on ubuntu.img server.vhd
rm -rf seed; mkdir seed; cp "$ZIP" seed/server.zip
printf 'instance-id: superradius-1\nlocal-hostname: superradius\n' > seed/meta-data
cat > seed/network-config <<N
version: 2
ethernets:
  main:
    match: {name: "e*"}
    dhcp4: false
    addresses: [$NET.2/24]
    routes: [{to: default, via: $NET.1}]
    nameservers: {addresses: [$DNS]}
N
cat > seed/user-data <<U
#cloud-config
timezone: Asia/Karachi
ssh_pwauth: false
users:
  - name: sr
    shell: /bin/bash
    lock_passwd: true
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    ssh_authorized_keys: ["$(tr -d '\r\n' < "$KEY")"]
write_files:
  - path: /usr/local/sbin/first-start
    permissions: "0755"
    content: |
      #!/bin/bash
      # Installs our server on the first start. It tries again on the next start if the internet was away.
      set -euo pipefail
      exec > >(tee -a /var/log/first-start.log) 2>&1
      [ -f /etc/superradius/ready ] && exit 0
      if [ ! -d /opt/super-radius-server ]; then
        mkdir -p /run/seed; mountpoint -q /run/seed || mount -o ro /dev/disk/by-label/cidata /run/seed
        python3 -m zipfile -e /run/seed/server.zip /opt; umount /run/seed
      fi
      for i in \$(seq 60); do apt-get update -q >/dev/null 2>&1 && break; sleep 5; done
      # No real router is added here. This address is only the Windows PC itself.
      bash /opt/super-radius-server/install.sh $NET.1
      touch /etc/superradius/ready
  - path: /etc/systemd/system/first-start.service
    content: |
      [Unit]
      After=network-online.target cloud-config.service
      Wants=network-online.target
      ConditionPathExists=!/etc/superradius/ready
      [Service]
      Type=oneshot
      ExecStart=/usr/local/sbin/first-start
      TimeoutStartSec=1800
      [Install]
      WantedBy=multi-user.target
runcmd:
  - [systemctl, daemon-reload]
  - [systemctl, enable, --now, --no-block, first-start.service]
U
genisoimage -quiet -output seed.iso -volid cidata -joliet -rock seed/user-data seed/meta-data seed/network-config seed/server.zip
mkdir -p "$OUT"; cp --sparse=never server.vhd seed.iso "$OUT/"; rm -rf server.vhd seed seed.iso
