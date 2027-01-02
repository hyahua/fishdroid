#!/bin/bash
# One-time migration of the original 7.1.1 service, after manual stop.
set -euo pipefail
cd "$(dirname "$0")"
test "$(id -u)" = 0
sha256sum -c SHA256SUMS
root=/opt/fishauto
test -f "$root/linux.py"
test ! -e "$root/launcher.py"
test -f "$root/config/plugin.json"
test -d "$root/venv"
test -e "$root/anchor-runtime/node"
grep -q 'VERSION = "7.1.1"' "$root/app/main.py"
test "$(systemctl show fishauto -p ActiveState --value)" = inactive || { echo '请先等待收竿并手动停止 fishauto'; exit 1; }
for path in app web linux.py config data plugins logs anchor-homes plugin-data; do
 test ! -L "$root/$path"
done
tmp=$(mktemp -d /opt/.fishauto-migrate.XXXXXXXX)
chmod 755 "$tmp"
python3 -m zipfile -e fishauto-linux-8.1.1.zip "$tmp"
ln -s /opt/fishauto/qq "$tmp/qq"
ln -s /opt/fishauto/anchor-runtime/node "$tmp/anchor-runtime/node"
(cd "$tmp" && runuser -u fishauto -- /opt/fishauto/venv/bin/python -B -c 'import linux, app.main, app.linux_ops;assert app.main.VERSION=="8.1.1"')
backup=$(mktemp -d /opt/fishauto-backup.XXXXXXXX)
echo "原程序备份 $backup"
restore(){
 trap - ERR
 systemctl stop fishauto || return
 for f in app web linux.py; do
  if [[ -e "$backup/$f" ]]; then
   if [[ -e "$root/$f" ]]; then mv "$root/$f" "$backup/failed-$f"; fi
   mv "$backup/$f" "$root/$f"
  fi
 done
 if [[ -e "$root/launcher.py" ]]; then mv "$root/launcher.py" "$backup/failed-launcher.py"; fi
 systemctl start fishauto
 echo '已恢复原程序'
 exit 1
}
if [[ ! -d "$root/plugin-data" ]]; then install -d -m700 -o fishauto -g fishauto "$root/plugin-data"; fi
test ! -L "$root/.config"
if [[ ! -e "$root/.config" ]]; then install -d -m700 -o fishauto -g fishauto "$root/.config"; fi
trap restore ERR
for f in app web linux.py; do
 mv "$root/$f" "$backup/$f"
 mv "$tmp/$f" "$root/$f"
done
mv "$tmp/launcher.py" "$root/launcher.py"
systemctl start fishauto
for i in {1..60}; do
 if python3 -I - <<'PY'
from pathlib import Path
import json,http.client
try:
 token=json.loads(Path('/opt/fishauto/config/plugin.json').read_bytes())['webui_token']
 c=http.client.HTTPConnection('127.0.0.1',6191,timeout=2)
 c.request('GET','/api/status?light=1',headers={'X-Token':token})
 r=c.getresponse()
 if r.status==200 and json.loads(r.read())['version']=='8.1.1':raise SystemExit(0)
except (ValueError,OSError,KeyError,http.client.HTTPException):pass
raise SystemExit(1)
PY
 then
  trap - ERR
  if [[ "$tmp" == /opt/.fishauto-migrate.???????? ]]; then rm -rf -- "$tmp"; fi
  echo 'Linux 8.1.1 控制台已就绪，请检查账号登录状态。'
  exit 0
 fi
 sleep 1
done
restore
