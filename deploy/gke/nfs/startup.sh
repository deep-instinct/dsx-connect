#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y nfs-kernel-server
DATA=/dev/disk/by-id/google-nfs-data
if ! blkid "$DATA" >/dev/null 2>&1; then mkfs.ext4 -F "$DATA"; fi
mkdir -p /srv/nfs
UUID=$(blkid -s UUID -o value "$DATA")
if ! grep -q "UUID=$UUID " /etc/fstab; then echo "UUID=$UUID /srv/nfs ext4 defaults 0 2" >> /etc/fstab; fi
mountpoint -q /srv/nfs || mount /srv/nfs
chown 1000:1000 /srv/nfs
chmod 2775 /srv/nfs
install -d -o 1000 -g 1000 -m 2775 /srv/nfs/staging /srv/nfs/documents
if [ ! -e /srv/nfs/staging/readme.txt ]; then
  echo 'Harmless NFS lab sample for DSX-Connect.' > /srv/nfs/staging/readme.txt
  chown 1000:1000 /srv/nfs/staging/readme.txt
fi
cat > /etc/nfs.conf.d/dsx-lab.conf <<'CONF'
[nfsd]
vers3=n
vers4=y
udp=n
CONF
cat > /etc/exports <<'EXPORTS'
/srv/nfs 10.150.0.0/20(rw,sync,no_subtree_check,root_squash,fsid=0) 10.125.0.0/17(rw,sync,no_subtree_check,root_squash,fsid=0)
EXPORTS
exportfs -ra
systemctl enable nfs-server
systemctl restart nfs-server
echo 'DSX NFS lab ready'
