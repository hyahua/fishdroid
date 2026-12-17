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
_OCR_SEM = asyncio.Semaphore(_OCR_PARALLEL)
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
    if _ENGINE is None or _INFLIGHT or not _LAST_USE or time.monotonic() - _LAST_USE < 900:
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
    global _OCR_PARALLEL, _OCR_SEM
    try:
        _OCR_PARALLEL = max(1, int(n))
    except (TypeError, ValueError):
        _OCR_PARALLEL = 2
    if _INFLIGHT:
        # Existing tasks keep their semaphore until the current batch drains.
        return
    _OCR_SEM = asyncio.Semaphore(_OCR_PARALLEL)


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
                _ENGINE = RapidOCR(**options)
            except TypeError:
                _ENGINE = RapidOCR()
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
    engine = _ENGINE if _ENGINE is not None else await asyncio.to_thread(_get_engine)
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


def _run(path: str) -> tuple[str, list[dict[str, Any]]]:
    engine = _get_engine()
    if engine is None:
        return "", []
    result, _elapse = engine(path)
    texts: list[str] = []
    boxes: list[dict[str, Any]] = []
    for item in result or []:
        box, text, _score = item
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        texts.append(str(text))
        boxes.append(
            {
                "x0": float(min(xs)),
                "y0": float(min(ys)),
                "x1": float(max(xs)),
                "y1": float(max(ys)),
                "text": str(text),
            }
        )
    return " ".join(texts), boxes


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
    if gate:
        gate.validate()
    if key and key in _CACHE:
        _CACHE.move_to_end(key)
        logger.info(f"[fishing_auto] OCR 命中缓存: {Path(p).name}")
        return _CACHE[key]

    if not key and not gate:
        return await _infer(p, key)
    # Managed requests have independent validity checks. Serial workers recheck
    # the cache after waiting, so an expired request cannot cancel another one.
    identity = f"request:{id(gate)}" if gate else key
    task_key = (asyncio.get_running_loop(), identity)
    task = _INFLIGHT.get(task_key)
    if task is None:
        task = asyncio.create_task(_infer(p, key))
        _INFLIGHT[task_key] = task
        def finished(done):
            if not done.cancelled():
                done.exception()
            _INFLIGHT.pop(task_key, None)
            if not _INFLIGHT:
                set_parallel(_OCR_PARALLEL)
        task.add_done_callback(finished)
    # 单个等待者被取消时，其他账号仍可取得识别结果。
    result = await asyncio.shield(task)
    if gate:
        gate.validate()
    return result


async def _infer(p: str, key: str) -> tuple[str, list[dict[str, Any]]]:
    try:
        async with _OCR_SEM:
            gate = memory_gate.get()
            if gate:
                if key and key in _CACHE:
                    return _CACHE[key]
                await gate()
                if _ENGINE is None:
                    if not await _initialize(*gate.options):
                        return "", []
                    await gate()
            result = await asyncio.to_thread(_run, p)
    except DeferredImage:
        raise
    except Exception as e:
        logger.error(f"[fishing_auto] OCR 失败: {type(e).__name__}: {e}")
        return "", []

    if key:
        _CACHE[key] = result
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return result
