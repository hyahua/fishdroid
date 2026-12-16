"""每账号最新快照：钓鱼记录/背包只保留上一次。

存放在 data/snapshots/<uin>/：
  record.json / bag.json   解析结果 + 原始 OCR 文本 + 时间
  record.jpg / bag.jpg     最近一张下载图（外部本地路径不复制/不删除）
"""
from __future__ import annotations

import copy
import json
import shutil
import time
from pathlib import Path
from typing import Any

from .logutil import logger

PROJECT = Path(__file__).resolve().parents[1]
DATA_ROOT = PROJECT / "data"
SNAPSHOT_ROOT = DATA_ROOT / "snapshots"
IMAGE_ROOT = DATA_ROOT / "images"


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def _clean_old_images(uin: str) -> int:
    """快照复制成功后删掉该账号所有旧原图（外部路径不会在这里）。"""
    removed = 0
    if not IMAGE_ROOT.is_dir():
        return 0
    for path in IMAGE_ROOT.glob(f"{uin}_*.jpg"):
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def save_snapshot(plugin, kind: str, image_path: str | Path | None,
                  text: str, parsed: Any) -> Path | None:
    """保存最新快照；kind=record/bag。"""
    kind = "bag" if str(kind).lower() == "bag" else "record"
    uin = str(getattr(plugin, "_UIN", None).get() if hasattr(plugin, "_UIN") else "")
    if not uin:
        uin = str(getattr(plugin, "_default_uin", "") or "")
    if not uin:
        return None
    folder = SNAPSHOT_ROOT / uin
    folder.mkdir(parents=True, exist_ok=True)
    now = time.time()

    saved_image = ""
    src = Path(str(image_path)) if image_path else None
    if src and src.is_file():
        try:
            dst = folder / f"{kind}.jpg"
            shutil.copy2(src, dst)
            saved_image = str(dst)
            # 下载图在 data/images 下：快照复制后清掉该账号旧原图
            try:
                if IMAGE_ROOT in src.resolve().parents:
                    _clean_old_images(uin)
            except OSError:
                pass
        except OSError as exc:
            logger.debug(f"[snapshot] 复制图片失败 {src}: {exc}")

    payload = {
        "kind": kind,
        "uin": uin,
        "ts": now,
        "text": str(text or "")[:20000],
        "parsed": copy.deepcopy(parsed),
        "image": saved_image,
    }
    path = folder / f"{kind}.json"
    try:
        _atomic_json(path, payload)
        logger.debug(f"[snapshot] uin={uin} 保存最新{kind}快照")
        return path
    except OSError as exc:
        logger.debug(f"[snapshot] 写快照失败 {path}: {exc}")
        return None


def snapshot_path(uin: str, kind: str) -> Path:
    return SNAPSHOT_ROOT / str(uin) / f"{'bag' if kind == 'bag' else 'record'}.json"
