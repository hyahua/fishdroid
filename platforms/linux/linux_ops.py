"""Linux runtime hooks. The supervisor owns the protocol processes."""
import asyncio
from collections import deque
import json
import os
from pathlib import Path
import socket
import time

ROOT=Path(__file__).resolve().parents[1]
STATE=ROOT/'data/linux-releases'
stats={}
latencies=deque(maxlen=100)
_failures=0
_previous=None
_pressure=False
handoff=False
shutdown=None


def limit_arenas():
    """Limit glibc worker heap growth on small Linux hosts before loading OCR."""
    try:
        if memory()['MemTotal'] < 3072:
            import ctypes
            libc = ctypes.CDLL(None)
            libc.mallopt(-8, 2)  # glibc M_ARENA_MAX
    except (AttributeError, KeyError, OSError, ValueError):
        pass


def trim_idle():
    try:
        import ctypes
        return bool(ctypes.CDLL(None).malloc_trim(0))
    except (AttributeError, OSError):
        return False


def can_trim(ocr, now, last, runs):
    return (stats.get('total', 4096) < 3072 and now - last >= 30
            and ocr.metrics['runs'] != runs and not ocr._busy
            and not ocr._INFLIGHT and not ocr._waiters and now - ocr._LAST_USE >= 3)


def rpc(action,home):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(36 if action!='status' else 3)
        conn.connect(os.environ['FISH_GUARD_SOCKET'])
        conn.sendall(json.dumps([action,Path(home).name]).encode()+b'\n')
        with conn.makefile('rb') as f:
            answer=json.loads(f.readline(8192))
    if 'error' in answer:
        raise RuntimeError('协议守护：'+answer['error'])
    return answer['data']


def connect():
    from . import anchor_guard
    if os.environ.get('FISH_GUARD_SOCKET'):
        anchor_guard.status=lambda home:rpc('status',home)
        anchor_guard.request=lambda home,node,start,timeout:rpc('start' if start else 'stop',home)


def memory():
    m={s.split(':')[0]:int(s.split()[1])//1024 for s in Path('/proc/meminfo').read_text().splitlines()
       if s.startswith(('MemTotal:','MemAvailable:','SwapTotal:','SwapFree:'))}
    for cap,used,key in [('memory.max','memory.current','MemAvailable')]:
        try:
            rel=next(s[3:] for s in Path('/proc/self/cgroup').read_text().splitlines() if s.startswith('0::'))
            path=Path('/sys/fs/cgroup')/rel.lstrip('/')
            limit=int((path/cap).read_text())
            m[key]=min(m[key],max(1,(limit-int((path/used).read_text()))//1048576))
        except (StopIteration,OSError,ValueError):
            pass
    return m


def available_mb():
    return memory()['MemAvailable']


def policy(free,previous,limit):
    return free<max(320 if previous else 210,limit+(160 if previous else 64))


def sample(plugin):
    global _previous,_pressure
    from . import ocr
    m=memory()
    cpu=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    cur=sum(cpu),cpu[3]+cpu[4]
    usage=None
    if _previous and cur[0]>_previous[0]:
        usage=round(100*(1-(cur[1]-_previous[1])/(cur[0]-_previous[0])),1)
    _previous=cur
    free=m['MemAvailable']
    limit=int(plugin._get('cloud_min_free_mb',120) or 120)
    _pressure=policy(free,_pressure,limit)
    requested = ocr._managed_parallel or int(plugin._get('ocr_parallel',1) or 1)
    n=1 if _pressure or m['MemTotal']<3072 else requested
    ocr.set_parallel(min(2,n))
    ocr.release_idle()
    measured=sorted(latencies)
    stats.update(cpu=usage,total=m['MemTotal'],free=free,swap=m['SwapTotal']-m['SwapFree'],
        swapTotal=m['SwapTotal'],pressure=_pressure,parallel=ocr.concurrency(),
        busy=ocr._busy,queued=len(ocr._waiters),samples=len(measured),failures=_failures,
        median=measured[len(measured)//2] if measured else None,
        p95=measured[(len(measured)*95-1)//100] if measured else None)


async def timed(send):
    global _failures
    start=time.monotonic()
    ok=False
    try:
        ok=await send
        return ok
    finally:
        if ok:latencies.append(round((time.monotonic()-start)*1000))
        else:_failures+=1


def cleanup():
    import re
    removed=0
    for file in (ROOT/'logs').iterdir():
        if file.name.startswith(('profit.', 'offering.')) or file.is_symlink():
            continue
        if not re.fullmatch(r'[\w.-]+\.log\.(?:\d+|\d{4}-\d{2}-\d{2})(?:\.gz)?',file.name):
            continue
        if file.is_file() and file.stat().st_mtime < time.time()-7*86400:
            file.unlink()
            removed+=1
    return removed


async def watch(plugin,stop):
    import logging
    from . import ocr
    global shutdown
    shutdown=stop
    next_cleanup=0
    last_trim = trimmed_runs = 0
    while not stop.is_set():
        try:
            if getattr(plugin,'_web_runner',None) and os.getenv('FISH_GUARD_SOCKET'):
                marker=STATE/'ready.tmp'
                marker.write_text(str(os.getpid()))
                marker.replace(STATE/'ready')
            sample(plugin)
            if can_trim(ocr, time.monotonic(), last_trim, trimmed_runs):
                last_trim, trimmed_runs = time.monotonic(), ocr.metrics['runs']
                stats['trimmed'] = await asyncio.to_thread(trim_idle)
            if time.monotonic()>=next_cleanup:
                next_cleanup=time.monotonic()+3600
                stats['removed']=await asyncio.to_thread(cleanup)
        except Exception:
            logging.getLogger(__name__).exception('Linux 监控暂不可用')
        await asyncio.sleep(10)


def switch():
    global handoff
    if not shutdown or not os.getenv('FISH_GUARD_SOCKET'):
        raise ValueError('需要通过 Linux 守护启动器更新')
    from . import run
    run.KEEP_ANCHORS=True
    handoff=True
    shutdown.set()
