"""把 OneBot v11 事件转成统一的事件对象。"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

from .components import At, File, Image, Plain, Reply

# QQ 号只接受 5~12 位；@227/@2484回流… 是游戏占位/编号，不能当账号。
_QQ_MIN, _QQ_MAX = 5, 12
_RE_AT_TINYID = re.compile(r"at_tinyid=(\d+)")
_RE_AT_SIMPLE = re.compile(r"\[At:(\d+)\]", re.I)
_RE_CQ_AT = re.compile(r"\[CQ:at,(?:qq|id)=([^,\]]+)[^\]]*\]")
_RE_AT_DIGITS = re.compile(r"@(\d{3,12})(?!\d)")
_RE_ANGLE_AT = re.compile(r"<@!?(\d{5,12})>")
_RE_BRACKET_AT = re.compile(r"\[@(\d{5,12})\]")
_RE_MD_LINK = re.compile(r"\[([^\]]{1,40})\]\(([^)]*)\)")
_RE_MD_QQ_PARAM = re.compile(r"(?:at_tinyid|uin|qq)=(\d{5,12})(?!\d)", re.I)
_RE_NAME_QQ = re.compile(r"@([^\s@()\[\]]{1,24})\((\d{5,12})\)")


_MENTION_TRANSLATION = str.maketrans({"＠": "@", "（": "(", "）": ")",
                                     "\u200b": None, "\ufeff": None, "\u2060": None})


def mention_text(text: str) -> str:
    """只标准化用于匹配的副本，保留消息和供奉词原文。"""
    return str(text or "").translate(_MENTION_TRANSLATION)


def numeric_mentions(text: str) -> list[str]:
    """从文本/markdown/CQ 里抠数字 QQ（按 5~12 位过滤）。"""
    raw = mention_text(text)
    out: list[str] = []

    def add(value: Any) -> None:
        qq = str(value or "").strip()
        if qq.isdigit() and _QQ_MIN <= len(qq) <= _QQ_MAX and qq not in out:
            out.append(qq)

    for pattern in (_RE_AT_TINYID, _RE_AT_SIMPLE, _RE_CQ_AT,
                    _RE_AT_DIGITS, _RE_ANGLE_AT, _RE_BRACKET_AT):
        for match in pattern.finditer(raw):
            add(match.group(1))
    for match in _RE_MD_LINK.finditer(raw):
        for qq in _RE_MD_QQ_PARAM.finditer(match.group(2) or ""):
            add(qq.group(1))
    for match in _RE_NAME_QQ.finditer(raw):
        add(match.group(2))
    return out


class OneBotEvent:
    def __init__(self, payload: dict[str, Any]):
        self.payload = payload
        self.self_id = str(payload.get("self_id") or "")
        self.group_id = str(payload.get("group_id") or "")
        sender = payload.get("sender")
        sender_id = payload.get("user_id")
        if sender_id is None and isinstance(sender, dict):
            sender_id = sender.get("user_id")
        self.sender_id = str(sender_id or "")
        self.message_obj = SimpleNamespace(
            message_id=str(payload.get("message_id") or ""),
            raw_message=payload.get("raw_message"),
            time=payload.get("time"),
        )
        self._messages = self._convert(payload.get("message"))
        self._add_text_mentions(str(payload.get("raw_message") or ""))
        text = "".join(p.text for p in self._messages if isinstance(p, Plain)).strip()
        if not text:
            raw = payload.get("raw_message")
            if isinstance(raw, str):
                # raw_message 现在是 CQ 码；纯图片/卡片不应该把整段 CQ 当正文。
                text = re.sub(r"\[CQ:[^\]]*\]", " ", raw).strip()
            else:
                text = ""
        self.message_str = text

    def _add_text_mentions(self, raw_message: str) -> None:
        """协议端的 markdown/富文本 @ 有时只留在文本里：补成 At 组件。

        只补 5~12 位真实 QQ；占位号 @227/@2484回流… 不补。
        这样 _at_me / 献祭归属 / 图片归属都能先按数字 QQ 识别。
        """
        existing = {
            str(comp.qq) for comp in self._messages
            if isinstance(comp, At) and str(comp.qq or "").strip()
        }
        text_parts = "".join(
            p.text for p in self._messages if isinstance(p, Plain)
        )
        for source in (raw_message, text_parts):
            for qq in numeric_mentions(source):
                if qq not in existing:
                    self._messages.append(At(qq, synthetic=True))
                    existing.add(qq)

    @staticmethod
    def _convert(message: Any) -> list[Any]:
        if isinstance(message, str):
            return [Plain(message)] if message else []
        if isinstance(message, dict):
            message = [message]
        out: list[Any] = []
        last_markdown: str | None = None
        for seg in message or []:
            if not isinstance(seg, dict):
                last_markdown = None
                continue
            kind = seg.get("type")
            data = seg.get("data") or {}
            if kind == "markdown":
                content = str(data.get("content") or data.get("text") or "")
                if content:
                    out.append(Plain(content))
                    last_markdown = content
                else:
                    last_markdown = None
            elif kind == "text":
                content = str(data.get("text") or "")
                # 协议端的 markdown 会紧跟一条同内容 text；只去这一条，
                # 不误伤用户自己连发的两条相同文本。
                if last_markdown is not None and content == last_markdown:
                    last_markdown = None
                    continue
                out.append(Plain(content))
                last_markdown = None
            elif kind == "at":
                qq = data.get("qq")
                if qq in (None, ""):
                    qq = data.get("user_id", data.get("uin", ""))
                out.append(At(qq))
                last_markdown = None
            elif kind == "image":
                out.append(
                    Image(
                        url=data.get("url") or None,
                        file=data.get("file") or None,
                        path=data.get("path") or None,
                    )
                )
                last_markdown = None
            elif kind == "reply":
                out.append(Reply(data.get("id")))
                last_markdown = None
            elif kind == "file":
                out.append(File(name=data.get("name") or "", file=data.get("file") or ""))
                last_markdown = None
            else:
                last_markdown = None
        return out

    def get_messages(self) -> list[Any]:
        return self._messages

    def get_sender_id(self) -> str:
        return self.sender_id

    def get_self_id(self) -> str:
        return self.self_id

    def get_group_id(self) -> str:
        return self.group_id
