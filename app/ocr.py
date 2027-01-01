"""
OCR 封装：懒加载 RapidOCR，跑在独立线程里，避免阻塞事件循环。

依赖装在 AstrBot 的 data/site-packages（打包版默认不会加这个路径，所以这里显式插入）。

性能相关：
  · use_cls=False      截图文字都是横排，跳过方向分类模型（省内存 + 更快）
  · 线程数可配         弱设备（安卓）限制 1-2 线程，避免抢占 CPU 造成卡顿
  · 结果缓存           同一张图重复识别直接命中（按字节哈希）
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import contextvars
import hashlib
import os
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .logutil import logger

_ENGINE = None
_LOCK = threading.Lock()
_INIT_ERROR: str | None = None

# 识别线程数（0 = 跟随 onnxruntime 默认）
_OCR_THREADS = 2
# OCR 同时推理数（低配云服务器设 1）
_OCR_PARALLEL = 2
metrics = dict(crop_hits=0, prewarmed=0, cache=0, joined=0, expired=0, runs=0, queue_ms=0, infer_ms=0, load_ms=0)
_waiters = []
_busy = 0
_pending_profile = None
_managed_parallel = None
_pressure = None


def configure_profile(parallel, threads, automatic, managed):
    global _pending_profile
    _pending_profile = (parallel, threads, automatic, managed)
    _apply_pending()


def _apply_pending():
    # A running call owns the old model until the last occupied slot drains.
    global _ENGINE, _pending_profile, _managed_parallel, _pressure, _INIT_ERROR
    if not _pending_profile or _busy or not _LOCK.acquire(blocking=False):
        return
    try:
        from .flow8.ocr_profile import Pressure
        parallel, threads, automatic, managed = _pending_profile
        if threads != _OCR_THREADS:
            _ENGINE = None
            _INIT_ERROR = None
        set_threads(threads)
        set_parallel(parallel)
        _managed_parallel = parallel if managed else None
        _pressure = Pressure() if automatic else None
        _pending_profile = None
    finally:
        _LOCK.release()


def concurrency():
    """Respect the configured/platform ceiling. Under pressure serialize new work."""
    _apply_pending()
    if _pending_profile:
        return 1
    if _OCR_PARALLEL > 1:
        try:
            from .cloud_guard import available_mb
            free, commit = available_mb(), commit_free_mb()
            if 0 < free < 320 or (commit is not None and commit < 768):
                return 1
        except (ImportError, OSError, TypeError):
            pass
        if _pressure:
            return _pressure.limit(_OCR_PARALLEL)
    return _OCR_PARALLEL


@asynccontextmanager
async def _slot():
    """FIFO within a priority, aging after 15s. A running inference is never interrupted."""
    global _busy
    start = time.monotonic()
    gate = memory_gate.get()
    future = asyncio.get_running_loop().create_future()
    entry = (start + 15 * getattr(gate, "priority", 4), future)
    _waiters.append(entry)

    def wake():
        global _busy
        _apply_pending()
        while _waiters and (not _busy or _busy < concurrency()):
            row = min(_waiters, key=lambda item: item[0])
            _waiters.remove(row)
            if not row[1].done():
                _busy += 1
                row[1].set_result(None)
    wake()
    try:
        await future
        metrics["queue_ms"] += round((time.monotonic()-start)*1000)
        yield
    finally:
        if entry in _waiters:
            _waiters.remove(entry)
        elif not future.cancelled():
            _busy -= 1
        wake()


_INFLIGHT: dict[tuple[asyncio.AbstractEventLoop, str], asyncio.Task] = {}
# 按完整内容缓存。
_CACHE: OrderedDict[str, tuple[str, list[dict[str, Any]]]] = OrderedDict()
_CACHE_MAX = 8
_LAST_USE = 0.0


def limit_native_threads():
    # ONNX thread limits do not control NumPy's BLAS thread pool.
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"


def commit_free_mb():
    if sys.platform == "win32":
        try:
            import ctypes
            info = (ctypes.c_uint64 * 8)()
            info[0] = ctypes.sizeof(info)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
                return info[4] // 1048576
        except (ImportError, OSError, AttributeError):
            pass
    return None


def release_idle():
    """Drop idle model references only. Retain the existing recognition cache."""
    global _ENGINE
    if _ENGINE is None or _INFLIGHT or _busy or not _LAST_USE:
        return
    age = time.monotonic()-_LAST_USE
    if age < 180:
        return
    try:
        from .cloud_guard import available_mb
        low = 0 < available_mb() < 180
    except Exception:
        low = False
    if not low and age < 1800:
        return
    if _LOCK.acquire(blocking=False):
        try:
            if not _INFLIGHT:
                _ENGINE = None
        finally:
            _LOCK.release()


def set_threads(n: int) -> None:
    """设置 onnxruntime 线程数（0 表示不限制）。需在首次识别前调用。"""
    global _OCR_THREADS
    try:
        _OCR_THREADS = max(0, int(n))
    except (TypeError, ValueError):
        _OCR_THREADS = 2


def set_parallel(n: int) -> None:
    """设置同时进行的 OCR 推理数（低配云服务器设 1）。"""
    global _OCR_PARALLEL
    try:
        _OCR_PARALLEL = max(1, int(n))
    except (TypeError, ValueError):
        _OCR_PARALLEL = 2


def _ensure_site_packages() -> None:
    """把 AstrBot 的 data/site-packages 加进 sys.path（打包版默认不加）。"""
    candidates: list[str] = []
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_site_packages_path

        candidates.append(get_astrbot_site_packages_path())
    except Exception:
        pass
    # 兜底：桌面版默认数据目录
    candidates.append(str(Path.home() / ".astrbot" / "data" / "site-packages"))

    for path in candidates:
        if path and Path(path).is_dir() and path not in sys.path:
            sys.path.insert(0, path)
            return


class _TextCache:
    """Reuse exact crops without changing RapidOCR's batch padding."""
    def __init__(self, recognizer):
        self.rec = recognizer
        self.rows = OrderedDict()
        self.lock = threading.Lock()

    def __getattr__(self, name):
        return getattr(self.rec, name)

    def __call__(self, images, return_word_box=False):
        if return_word_box or not isinstance(images, list) or not images:
            return self.rec(images, return_word_box)
        try:
            import numpy as np
            batch = self.rec.rec_batch_num
            _, height, width = self.rec.rec_image_shape[:3]
            ratios = [im.shape[1]/im.shape[0] for im in images]
            order = np.argsort(ratios)
            keys = [(im.shape, im.dtype.str, hashlib.blake2b(im.tobytes(), digest_size=16).digest())
                    for im in images]
        except (AttributeError, ValueError, TypeError, IndexError, ZeroDivisionError):
            return self.rec(images, False)
        result = [None]*len(images)
        elapsed = 0.0
        hits = 0
        for pos in range(0, len(images), batch):
            ids = order[pos:pos+batch]
            ratio = max(width/height, ratios[ids[-1]])
            with self.lock:
                for i in ids:
                    key = (keys[i], ratio)
                    if key in self.rows:
                        result[i] = self.rows[key]
                        self.rows.move_to_end(key)
            todo = [i for i in ids if result[i] is None]
            # Never drop the widest crop if it determines padding of a miss.
            if todo and max(width/height, ratios[todo[-1]]) != ratio:
                todo = list(ids)
            hits += len(ids)-len(todo)
            if todo:
                rows, cost = self.rec([images[i] for i in todo], False)
                if len(rows) != len(todo):
                    return self.rec(images, False)
                elapsed += cost
                with self.lock:
                    for i, row in zip(todo, rows):
                        result[i] = row
                        if isinstance(row, tuple) and len(row)==2 and row[0] and row[1]>=0.90:
                            self.rows[(keys[i], ratio)] = row
                    while len(self.rows)>512:
                        self.rows.popitem(last=False)
        metrics["crop_hits"] += hits
        logger.info(f"[OCR] crop_hits={hits}/{len(images)} rec_ms={round(elapsed*1000)}")
        return result, elapsed


_WARM = None


def prewarm():
    """Only overlap local model loading with a pending cloud image response."""
    global _WARM
    if (_ENGINE is not None or _busy or _INFLIGHT or _INIT_ERROR or
            (_WARM is not None and not _WARM.done())):
        return

    async def warm():
        global _LAST_USE
        try:
            from .cloud_guard import available_mb
            commit = commit_free_mb()
            if not 320 <= available_mb() < 999999 or (commit is not None and commit < 512):
                return
            if _ENGINE is not None or _busy or _INFLIGHT:
                return
            token = memory_gate.set(True)
            try:
                start = time.monotonic()
                if await asyncio.to_thread(_get_engine) is not None:
                    _LAST_USE = time.monotonic()
                    metrics["prewarmed"] += 1
                    logger.info(f"[OCR] warm_ms={round((_LAST_USE-start)*1000)}")
            finally:
                memory_gate.reset(token)
        except Exception as exc:
            logger.debug(f"[OCR] prewarm skipped: {type(exc).__name__}")

    _WARM = asyncio.create_task(warm())


def _get_engine():
    global _ENGINE, _INIT_ERROR
    if _ENGINE is not None:
        return _ENGINE
    with _LOCK:
        if _ENGINE is not None:
            return _ENGINE
        _ensure_site_packages()
        try:
            from rapidocr_onnxruntime import RapidOCR

            options: dict[str, Any] = {"use_cls": False}
            if memory_gate.get() and _OCR_THREADS == 1:
                options["rec_batch_num"] = 1
            if _OCR_THREADS > 0:
                options["intra_op_num_threads"] = _OCR_THREADS
                options["inter_op_num_threads"] = 1
            try:
                engine = RapidOCR(**options)
            except TypeError:
                engine = RapidOCR()
            if type(getattr(engine, "text_rec", None)).__module__.startswith("rapidocr_onnxruntime."):
                engine.text_rec = _TextCache(engine.text_rec)
            _ENGINE = engine
            logger.info(
                f"[fishing_auto] RapidOCR 已加载"
                f"（use_cls=False, threads={_OCR_THREADS or 'default'}）"
            )
        except Exception as e:  # 没装依赖时不炸插件，只是不出图
            _INIT_ERROR = f"{type(e).__name__}: {e}"
            logger.error(f"[fishing_auto] OCR 不可用: {_INIT_ERROR}")
            _ENGINE = None
    return _ENGINE


def available() -> bool:
    return _get_engine() is not None


def last_error() -> str | None:
    return _INIT_ERROR


_ENSURE_TRIED = False
memory_gate = contextvars.ContextVar("image_memory_gate", default=None)


class DeferredImage(Exception):
    """The original image is no longer safe to process."""



async def ensure_available(pip_index: str | None = None, auto_install: bool = True) -> bool:
    """确保 OCR 可用。缺依赖时自动安装（只试一次），失败也不抛异常。"""
    gate = memory_gate.get()
    if gate:
        # Old platform adapters call ensure before they give us the image path.
        # Defer initialization until after hashing and admission to the queue.
        gate.options = (pip_index, auto_install)
        return True
    return await _initialize(pip_index, auto_install)


async def _initialize(pip_index, auto_install):
    global _ENSURE_TRIED
    cold = _ENGINE is None
    start = time.monotonic()
    engine = _ENGINE if not cold else await asyncio.to_thread(_get_engine)
    if cold:
        metrics["load_ms"] += round((time.monotonic()-start)*1000)
    if engine is not None:
        return True
    if _ENSURE_TRIED or not auto_install:
        return False

    _ENSURE_TRIED = True
    logger.info("[fishing_auto] OCR 未就绪，开始自举安装（首次会下载约 250 MB）")
    try:
        from . import ocr_bootstrap

        ok, msg = await ocr_bootstrap.ensure_ocr(__file__, pip_index)
    except Exception as e:  # noqa: BLE001
        ok, msg = False, f"{type(e).__name__}: {e}"

    if ok:
        logger.info(f"[fishing_auto] OCR 自举完成：{msg}")
    else:
        logger.error(f"[fishing_auto] OCR 自举失败：{msg}")
    return await asyncio.to_thread(_get_engine) is not None


def _selection(kind, rects, width, height):
    """Keep every field used by the record parser, including rate and coins."""
    if kind == "record" and width == 840 and 1400 <= height <= 3000:
        # A header with balance/stamina above the fishing pole panel, and four stats.
        top = [y for x,x1,y,h in rects if 645<x<706 and 765<x1<=808 and 490<y<528
               and any(205<l<240 and 300<r<440 and abs(c-y)<12 for l,r,c,_ in rects)]
        end = [y for x,x1,y,h in rects if 36<x<72 and 95<x1<166 and height-392<y<height-335
               and any(400<l<450 and 470<r<545 and abs(c-y)<15 for l,r,c,_ in rects)]
        if len(top)==1 and len(end)==1 and end[0]-top[0]>600:
            return [i for i,(_,_,y,_) in enumerate(rects)
                    if top[0]+64<y<end[0]-265 or y>end[0]+90]
    return []


def _fields_ok(kind, rows):
    from . import parser
    text = " ".join(r["text"] for r in rows)
    if kind == "record":
        data = parser.parse_record(text)
        return (all(data[k] is not None for k in ("stamina","stamina_max","karma","spirit","coins","level","casts","empty_casts"))
                and 10 <= data["stamina_max"] <= 999 and data["stamina"] <= data["stamina_max"]
                and data["empty_casts"] <= data["casts"])
    return False


def _boxes(result):
    rows = []
    for box, text, _ in result or ():
        xs, ys = zip(*box)
        rows.append(dict(x0=float(min(xs)),y0=float(min(ys)),x1=float(max(xs)),y1=float(max(ys)),text=str(text)))
    return " ".join(r["text"] for r in rows), rows


def _wave_rows(engine, images, geometry, width, height, info):
    """Find section headings first, then read only the effect panel."""
    from . import parser
    packed = [("", 0.)] * len(images)
    anchors = {i for i, (x, right, y, h) in enumerate(geometry)
               if (x < width * .065 and right - x < width * .55 and h > width * .015)
               or (x < width * .15 and y < width * .10)
               or (width * .35 < x < width * .65 and y > height - width * .06)}
    def read(indices):
        if not indices:
            return 0.
        rows, cost = engine.text_rec([images[i] for i in indices], False)
        if len(rows) != len(indices):
            raise ValueError("incomplete wave OCR")
        for i, row in zip(indices, rows):
            packed[i] = row
        return cost
    cost = read(sorted(anchors))
    headings = parser.section_headers([dict(y0=geometry[i][2], text=packed[i][0])
                                       for i in anchors if packed[i][1] >= .5])
    starts = [y for y, label in headings if label == "生效中"]
    panel = []
    if len(starts) == 1:
        end = min((y for y, label in headings if y > starts[0] and label != "生效中"),
                  default=min(height, starts[0] + width * .48))
        panel = [i for i, (_, _, y, _) in enumerate(geometry)
                 if starts[0] < y < end and i not in anchors]
        cost += read(panel)
    info["omit"] = len(images) - len(anchors) - len(panel)
    return packed, cost


def _scan(engine, path, kind, info):
    # Per-call shallow copy: never mutate the shared detector or recognizer.
    from copy import copy
    reader = copy(engine)
    skipped = []
    all_crops = []
    wave = {}
    def crop(img, polys):
        crops = engine.get_crop_img_list(img, polys)
        all_crops.extend(crops)
        geometry = [(min(b[:,0]),max(b[:,0]),(min(b[:,1])+max(b[:,1]))/2,
                     max(b[:,1])-min(b[:,1])) for b in polys]
        skipped.extend(_selection(kind, geometry, img.shape[1], img.shape[0]))
        if kind == "wave":
            wave.update(geometry=geometry, width=img.shape[1], height=img.shape[0])
        return crops

    def recognize(images, word=False):
        if kind == "wave":
            if word or len(images) != len(all_crops):
                raise ValueError("unsupported wave layout")
            return _wave_rows(engine, images, info=info, **wave)
        if not skipped or word or len(images)!=len(all_crops):
            skipped.clear()
            return engine.text_rec(images, word)
        keep = [i for i in range(len(images)) if i not in skipped]
        results,cost = engine.text_rec([images[i] for i in keep], False)
        if len(results)!=len(keep):
            skipped.clear()
            return engine.text_rec(images, word)
        packed=[("",0.)]*len(images)
        for i,row in zip(keep,results):
            packed[i]=row
        return packed,cost

    reader.get_crop_img_list=crop
    reader.text_rec=recognize
    def finish(polys, cls, rows, det_s, cls_s, rec_s):
        raw, times = engine.get_final_res(polys, cls, rows, det_s, cls_s, rec_s)
        if skipped and not _fields_ok(kind, _boxes(raw)[1]):
            # Same detected text positions and crops. Only fill the deferred boxes.
            extra, cost = engine.text_rec([all_crops[i] for i in skipped], False)
            if len(extra) != len(skipped):
                raise ValueError("incomplete OCR fallback")
            for i, row in zip(skipped, extra):
                rows[i] = row
            info["fallback"]=1
            return engine.get_final_res(polys, cls, rows, det_s, cls_s, rec_s+cost)
        return raw, times

    reader.get_final_res=finish
    raw,times=reader(path)
    info.update(total=len(all_crops),omit=info.get("omit", 0 if info.get("fallback") else len(skipped)),
                det_ms=round(1000*times[0]) if times else 0,
                rec_ms=round(1000*times[-1]) if times else 0)
    return _boxes(raw)


def _run(path: str) -> tuple[str, list[dict[str, Any]]]:
    engine = _get_engine()
    if engine is None:
        return "", []
    gate = memory_gate.get()
    kind = getattr(gate, "snapshot", None)
    info = getattr(gate, "timing", {})
    if kind == "wave":
        return _scan(engine, path, kind, info)
    if (kind == "record" and not getattr(engine,"use_cls",True)
            and getattr(engine.text_rec,"rec_batch_num",0)==1):
        try:
            return _scan(engine,path,kind,info)
        except Exception as exc:
            logger.warning(f"[OCR] 局部识别不可用，恢复全图 {type(exc).__name__}")
            info.update(fallback=1,omit=0)
    raw,times=engine(path)
    if times:
        info.update(det_ms=round(times[0]*1000),rec_ms=round(times[-1]*1000))
    return _boxes(raw)


def _file_key(path: str) -> str:
    """对整个文件计算指纹，避免等长图片共用相同前缀。"""
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except Exception:  # noqa: BLE001
        return ""


async def recognize(path: str | Path) -> tuple[str, list[dict[str, Any]]]:
    """异步识别一张图，返回 (拼接全文, 带坐标的框)。识别失败返回空。"""
    global _LAST_USE
    _LAST_USE = time.monotonic()
    p = str(path)
    if not Path(p).exists():
        logger.warning(f"[fishing_auto] 图片不存在: {p}")
        return "", []

    gate = memory_gate.get()
    if gate:
        gate.options = getattr(gate, "options", (None, False))
        gate.started = True
    key = await asyncio.to_thread(_file_key, p)
    if key and getattr(gate, "snapshot", None):
        # A partial read is never a full-text result for other consumers.
        key = gate.snapshot + ":" + key
    if gate:
        gate.validate()
    if key and key in _CACHE:
        metrics["cache"] += 1
        _CACHE.move_to_end(key)
        logger.info(f"[fishing_auto] OCR 命中缓存: {Path(p).name}")
        return _CACHE[key]

    if not key and not gate:
        return await _infer(p, key)
    # Content + recognition profile identify the work. Every consumer still
    # validates its own request before accepting a shared reply.
    identity = key or f"request:{id(gate)}"
    task_key = (asyncio.get_running_loop(), identity)
    task = _INFLIGHT.get(task_key)
    joined = task is not None
    if task is None:
        task = asyncio.create_task(_infer(p, key))
        _INFLIGHT[task_key] = task
        def finished(done):
            if not done.cancelled():
                done.exception()
            if _INFLIGHT.get(task_key) is done:
                _INFLIGHT.pop(task_key, None)
        task.add_done_callback(finished)
    else:
        metrics["joined"] += 1
    # 单个等待者被取消时，其他账号仍可取得识别结果。
    try:
        result = await asyncio.shield(task)
    except DeferredImage:
        if not joined:
            raise
        # The producer expired during admission. Re-elect one valid owner.
        if gate:
            gate.validate()
        if _INFLIGHT.get(task_key) is task:
            _INFLIGHT.pop(task_key)
        return await recognize(path)
    if gate:
        try:
            gate.validate()
        except DeferredImage:
            metrics["expired"] += 1
            raise
    return result


async def _infer(p: str, key: str) -> tuple[str, list[dict[str, Any]]]:
    try:
        gate = memory_gate.get()
        # Do the first memory wait outside the model slot.
        if gate:
            await gate()
        waiting = time.monotonic()
        queued = _busy > 0 and _busy >= concurrency()
        async with _slot():
            queue_ms = round((time.monotonic()-waiting)*1000)
            model_ms = 0
            if gate:
                gate.validate()
                if key and key in _CACHE:
                    metrics["cache"] += 1
                    return _CACHE[key]
                if queued:
                    await gate()
                if _ENGINE is None:
                    loading = time.monotonic()
                    if not await _initialize(*gate.options):
                        return "", []
                    model_ms = round((time.monotonic()-loading)*1000)
                    await gate()
            start = time.monotonic()
            result = await asyncio.to_thread(_run, p)
            infer_ms = round((time.monotonic()-start)*1000)
            if hasattr(gate, "timing"):
                gate.timing.update(queue_ms=queue_ms, model_ms=model_ms, infer_ms=infer_ms)
                metrics["omitted_boxes"] = metrics.get("omitted_boxes",0) + gate.timing.get("omit",0)
                metrics["full_fallbacks"] = metrics.get("full_fallbacks",0) + gate.timing.get("fallback",0)
            from .flow8.diagnostics import observe
            observe("ocr", infer_ms)
            observe("ocr_queue", queue_ms)
            metrics["infer_ms"] += infer_ms
            logger.info(f"[OCR] queue_ms={queue_ms} model_ms={model_ms} infer_ms={infer_ms}")
            metrics["runs"] += 1
    except DeferredImage:
        metrics["expired"] += 1
        raise
    except Exception as e:
        logger.error(f"[fishing_auto] OCR 失败: {type(e).__name__}: {e}")
        return "", []

    if key and result[0] and len(result[0]) <= 65536 and len(result[1]) <= 2048:
        _CACHE[key] = result
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return result
