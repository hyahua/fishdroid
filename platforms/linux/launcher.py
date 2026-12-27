"""Unprivileged Linux supervisor. Own protocol processes across console upgrades."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections import deque

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
CHANNEL = DATA / 'linux-releases'
SOCK = DATA / 'linux-guard.sock'
HOMES = ROOT / 'anchor-homes'
SHARED = ('data','logs','config','anchor-homes','plugins','plugin-data','qq','anchor-runtime','venv')
stop = threading.Event()


def write(path, doc):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(doc))
    tmp.replace(path)


class Guard(socketserver.StreamRequestHandler):
    def handle(self):
        from app import anchor_guard
        self.request.settimeout(40)
        try:
            action, uid = json.loads(self.rfile.readline(512))
            if not re.fullmatch('[0-9]{5,20}', uid) or action not in ('start','stop','status'):
                raise ValueError()
            home = HOMES / uid
            if home.is_symlink():
                raise ValueError()
            if action == 'status':
                data = anchor_guard.status(home)
            else:
                data = anchor_guard.request(home, ROOT/'anchor-runtime/node', action == 'start', 30)
            reply = {'data': data}
        except Exception as exc:
            reply = {'error': type(exc).__name__}
        self.wfile.write(json.dumps(reply).encode()+b'\n')


def prepare():
    from app.cloud_update import verify_signature, version_tuple
    from app.main import VERSION
    folder = DATA/'cloud-update'
    raw = (folder/'linux.json').read_bytes()
    verify_signature(raw, (folder/'linux.sig').read_bytes())
    manifest = json.loads(raw)
    spec = manifest['assets']['linux']
    version = manifest['version']
    if manifest['schema'] != 1 or spec['environment'] != 'ubuntu22-amd64-v1':
        raise ValueError('platform')
    if not re.fullmatch(r'\d+\.\d+\.\d+',version) or version_tuple(version) <= version_tuple(active() or VERSION):
        raise ValueError('version')
    payload = (folder/'linux.zip').read_bytes()
    if len(payload)!=spec['size'] or hashlib.sha256(payload).hexdigest()!=spec['sha256']:
        raise ValueError('digest')
    import io
    with tempfile.TemporaryDirectory(dir=CHANNEL) as tmp, zipfile.ZipFile(io.BytesIO(payload)) as z:
        dest = Path(tmp)/'program'
        dest.mkdir()
        if sum(a.file_size for a in z.infolist())>96*1024**2:
            raise ValueError('size')
        for name in z.namelist():
            if ('..' in Path(name).parts or '\\' in name or
                not (name.startswith(('app/','web/')) or name=='linux.py')):
                raise ValueError('path')
            if name.endswith('.py'):
                compile(z.read(name),name,'exec')
        z.extractall(dest)
        for name in SHARED:
            (dest/name).symlink_to(ROOT/name)
        if not (dest/'web/ui-12.html').is_file():
            raise ValueError('web')
        subprocess.run([sys.executable,'-B','-c',
                        'import linux,app.main,app.linux_ops; assert app.main.VERSION=='+repr(version)],
                       cwd=dest,check=True,timeout=40)
        dest.rename(CHANNEL/version)
    return version


def active():
    path = CHANNEL/'active'
    if path.exists():
        value = path.read_text().strip()
        if re.fullmatch(r'\d+\.\d+\.\d+',value) and (CHANNEL/value/'linux.py').is_file():
            return value
    return ''


def main():
    os.umask(0o077)
    for name in SHARED[:6]:
        (ROOT/name).mkdir(exist_ok=True)
    CHANNEL.mkdir(exist_ok=True)
    import fcntl
    lock = (DATA/'linux-supervisor.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
    SOCK.unlink(missing_ok=True)
    server = socketserver.ThreadingUnixStreamServer(str(SOCK),Guard)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever,daemon=True).start()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())
    trial = ''
    crashes = deque(maxlen=5)
    result = DATA/'cloud-update/result.json'
    ready = CHANNEL/'ready'
    while not stop.is_set():
        version = trial or active()
        cwd = CHANNEL/version if version else ROOT
        ready.unlink(missing_ok=True)
        child = subprocess.Popen([sys.executable,'-B','-X','utf8',str(cwd/'linux.py')],
            cwd=cwd,env=dict(os.environ,FISH_GUARD_SOCKET=str(SOCK),FISH_MEOW_ANCHOR_HOMES=str(HOMES)))
        started = time.monotonic()
        last_seen = started
        stamp = None
        while child.poll() is None and not stop.wait(1):
            if ready.is_file() and ready.read_text().strip()==str(child.pid):
                if ready.stat().st_mtime_ns != stamp:
                    stamp = ready.stat().st_mtime_ns
                    last_seen = time.monotonic()
                if trial:
                    marker = CHANNEL/'active.tmp'
                    marker.write_text(trial)
                    marker.replace(CHANNEL/'active')
                    write(result,dict(state='installed',version=trial))
                    trial = ''
            elif trial and time.monotonic()-started>90:
                child.terminate()
                break
            if time.monotonic()-last_seen > 180:
                print('Linux console heartbeat timeout',flush=True)
                break
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=55)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if stop.is_set():
            break
        if trial:
            write(result,dict(state='failed',version=trial))
            trial=''
            continue
        if child.returncode==72:
            try:
                trial=prepare()
            except Exception as exc:
                print('Linux upgrade rejected',type(exc).__name__,flush=True)
                write(result,dict(state='failed',reason=type(exc).__name__))
            continue
        crashes.append(time.monotonic())
        if len(crashes)==5 and crashes[-1]-crashes[0]<120:
            raise RuntimeError('控制台连续退出，交由系统服务恢复')
        stop.wait(min(15,2**sum(t>time.monotonic()-60 for t in crashes)))
    server.shutdown()
    server.server_close()
    SOCK.unlink(missing_ok=True)


if __name__=='__main__':
    main()
