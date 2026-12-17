"""In-process routing. Keep transport identity intact for private receipts and replies."""
from __future__ import annotations

import asyncio
import hashlib
import time
from collections import Counter, OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field

from . import parser
from .components import Image, Reply

INCOMING = ContextVar("fishing_incoming", default=None)


@dataclass
class Health:
    lag: float | None = None
    slow: int = 0
    good: int = 0
    isolated: bool = False
    stale: int = 0
    skipped: int = 0

    def sample(self, lag):
        self.lag = lag
        self.slow = self.slow+1 if lag >= 5 else 0
        self.good = self.good+1 if lag < 2 else 0
        if lag > 10 or self.slow >= 3:
            self.isolated = True
        elif self.good >= 4:
            self.isolated = False


@dataclass
class Group:
    members: dict = field(default_factory=dict)
    primary: str = ""
    backup: str = ""
    checked: float = 0


class Receiver:
    def __init__(self, plugin):
        self.p = plugin
        self.groups = OrderedDict()
        self.health = {}
        self.seen = OrderedDict()
        self.pending = {}
        self.last_prompt = {}
        self.observed = {}

    def depth(self, uid):
        hub = self.p.hubs.get(uid)
        conn = getattr(hub, "_connections", {}).get(uid)
        q = getattr(conn, "queue", None)
        return q.qsize() if q is not None else 0

    def online(self, uid):
        hub = self.p.hubs.get(uid)
        return bool(hub and (not hasattr(hub, "status") or hub.status().get("connected")))

    def elect(self, group):
        now = time.monotonic()
        eligible = [u for u,t in group.members.items() if now-t < 3600 and self.online(u)
                    and not self.health[u].isolated]
        if not eligible:
            group.primary = group.backup = ""
            return
        loads = Counter(g.primary for g in self.groups.values() if g is not group)
        def rank(u):
            lag = self.health[u].lag or 0
            return (lag >= 2, self.depth(u) >= 10, loads[u], u != group.primary, u)
        ordered = sorted(eligible, key=rank)
        group.primary = ordered[0]
        group.backup = ordered[1] if len(ordered)>1 else ""

    def status(self, uid):
        h = self.health.get(uid, Health())
        return dict(primary=sum(g.primary==uid for g in self.groups.values()),
                    backup=sum(g.backup==uid for g in self.groups.values()),
                    lag_ms=None if h.lag is None else round(h.lag*1000),
                    isolated=h.isolated, backlog=self.depth(uid), stale=h.stale, skipped=h.skipped)

    def _choose(self, key, uid):
        g = self.groups.setdefault(key, Group())
        self.groups.move_to_end(key)
        if len(self.groups)>512:
            self.groups.popitem(last=False)
        now = time.monotonic()
        refresh = (uid not in g.members or now-g.checked >= 2 or not g.primary
                   or self.health[g.primary].isolated or not self.online(g.primary))
        g.members[uid] = now
        if refresh:
            g.checked = now
            self.elect(g)
        return g

    def _recent(self, key, stamp):
        now = time.monotonic()
        while self.seen and (len(self.seen)>=4096 or now-next(iter(self.seen.values()))>360):
            self.seen.popitem(last=False)
        full = (key, stamp)
        if full in self.seen and (stamp or now-self.seen[full]<3):
            return True
        self.seen[full] = now
        self.seen.move_to_end(full)
        return False

    def valid_cycle(self, event, target):
        s = self.p._accounts.get(target, {})
        stamp = self.p._rare_time(event)
        cast = float(s.get("last_cast_ts") or 0)
        reel = float(s.get("last_reel_ts") or 0)
        if cast and stamp and stamp < int(cast):
            return False
        if cast and reel >= cast and s.get("last_reel_group") == str(event.get_group_id()):
            return False
        if target in self.p._reeling or target in self.p._bite_sending:
            return False
        return True

    @staticmethod
    def kind(text):
        if parser.is_cast_notice(text):
            return "start"
        if parser.is_miss(text) or parser.is_wait_notice(text):
            return "state"
        if parser.is_bite_like(text):
            return "bite"
        if parser.parse_shortage(text) or parser.parse_bait_empty_slots(text) is not None:
            return "state"
        return ""

    def admit(self, event):
        p = self.p
        uid, gid, sender = map(str, (event.get_self_id(),event.get_group_id(),event.get_sender_id()))
        if not uid or not gid or not sender:
            return True
        stamp = p._rare_time(event)
        now = time.time()
        h = self.health.setdefault(uid, Health())
        bot = str(p._acc_get_for(uid, "game_bot_qq", "")).strip()
        game = sender == bot
        if stamp and game:
            before = h.isolated
            h.sample(max(0,now-stamp))
            if before != h.isolated:
                p._event("debug","暂停跨号接收" if h.isolated else "恢复跨号接收")
        group = self._choose((gid,bot),uid)
        text = event.message_str or ""
        mentions = p._all_mentioned(event)
        targets = [u for u in mentions if u in p._accounts or u in p.hubs]
        owner = targets[0] if len(targets)==1 else ""
        parts = event.get_messages()
        image = any(isinstance(c,Image) for c in parts)
        if not game and (text.lstrip().startswith(("/", "／","@","＠")) or
                         p._get("custom_sentence_map","") and text.strip() in self._sentences()):
            return True
        kind = self.kind(text) if game else ""
        if game and not kind and (image or "丢弃" in text or "罐装净潮" in text
                     or owner in p._receipts or owner in p._charm_requests):
            if owner and owner != uid:
                h.skipped += 1
                return False
            if image or "丢弃" in text or "罐装净潮" in text:
                return True
        if not kind and (image or any(isinstance(c,Reply) for c in parts)):
            return True
        if kind and mentions and not targets:
            # Explicit remote player. Preserve offering observation but do not route as a local bite.
            kind = ""
        if kind:
            if (stamp and (stamp > now+5 or now-stamp>45)) or (h.isolated and owner!=uid):
                h.stale += 1
                return False
            if not owner:
                # Nickname and broadcast resolution happens in the platform adapter.
                return True
            if len(mentions)!=1 or (owner!=uid and (
                    not stamp or str(p._acc_get_for(owner,"game_bot_qq","")).strip()!=bot
                    or str(p._acc_get_for(owner,"group_b","")).strip()!=gid
                    or str(p._acc_get_for(uid,"group_b","")).strip()!=gid)):
                h.skipped += 1
                return False
            if not self.valid_cycle(event,owner):
                h.stale += 1
                return False
            s = p._accounts.get(owner,{})
            cycle = (s.get("cycle",0),s.get("last_cast_ts",0))
            fp = p._event_fingerprint(event,text,owner)
            if kind=="start":
                self.observed[uid,owner]=cycle
            elif kind=="bite":
                previous = self.last_prompt.get(owner)
                if (uid!=owner and previous and previous[0]==fp and previous[1]!=cycle
                        and self.observed.get((uid,owner))!=cycle):
                    # A lagging adapter may replace original timestamps with delivery time.
                    h.stale += 1
                    return False
                self.last_prompt[owner]=(fp,cycle)
            if self._recent((kind,cycle,fp),stamp):
                h.skipped += 1
                return False
            return True
        # Never discard per-adapter prompt IDs, private game receipts, or commands.
        if targets or (game and (not mentions or parser.is_offering(text)
                                  or any(k in text for k in ("献祭","幽影","火精灵","贡品","供奉")))):
            return True
        if not text.strip():
            return True
        # One public copy, preserving literal spaces in offering answers.
        digest = hashlib.blake2s(text.encode("utf8","replace"),digest_size=16).digest()
        key = (gid,bot,sender,tuple(mentions),digest)
        item = (key,stamp)
        if game and stamp and (now-stamp>45 or stamp>now+5):
            h.stale += 1
            return False
        if uid != group.primary and group.primary and len(self.pending)<256:
            if item not in self.pending and (item not in self.seen or not stamp):
                self.pending[item] = p._background(self._fallback(item,event))
            else:
                h.skipped += 1
            return False
        job = self.pending.pop(item,None)
        if job:
            job.cancel()
        if self._recent(key,stamp):
            h.skipped += 1
            return False
        return True

    def _sentences(self):
        from .commands import parse_sentence_map
        return parse_sentence_map(self.p._get("custom_sentence_map",""))

    async def _fallback(self,item,event):
        try:
            await asyncio.sleep(.12)
            if self.pending.get(item) is asyncio.current_task() and not self._recent(*item):
                await self.p._dispatch_received(event)
        finally:
            if self.pending.get(item) is asyncio.current_task():
                self.pending.pop(item,None)
