"""One immutable write in flight per instance. Forced saves are ordered barriers."""
from concurrent.futures import ThreadPoolExecutor
import time


_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="state")


def replace(path, payload):
    started = time.monotonic()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(payload)
    tmp.replace(path)
    return payload, round((time.monotonic()-started)*1000, 2)


def checkpoint(p, path, payload, force):
    from .diagnostics import observe
    pending = getattr(p, "_writing", None)
    if pending is not None:
        try:
            p._written, duration = pending.result()
            observe("state_write", duration)
        except OSError:
            # Retry the freshest snapshot even if its bytes equal the old cache.
            p._written = None
        finally:
            p._writing = None
    if p._written == payload and path.exists():
        return
    if force:
        p._written, duration = replace(path, payload)
        observe("state_write", duration)
    else:
        p._writing = _pool.submit(replace, path, payload)
