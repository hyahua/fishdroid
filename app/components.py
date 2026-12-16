"""消息组件与 OneBot 段转换。"""
from __future__ import annotations

from pathlib import Path
from typing import Any


class Plain:
    def __init__(self, text: str = ""):
        self.text = str(text)


class At:
    def __init__(self, qq: str | int = "", synthetic: bool = False):
        self.qq = str(qq)
        # 由文本/markdown 兜底补出来的 At，不是协议端真实 At 段。
        # 供奉词拼接时不能把它重复追加到正文末尾。
        self.synthetic = bool(synthetic)


class Reply:
    def __init__(self, id: str | int = ""):
        self.id = str(id)


class Image:
    def __init__(self, url: str | None = None, file: str | None = None,
                 path: str | None = None):
        self.url = url
        self.file = file
        self.path = path


class File:
    def __init__(self, name: str = "", file: str = ""):
        self.name = name
        self.file = file


class MessageChain:
    def __init__(self, chain: list[Any] | None = None):
        self.chain = list(chain or [])

    def __iter__(self):
        return iter(self.chain)

    def __len__(self) -> int:
        return len(self.chain)

    def __getitem__(self, index: int):
        return self.chain[index]


def chain_to_segments(chain: Any) -> list[dict[str, Any]]:
    """把组件链转成 OneBot v11 message 段。"""
    if isinstance(chain, MessageChain):
        items = list(chain)
    elif isinstance(chain, (list, tuple)):
        items = list(chain)
    else:
        items = [chain]
    segments: list[dict[str, Any]] = []
    for seg in items:
        if isinstance(seg, Plain):
            segments.append({"type": "text", "data": {"text": seg.text}})
        elif isinstance(seg, At):
            segments.append({"type": "at", "data": {"qq": str(seg.qq)}})
        elif isinstance(seg, Reply):
            segments.append({"type": "reply", "data": {"id": str(seg.id)}})
        elif isinstance(seg, Image):
            src = seg.url or seg.file or seg.path
            if src:
                segments.append({"type": "image", "data": {"file": src}})
        elif isinstance(seg, File):
            data: dict[str, Any] = {"file": seg.file}
            if seg.name:
                data["name"] = seg.name
            segments.append({"type": "file", "data": data})
    return segments


async def download_image_by_url(url: str, path: str | None = None) -> None:
    """下载图片到本地（游戏机器人发的记录/背包截图）。"""
    import aiohttp

    async with aiohttp.ClientSession() as session:
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=30)
        ) as resp:
            resp.raise_for_status()
            data = await resp.read()
    if path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
