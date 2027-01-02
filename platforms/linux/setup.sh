#!/bin/bash
# FishAuto 8.1.0 - fresh Ubuntu 22.04 x86-64 only
set -euo pipefail
cd "$(dirname "$0")"
test "$(id -u)" = 0
test "$(uname -m)" = x86_64
test "$(lsb_release -rs)" = 22.04
sha256sum -c SHA256SUMS
test -f linuxqq.deb || { echo "Place the official Linux QQ amd64 .deb here as linuxqq.deb."; exit 2; }
test "$(dpkg-deb -f linuxqq.deb Architecture)" = amd64
test ! -e /etc/fishauto
host_ip="$(python3 -c 'import sys,ipaddress;print(ipaddress.IPv4Address(sys.argv[1]))' "${1:-127.0.0.1}")"
test ! -e /opt/fishauto || { echo "Existing installation, aborting."; exit 2; }
if id fishauto >/dev/null 2>&1 || test -e /etc/systemd/system/fishauto.service; then echo "Account or service already exists"; exit 2; fi
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-venv libgl1 libglib2.0-0 libnss3 libatk-bridge2.0-0 libxss1 libasound2 libgbm1 libgtk-3-0 libx11-xcb1 libxkbcommon0 fonts-wqy-zenhei openssl
useradd --system --home-dir /opt/fishauto --shell /usr/sbin/nologin fishauto
install -d -o root -g fishauto -m 750 /opt/fishauto
install -d -o fishauto -g fishauto -m 750 /opt/fishauto/venv
dpkg-deb -x linuxqq.deb /opt/fishauto/qq
python3 -m zipfile -e fishauto-linux-8.1.0.zip /opt/fishauto
install -m 644 python-linux.lock /opt/fishauto/
cd /opt/fishauto
for dir in .config config logs data anchor-homes plugins plugin-data; do install -d -o fishauto -g fishauto -m 700 "$dir"; done
runuser -u fishauto -- python3 -m venv venv
runuser -u fishauto -- venv/bin/pip install -i https://mirrors.aliyun.com/pypi/simple --only-binary=:all: -r python-linux.lock
install -d -m 750 -o root -g fishauto /etc/fishauto
openssl req -x509 -newkey rsa:3072 -nodes -days 365 -subj "/CN=$host_ip" -addext "subjectAltName=IP:$host_ip" -keyout /etc/fishauto/tls.key -out /etc/fishauto/tls.crt
chgrp fishauto /etc/fishauto/tls.key
chmod 640 /etc/fishauto/tls.key
openssl x509 -in /etc/fishauto/tls.crt -noout -fingerprint -sha256
bash install.sh
sleep 5
systemctl is-active fishauto
