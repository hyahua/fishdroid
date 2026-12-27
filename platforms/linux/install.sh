#!/bin/bash
set -eu
cd /opt/fishauto
test "$(uname -m)" = x86_64
test -f qq/opt/QQ/resources/app/wrapper.node
node=$(find venv/lib -path '*/nodejs_wheel/bin/node' -type f -print -quit)
test -x "$node"
ln -sfn "/opt/fishauto/$node" anchor-runtime/node
chmod 755 anchor-runtime/anchor/standalone.sh
runuser -u fishauto -- env HOME=/opt/fishauto venv/bin/python -B -X utf8 test.py
install -m 644 fishauto.service /etc/systemd/system/fishauto.service
systemctl daemon-reload
systemctl enable --now fishauto
