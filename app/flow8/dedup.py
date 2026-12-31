import hashlib, re, time


class EventClaims:
    @staticmethod
    def _normalize_event_text(event, text: str = "") -> str:
        """把同一条群消息在不同协议实例里的不同形态收敛成同一个文本。

        不同号收到的同一句可能是：
          · At 组件 + 正文（被 @ 的那个号）
          · 纯文本「@昵称 正文」（其他号）
          · markdown/CQ @、零宽空格、全角空格
        这里去掉 At/Reply 与开头所有 @名字，压缩空白；空文本用原始段类型兜底。
        """
        parts: list[str] = []
        try:
            for comp in event.get_messages():
                name = type(comp).__name__.lower()
                if name in ("at", "reply"):
                    continue
                if name == "plain":
                    parts.append(str(getattr(comp, "text", "") or ""))
                elif name == "image":
                    parts.append("[图片]")
                elif name == "file":
                    parts.append("[文件]")
        except Exception:  # noqa: BLE001
            parts = []
        value = "".join(parts) if parts else str(text or "")
        value = value.replace("\u200b", "")
        value = re.sub(r"\[CQ:at,[^\]]*\]", " ", value)
        value = re.sub(r"<at[^>]*>.*?</at>", " ", value, flags=re.I | re.S)
        # markdown @：[@名字](...at_tinyid=QQ / uin=QQ / qq=QQ...) / [At:QQ] / [@QQ]
        value = re.sub(r"\[[^\]]*\]\([^)]*(?:at_tinyid|uin|qq)=\d+[^)]*\)", " ", value)
        value = re.sub(r"\[At:\d+\]|\[@\d+\]|<@!?\d+>", " ", value, flags=re.I)
        value = re.sub(r"^\s*(?:[@＠]\S+\s*)+", "", value)
        value = re.sub(r"\s+", " ", value).strip()
        if value:
            return value
        raw = str(getattr(getattr(event, "message_obj", None), "raw_message", "") or text or "")
        raw = raw.replace("\u200b", "")
        raw = re.sub(r"\[CQ:at,[^\]]*\]", " ", raw)
        raw = re.sub(r"\[[^\]]*\]\([^)]*(?:at_tinyid|uin|qq)=\d+[^)]*\)", " ", raw)
        raw = re.sub(r"\[At:\d+\]|\[@\d+\]|<@!?\d+>", " ", raw, flags=re.I)
        raw = re.sub(r"^\s*(?:[@＠]\S+\s*)+", "", raw)
        return re.sub(r"\s+", " ", raw).strip()

    def _event_fingerprint(self, event, text: str = "", target: str = "") -> str:
        """逻辑消息指纹：群 + 发送者 + 目标号 + 归一化文本。

        刻意不包含 message_id：实测每个协议实例给同一条群消息分配的 id 不同，
        也不包含接收账号，这样 10 个 hub 的副本才能命中同一个 claim。
        """
        group = str(getattr(event, "group_id", "") or "")
        sender = str(getattr(event, "sender_id", "") or "")
        norm = self._normalize_event_text(event, text)
        digest = hashlib.sha1(norm.encode("utf-8", "replace")).hexdigest()[:16]
        return f"{group}:{sender}:{str(target or '')}:{digest}"

    def _claim_event(self, key: str, ttl: float = 5.0,
                     self_id: str = "", mid: str = "") -> bool:
        """同一条逻辑消息只允许一个副本继续；True=第一个。

        key 不含 message_id（各实例不同）和接收账号。为了不误伤同一个号
        连续发的两条相同文本，额外记 self_id + mid：
          · 不同 self_id 的相同 key → 同一条群消息的副本，丢弃
          · 同一个 self_id 且 mid 不同 → 是这个号自己的新消息，放行
          · mid 缺失或相同 → 重复投递，丢弃
        """
        claims = getattr(self, "_event_claims", None)
        if not isinstance(claims, dict):
            claims = {}
            self._event_claims = claims
        now = time.time()
        if now >= getattr(self, "_claims_cleanup", 0):
            self._claims_cleanup = now + 2
            for old_key, row in list(claims.items()):
                expires = float(row.get("expires") or 0) if isinstance(row, dict) else float(row or 0)
                if expires <= now:
                    claims.pop(old_key, None)
        prev = claims.get(key)
        if isinstance(prev, dict) and float(prev.get("expires") or 0) > now:
            same_account = (
                bool(self_id) and bool(prev.get("self_id"))
                and str(self_id) == str(prev.get("self_id"))
            )
            different_mid = (
                bool(mid) and bool(prev.get("mid"))
                and str(mid) != str(prev.get("mid"))
            )
            if same_account and different_mid:
                prev["mid"] = str(mid)
                prev["expires"] = now + max(0.1, float(ttl or 5.0))
                return True
            return False
        claims[key] = {
            "expires": now + max(0.1, float(ttl or 5.0)),
            "self_id": str(self_id or ""),
            "mid": str(mid or ""),
        }
        if len(claims) > 2000:
            # 极端情况下别无限涨：保留最近 1000 条
            for old_key, _ in list(claims.items())[:1000]:
                claims.pop(old_key, None)
        return True
