"""
OCR 依赖自举：插件没装 rapidocr 时，自动 pip 安装到 AstrBot 的 data/site-packages。

为什么不直接把 253 MB 打进插件包：
  onnxruntime / opencv 是平台相关二进制（win_amd64、manylinux aarch64 各一份），
  一个包不可能同时覆盖 Windows 和安卓。所以改成「首次运行自动装」+「离线 vendor 目录」。

离线/内网场景：把装好的 rapidocr_onnxruntime、onnxruntime、cv2、numpy 等
直接放到插件的 vendor/ 目录，插件会优先从那里加载，不再联网。
"""

from __future__ import annotations

import asyncio
import os
import platform
import subprocess
import sys
from pathlib import Path

from .logutil import logger

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
DEFAULT_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"

# 国内公共镜像，按顺序重试（都不需要代理）
DEFAULT_MIRRORS = [
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://mirrors.ustc.edu.cn/pypi/simple",
    "https://mirrors.cloud.tencent.com/pypi/simple",
]

# 主包；它的依赖会一起拉下来
PACKAGE = "rapidocr-onnxruntime>=1.4.0"

# opencv 在 aarch64 上经常没有官方 wheel，退化成 headless（不带 GUI，够用）
AARCH64_DEPS = [
    "opencv-python-headless",
    "numpy",
    "onnxruntime",
    "shapely",
    "pyclipper",
    "PyYAML",
    "Pillow",
    "six",
    "protobuf",
    "flatbuffers",
    "colorama",
    "tqdm",
    "packaging",
]


def _machine() -> str:
    return (platform.machine() or "").lower()


def _site_packages() -> Path:
    """定位 AstrBot 的 data/site-packages。

    优先用 AstrBot 自己的工具函数；它依赖 ASTRBOT_ROOT，解析不到时退回家目录默认位置。
    """
    candidates: list[Path] = []
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_site_packages_path

        candidates.append(Path(get_astrbot_site_packages_path()))
    except Exception:
        pass
    candidates.append(Path.home() / ".astrbot" / "data" / "site-packages")

    for c in candidates:
        if c.is_dir():
            return c
    return candidates[0]


def vendor_dir(plugin_file: str) -> Path:
    return Path(plugin_file).resolve().parent / "vendor"


def _run_pip(args: list[str], timeout: int = 900) -> tuple[int, str]:
    cmd = [sys.executable, "-m", "pip"] + args
    logger.info(f"[fishing_auto] OCR 安装: {' '.join(cmd)}")
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode, out[-3000:]
    except subprocess.TimeoutExpired:
        return 1, "pip 超时"
    except Exception as e:  # noqa: BLE001
        return 1, f"{type(e).__name__}: {e}"


def _pip_ok() -> bool:
    code, _ = _run_pip(["--version"], timeout=60)
    return code == 0


def mirror_list(index: str | None) -> list[str]:
    """用户配置的源优先，后面自动补国内公共镜像（去重）。"""
    out: list[str] = []
    for part in str(index or "").replace("，", ",").split(","):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    for m in DEFAULT_MIRRORS:
        if m not in out:
            out.append(m)
    return out


def _index_args(index: str) -> list[str]:
    host = index.split("//", 1)[-1].split("/", 1)[0]
    return ["-i", index, "--trusted-host", host]


def _install_with(target: Path, packages: list[str], extra: list[str], indexes: list[str],
                  timeout: int) -> tuple[bool, str, str]:
    """按镜像顺序逐个尝试，返回 (成功, 说明, 用到的源)。"""
    last = ""
    for idx in indexes:
        args = [
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "--no-cache-dir",
            "--retries", "2",
            "--timeout", "30",
            "--target", str(target),
        ] + _index_args(idx) + extra + packages
        code, out = _run_pip(args, timeout=timeout)
        if code == 0:
            return True, "ok", idx
        last = f"[{idx}] {out}"
        logger.warning(f"[fishing_auto] 镜像失败，换下一个：{idx}")
    return False, last, ""


def install(index: str | None = DEFAULT_INDEX, timeout: int = 900) -> tuple[bool, str]:
    """把 OCR 装到 data/site-packages。返回 (是否成功, 说明)。"""
    target = _site_packages()
    target.mkdir(parents=True, exist_ok=True)

    if not _pip_ok():
        return False, "pip 不可用，请先在该 Python 环境里安装 pip"

    indexes = mirror_list(index)

    # aarch64（含安卓）：先装 headless 版 opencv，再用 --no-deps 装主包
    if _machine() not in ("x86_64", "amd64", "i386", "i686"):
        ok, msg, used = _install_with(target, AARCH64_DEPS, [], indexes, timeout)
        if not ok:
            return False, f"依赖安装失败：{msg}"
        ok, msg, used2 = _install_with(target, [PACKAGE], ["--no-deps"], indexes, timeout)
        return (ok, f"ok（源 {used2 or used}）" if ok else f"主包安装失败：{msg}")

    ok, msg, used = _install_with(target, [PACKAGE], [], indexes, timeout)
    if ok:
        return True, f"ok（源 {used}）"

    # 兜底：opencv 的 wheel 问题，退化到 headless + --no-deps
    ok2, msg2, used2 = _install_with(target, AARCH64_DEPS + [PACKAGE], ["--no-deps"], indexes, timeout)
    if ok2:
        return True, f"ok（降级路径，源 {used2}）"
    return False, f"{msg}\n--- 兜底 ---\n{msg2}"


async def ensure_ocr(plugin_file: str, index: str | None = DEFAULT_INDEX) -> tuple[bool, str]:
    """确保能 import rapidocr。先试 vendor，再试现有环境，最后自动安装。"""
    vendor = vendor_dir(plugin_file)
    if vendor.is_dir() and str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))

    try:
        import rapidocr_onnxruntime  # noqa: F401

        return True, "已就绪"
    except Exception:
        pass

    if not os.access(_site_packages().parent, os.W_OK):
        return False, f"没有写权限：{_site_packages()}"

    ok, msg = await asyncio.to_thread(install, index)
    if not ok:
        return False, msg

    # 重新加载
    import importlib

    sys.path.insert(0, str(_site_packages()))
    importlib.invalidate_caches()
    try:
        import rapidocr_onnxruntime  # noqa: F401

        return True, "安装成功"
    except Exception as e:  # noqa: BLE001
        return False, f"安装完成但仍无法导入：{type(e).__name__}: {e}"
