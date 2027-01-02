"""Trusted extensions. The worker isolates stalls, not hostile Python code."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import zipfile
from collections import deque
from copy import deepcopy

if __name__ != "__main__":
    from . import plugin_api4 as v4
    from . import plugin_api5 as v5
    v4.CAPABILITIES.update(v5.CAPS)

LOG = logging.getLogger("fishing")
ROOT = Path(__file__).resolve().parents[1]
ID = re.compile(r"[a-z][a-z0-9_]{1,39}")
DECISIONS = {"before_cast", "before_item_plan", "before_item_use", "before_discard",
             "before_offering", "on_command"}
EVENTS = DECISIONS | set("""on_start on_stop on_timer on_message on_config on_online on_offline
after_cast on_cast_notice on_bite before_reel after_reel on_catch on_cast_timeout
on_stamina_low on_effect_change on_wave_change on_rare on_bag_update on_record_update
after_item_use on_item_failed on_offering on_settlement on_shade_start on_shade_end""".split())
PERMS = {"read_bag", "read_effects", "read_stats", "read_messages", "reply", "use_item",
         "control_cast", "control_discard", "control_offering"}
MAX = 384 * 1024


def require(ok, message="插件参数无效"):
    if not ok:
        raise ValueError(message)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(files):
    return b"FishPlugin/v1\n" + encode({k: digest(v) for k, v in sorted(files.items()) if k != "manifest.sig"})


def field(spec, value):
    kind = spec["type"]
    if kind == "boolean":
        require(type(value) is bool)
    elif kind in ("integer", "number"):
        require(type(value) in (int, float) and math.isfinite(value))
        require(kind != "integer" or type(value) is int)
        require(spec.get("min", -1e9) <= value <= spec.get("max", 1e9), "数值超出范围")
    else:
        require(kind in ("string", "select") and isinstance(value, str) and len(value) <= 300)
        if kind == "select":
            require(isinstance(spec["options"], list) and value in spec["options"]
                    and all(isinstance(o, str) for o in spec["options"]))
    return value


def pond_blacklist(value):
    require(isinstance(value,str) and len(value)<=4096,"鱼塘黑名单最多 4096 个字符")
    groups = [g for g in re.split(r"[\s,，、;；]+",value) if g]
    require(all(re.fullmatch(r"[1-9][0-9]{4,11}",g) for g in groups),
            "黑名单请填写 5 至 12 位群号，用空格、逗号或换行分隔")
    return list(dict.fromkeys(groups))


def version(v):
    require(isinstance(v, str) and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", v), "版本号格式应为 1.0.0")
    return tuple(map(int, v.split(".")))


def strings(values, allowed=None):
    require(isinstance(values, list) and all(isinstance(v, str) and len(v) <= 64 for v in values))
    require(len(values) == len(set(values)) and (allowed is None or set(values) <= allowed))
    return values


V2_EVENTS = {"on_image","on_panel","on_task_done","on_task_error","on_delivery"}
V2_PERMS = {"read_images","read_profile","background_task","panel","send_image","send_private"}
BUNDLE = 12*1024*1024


V3_EVENTS = {"on_event","on_trigger","on_schedule","on_bus","on_receipt","on_ocr",
             "on_state_change","before_bait_plan","on_reconnect"}
V3_PERMS = {"read_segments","read_history","shared_ocr","bus","wait_receipt",
            "custom_page","widget","send_forward","control_bait","send_group"}
MARKET = "https://raw.githubusercontent.com/hyahua/fishdroid-plugins/main/"


def check_v3(m, files):
    perms=set(m["permissions"])
    events=set(m["events"])
    if m["api_version"]<3:
        m.pop("aliases",None)
        return
    for evt,perm in (("on_event","read_segments"),("on_trigger","read_messages"),
                     ("on_receipt","wait_receipt"),("on_bus","bus"),("on_ocr","shared_ocr"),
                     ("before_bait_plan","control_bait")):
        require(evt not in events or perm in perms,evt+" 缺少 "+perm)
    require("on_ocr" not in events or "read_images" in perms and m["scope"]=="hybrid")
    require(("page.html" in files)==("custom_page" in perms))
    if "page.html" in files:
        require(len(files["page.html"])<=128*1024)
        files["page.html"].decode("utf8")
    for k in ("aliases","limits","schedules","triggers"):
        require(isinstance(m.setdefault(k,{}),dict) and len(m[k])<=20)
    for alias,target in m["aliases"].items():
        require(re.fullmatch(r"[\w-]{2,30}",alias) and target in m["commands"]
                and alias not in {"收益","祭品","献祭","切换","发送","切换模式"},"别名无效")
    for key,rule in m["schedules"].items():
        require(ID.fullmatch(key) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d(?:@[1-7]+)?",rule),
                "定时格式为 HH:MM 或 HH:MM@12345")
    for k,v in m["triggers"].items():
        require(ID.fullmatch(k) and isinstance(v,str) and 0<len(v)<=100)
        if v.startswith("re:"):
            re.compile(v[3:])
    limits={"seconds":120,"queue":32,"disk_mb":512,"memory_mb":1024,"cpu_seconds":120}
    for k,limit in limits.items():
        require(type(m["limits"].setdefault(k,limit)) is int and 1<=m["limits"][k]<=limit)
    modules=strings(m.setdefault("modules",[]))
    require(all(re.fullmatch(r"[A-Za-z_]\w*",n) for n in modules))
    import importlib.util
    m["missing_modules"]=[n for n in modules if importlib.util.find_spec(n) is None]


class PluginAPI3:
    def init_v3(self):
        self.market_transfers = {}
        self.market_lock = asyncio.Lock()
        self.market_expiry = 0
        self.history={}
        self.waits={}
        self.scheduled={}
        self.widgets={}
        self.phases={}
        self.independent={}
        self.bus_window={}
        self.needs_messages=False

    def permitted(self,n,uid,group):
        if not group:
            return True
        allowed=self.config[n].get("groups",{}).get(uid)
        return group in self.groups(uid) and (allowed is None or group in allowed)

    def refresh_commands(self):
        """Publish only names of enabled, explicitly opted-in commands to each adapter."""
        from .commands import shortcut_heads
        shortcuts = shortcut_heads(self.p._get("custom_sentence_map", ""))
        self.all_group_commands = {}
        for name in self.subs.get("on_command", ()):
            m = self.entries[name]
            if (self.config[name]["mode"] == "observe" or "reply" not in m["permissions"]
                    or not m.get("trusted")):
                continue
            if m.get("report_bridge") or m.get("group_reply_setting"):
                self.all_group_commands[name] = m["commands"]
        try:
            from . import anchor
            home_dir = anchor.home_dir
        except (ImportError, AttributeError):
            return
        for uid in self.p._all_uins():
            if not re.fullmatch("[0-9]+",uid):
                continue
            rules = {}
            if shortcuts:
                rules["/shortcuts"] = shortcuts
            for name,commands in self.all_group_commands.items():
                if self.active(name,uid) and self.cross_group(name,uid):
                    rules[name] = list(commands) + list(self.entries[name].get("aliases",{}))
            folder = home_dir(uid)
            path = folder / "fishauto-commands.json"
            if folder.is_symlink() or path.is_symlink() or not folder.is_dir():
                continue
            try:
                if rules or path.exists():
                    save(path,encode(rules))
            except OSError:
                self.note("system","协议指令表保存失败，请检查账号目录")

    def cross_group(self,name,uid):
        m = self.entries[name]
        cfg = self.options(name,uid)
        if m.get("report_bridge"):
            return cfg.get("host_compat") == "安装并允许全群回复"
        return (self.config[name].get("groups",{}).get(uid) is None
                and cfg.get(m.get("group_reply_setting")) is True)

    def pond_enabled(self):
        name = "auto_pond"
        return (self.started and name in self.subs.get("on_schedule", ())
                and self.entries[name].get("pond_bridge")
                and self.config[name]["enabled"]
                and "pond_time" in self.config[name]["settings"])

    def pond_time(self):
        h, m = map(int, self.config["auto_pond"]["settings"]["pond_time"].split(":"))
        return max(5, h * 3600 + m * 60)

    def pond_online(self, uid):
        p = self.p
        hub = p.hubs.get(uid)
        return (hub and uid in getattr(hub, "_connections", {})
                and p._acc_get_for(uid, "enabled", True)
                and not p._acc_get_for(uid, "dry_run", False))

    def pond_sources(self):
        row = self.config["auto_pond"]
        sources = {}
        for uid in row["accounts"]:
            if self.active("auto_pond",uid) and self.pond_online(uid):
                bot = str(self.p._acc_get_for(uid,"game_bot_qq","") or row["settings"].get("bot","")).strip()
                if re.fullmatch(r"[1-9]\d{4,11}",bot):
                    sources[uid] = bot
        return sources

    async def pond_collect(self, generation, msg):
        """Two passes. A subprocess deadline applies to one batch, never to the union."""
        name, job = "auto_pond", msg["job"]
        sources = self.pond_sources()
        home = (self.data/name/"files").resolve()
        owners, scores, effects, failures, last = {}, {}, {}, {}, {}
        missing, eligible, retried, images = set(sources), set(), set(), set()
        extras = set(re.findall(r"(?<!\d)[1-9][0-9]{4,11}(?!\d)",msg["settings"]["extra_groups"]))
        blocked = set(pond_blacklist(msg["settings"].get("pond_blacklist","")))
        skipped = set()
        reread = recovered = 0
        sent_at = 0

        def check():
            day, sec = v4.switch_clock()
            if not self.live(name,generation) or day != job["day"] or sec >= 85500:
                raise RuntimeError("查询已取消或已进入跨日收竿期")

        async def batch(uid, kind, groups=(), **state):
            check()
            async with self.job_slots:
                check()
                if kind == "collect":
                    active = self.pond_sources()
                    participants = {uid} | {r[0] for r in state["pending"].values()}
                    state["bots"] = {u:sources[u] for u in participants if active.get(u)==sources[u]}
                elif kind != "ocr" and self.pond_sources().get(uid) != sources[uid]:
                    return {}
                ctx = dict(msg,uid=uid,settings=dict(bot=sources[uid]),
                           job=dict(job,kind=kind,groups=list(groups),**state))
                try:
                    answer = await self.child(home,ctx,None)
                    if "error" in answer:
                        self.note(name,kind+" 失败 "+str(answer["error"])[:80])
                        return {}
                    return answer
                except Exception as exc:
                    self.note(name,kind+" 失败 "+type(exc).__name__)
                    return {}

        for turn in (1,2):
            label = "首查" if turn == 1 else "补查"
            self.pond_status(f"{label} · 刷新 {len(sources)} 个账号的群列表")
            for uid in sources:
                answer = await batch(uid,"list")
                if "groups" in answer:
                    missing.discard(uid)
                for group in set(answer.get("groups",())) | extras:
                    if group in blocked:
                        skipped.add(group)
                        continue
                    owners.setdefault(group,set()).add(uid)
            unresolved = set(owners) - scores.keys()
            routes = {}
            # Try a different member first on a retry. A failed membership check
            # never authorizes a send and can fall through to another account.
            for alternate in (True,False):
                for uid in sources:
                    candidates = sorted((g for g in unresolved if uid in owners[g]
                                         and (last.get(g)!=uid)==alternate), key=int)
                    for start in range(0,len(candidates),8):
                        chunk = candidates[start:start+8]
                        checked = await batch(uid,"members",chunk)
                        for g in checked.get("verified",()):
                            if g in chunk:
                                routes.setdefault(uid,[]).append(g)
                                unresolved.remove(g)
                                eligible.add(g)
            for g in unresolved & eligible:
                failures.setdefault(g,"补查时无法核实成员")
            queue = [(uid,g) for uid,groups in routes.items() for g in groups]
            total = len(queue)
            pending, saved = {}, []

            def progress(stage, done, count, offset):
                self.panel_data[name] = v4.panel_ui(self.entries[name],dict(
                    stats=[dict(label="已识别",value=len(scores)),dict(label="待处理",value=count-done)],
                    progress=(turn-1)*50+offset+int(25*done/count)))
                self.pond_status(f"{label} · {stage} {done}/{count} 群，已成功 {len(scores)} 群")

            # Carry in-flight receipts across worker lifetimes and account changes.
            # Dispatch every group before loading OCR. Only the retry pass may repeat a failed send.
            index = 0
            while index < total or pending:
                check()
                uid, group = queue[index] if index < total else (None,None)
                if group and not self.switch_idle(uid) and self.pond_online(uid):
                    if not pending:
                        await asyncio.sleep(1)
                        continue
                    group = None
                progress("查询",index,total,0)
                if group:
                    if not job["manual"] and not last:
                        save(home.parent/"pond-sent.json",encode(job["day"]))
                    if turn == 2:
                        retried.add(group)
                    last[group] = uid
                    index += 1
                else:
                    uid = next(iter(pending.values()))[0]
                work = set(pending)
                if group:
                    work.add(group)
                answer = await batch(uid,"collect",[group] if group else (),
                                     pending=pending, next_send=sent_at)
                pending = answer.get("pending",{})
                sent_at = answer.get("next_send",time.monotonic()+4)
                for g in work - pending.keys():
                    if g in answer.get("images",()):
                        images.add(g)
                        saved.append(g)
                    else:
                        failures[g] = answer.get("failures",{}).get(g,"账号离线或收图失败")
            # No OCR until all outstanding requests in this pass have drained.
            for index,g in enumerate(saved):
                for attempt in (1,2):
                    if attempt == 2:
                        reread += 1
                    progress("逐张识别" if attempt == 1 else "原图复识",index,len(saved),25)
                    answer = await batch(last[g],"ocr",[g],attempt=attempt)
                    if g in answer.get("scores",{}) and g in answer.get("effects",{}):
                        scores[g] = answer["scores"][g]
                        effects[g] = answer["effects"][g]
                        failures.pop(g,None)
                        recovered += int(attempt == 2)
                        break
                else:
                    failures[g] = "同一张图两次识别失败"
        check()
        if not owners and missing and not skipped:
            return dict(retry=True,panel="未取得可用群列表")
        stats = (f"查询账号 {len(sources)} 个，未取到群列表 {len(missing)} 个\n"
                 f"去重群聊 {len(owners)} 个，含机器人 {len(eligible)} 个，未核实 {len(owners)-len(eligible)} 个\n"
                 f"黑名单跳过 {len(skipped)} 群，原图复识 {reread} 张，复识成功 {recovered} 张\n"
                 f"收到回图 {len(images)} 群，补查 {len(retried)} 群，成功 {len(scores)} 群，失败 {len(failures)} 群")
        details = [f"失败群 {g}（{failures[g]}）" for g in sorted(failures,key=int)]
        self.panel_data[name] = v4.panel_ui(self.entries[name],dict(progress=100,
            stats=[dict(label=k,value=len(v)) for k,v in (
                ("账号",sources),("去重群",owners),("可查",eligible),
                ("补查",retried),("成功",scores),("失败",failures))]))
        result = dict(day=job["day"],scores=scores,effects=effects,stats=stats,details=details)
        return dict(panel="\n".join([stats,*details]),result=result)

    def pond_status(self, text):
        if self.cards.get("auto_pond") != text:
            self.cards["auto_pond"] = text
            self.note("auto_pond", text)
            LOG.info("[自动查鱼塘] %s", text.splitlines()[0][:100])

    def pond_sent(self):
        try:
            return json.loads((self.data/"auto_pond"/"pond-sent.json").read_bytes())
        except (OSError,ValueError):
            return ""

    def pond_due(self, day, sec):
        return self.pond_done != day and self.pond_time() <= sec < 85500

    def pond_start(self, manual=False):
        name = "auto_pond"
        if not self.pond_enabled():
            if manual:
                raise ValueError("请先启用自动查鱼塘")
            return
        day, sec = v4.switch_clock()
        task = self.runners.get(name)
        if task and not task.done():
            if manual:
                raise ValueError("正在收竿或查询，请勿重复操作")
            return
        if manual:
            require(sec < 85500, "已进入午夜收竿期，将按设定时间查询")
            require(self.pond_sources(), "请检查在线账号、运行开关、干跑模式和钓鱼机器人 QQ")
        elif not self.pond_due(day,sec) or time.monotonic() < self.pond_retry:
            return
        elif self.pond_sent() == day:
            self.pond_done = day
            self.pond_status("上次查询中断，保留原群，避免重复群发。可主动查鱼塘")
            return
        self.pond_running = True
        self.pond_status("正在等待收竿" if manual else "定时查询到点，正在等待收竿")
        self.panel_data.pop(name,None)
        self.runners[name] = asyncio.create_task(self.pond_run(self.generation,manual,day))
        if manual:
            self.pond_manual_runner = self.runners[name]
            self.runners[name].add_done_callback(self.pond_finished)

    async def pond_run(self, generation, manual, planned):
        name, p = "auto_pond", self.p
        try:
            while self.live(name,generation):
                now_day, now_sec = v4.switch_clock()
                if now_day != planned or now_sec >= 85500:
                    self.pond_status("进入跨日收竿期，本次不再发送")
                    return
                source = self.pond_sources()
                if not source:
                    self.pond_status("等待查询账号上线，请检查启用状态、干跑和机器人 QQ")
                elif self.switch_idle(""):
                    break
                await asyncio.sleep(1)
            else:
                return
            day, sec = v4.switch_clock()
            if day != planned or sec>=85500 or (not manual and not self.pond_due(day,sec)):
                return
            row = self.config[name]
            job = dict(day=day,host_ready=True,previous=str(p._get("group_b","")),
                       manual=manual,not_before=0 if manual else time.time()-sec+self.pond_time())
            msg = dict(path=str(self.path(row)),sha256=row["sha256"],storage=str((self.data/name/"files").resolve()),
                       uid=next(iter(source)),event="pond_query",job=job,data={},time=time.time(),
                       settings=dict(extra_groups=row["settings"].get("extra_groups",""),
                                     pond_blacklist=row["settings"].get("pond_blacklist","")),
                       platform=self.platform,limits=self.entries[name].get("limits",{}))
            answer = await self.pond_collect(generation,msg)
            if not self.live(name,generation):
                return
            if answer.get("retry"):
                self.pond_retry = time.monotonic()+15
                self.pond_status(answer["panel"] + ("，稍后自动重试" if not manual else "，未发查询"))
                return
            if "error" in answer:
                raise RuntimeError(answer["error"])
            result = answer["result"]
            if not manual:
                save(self.data/name/"pond-day.json", encode(day))
                self.pond_done = day
            msg["uid"] = next(iter(self.pond_sources()),msg["uid"])
            note = self.commit_switch(name,msg,answer)
            self.pond_running = False
            self.pond_status(note + "\n" + answer["panel"])
            sent = await self.pond_notify(result,note,generation)
            self.pond_status(note + "\n" + answer["panel"] + "\n" + sent)
        except Exception as exc:
            if not manual and self.pond_sent() == planned:
                self.pond_done = planned
            LOG.exception("[自动查鱼塘] 执行失败")
            self.pond_retry = time.monotonic()+60
            self.pond_status("处理失败：" + type(exc).__name__ + "，请检查日志")
        finally:
            self.pond_running = False

    async def pond_notify(self, result, note, generation):
        p = self.p
        users = self.config["auto_pond"]["accounts"]
        admins = set(p._global_admin_ids())
        for u in p._all_uins():
            admins.update(p._admin_qq_for(u))
        sender = next((u for u in users if u not in admins and self.pond_online(u)
                       and self.active("auto_pond",u) and (p._global_admin_ids() or p._admin_qq_for(u))),None)
        if not sender:
            return "无可用的非管理员发信账号或未配置管理员，跳过私信"
        scores = result["scores"]
        lines = ["鱼塘金币排行 · " + result["day"], note, result["stats"], *result["details"]]
        for i,g in enumerate(sorted(scores,key=lambda g:(-scores[g][1],int(g))),1):
            lines.append(f"{i}. {scores[g][0]}  {result['effects'][g]}  QQ群 {g}")
        if not scores:
            lines.append("未识别到天气和效果")
        pages = [""]
        for line in lines:
            if len(pages[-1]) + len(line) + 1 > 900:
                pages.append("")
            pages[-1] += line + "\n"
        sent = 0
        for dest in sorted(p._global_admin_ids() | p._admin_qq_for(sender)):
            if not self.live("auto_pond",generation) or not self.pond_online(sender):
                break
            if not dest.isdigit() or dest == sender:
                continue
            try:
                for page in pages:
                    if not self.live("auto_pond",generation) or not self.pond_online(sender):
                        break
                    if dest not in p._global_admin_ids() | p._admin_qq_for(sender):
                        break
                    content = [dict(type="text",data=dict(text=page.rstrip()))]
                    if not await asyncio.wait_for(p.hubs[sender].send_private_msg(dest,content,self_id=sender),10):
                        break
                else:
                    sent += 1
            except Exception:
                LOG.warning("[自动查鱼塘] 排行私信发送失败")
        return f"已向 {sent} 位管理员私信排行" if sent else "排行私信未送达"

    def switch_owner(self):
        if not self.started or not self.subs.get("on_schedule"):
            return None
        for n in self.subs.get("on_schedule",()):
            row = self.config[n]
            if not self.entries[n].get("pond_bridge") or row["mode"] != "enhance" or len(row["accounts"]) != 1:
                continue
            uid = row["accounts"][0]
            opts = self.options(n,uid)
            if (self.active(n,uid) and opts.get("auto_switch") and opts.get("enabled_all")
                    and opts.get("install_patch") and not opts.get("restore_patch")
                    and self.p._acc_get_for(uid,"enabled",True) and not self.p._acc_get_for(uid,"dry_run",False)):
                return n,uid
        return None

    def inherited_b(self,uid):
        return not str(self.p._account_override_for(uid).get("group_b") or "").strip()

    def hold_cast(self,uid):
        day, sec = v4.switch_clock()
        if self.pond_enabled():
            return self.inherited_b(uid) and (self.pond_running or sec >= 85500
                    or (self.pond_done != day and (sec >= self.pond_time() or self.config["auto_pond"]["settings"].get("pond_from") != day)))
        if 900 <= sec < 85500:
            return False
        source = self.switch_owner()
        if not source or not self.inherited_b(uid):
            return False
        name, account = source
        if sec >= 85500:
            return True
        state = self.state.get(name,{}).get(account,{})
        if state.get("day") != day:
            return sec < 60
        return state.get("busy",0) > time.time() or self.switch_busy == source

    def switch_idle(self,uid):
        p = self.p
        for a in p._all_uins():
            if a != uid and not self.inherited_b(a):
                continue
            if ((p._accounts.get(a) or {}).get("phase") == "wait_bite" or a in p._reeling
                    or a in p._bite_sending or a in p._receipts):
                return False
        return True

    async def prepare_switch(self,name,msg,generation):
        uid, job = msg["uid"],msg["job"]
        while self.live(name,generation) and self.switch_owner() == (name,uid):
            day, sec = v4.switch_clock()
            if day != job.get("day") or sec >= 720:
                break
            if sec >= 5 and self.switch_idle(uid):
                job.update(host_ready=True,previous=str(self.p._get("group_b","")))
                return True
            await asyncio.sleep(1)
        return False

    def commit_switch(self,name,msg,answer):
        day, sec = v4.switch_clock()
        uid,job = msg["uid"], msg["job"]
        result = answer.get("result") or {}
        p = self.p
        previous = str(p._get("group_b",""))
        native = msg.get("event") == "pond_query"
        valid = (self.pond_enabled() and self.active(name,uid) and self.pond_online(uid)
                 if native else self.switch_owner() == (name,uid) and sec < 900)
        if (not valid or not job.get("host_ready")
                or day != result.get("day") or day != job["day"] or previous != job["previous"]
                or not self.switch_idle("" if native else uid) or p.conf is None):
            return "切群窗口或配置变化，保留原群"
        selected = v4.choose_group(result.get("scores",{}),previous)
        if not selected or selected == previous:
            return "保留原群"
        accounts = [a for a in p._all_uins() if self.inherited_b(a)]
        old = p.conf.get("group_b")
        p.conf["group_b"] = selected
        try:
            p.conf.save_config()
        except Exception:
            p.conf["group_b"] = old
            return "群 B 保存失败，保留原群"
        for a in accounts:
            if native and a in p._accounts:
                state = p._accounts[a]
                state.pop("pond_upgrade_date",None)
                state.pop("pond_upgrade_pending",None)
                if job["manual"] and p._acc_get_for(a,"enabled",True) and not p._acc_get_for(a,"dry_run",False):
                    state["pond_upgrade_group"] = selected
            p._rare_images.pop(a,None)
            if "on_config" in self.subs:
                self.emit("on_config",a)
            if a in getattr(p,"anchor_entries",{}):
                try:
                    from . import anchor
                    anchor.refresh_groups(a,str(p._acc_get_for(a,"group_a","")),selected,
                        str(p._acc_get_for(a,"game_bot_qq","")),bool(a in self.media_users or
                        p._acc_get_for(a,"forward_rare_catch_images",False)),p._get("custom_sentence_map",""))
                except Exception:
                    self.note(name,"部分账号需要刷新协议群配置")
        if native:
            p._save_state(force=True)
        self.refresh_commands()
        return f"群 B 已切换至 {selected}，继承账号 {len(accounts)} 个"


    def command_permitted(self,name,uid,group,command,sender):
        # Only user-initiated commands and their original-group replies can opt in.
        if not group or not uid or command not in self.entries[name]["commands"]:
            return False
        if self.entries[name].get("report_bridge"):
            settings = self.options(name,uid)
            groups = re.split(r"[\s,，、;；]+", settings.get("blacklist_groups", "").strip())
            if group in groups or any(g and not re.fullmatch(r"[1-9][0-9]*", g) for g in groups):
                return False
        if self.permitted(name,uid,group):
            return True
        if (not sender or not re.fullmatch(r"[1-9][0-9]*",group)
                or command not in self.all_group_commands.get(name,())):
            return False
        if not self.cross_group(name,uid):
            return False
        return sender == uid or sender in self.p._global_admin_ids() or sender in self.p._admin_qq_for(uid)

    def _report_account(self, name, target, sender, data):
        p = self.p
        return bool(sender and self.entries[name].get("report_api") and self.active(name, target)
            and (target == sender or sender in p._global_admin_ids() or sender in p._admin_qq_for(target))
            and p._acc_get_for(target, "enabled", True) and not p._acc_get_for(target, "dry_run", False)
            and self.command_permitted(name, target, data.get("group"), data.get("command"), sender))

    async def _report_encounters(self, profiles):
        # Export only timestamps and variants for permitted account/group pairs.
        get_book = getattr(self.p, "_offering_book", None)
        if not get_book:
            return {}
        book = get_book()
        if not book.enabled:
            return {}
        cutoff = time.time() - 8 * 86400
        def collect():
            out = {}
            for record in book._read_records():
                uid = str(record.get("uin", ""))
                group = str(record.get("group", ""))
                if uid not in profiles or group not in self.groups(uid) or group not in profiles[uid]["cards"] or record.get("manual"):
                    continue
                ts, variant = record.get("ts"), record.get("variant")
                if (type(ts) in (int, float) and cutoff <= ts <= cutoff + 8 * 86400
                        and variant in ("fire", "shade")):
                    out.setdefault(uid, []).append([group, ts, variant])
            return out
        return await asyncio.to_thread(collect)

    def context_v3(self,name,ctx):
        m=self.entries[name]
        uid=ctx["uid"]
        ctx["limits"]=m["limits"]
        ctx["platform"]=self.platform
        if m["api_version"]>=4:
            ctx["api_versions"]=dict(v4.CAPABILITIES)
            ctx["capabilities"]=list(ctx["api_versions"])
            if "api_providers" in m:
                ctx["provider_keys"]={k:s["version"] for k,s in m["api_providers"].items() if s["event"]==ctx["event"]}
        if "image_filter" in m:
            ctx["image_filter"]=m["image_filter"].get("window","always")
        if "read_history" in m["permissions"] and uid:
            ctx["history"]=[r for r in self.history.get((name,uid),()) if self.permitted(name,uid,r["group"])][-20:]
        if ctx["event"]=="on_trigger":
            ctx["patterns"]=m["triggers"]

    def record(self,uid,event,group,sender,mid,text):
        from .components import At,Reply,Image,Plain
        parts=[]
        for c in event.get_messages()[:40]:
            if isinstance(c,At):
                parts.append({"type":"at","qq":str(c.qq)})
            elif isinstance(c,Reply):
                parts.append({"type":"reply","id":str(c.id)})
            elif isinstance(c,Image):
                parts.append({"type":"image"})
            elif isinstance(c,Plain):
                parts.append({"type":"text","text":c.text[:500]})
        stamp=int(self.p._rare_time(event) or time.time())
        data=dict(group=group,sender=sender,message_id=mid,text=text,time=stamp)
        for n,m in self.entries.items():
            if m["api_version"]<3 or not self.live(n,self.generation) or not self.active(n,uid) or not self.permitted(n,uid,group):
                continue
            if "read_history" in m["permissions"]:
                self.history.setdefault((n,uid),deque(maxlen=50)).append(data)
            if "on_raw_message" in m["events"]:
                raw=getattr(event.message_obj,"raw_message",None)
                self.emit("on_raw_message",uid,n,raw=raw[:4000] if isinstance(raw,str) else text,**data)
            if "on_event" in m["events"]:
                self.emit("on_event",uid,n,segments=parts,**data)
            if "on_trigger" in m["events"]:
                self.emit("on_trigger",uid,n,**data)
            key=(n,uid,group)
            wait=self.waits.get(key)
            if wait and sender==str(self.p._acc_get_for(uid,"game_bot_qq","")) and wait[0]>=time.monotonic() and wait[1] in text:
                self.waits.pop(key,None)
                self.emit("on_receipt",uid,n,ok=True,key=wait[2],**data)

    def returned(self,name,uid,event,data,result):
        m=self.entries[name]
        perms=m["permissions"]
        if "ui" in result and "panel" in perms and m.get("ui"):
            self.panel_data[name] = v4.panel_ui(m, result["ui"])
        if "panel" in result and "panel" in perms:
            self.cards[name]=str(result["panel"])[:1000]
        if "notify" in result and "notify" in perms and m["api_version"]>=4:
            self.notices[name]={"time":time.time(),"text":str(result["notify"])[:200]}
        if "widget" in result and "widget" in perms:
            self.widgets[name]=str(result["widget"])[:160]
        if "wait" in result:
            spec=result["wait"]
            group=data.get("group")
            require(uid and group and "on_receipt" in m["events"] and event!="on_receipt")
            require(isinstance(spec.get("contains"),str) and 1<=len(spec["contains"])<=80)
            delay=spec.get("seconds",10)
            require(type(delay) is int and 1<=delay<=300)
            self.waits[name,uid,group]=(time.monotonic()+delay,spec["contains"],str(spec.get("key",""))[:40])
        if "publish" in result:
            require("bus" in perms and uid and event!="on_bus")
            bus=result["publish"]
            require(isinstance(bus,dict) and ID.fullmatch(bus["topic"]) and len(encode(bus))<=4096)
            key=(name,uid)
            if time.monotonic()-self.bus_window.get(key,-1e6)<.5:
                return
            self.bus_window[key]=time.monotonic()
            for to in self.subs.get("on_bus",()):
                if name in self.entries[to]["requires"] and self.active(to,uid) and self.permitted(to,uid,data.get("group")):
                    self.emit("on_bus",uid,to,source=name,topic=bus["topic"],value=bus.get("value"))

    def tick3(self,now):
        for (n,uid,g),(end,_,key) in list(self.waits.items()):
            if now>=end:
                del self.waits[n,uid,g]
                self.emit("on_receipt",uid,n,ok=False,key=key,group=g)
        local=time.gmtime(time.time()+28800)
        self.pond_start()
        for n in self.subs.get("on_schedule",()):
            if n=="auto_pond" and self.pond_enabled():
                continue
            for k,rule in self.entries[n]["schedules"].items():
                clock,_,days=rule.partition("@")
                if clock!=time.strftime("%H:%M",local) or days and str(local.tm_wday+1) not in days:
                    continue
                stamp=time.strftime("%Y%m%d%H%M",local)
                if self.scheduled.get((n,k))!=stamp:
                    self.scheduled[n,k]=stamp
                    for uid in self.lifecycle("on_schedule",n):
                        self.emit("on_schedule",uid,n,key=k,stamp=stamp)
        if "on_state_change" in self.subs:
            for uid in self.p._all_uins():
                phase=self.p._accounts.get(uid,{}).get("phase")
                if phase!=self.phases.get(uid):
                    self.emit("on_state_change",uid,previous=self.phases.get(uid),phase=phase)
                    self.phases[uid]=phase

    async def replay(self,n,uid,events):
        require(self.live(n,self.generation) and self.active(n,uid) and uid and isinstance(events,list) and 1<=len(events)<=20)
        m=self.entries[n]
        gen=self.generation
        proc=await self.new_worker()
        try:
            state={}
            shared={}
            out=[]
            for row in events:
                require(self.live(n,gen) and row["event"] in m["events"] and isinstance(row.get("data",{}),dict)
                        and len(encode(row))<8192)
                ctx=dict(event=row["event"],uid=uid,data=row.get("data",{}),account={},settings=self.options(n,uid),
                         time=time.time(),state=state,shared=shared,mode="observe",debug=True)
                if "read_profile" in m["permissions"]:
                    ctx["profiles"]=self.profiles(n)
                if m["api_version"]>=3:
                    self.context_v3(n,ctx)
                    ctx.pop("history",None)
                if "api_imports" in m:
                    ctx["imports"]={}
                if "custom_api" in m:
                    group=ctx["data"].get("group")
                    require(not group or self.permitted(n,uid,group))
                    ctx["api"]=v4.custom_results(self,n,row["event"],uid,ctx["data"],ctx["settings"],{})
                    if ctx["api"] is None:
                        out.append({"filtered":True})
                        continue
                v4.resolve_definitions(m,ctx)
                msg=dict(instance=[n,uid],context=ctx,path=str(self.path(self.config[n])),sha256=m["sha256"])
                reply=await asyncio.wait_for(self.exchange(proc,msg),1)
                state,shared=reply.get("state",{}),reply.get("shared",{})
                out.append(reply.get("result",{"error":reply.get("error")}))
            return {"results":out}
        finally:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()

    async def tracked_market(self, body):
        token = body.get("transfer")
        if token is None:
            return await self.extras(body)
        require(isinstance(token, str) and re.fullmatch("[a-f0-9]{32}", token))
        require(token not in self.market_transfers and len(self.market_transfers) < 32, "下载任务繁忙")
        status = {"stage":"connecting"}
        self.market_transfers[token] = (asyncio.current_task(), status)
        try:
            return await self.extras(body)
        finally:
            self.market_transfers.pop(token, None)

    def market_progress(self):
        current = asyncio.current_task()
        return next((status for task,status in self.market_transfers.values() if task is current), {})

    async def market_read(self, path, limit):
        import aiohttp
        from .cloud_update import MIRROR_ERRORS, mirror_read, signed_mirror
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as client:
                try:
                    if path == "catalog.json":
                        data, _ = await signed_mirror(client, path, bool(os.getenv("FISH_CLOUD_ANDROID")))
                        return data
                    if path.startswith("examples/plugins/"):
                        entry = self.market_items[path.split("/")[-1][:-4]]
                        progress = self.market_progress()
                        progress.update(stage="downloading")
                        return await mirror_read(client, path, limit, progress, sha=entry["sha256"])
                except MIRROR_ERRORS:
                    pass
                async with client.get(MARKET + path, allow_redirects=False) as response:
                    require(response.status == 200, "插件仓库暂不可用，请稍后刷新")
                    raw = bytearray()
                    progress = self.market_progress()
                    catalog = path == "catalog.json"
                    size = 0 if response.headers.get("Content-Encoding") else response.content_length
                    progress.update(stage="catalog" if catalog else "downloading",
                                    total=(size or 0) if catalog else limit, received=0)
                    async for chunk in response.content.iter_chunked(65536):
                        require(len(raw) + len(chunk) <= limit, "插件仓库文件过大")
                        raw.extend(chunk)
                        progress["received"] = len(raw)
                    return bytes(raw)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ValueError("无法连接插件仓库，请检查网络或使用本地安装") from exc

    async def market_index(self, refresh=False):
        async with self.market_lock:
            if not refresh and time.monotonic() < self.market_expiry:
                return self.market_items
            raw = await self.market_read("catalog.json", 512 * 1024)
            items = {}
            try:
                doc = json.loads(raw)
                require(doc["schema_version"] == 1 and isinstance(doc["plugins"], list)
                        and len(doc["plugins"]) <= 500)
                for entry in doc["plugins"]:
                    n = entry["id"]
                    require(ID.fullmatch(n) and n not in items)
                    require(entry["url"] == MARKET + "examples/plugins/" + n + ".zip")
                    require(type(entry["size"]) is int and 0 < entry["size"] <= BUNDLE)
                    require(re.fullmatch("[0-9a-f]{64}", entry["sha256"]))
                    require(isinstance(entry["name"], str) and 0 < len(entry["name"]) <= 80)
                    require(type(entry["api_version"]) is int and entry["api_version"] > 0)
                    version(entry["version"])
                    minimum = version(entry["min_core_version"])
                    items[n] = {key: entry[key] for key in
                                ("id","name","version","min_core_version","api_version","size","sha256")}
                    items[n]["integrated"] = entry["sha256"] in RETIRED_PATCHES
                    items[n]["compatible"] = minimum <= version(self.p.VERSION) and entry["api_version"] <= 5
            except (KeyError, TypeError, ValueError, RecursionError) as exc:
                raise ValueError("插件目录格式错误，请稍后刷新") from exc
            self.market_items = items
            self.market_expiry = time.monotonic() + 300
            return items

    async def catalog_package(self,n):
        entry = (await self.market_index()).get(n)
        require(entry and entry["compatible"], "插件不存在或需要升级主程序")
        old = self.entries.get(n)
        require(not old or version(old["version"]) <= version(entry["version"]), "本地插件版本更高")
        raw = await self.market_read("examples/plugins/" + n + ".zip", entry["size"])
        self.market_progress()["stage"] = "verifying"
        require(len(raw) == entry["size"] and digest(raw) == entry["sha256"],
                "插件包与目录不一致，请刷新目录后重试")
        m = await asyncio.to_thread(self.inspect, raw)
        require(m["signed"] and all(m[k] == entry[k] for k in ("id","name","version","api_version"))
                and m.get("min_core_version","5.30.0") == entry["min_core_version"],
                "插件签名或版本信息与目录不匹配")
        return raw, m


    async def extras(self,body):
        action=body["action"]
        n=body.get("id","")
        if action=="widgets":
            return {"slots":[dict(id=n,key=k,slot=slot,label=m.get("actions",{}).get(k,{}).get("label",m["name"]))
                             for n,m in self.entries.items() if n in self.engine.v5 and self.live(n,self.generation)
                             for k,slot in m["slots"].items()],
                    "pages":[dict(id=n,label=m["navigation"]) for n,m in self.entries.items()
                             if m["api_version"]>=4 and m.get("navigation") and self.live(n,self.generation)],
                    "notices":[dict(id=n,**msg) for n,msg in self.notices.items()
                               if self.live(n,self.generation) and time.time()-msg["time"]<90],
                    "has_widgets":any("notify" in m["permissions"] and self.live(k,self.generation)
                                      for k,m in self.entries.items()) or any("widget" in m["permissions"] and self.live(k,self.generation) for k,m in self.entries.items()),
                    "widgets":[{"name":self.entries[n]["name"],"text":w} for n,w in self.widgets.items()
                               if w and self.live(n,self.generation)]}
        if action=="catalog":
            items = await self.market_index(body.get("refresh") is True)
            return {"entries":list(items), "plugins":list(items.values())}
        if action in ("download","rollback"):
            if action=="download":
                raw,m=await self.catalog_package(n)
            else:
                require(n in self.entries)
                raw=await asyncio.to_thread((self.root/(n+".previous")).read_bytes)
                m=await asyncio.to_thread(self.inspect,raw)
                require(m["id"]==n and m["trusted"])
            if "confirm" not in body:
                return {"manifest":m,"inherits":bool(v5.inherit(self.entries.get(n),m))}
            require(m["sha256"]==body["confirm"])
            self.market_progress()["stage"] = "installing"
            return await self.change(dict(action="install",confirm=m["sha256"],zip=base64.b64encode(raw).decode()))
        require(n in self.entries)
        if action=="replay":
            return await self.replay(n,body["uid"],body["events"])
        if action=="page":
            m=self.entries[n]
            require(self.live(n,self.generation) and "custom_page" in m["permissions"])
            def page():
                raw=self.path(self.config[n]).read_bytes()
                require(digest(raw)==m["sha256"])
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    return z.read("page.html").decode("utf8")
            return {"html":await asyncio.to_thread(page),"panel":self.cards.get(n,""),"widget":self.widgets.get(n,"")}
        if action=="history":
            uid=body["uid"]
            require(self.live(n,self.generation) and self.active(n,uid) and "read_history" in self.entries[n]["permissions"])
            return {"events":[r for r in self.history.get((n,uid),()) if self.permitted(n,uid,r["group"])]}
        raise ValueError("未知操作")

    async def new_worker(self):
        return await asyncio.create_subprocess_exec(
            sys.executable,"-I","-S","-B",str(Path(__file__).resolve()),
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,cwd=self.root,
            creationflags=getattr(__import__("subprocess"),"CREATE_NO_WINDOW",0))

    async def exchange(self,proc,msg):
        proc.stdin.write(encode(msg)+b"\n")
        await proc.stdin.drain()
        return json.loads(await proc.stdout.readline())

    async def drop_worker(self,n):
        proc=self.independent.pop(n,None)
        if proc:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()



def unpack(raw, root, engine, platform):
    require(len(raw) <= BUNDLE,"插件包超过 12 MiB")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=z.namelist()
        require(len(names)<=1024 and len(set(n.casefold() for n in names))==len(names)
                and {"manifest.json","main.py"}<=set(names))
        require(z.getinfo("manifest.json").file_size<16384)
        api=json.loads(z.read("manifest.json")).get("api_version")
        v2=api in (2,3,4,5)
        basic={"manifest.json","main.py","config.schema.json","README.md","icon.png","manifest.sig"}
        if api>=3:basic.add("page.html")
        require(v2 or len(raw)<=MAX)
        for n in names:
            if n in basic:
                continue
            require(v2 and (n=="task.py" or (n.startswith("resources/") and len(n)<=190
                    and all(re.fullmatch(r"[\w.-]+",part) and not part.endswith(".") and not Path(part).is_reserved()
                            for part in n.split("/")))), "资源目录或文件名称无效")
        require(sum(z.getinfo(n).file_size for n in names if n in basic)<=MAX)
        require(sum(i.file_size for i in z.infolist()) <= (BUNDLE*2 if v2 else MAX)
                and all(not i.flag_bits & 1 and (i.external_attr>>28)!=10 for i in z.infolist()))
        files={n:z.read(n) for n in names}
    trusted = False
    if "manifest.sig" in files:
        from .cloud_update import verify_signature
        verify_signature(canonical(files), files["manifest.sig"], android=platform == "android")
        trusted = True
    else:
        allow = root / "trusted.sha256"
        trusted = allow.is_file() and digest(raw) in allow.read_text("ascii").split()
    require(len(files["manifest.json"]) < 16384 and len(files.get("config.schema.json", b"")) < 32768)
    m = json.loads(files["manifest.json"])
    require(isinstance(m, dict) and ID.fullmatch(m["id"]) and type(m["api_version"]) is int and m["api_version"] in (1,2,3,4,5), "插件 ID 或 API 版本无效")
    require(isinstance(m["name"], str) and 0 < len(m["name"]) <= 50)
    version(m["version"])
    require(version(m.get("min_core_version", "5.30.0")) <= version(engine), "请先升级核心")
    require(platform in strings(m.get("platforms", ["windows", "android"]), {"windows", "android"}), "平台不兼容")
    require(m["scope"] in ("global", "account", "hybrid"))
    require(m.setdefault("mode", "observe") in ("observe", "enhance", "takeover"))
    require(type(m.setdefault("priority", 500)) is int and 1 <= m["priority"] <= 1000)
    require(strings(m["events"], EVENTS | V2_EVENTS | V3_EVENTS | (v5.EVENTS if api==5 else set()) | (v4.EVENTS if api>=4 else set()) if api>=3 else EVENTS | V2_EVENTS if v2 else EVENTS), "未订阅事件")
    perms = strings(m.setdefault("permissions", []), PERMS | V2_PERMS | V3_PERMS | (v5.PERMS if api==5 else set()) | (v4.PERMS if api>=4 else set()) if api>=3 else PERMS | V2_PERMS if v2 else PERMS)
    if v2:
        require(version(engine)>=version("5.31.0"))
        require(("task.py" in files)==("background_task" in perms))
        require("on_image" not in m["events"] or {"read_images","background_task"}<=set(perms))
        require("on_panel" not in m["events"] or "panel" in perms)
        require("on_image" not in m["events"] or m["scope"]=="hybrid","图片事件需要混合范围")
    strings(m.setdefault("commands", []))
    require(all(re.fullmatch(r"/[\w-]{1,30}", c) and c.lower() not in
                {"/收益", "/祭品", "/献祭", "/offer", "/offering", "/fish", "/切换", "/发送", "/切换模式"}
                for c in m["commands"]), "指令格式错误或与内置指令重名")
    require(not m["commands"] or "on_command" in m["events"])
    require("on_message" not in m["events"] or "read_messages" in m["permissions"])
    require(type(m.setdefault("interval", 60)) is int and 5 <= m["interval"] <= 86400)
    require(type(m.setdefault("hot_reload", True)) is bool)
    require(m.setdefault("storage", "memory") in ("memory", "persistent"))
    for k in ("requires", "conflicts"):
        require(all(ID.fullmatch(v) and v != m["id"] for v in strings(m.setdefault(k, []))))
    minimum = m.setdefault("min_versions", {})
    require(isinstance(minimum, dict) and set(minimum) <= set(m["requires"]))
    for v in minimum.values():
        version(v)
    schema = json.loads(files.get("config.schema.json", b"{}"))
    require(isinstance(schema, dict) and len(schema) <= 40)
    for k, spec in schema.items():
        require(ID.fullmatch(k) and isinstance(spec, dict))
        field(spec, spec["default"])
        require(spec.get("scope", "account") in ("global", "account"))
    if api>=3:require(version(engine)>=version("5.32.0"))
    check_v3(m,files)
    m["schema"] = schema
    if {"custom_api","api_imports","api_exports"}.intersection(m):
        require(version(m.get("min_core_version","5.30.0")) >= version("6.1.0"),
                "自定义接口需声明最低主程序版本 6.1.0，避免旧版忽略筛选")
    if "image_filter" in m:
        rule=m["image_filter"]
        require(api>=4 and isinstance(rule,dict) and {"on_image","on_ocr"} & set(m["events"])
                and set(rule)<={"group","window","enabled_setting"}, "图片筛选配置无效")
        require(rule.get("group") in ("A","B") and rule.get("window","always") in ("always","reel_to_cast"))
        require(rule.get("window")!="reel_to_cast" or rule["group"]=="B")
        if "enabled_setting" in rule:
            key=rule["enabled_setting"]
            require(isinstance(key,str) and schema.get(key,{}).get("type")=="boolean")
    if api>=4:require(version(engine)>=version("6.0.0"),"API 4 需要主程序 6.0.0")
    if {"api_definitions","api_providers","group_reply_setting"}.intersection(m):
        require(version(m.get("min_core_version","0.0.0"))>=version("6.3.0"),"请声明最低主程序版本 6.3.0")
    v4.validate_manifest(m)
    v4.validate_ui(m)
    if "api_providers" in m:
        providers=m["api_providers"]
        require(api>=4 and isinstance(providers,dict) and 1<=len(providers)<=16)
        for key,spec in providers.items():
            require(v4.KEY.fullmatch(key) and key not in v4.CAPABILITIES and key not in m.get("custom_api",{})
                    and key not in m.get("api_definitions",{}) and isinstance(spec,dict)
                    and set(spec)=={"event","version"} and spec["event"] in m["events"]
                    and type(spec["version"]) is int and 1<=spec["version"]<=99,"自定义提供器声明无效")
    if "requires_capabilities" in m:
        needs = m["requires_capabilities"]
        require(api>=4 and isinstance(needs,dict) and version(m.get("min_core_version","0.0.0"))>=version("6.2.0"))
        for key,rev in needs.items():
            require(api>=5 or key not in v5.CAPS,"接口需要 API 5")
            available = v4.CAPABILITIES.get(key,m.get("api_definitions",{}).get(key,m.get("api_providers",{}).get(key,{})).get("version",0))
            require(type(rev) is int and 1 <= rev <= available, "主程序或插件未提供所需接口 "+key[:60])
            if key in ("item_rules","item_context","item_inventory","receipt_state"):require("read_bag" in m["permissions"])
            if key == "account_task":require("read_stats" in m["permissions"])
            if key in ("report_targets_v3","encounters"):require({"read_profile","read_stats"}<=set(m["permissions"]))
    v4.register_bindings(m)
    v5.validate(m)
    m["trusted"] = trusted
    m["signed"] = "manifest.sig" in files
    if "supersedes" in m:
        # Optional on old hosts. Never delegate cross-plugin writes to a worker.
        targets = strings(m["supersedes"])
        require(api >= 4 and m["signed"] and trusted and m["hot_reload"]
                and 1 <= len(targets) <= 8 and not set(targets).intersection(m["requires"])
                and all(ID.fullmatch(k) and k != m["id"] for k in targets),
                "自动停用互斥插件需要项目签名和有效的插件编号")
    m["sha256"] = digest(raw)
    return m


def worker():
    # Only JSON crosses this boundary, including on failures.
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    instances = {}
    for line in sys.stdin.buffer:
        try:
            msg = json.loads(line)
            if "evict" in msg:
                instances = {k:v for k,v in instances.items() if k[0] != msg["evict"]}
                out.write(b"{}\n")
                continue
            ctx = msg["context"]
            key = tuple(msg["instance"])
            if key not in instances:
                raw = Path(msg["path"]).read_bytes()
                require(digest(raw) == msg["sha256"])
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    code = z.read("main.py")
                ns = {"__name__": key[0]}
                exec(compile(code, key[0]+"/main.py", "exec"), ns)
                instances[key] = ns["handle"], ns.get("provide_api")
            handler, provide = instances[key]
            for field,rev in ctx.pop("provider_keys",{}).items():
                value = provide(field,deepcopy(ctx))
                require(len(encode(value)) <= 4096,"自定义 API 结果过大")
                ctx.setdefault("api",{})[field]=value
                ctx["api_versions"][field]=rev
                ctx["capabilities"].append(field)
            if ctx["event"]=="on_trigger":
                text=ctx["data"]["text"]
                hits=[k for k,v in ctx.pop("patterns").items() if
                      (re.search(v[3:],text) if v.startswith("re:") else v in text)]
                ctx["data"]["matches"]=hits
                result=handler(ctx) if hits else None
            else:
                result = handler(ctx)
            reply = encode(dict(result={} if result is None else result, state=ctx["state"],
                                shared=ctx.get("shared", {})))
            require(len(reply) < 48000)
        except BaseException as exc:
            reply = encode(dict(error=type(exc).__name__[:60]))
        out.write(reply+b"\n")


# API 2. A short-lived child owns imports, decoding and disk-heavy operations.
RETIRED_PATCH = "5d057c556e2e3c953520c62ec81532152ab4df5f248d5e51e37488cd6e8b9148"
RETIRED_PATCHES = {RETIRED_PATCH, "7a2238d313c1d660406f477aada68cb997f339512c941238315ebf59b407e8bd"}
POND_UI_SHA = "72589cf169d34ca5e4069d3dcc46029eb30eae4b639eb2787c703a3155a51cd2"
POND_SHA = "33e506b56180eef01da2488b5be2e283e489e85a4a78eda80c0eb7da4e13693b"


def pond_collect_step(task, msg):
    """One send and overlapping reply polls, or drain the final replies."""
    uid, job = msg["uid"], msg["job"]
    groups, pending = job["groups"], job["pending"]
    require(len(groups) <= 1 and len(pending) <= 4)
    folder = Path(msg["storage"]) / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    day, next_send = job["day"], job["next_send"]
    clients, failures, images = {}, {}, []

    def client(account):
        if account not in job["bots"]:
            raise ValueError("账号离线或已取消授权")
        if account not in clients:
            call = task["client"](task["account_port"](dict(msg,uid=account)))
            if str(call("get_login_info")["user_id"]) != account:
                raise ValueError("账号变化")
            clients[account] = call
        return clients[account]

    while pending or groups:
        now = time.monotonic()
        if groups and now >= next_send and len(pending) < 4:
            g = groups[0]
            try:
                call = client(uid)
                before = call("get_group_msg_history", group_id=int(g), count=1)["messages"]
                old = str(before[0]["message_id"]) if before else ""
                if str(call("get_login_info")["user_id"]) != uid:
                    raise ValueError("账号变化")
                wall = time.time()
                if (wall < job["not_before"] or time.strftime("%Y%m%d",time.gmtime(wall+28800)) != day
                        or (wall+28800)%86400 >= 85500):
                    raise ValueError("已离开查询窗口")
                receipt = call("send_group_msg",group_id=int(g),message="查看鱼塘")
                sent = time.monotonic()
                pending[g] = [uid,str(receipt["message_id"]),old,sent,sent+3]
            except Exception as exc:
                failures[g] = "发送未确认 " + type(exc).__name__
            next_send = time.monotonic()+4
            break
        g = min(pending,key=lambda k:pending[k][4]) if pending else None
        wake = pending[g][4] if g else next_send
        if groups and len(pending) < 4:
            wake = min(wake,next_send)
        if wake > now:
            time.sleep(wake-now)
            continue
        account, mid, old, sent, _ = pending[g]
        try:
            call = client(account)
            rows = call("get_group_msg_history",group_id=int(g),count=12)["messages"]
            image = task["find_reply"](rows,mid,account,job["bots"][account],g,old,set(),call)
            if image is not None:
                image.thumbnail((1600,1000))
                image.save(folder / f"pond_{day}_{g}.png")
                images.append(g)
                del pending[g]
                continue
            reason = "超时，未找到匹配图片"
        except Exception as exc:
            reason = "回图读取失败 " + type(exc).__name__
        now = time.monotonic()
        if now >= sent+12 or account not in job["bots"]:
            failures[g] = reason
            del pending[g]
        else:
            pending[g][4] = min(sent+12,now+2)
    return dict(pending=pending,next_send=next_send,images=images,failures=failures)


def pond_query(task, msg):
    """One bounded discovery, verification or OCR batch, using the signed plugin."""
    uid, cfg, job = msg["uid"], msg["settings"], msg["job"]
    day, bot = job["day"], cfg["bot"]
    if job["kind"] == "collect":
        return pond_collect_step(task,msg)
    if job["kind"] == "ocr":
        return pond_ocr(task,msg)
    call = task["client"](task["account_port"](msg))
    if str(call("get_login_info")["user_id"]) != uid:
        return {}
    if job["kind"] == "list":
        try:
            call("get_group_info",group_id=0,no_cache=False)
        except (OSError,ValueError):
            pass
        rows = call("get_group_list",no_cache=True)
        if not rows or str(call("get_login_info")["user_id"]) != uid:
            return {}
        return dict(groups=list(dict.fromkeys(str(r["group_id"]) for r in rows
                    if re.fullmatch(r"[1-9]\d{4,11}",str(r.get("group_id",""))))))
    if job["kind"] == "members":
        verified = []
        for g in job["groups"]:
            try:
                for who in (uid,bot):
                    m = call("get_group_member_info", group_id=int(g),user_id=int(who),no_cache=True)
                    if str(m.get("user_id")) != who or str(m.get("group_id")) != g:
                        break
                else:
                    verified.append(g)
            except Exception:
                continue
        return dict(verified=verified)
    raise ValueError("未知鱼塘任务")


def pond_ocr(task,msg):
    day, saved = msg["job"]["day"], msg["job"]["groups"]
    require(len(saved)==1 and msg["job"]["attempt"] in (1,2))
    folder = Path(msg["storage"]) / "reports"
    mobile = msg["platform"] == "android"
    scores, effects = {}, {}
    failures = {g:"识别异常" for g in saved}
    for key in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS"):
        os.environ[key] = "1"
    if saved:
        from PIL import Image
        from rapidocr_onnxruntime import RapidOCR
        import numpy as np
        engine = RapidOCR(use_cls=False,intra_op_num_threads=1 if mobile else 2,
                          inter_op_num_threads=1,rec_batch_num=1 if mobile else 4)
        for group in saved:
            try:
                with Image.open(folder / f"pond_{day}_{group}.png") as im:
                    im = im.convert("RGB").resize((1200, round(1200*im.height/im.width)))
                    area = im.crop((38,310,410,im.height-130))
                    if msg["job"]["attempt"] == 2:
                        # Different resolution and contrast for small, faint effect text.
                        from PIL import ImageOps
                        area = ImageOps.autocontrast(area.convert("L"),cutoff=1).convert("RGB")
                        area = area.resize((area.width*2,area.height*2),Image.Resampling.LANCZOS)
                    lines = engine(np.array(area)[:,:,::-1].copy())[0] or []
                text = "".join(x[1] for x in lines if x[2]>=.7)
                text = re.sub(r"\s+","",text).replace("％","%").replace("＋","+").replace("−","-")
                weather, gold = task["parse_effect"](text)
                effect = text.partition("效果")[2].lstrip(":：")
                effect = re.split(r"贡献|排名|鱼塘消耗",effect)[0][:70]
                if weather=="未知" or not effect or not re.search(r"\d+%",effect):
                    continue
                coin = re.search(r"金币(提升|增加|加成|降低|减少|下降)?([+-]?)([1-9]\d?)%",effect)
                if "金币" in effect:
                    if not coin or not (coin[1] or coin[2]):
                        continue
                    negative = coin[1] in ("降低","减少","下降")
                    if (negative and coin[2]=="+") or (coin[1] and not negative and coin[2]=="-"):
                        continue
                    gold = -int(coin[3]) if negative or coin[2]=="-" else int(coin[3])
                else:
                    gold = 0
                if weather=="宝涡" and gold!=25:
                    continue
                scores[group] = [weather,gold]
                effects[group] = effect
                del failures[group]
            except Exception:
                continue
    return dict(scores=scores,effects=effects,images=saved,failures=failures)


def background_main():
    import runpy
    msg = json.loads(sys.stdin.buffer.readline())
    limits=msg.get("limits")
    if limits and os.name=="nt":
        # Windows Job Object limits apply to this task and children it creates.
        import ctypes as ct
        from ctypes import wintypes as wt
        class Basic(ct.Structure):
            _fields_=[("process_time",ct.c_longlong),("job_time",ct.c_longlong),
                      ("flags",wt.DWORD),("minimum",ct.c_size_t),("maximum",ct.c_size_t),
                      ("active",wt.DWORD),("affinity",ct.c_size_t),("priority",wt.DWORD),("schedule",wt.DWORD)]
        class Extended(ct.Structure):
            _fields_=[("basic",Basic),("io",ct.c_ulonglong*6),("process_memory",ct.c_size_t),
                      ("job_memory",ct.c_size_t),("peak_process",ct.c_size_t),("peak_job",ct.c_size_t)]
        kernel=ct.WinDLL("kernel32",use_last_error=True)
        kernel.CreateJobObjectW.restype=wt.HANDLE
        job=kernel.CreateJobObjectW(None,None)
        info=Extended()
        info.basic.flags=0x200|0x4
        info.basic.job_time=limits["cpu_seconds"]*10000000
        info.job_memory=limits["memory_mb"]*1024**2
        if not job or not kernel.SetInformationJobObject(wt.HANDLE(job),9,ct.byref(info),ct.sizeof(info)) or not kernel.AssignProcessToJobObject(wt.HANDLE(job),wt.HANDLE(-1)):
            raise ct.WinError(ct.get_last_error())
    if limits and os.name=="posix":
        import resource
        cpu=limits["cpu_seconds"]
        resource.setrlimit(resource.RLIMIT_CPU,(cpu,cpu))
        mem=limits["memory_mb"]*1024**2
        resource.setrlimit(resource.RLIMIT_AS,(mem,mem))
    raw = Path(msg["path"]).read_bytes()
    require(digest(raw) == msg["sha256"])
    with tempfile.TemporaryDirectory(dir=msg["storage"]) as tmp:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for f in archive.namelist():
                if f.startswith("resources/") or f == "task.py":
                    archive.extract(f, tmp)
        resources = Path(tmp)/"resources"
        sys.path.insert(0, str(resources))
        for d in [Path(sys.executable).resolve().parents[1]/"site-packages", ROOT/"runtime"/"site-packages"]:
            if d.is_dir():
                sys.path.append(str(d))
        msg["resources"] = str(resources)
        original = sys.stdout
        sys.stdout = sys.stderr
        try:
            task = runpy.run_path(str(Path(tmp)/"task.py"))
            if msg["event"] == "pond_query" and msg["sha256"] in (POND_SHA,POND_UI_SHA):
                result = pond_query(task,msg)
            else:
                result = task["run"](msg)
        except Exception as exc:
            result = {"error": type(exc).__name__ + (" "+str(exc.name) if isinstance(exc, ImportError) else "")}
        out = encode(result or {})
        require(len(out) < 48000)
        original.buffer.write(out)


class JobFailure(ValueError):
    """User-facing host diagnostics without child stderr or local paths."""


class PluginJobs:
    def refresh_media(self):
        selected={uid for n in self.image_subs() for uid in self.config[n]["accounts"]}
        for uid in (selected | self.media_users) & set(getattr(self.p,"anchor_entries",{})):
            try:
                from . import anchor
                get=lambda k:self.p._acc_get_for(uid,k,"")
                if uid in selected:
                    cfg=anchor.read_config(uid)
                    if not cfg or str(get("group_b")) in (cfg.get("imageGroups") or []):
                        continue
                anchor.refresh_groups(uid,str(get("group_a")),str(get("group_b")),str(get("game_bot_qq")),
                    bool(uid in selected or get("forward_rare_catch_images")),self.p._get("custom_sentence_map",""))
            except Exception as exc:
                self.note("core","刷新图片范围失败 "+type(exc).__name__)
        self.media_users=selected

    def init_jobs(self):
        self.media_users=set()
        self.next_media_check=0
        self.inflight=set()
        self.image_notes={}
        self.outgoing=set()
        self.runners = {}
        self.queues = {}
        self.cards = {}
        self.panel_data = {}
        self.media_seen = {}
        self.pictures = set()
        self.media_slots = asyncio.Semaphore(2)
        self.job_slots = asyncio.Semaphore(1)

    def image_note(self,name,stage,detail=""):
        key=(name,stage)
        now=time.monotonic()
        if now-self.image_notes.get(key,-100)<30:
            return
        self.image_notes[key]=now
        self.note(name,"图片 · "+stage+" "+detail)

    def options(self, name, uid):
        row = self.config[name]
        values = {k: v["default"] for k,v in self.entries[name]["schema"].items()}
        values.update(row["settings"])
        values.update(row["overrides"].get(uid, {}))
        return values

    def report_destination(self, name, uid):
        """An explicit outbound address, never an event or game-command subscription."""
        m, row = self.entries[name], self.config[name]
        if not (m.get("signed") and m.get("trusted") and "send_group" in m["permissions"]
                and row["enabled"] and row["mode"] != "observe" and self.active(name, uid)
                and uid not in row.get("groups", {})):
            return ""
        settings = row["settings"]
        group = str(settings.get("group_id", "")).strip()
        if settings.get("channel") == "群聊" and re.fullmatch(r"[1-9][0-9]{4,11}", group):
            return group
        return ""

    def profiles(self, name):
        result = {}
        for uid in self.config[name]["accounts"]:
            if self.active(name, uid):
                s = self.p._accounts.get(uid, {})
                result[uid] = dict(nickname=str(s.get("nickname") or "")[:100],
                    cards={g:str((s.get("group_cards") or {}).get(g,""))[:100] for g in self.groups(uid) if self.permitted(name,uid,g)},
                    settings=self.options(name,uid))
                # Existing report plugins test membership in cards before rendering.
                dest = self.report_destination(name, uid)
                if dest:
                    result[uid]["cards"].setdefault(dest, "")
        return result

    def groups(self, uid):
        return {str(self.p._acc_get_for(uid,k,"") or "") for k in ("group_a","group_b")} - {""}

    def live(self, name, generation):
        return (generation == self.generation and self.started and name in self.entries
                and self.config[name]["enabled"] and any(name in v for v in self.subs.values()))

    def image_subs(self):
        queries = {n for n in self.subs.get("on_query",())
                   if any(a.get("query") in ("record","bag")
                          for a in self.entries[n].get("actions",{}).values())}
        return set(self.subs.get("on_image",())) | set(self.subs.get("on_ocr",())) | queries

    def image_eligible(self,name,account,group,stamp):
        rule=self.entries[name]["image_filter"]
        if group!=str(self.p._acc_get_for(account,"group_"+rule["group"].lower(),"")):
            return False
        key=rule.get("enabled_setting")
        if key and not self.options(name,account)[key]:
            return False
        if rule.get("window")!="reel_to_cast":
            return True
        state=self.p._accounts.get(account) or {}
        return v4.reel_window(state,group,stamp)

    def capture(self, event):
        if not self.started or not self.p.enabled or self.p.dry_run:
            return
        from .components import Image, At
        uid, group, sender = map(str, (event.get_self_id(),event.get_group_id(),event.get_sender_id()))
        if group not in self.groups(uid) or sender != str(self.p._acc_get_for(uid,"game_bot_qq","")):
            return
        parts = event.get_messages()
        targets = {str(c.qq) for c in parts if isinstance(c, At)}
        stamp = self.p._rare_time(event)
        ts = stamp or time.time()
        window = self.scan_window
        inbox = self.identity_inbox
        if window and inbox is not None and not any(isinstance(c, Image) for c in parts):
            name, target, room, sent, future = window
            mentions = [c for c in parts if isinstance(c, At)]
            text = (event.message_str or "").strip()
            if (not future.done() and uid == target and group == room and sent <= stamp <= time.time()+2
                    and len(mentions) == 1 and not getattr(mentions[0], "synthetic", False)
                    and targets == {target} and self.active(name, target) and self.permitted(name, target, room)
                    and 0 < len(text) <= 512 and "昵称" in text and re.search("ID|ＩＤ", text, re.I)):
                if not inbox.full():
                    inbox.put_nowait(text)
            return
        if len(self.pictures)>=32:
            return
        for part in [c for c in parts if isinstance(c,Image)][:8]:
            for name in self.image_subs():
                if name not in self.subs.get("on_image",()) and name not in self.subs.get("on_ocr",()) and not (self.scan_window and name==self.scan_window[0]):
                    continue
                if not self.active(name,uid) or not self.permitted(name,uid,group):
                    continue
                candidates = [a for a in self.config[name]["accounts"] if self.active(name,a)
                    and (not targets or a in targets) and self.permitted(name,a,group)
                    and str(self.p._acc_get_for(a,"game_bot_qq","")) == sender]
                if not candidates or len(self.pictures)>=32:
                    continue
                window = self.scan_window
                if window and (inbox is not None or window[0]!=name or targets!={window[1]} or window[1] not in candidates
                               or window[2]!=group or stamp<window[3]):
                    window=None
                # An explicit query is a separate operation, never a passive sample.
                m=self.entries[name]
                rule=m.get("image_filter")
                custom=any(r["event"]=="before_image" for r in m.get("custom_api",{}).values())
                target_api={}
                if not window:
                    if not v4.IMAGE_EVENTS.intersection(m["events"]):
                        continue
                    if rule:
                        candidates=[a for a in candidates if self.image_eligible(name,a,group,stamp)]
                    if custom:
                        facts=dict(group=group,timestamp=stamp or None,mentioned=bool(targets))
                        for a in candidates:
                            result=v4.custom_results(self,name,"before_image",a,facts,self.options(name,a))
                            if result is not None:
                                target_api[a]=result
                        candidates=list(target_api)
                    if not candidates:
                        self.image_note(name,"订阅条件未命中")
                        continue
                    if rule or custom:
                        self.image_note(name,"订阅命中",f"候选 {len(candidates)}")
                source=part.path or part.url or part.file or ""
                ident=(name,group,source,tuple(sorted(candidates)))
                if (rule or custom) and window:
                    ident+=("query",window[3])
                if ident in self.inflight:
                    continue
                self.inflight.add(ident)
                task = asyncio.create_task(self.fetch_image(name,self.generation,part,group,ts,candidates,window,target_api))
                task.add_done_callback(lambda _,key=ident:self.inflight.discard(key))
                self.pictures.add(task)
                task.add_done_callback(self.pictures.discard)

    async def fetch_image(self,name,generation,part,group,ts,candidates,window=None,target_api=None):
        try:
            async with self.media_slots:
                for attempt in range(2):
                    try:
                        raw = await asyncio.wait_for(self.p._image_bytes(part),16)
                        if raw:
                            break
                    except (OSError,asyncio.TimeoutError):
                        raw = None
                require(raw and len(raw)<=8*1024*1024)
                sha = await asyncio.to_thread(digest, raw)
            if not self.live(name,generation):
                return
            key = (name,group,sha,tuple(sorted(candidates)))
            now = time.monotonic()
            m=self.entries[name]
            rule=m.get("image_filter")
            isolated=bool(rule or any(r["event"]=="before_image" for r in m.get("custom_api",{}).values()))
            if window and (isolated or sha in self.profile_hashes):
                key += ("profile",window[3])
            if now-self.media_seen.get(key,-1e9)<300:
                if isolated:
                    self.image_note(name,"跳过重复图片")
                return
            if len(self.media_seen)>=512:
                self.media_seen.pop(next(iter(self.media_seen)))
            self.media_seen[key]=now
            data = dict(group=group,sha256=sha,timestamp=ts,targets=candidates)
            if target_api:
                data["target_api"]=target_api
            if rule and not window:
                data["image_filter"]=rule.get("window","always")
            if not window and name in self.subs.get("on_image",()):
                await self.dispatch("on_image",candidates[0],data,only=name,media=raw)
            try:
                if window or name in self.subs.get("on_ocr",()):
                    from . import ocr
                    with tempfile.TemporaryDirectory() as tmp:
                        path=Path(tmp)/"source.png"
                        region=self.entries[name].get("ocr_region") if self.entries[name]["api_version"]>=4 else None
                        image=await asyncio.to_thread(self.region_image,raw,region) if region else raw
                        await asyncio.to_thread(path.write_bytes,image)
                        text,boxes=await asyncio.wait_for(ocr.recognize(path),45)
                        if window and window is self.scan_window and not window[4].done():
                            if await self.query_reply(window,text,boxes):
                                self.profile_hashes.append(sha)
                                return
                        if not (window and isolated) and name in self.subs.get("on_ocr",()) and self.live(name,generation):
                            await self.dispatch("on_ocr",candidates[0],dict(data,text=text[:6000],boxes=boxes[:150]),only=name)
            except Exception as exc:
                self.note(name,"图片识别失败 "+type(exc).__name__)
            if window and not isolated and name in self.subs.get("on_image",()) and self.live(name,generation):
                await self.dispatch("on_image",candidates[0],data,only=name,media=raw)
        except Exception as exc:
            self.note(name,"图片读取失败 "+type(exc).__name__)

    async def stop_jobs(self):
        tasks = list(self.runners.values()) + list(self.pictures) + list(self.outgoing)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        self.outgoing.clear()
        self.runners.clear()
        self.pond_running = False
        self.queues.clear()
        self.media_seen.clear()
        self.inflight.clear()
        self.image_notes.clear()
        self.api_values.clear()

    def enqueue(self,name,event,uid,payload,job,media,command_sender=None):
        m=self.entries[name]
        require(m["api_version"]>=2 and "background_task" in m["permissions"])
        require(isinstance(job,dict) and len(encode(job))<=4096)
        queue=self.queues.setdefault(name,deque())
        if len(queue)>=m.get("limits",{}).get("queue",32) or sum(len(x[-1] or b"") for x in queue)+len(media or b"")>24*1024*1024:
            self.note(name,"后台队列已满，任务未接收")
            return False
        if m.get("pond_bridge") and self.pond_enabled():
            return True
        if event=="on_start" and m.get("pond_bridge"):
            self.cards[name]="已接入安全切群接口，按授权及设置运行"
            return True
        if event=="on_start" and m.get("report_bridge"):
            if not job.get("backfill"):
                return True
            job=dict(job,action="保持现状")
        if event=="on_timer" and any(x[:2]==(event,uid) for x in queue):
            return True
        queue.append((event,uid,payload,job,time.monotonic(),command_sender,media))
        if name not in self.runners or self.runners[name].done():
            self.runners[name]=asyncio.create_task(self.run_queue(name,self.generation))
        return True

    def job_error(self,name,uid,event,reason,detail=None):
        diagnostic = event+" · "+(detail or reason)
        self.note(name,"后台任务失败 "+diagnostic)
        if "panel" in self.entries[name]["permissions"]:
            self.cards[name]="任务失败 · "+diagnostic
        self.emit("on_task_error",uid,name,source=event,error=reason)

    async def run_queue(self,name,generation):
        queue=self.queues[name]
        while queue and self.live(name,generation):
            # Let images already downloading at query time enter this queue first.
            if queue[0][0] in ("on_command","on_panel","on_timer") and self.pictures:
                await asyncio.wait(list(self.pictures),timeout=8)
                ready=[x for x in queue if x[0]=="on_image"]
                rest=[x for x in queue if x[0]!="on_image"]
                queue.clear()
                queue.extend(ready+rest)
            event,uid,data,job,enqueued,command_sender,media=queue.popleft()
            try:
                if not self.active(name,uid):
                    continue
                row=self.config[name]
                perms=self.entries[name]["permissions"]
                home=(self.data/name/"files").resolve()
                msg=dict(path=str(self.path(row)),sha256=row["sha256"],storage=str(home),
                    uid=uid,event=event,data=data,job=job,settings=self.options(name,uid),
                    platform=self.platform,time=time.time())
                if "read_profile" in perms:
                    msg["profiles"]=self.profiles(name)
                if self.entries[name].get("report_api") and "profiles" in msg and (event == "on_command" or job.get("kind") in ("today","yesterday","week","daily") or job.get("encounters") is True):
                    if event == "on_command":
                        # One worker per target, one queue slot per query. Keep the original reply route.
                        msg["time"] = job.get("query_time", msg["time"])
                        targets = job.get("report_targets")
                        if targets is not None:
                            require(isinstance(targets,list) and 0 < len(targets) <= len(row["accounts"]) and all(isinstance(a,str) and a in row["accounts"] for a in targets) and len(set(targets))==len(targets))
                            target = targets[0]
                            if len(targets) > 1:
                                rest = dict(job, report_targets=targets[1:])
                                queue.appendleft((event,uid,data,rest,enqueued,command_sender,media))
                            if not self._report_account(name,target,command_sender,data):
                                continue
                            msg["report_target"] = target
                        else:
                            target = uid
                        msg["profiles"] = {target:msg["profiles"][target]}
                    elif event == "on_panel":
                        msg["profiles"] = {uid:msg["profiles"][uid]}
                    try:
                        msg["report_encounters"] = await self._report_encounters(msg["profiles"])
                    except Exception:
                        self.note(name, "献祭记录暂不可读，使用已收集的遭遇")
                msg["limits"]=self.entries[name].get("limits",{})
                switch = event=="on_schedule" and self.switch_owner()==(name,uid)
                if switch:
                    self.switch_busy=(name,uid)
                try:
                    if switch and not await self.prepare_switch(name,msg,generation):
                        self.job_error(name,uid,event,"切群窗口已过")
                        continue
                    async with self.job_slots:
                        if not self.live(name,generation) or (switch and (self.switch_owner()!=(name,uid)
                                or not self.switch_idle(uid) or v4.switch_clock()[1]>=720)):
                            self.job_error(name,uid,event,"任务授权或切群窗口已变化")
                            continue
                        started=time.monotonic()
                        answer=await self.child(home,msg,media)
                        if switch and self.live(name,generation) and "error" not in answer:
                            note=self.commit_switch(name,msg,answer)
                            answer["panel"]=note+"\n"+str(answer.get("panel",""))
                            self.note(name,note)
                finally:
                    if switch:
                        self.switch_busy=None
                if event in v4.IMAGE_EVENTS:
                    self.image_note(name,"后台任务",f"排队 {int((started-enqueued)*1000)} ms · 耗时 {int((time.monotonic()-started)*1000)} ms")
                if not self.live(name,generation):
                    return
                if "error" in answer:
                    self.job_error(name,uid,event,str(answer["error"])[:100])
                    continue
                if self.entries[name].get("report_bridge") and event=="on_panel":
                    answer["panel"]="已接入原群回复与多账号查询接口\n"+str(answer.get("panel","")).partition("\n")[2]
                    answer.pop("log",None)
                if answer.get("log"):
                    self.note(name,answer["log"])
                if "ui" in answer and "panel" in perms and self.entries[name].get("ui"):
                    self.panel_data[name] = v4.panel_ui(self.entries[name], answer["ui"])
                if "panel" in perms and "panel" in answer:
                    self.cards[name]=str(answer["panel"])[:1000]
                deliveries=answer.get("deliver",[])
                if deliveries:
                    require(isinstance(deliveries,list) and len(deliveries)<=64 and len(self.outgoing)<16,
                            "发送队列已满")
                    # Host-only identity, never supplied by or exposed to the worker.
                    msg["command_sender"]=command_sender
                    t=asyncio.create_task(self.send_results(name,generation,msg,deliveries))
                    self.outgoing.add(t)
                    t.add_done_callback(self.outgoing.discard)
                if name in self.subs.get("on_task_done",()):
                    self.emit("on_task_done",uid,name,result=answer.get("result"),source=event)
            except Exception as exc:
                reason = str(exc) if isinstance(exc,JobFailure) else type(exc).__name__
                if isinstance(exc,asyncio.TimeoutError):
                    reason = "后台进程超时"
                self.job_error(name,uid,event,"ValueError" if isinstance(exc,JobFailure) else type(exc).__name__,reason)

    async def child(self,home,msg,media):
        home.mkdir(exist_ok=True,parents=True)
        limits=msg.get("limits",{})
        if limits:
            size=await asyncio.to_thread(lambda:sum(p.stat().st_size for p in home.rglob("*") if p.is_file()))
            if size >= limits["disk_mb"]*1024**2:
                raise JobFailure(f'插件空间已满（{size//1024**2}/{limits["disk_mb"]} MiB），请先备份并清理过期文件')
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            if media:
                image=Path(tmp)/"image.bin"
                await asyncio.to_thread(image.write_bytes,media)
                msg["image"]=str(image)
            proc=await asyncio.create_subprocess_exec(sys.executable,"-I","-B",str(Path(__file__).resolve()),"--job",
                cwd=tmp,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(__import__("subprocess"),"CREATE_NO_WINDOW",0))
            try:
                out,_=await asyncio.wait_for(proc.communicate(encode(msg)+b"\n"),limits.get("seconds",120))
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            if proc.returncode:
                raise JobFailure(f"后台进程异常退出（代码 {proc.returncode}）")
            if len(out)>=48000:
                raise JobFailure("后台结果超出 48000 字节限制")
            try:
                ans=json.loads(out)
            except (ValueError,UnicodeError):
                raise JobFailure("后台结果不是有效的 JSON") from None
            if not isinstance(ans,dict):
                raise JobFailure("后台结果格式错误")
            return ans

    def output_path(self,name,file):
        require(isinstance(file,str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}\.png",file))
        root=self.data/name/"files"/"reports"
        path=root/file
        require(path.is_file() and not path.is_symlink() and path.stat().st_size<=8*1024*1024)
        return path

    async def send_results(self,name,generation,msg,deliveries):
        from .flow8 import delivery
        for item in deliveries:
            try:
                if isinstance(item,dict) and "kind" in item:
                    await delivery.enqueue(self,name,generation,msg,item)
                else:
                    await self.deliver(name,generation,msg,item)
            except Exception as exc:
                self.note(name,"发送结果被拒绝或失败 "+type(exc).__name__)

    async def deliver(self,name,generation,msg,item):
        if "kind" in item or (name=="rare_books" and "images" in item):
            from .flow8.delivery import deliver
            return await deliver(self,name,generation,msg,item)
        p=self.p
        uid=msg["uid"]
        perms=self.entries[name]["permissions"]
        if not self.live(name,generation) or self.config[name]["mode"]=="observe":
            return
        private=item.get("to")=="admins"
        group=msg["data"].get("group","")
        def allowed_group(dest):
            if "report_target" in msg and not self._report_account(
                    name,msg["report_target"],msg.get("command_sender"),msg["data"]):
                return False
            if item.get("to")=="reply":
                return (dest==msg["data"].get("group") and msg["event"]=="on_command"
                        and "reply" in perms and self.command_permitted(
                            name,uid,dest,msg["data"].get("command"),msg.get("command_sender")))
            return self.permitted(name,uid,dest) or (
                item.get("to") == "group" and dest and dest == self.report_destination(name,uid))

        if private:
            require("send_private" in perms and msg["event"] in ("on_timer","on_panel","on_command","on_schedule"))
            uid=uid or str(item["uid"])
        elif item.get("to")=="group":
            require("send_group" in perms and msg["event"] in ("on_action","on_query","on_panel","on_timer","on_schedule","on_trigger","on_command"))
            uid=uid or str(item["uid"])
            group=str(item.get("group",group))
            require(group and allowed_group(group))
        else:
            require(item.get("to")=="reply" and allowed_group(group))
        require(self.active(name,uid) and uid)
        if item.get("forward"):
            require(not private and "send_forward" in perms)
            lines=strings(item["forward"])
            require(0<len(lines)<=10)
            content=[dict(type="node",data=dict(name="插件",uin=uid,content=[dict(type="text",data=dict(text=x))])) for x in lines]
        elif "image" in item:
            require("send_image" in perms)
            raw=await asyncio.to_thread(self.output_path(name,item["image"]).read_bytes)
            require(raw.startswith(b"\x89PNG\r\n\x1a\n"))
            content=[{"type":"image","data":{"file":"base64://"+base64.b64encode(raw).decode()}}]
        else:
            text=item["text"]
            require(isinstance(text,str) and 0<len(text.strip())<=500)
            require(private or not v5.forbidden(text),"受保护的游戏指令须使用交易接口")
            content=[{"type":"text","data":{"text":text}}]
        if item.get("quote"):
            require(not item.get("forward"))
            require(not private and msg["event"]=="on_command" and group==msg["data"].get("group")
                    and msg["data"].get("message_id"))
            content.insert(0,dict(type="reply",data=dict(id=msg["data"]["message_id"])))
        mark=p._UIN.set(uid)
        try:
            recipients=sorted(p._global_admin_ids() | p._admin_qq_for(uid)) if private else [group]
            if not recipients:
                self.note(name,"未配置管理员，跳过推送")
            for dest in recipients:
                for attempt in range(300):
                    if not self.live(name,generation) or p.dry_run or not p.enabled or not self.active(name,uid):
                        return
                    if private and dest not in p._global_admin_ids() | p._admin_qq_for(uid):
                        break
                    if not private and not allowed_group(dest):
                        break
                    if uid not in p._receipts and not p._pending_charm() and (private or p._profit_ready(group)):
                        hub=p.hubs.get(uid)
                        if private:
                            ok=hub and await hub.send_private_msg(dest,content,self_id=uid)
                        else:
                            ok=hub and await p._plugin_send_group(uid,dest,content,
                                lambda:self.live(name,generation) and self.active(name,uid) and allowed_group(dest))
                        self.note(name,"消息已提交" if ok else "消息发送失败")
                        self.emit("on_delivery",uid,name,source=msg["event"],to=item["to"],
                                  status="submitted" if ok else "failed")
                        await asyncio.sleep(1)
                        break
                    await asyncio.sleep(1)
                else:
                    self.note(name,"等待发送超时")
                    self.emit("on_delivery",uid,name,source=msg["event"],to=item["to"],status="timeout")
        finally:
            p._UIN.reset(mark)




if __name__ == "__main__":
    background_main() if "--job" in sys.argv else worker()
    sys.exit(0)


class Plugins(v4.Extensions,PluginAPI3,PluginJobs):
    def __init__(self, owner, root=ROOT):
        self.profile_hashes=deque(maxlen=128)
        self.init_v3()
        self.init_jobs()
        self.p = owner
        self.root = root / "plugins"
        self.data = root / "plugin-data"
        self.index = self.root / "installed.json"
        self.unloaded = {}
        self.load_errors = {}
        self.platform = "android" if os.environ.get("FISH_ANDROID_APP_CODE") or sys.platform.startswith("linux") else "windows"
        self.entries = {}
        self.config = {}
        self.stats = {}
        self.logs = deque(maxlen=200)
        self.all_group_commands = {}
        self.switch_busy = None
        self.pond_running = False
        self.pond_retry = 0
        try:
            self.pond_done = json.loads((self.data/"auto_pond"/"pond-day.json").read_bytes())
        except (ValueError,OSError):
            self.pond_done = ""
        self.state = {}
        self.lock = asyncio.Lock()
        self.changes = asyncio.Lock()
        self.proc = self.timer = None
        self.jobs = set()
        self.subs = {}
        self.pending_restart = set()
        self.online = {}
        self.timers = {}
        self.deferred = {}
        self.seen = {}
        self.generation = 0
        self.started = False
        self.init_extensions()
        self.engine=v5.Runtime(self)
        if self.index.is_file():
            try:
                self.config = json.loads(self.index.read_bytes())
                require(isinstance(self.config, dict))
                for name, row in self.config.items():
                    try:
                        require(ID.fullmatch(name) and re.fullmatch("[0-9a-f]{64}", row["sha256"]))
                        m = self.inspect(self.path(row).read_bytes())
                        require(m["id"] == name and m["sha256"] == row["sha256"])
                        if not m["trusted"] or m.get("integrated") or m.get("compat_error"):
                            row["enabled"] = False
                        self.validate(m, row, False)
                        self.entries[name] = m
                        self.load_state(name)
                    except Exception as e:
                        # Retain unparsed settings when a different plugin is saved.
                        # Never add a failed entry to live subscriptions or publish its contents.
                        if ID.fullmatch(name):
                            self.unloaded[name] = row
                            self.load_errors[name] = str(e)[:100] if type(e) is ValueError else type(e).__name__
                            self.note(name, "加载失败 "+self.load_errors[name])
                self.config = {k:self.config[k] for k in self.entries}
                self.reindex()
            except Exception:
                LOG.exception("插件索引不可用，继续运行核心")
                self.config, self.entries, self.subs = {}, {}, {}

    async def store_config(self,updated):
        await asyncio.to_thread(save,self.index,encode({**self.unloaded, **updated}))

    def action_request(self, body):
        name = body.get("id")
        if name != "auto_pond" or not self.entries.get(name, {}).get("pond_ui"):
            if body.get("action")=="action_start" and self.pond_running:
                raise ValueError("自动查鱼塘正在运行")
            return super().action_request(body)
        row = self.config[name]
        action = body["action"]
        if action == "action_start":
            require(body.get("key") == "pond_query" and not body.get("uid"),
                    "主动查鱼塘由主程序自动选择账号")
            require(body.get("confirm") == row["sha256"] and
                    sorted(body.get("accounts", [])) == sorted(row["accounts"]),
                    "账号或插件已变更，请刷新后确认")
            require(row["mode"] == "enhance" and self.live(name,self.generation),
                    "请先授权启用自动查鱼塘")
            require(not self.scan_task or self.scan_task.done(), "请等待其他操作完成")
            self.pond_start(manual=True)
        runner = self.runners.get(name)
        running = bool(runner and not runner.done())
        manual = running and runner is getattr(self, "pond_manual_runner", None)
        if action == "action_stop" and running:
            require(manual and self.pond_running, "只能停止尚未切群的主动查询")
            runner.cancel()
            self.pond_status("正在停止主动查询")
        return dict(id=name,key="pond_query",running=running,manual=manual,
                    stoppable=manual and self.pond_running,rows=[],
                    stage=self.cards.get(name,""),total=len(row["accounts"]),
                    ui=self.panel_data.get(name,{}) if self.pond_enabled() else {})

    def pond_finished(self, runner):
        if runner is self.runners.get("auto_pond") and runner.cancelled():
            self.pond_running = False
            self.panel_data.pop("auto_pond",None)
            self.pond_status("主动查询已停止，未切群")

    def inspect(self, raw):
        m = unpack(raw, self.root, self.p.VERSION, self.platform)
        # Reviewed legacy task formats. Do not run their on-disk installers.
        m["integrated"] = m["signed"] and m["sha256"] in RETIRED_PATCHES
        if m["integrated"]:
            m["install_patch"] = False
        m["pond_ui"] = m["signed"] and m["id"]=="auto_pond" and m["sha256"]==POND_UI_SHA
        m["pond_bridge"] = m["pond_ui"] or (m["signed"] and m["sha256"]==POND_SHA)
        m["report_bridge"] = m["signed"] and m["sha256"]=="d872bc8f0dd0b3f7bc428bbe49e5972e2a9c09d6669bb18371cadba2a24a262a"
        m["report_api"] = m["report_bridge"] or bool({"report_targets_v3","encounters"}.intersection(m.get("requires_capabilities",{})))
        if m["report_bridge"]:
            m["install_patch"]=False
            m["schema"]["host_compat"]["label"]="原群回复范围（6.3 起由本体接管，无需写入补丁）"
        if m["pond_ui"]:
            m["install_patch"]=False
            m["schema"]["pond_from"]=dict(type="string",scope="global",default="")
        if m["pond_bridge"] and not m["pond_ui"]:
            m["schema"]["pond_from"]=dict(type="string",scope="global",default="")
            m["schema"]["pond_time"]=dict(type="string",scope="global",default="00:00",label="查鱼塘时间")
            m["schema"]["install_patch"]["label"]="允许本体协调午夜切群"
            m["schema"]["restore_patch"]["label"]="停用切群接管"
        if m["pond_bridge"]:
            m["schema"]["pond_blacklist"] = dict(type="string",scope="global",default="",label="鱼塘群黑名单")
            if m["pond_ui"]:
                m["actions"]["pond_query"]["hint"] = (
                    "等待收竿，跳过黑名单群，全部收图后逐张识别。缺图或同图两次识别失败时补查一次。"
                    "修改全局 B 群，换群时按配置花费金币升级鱼塘，私信管理员排行。")
                m["ui"]["fields"]["pond_blacklist"] = dict(label="鱼塘群黑名单",hint="群号用逗号、空格或换行分隔")
                m["ui"]["groups"][0]["fields"].append("pond_blacklist")
            m["bindings"]["group_switch"] = 1
            m["install_patch"] = False
        if m.get("install_patch"):
            m["compat_error"] = "插件依赖已停用的源码补丁，请迁移到功能注册接口"
            m["install_patch"] = False
        return m

    def path(self, row):
        return (self.root / (row["sha256"] + ".zip")).resolve()

    def note(self, name, text):
        self.logs.append([time.strftime("%m-%d %H:%M:%S"), name, str(text)[:200]])

    def load_state(self, name):
        self.state[name] = {}
        path = self.data / name / "state.json"
        if self.entries[name]["storage"] == "persistent" and path.is_file():
            try:
                stored = json.loads(path.read_bytes())
                if stored["scope"] == self.entries[name]["scope"] and isinstance(stored["data"], dict):
                    self.state[name] = stored["data"]
            except Exception:
                self.note(name, "未能读取插件数据")

    def validate(self, m, row, editing=True):
        require(type(row["enabled"]) is bool and type(row["priority"]) is int
                and 1 <= row["priority"] <= 1000 and type(row["order"]) is int)
        require(row["mode"] in ("observe", "enhance", "takeover"))
        modes = ["observe", "enhance", "takeover"]
        require(modes.index(row["mode"]) <= modes.index(m["mode"]))
        accounts = strings(row["accounts"])
        require(all(a.isascii() and a.isdigit() for a in accounts))
        if editing:
            require(set(accounts) <= set(self.p._all_uins()), "请选择当前控制台账号")
        groups=row.get("groups",{})
        require(isinstance(groups,dict) and set(groups)<=set(accounts))
        for a,vals in groups.items():
            require(all(g.isdecimal() for g in strings(vals)))
            if editing:require(set(vals)<=self.groups(a),"群不在账号当前范围内")
        if row.get("auto_accounts"):
            require(m["signed"] and m["trusted"] and m["id"] in ("better_items","angler_digest"))
        if row["enabled"]:
            require(not m.get("integrated"),"该补丁已集成，无需启用")
            require(not m.get("compat_error"),m.get("compat_error", ""))
            require(not m.get("missing_modules"),"运行环境缺少依赖")
            require(m["trusted"], "未签名插件需要在设备上核准 SHA-256")
            require(accounts or row.get("auto_accounts") or m["scope"] == "global", "请先选择生效账号")
        require(isinstance(row["overrides"], dict) and set(row["overrides"]) <= set(accounts))
        require(not row["overrides"] or m["scope"] != "global")
        for uid, values in [("", row["settings"]), *row["overrides"].items()]:
            require(isinstance(values, dict))
            for k, v in values.items():
                spec = m["schema"][k]
                require(not uid or spec.get("scope") != "global")
                if m.get("pond_bridge") and k=="pond_blacklist":
                    pond_blacklist(v)
                    continue
                field(spec, v)
                if m.get("pond_bridge") and k=="pond_time":
                    require(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",v),"请输入北京时间 HH:MM")
                    require(v < "23:45","23:45 起等待次日刷新，请选择 00:00 至 23:44")

    def reindex(self):
        self.api_values.clear()
        active = {k for k in self.entries if self.config[k]["enabled"] and k not in self.pending_restart
                  and (self.config[k]["accounts"] or not self.config[k].get("auto_accounts"))}
        for _ in range(len(active)):
            for k in list(active):
                if (not set(self.entries[k]["requires"]) <= active
                        or any(version(self.entries[d]["version"]) < version(v)
                               for d,v in self.entries[k]["min_versions"].items())):
                    active.discard(k)
        self.subs = {}
        self.needs_messages=any("on_raw_message" in self.entries[k]["events"] or "read_history" in self.entries[k]["permissions"] for k in active)
        for k in sorted(active, key=lambda i: (-self.config[i]["priority"], self.config[i]["order"], i)):
            for evt in self.entries[k]["events"]:
                self.subs.setdefault(evt, []).append(k)
            for hook,feature in v4.HOOKS.items():
                if any(x["feature"]==feature for x in self.entries[k].get("providers",{}).values()):
                    self.subs.setdefault(hook,[])

        self.engine.index()
        if self.started:
            self.refresh_commands()

    async def kill(self):
        proc, self.proc = self.proc, None
        if proc:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()

    async def rpc(self, msg):
        n=msg.get("instance",[""])[0]
        if n and self.entries[n]["api_version"]>=3:
            proc=self.independent.get(n)
            if proc is None or proc.returncode is not None:
                proc=self.independent[n]=await self.new_worker()
            return await self.exchange(proc,msg)
        if not self.proc or self.proc.returncode is not None:
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, cwd=self.root,
                creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0))
        self.proc.stdin.write(encode(msg)+b"\n")
        await self.proc.stdin.drain()
        return json.loads(await self.proc.stdout.readline())

    def active(self, name, uid):
        if uid:
            return uid in self.config[name]["accounts"] and uid in self.p._all_uins()
        return self.entries[name]["scope"] != "account"

    async def invoke(self, name, event, uid, payload, limit, media=None, *, command_sender=None):
        row, m = self.config[name], self.entries[name]
        perms = m["permissions"]
        scope = m["scope"]
        key = uid if scope != "global" else "*"
        state = self.state[name]
        settings = {k: v["default"] for k, v in m["schema"].items()}
        settings.update(row["settings"])
        settings.update(row["overrides"].get(uid, {}))
        ctx = dict(event=event, uid=uid, settings=settings, state=state.get(key, {}),
                   data=payload, mode=row["mode"], time=time.time(), account={})
        if m["api_version"]==5:
            if "call_service" in perms:
                ctx["services"]=v5.available_services(self,name,uid)
        if name=="rare_books" and m["api_version"]==5 and event=="on_timer" and {"send_private","send_image","send_forward"}<=set(perms):
            ctx["private_album_v1"]=True
        if m["api_version"]>=3:self.context_v3(name,ctx)
        if m["api_version"]==5 and uid and "read_resources" in perms:
            ctx["resources"]=self.engine.snapshot(name,uid)
        if "read_profile" in perms:
            if m.get("report_api") and event == "on_command" and command_sender:
                allowed = [u for u in row["accounts"] if self._report_account(name,u,command_sender,payload)]
                ctx["data"] = dict(payload, report_accounts=allowed)
            ctx["profiles"]=self.profiles(name)
            if event=="on_command" and m.get("report_api"):
                ctx["profiles"]={a:v for a,v in ctx["profiles"].items() if a in ctx["data"].get("report_accounts", [uid])}
        if event=="on_command" and m["api_version"]==1:
            ctx["data"]={k:v for k,v in payload.items() if k not in ("group","message_id")}
        if not uid and event == "on_timer" and "read_stats" in perms:
            from .daily_stats import get_daily_stats
            stats_book = get_daily_stats()
            ctx["data"] = {"income":{a:int(stats_book.today(a).get("income") or 0)
                                     for a in row["accounts"] if a in self.p._all_uins()}}
        if scope == "hybrid":
            ctx["shared"] = state.get("*", {})
        if uid:
            s = self.p._accounts.get(uid, {})
            account = ctx["account"]
            from .flow8.diagnostics import extend
            extend(account, self.p, uid, m)
            account.update({k:s.get(k) for k in ("phase", "cycle", "casts", "stamina", "last_cast_ts", "last_reel_ts")})
            if "read_policy" in perms:
                account["policy"]={k:self.p._acc_get_for(uid,k,None) for k in v4.POLICIES}
            if "read_bag" in perms and m.get("requires_capabilities",{}).get("item_inventory"):
                from .managed_items import inventory
                account["inventory"] = inventory(s)
            if "read_bag" in perms and isinstance(s.get("items"),list):
                account["items"] = [{k:it.get(k) for k in ("id","name","held")} for it in (s.get("items") or [])[:300] if isinstance(it,dict)]
            if "read_effects" in perms:
                account["wave"] = s.get("rare_effect_layers", 0)
            if "read_stats" in perms:
                from .daily_stats import get_daily_stats
                account["today"] = get_daily_stats().today(uid)
        if "api_imports" in m:
            ctx["imports"]=self.api_inputs(name,uid,ctx["data"])
        if "custom_api" in m:
            ctx["api"]=v4.custom_results(self,name,event,uid,ctx["data"],settings,ctx.get("imports",{}))
            if ctx["api"] is None:
                return {}
        v4.resolve_definitions(m,ctx)
        started = time.monotonic()
        stats = self.stats.setdefault(name, dict(calls=0, errors=0, streak=0, ms=0))
        stats["calls"] += 1
        received = False
        try:
            msg = dict(instance=[name, uid if scope == "account" else "*"],
                       path=str(self.path(row)), sha256=row["sha256"], context=ctx)
            answer = await asyncio.wait_for(self.rpc(msg), timeout=limit)
            received = True
            require("error" not in answer, answer.get("error", "执行异常"))
            result = answer["result"]
            require(isinstance(result, dict))
            if m["api_version"]==5:
                if event=="on_transaction":
                    require(set(result)<= {"panel","widget"},"交易通知只允许更新展示")
                if event=="on_action" and payload.get("key")=="shop_plan":
                    require(set(result)<= {"orders","action","message"},"购物决策禁止附加操作")
            action = result.get("action", "PASS")
            require(action in ("PASS","MODIFY","HANDLED","BLOCK","DEFER"), "返回值无效")
            if event=="on_decide":
                v4.validate_decision(payload,result)
                require("job" not in result and "publish" not in result and "wait" not in result)
            if action == "MODIFY" or (action == "HANDLED" and event in ("before_item_plan","before_bait_plan","before_offering")):
                if event in ("before_item_plan","before_bait_plan"):
                    strings(result["items"], set(payload["items"]))
                elif event == "before_offering":
                    require(re.fullmatch(r"[\w ]{1,40}", result["answer"]) and result["answer"].strip())
                else:
                    raise ValueError("此事件不支持修改")
            if event == "before_cast" and action != "PASS":
                require(type(result.get("seconds",5)) is int and 1 <= result.get("seconds",5) <= 300)
            exports=result.get("api_values") if "api_exports" in m else None
            if exports is not None:
                require(isinstance(exports,dict) and set(exports)<=m["api_exports"].keys()
                        and len(encode(exports))<=4096 and uid and payload.get("group")
                        and self.permitted(name,uid,payload["group"]),"共享结果无效或未授权")
            if m["api_version"]==5 and uid and ("steps" in result or "resources" in result or "request_snapshot" in result):
                require(event not in ("on_stop","on_transaction","on_service","on_decide","on_flow"))
                self.engine.submit(name,uid,payload,result)
            if m["api_version"]>=3:self.returned(name,uid,event,payload,result)
            require(isinstance(answer["state"], dict) and isinstance(answer["shared"], dict))
            next_state = dict(state)
            next_state[key] = answer["state"]
            if scope == "hybrid":
                next_state["*"] = answer["shared"]
            require(len(encode(next_state)) <= 512*1024)
            if state != next_state:
                if m["storage"] == "persistent":
                    await asyncio.to_thread(save, self.data/name/"state.json", encode(dict(scope=scope, data=next_state)))
                self.state[name] = next_state
            if m["api_version"]>=2 and "job" in result and event not in ("on_stop","on_task_done","on_task_error","on_delivery"):
                require(event not in (DECISIONS|{"before_bait_plan"}) or (event=="on_command" and "reply" in perms and row["mode"]!="observe"))
                if not self.enqueue(name,event,uid,payload,result["job"],media,command_sender):
                    return {}
            if exports:
                self.publish_values(name,uid,payload,exports)
            stats["streak"] = 0
            if result.get("log"):
                self.note(name, result["log"])
            return result
        except asyncio.CancelledError:
            if m["api_version"]>=3:
                await self.drop_worker(name)
            else:
                await self.kill()
            raise
        except Exception as e:
            if m["api_version"]>=3:
                if not received:
                    await self.drop_worker(name)
            elif not isinstance(e, (ValueError, KeyError, TypeError)) or isinstance(e, json.JSONDecodeError):
                await self.kill()
                if self.started and self.subs:
                    job = asyncio.create_task(self.prepare())
                    self.jobs.add(job)
                    job.add_done_callback(self.jobs.discard)
            # Start a fresh isolated worker outside the next decision's deadline.
            # A failed call is never replayed. Preserve the five-failure cutoff.
            if (event == "before_item_plan" and not received and m["api_version"] >= 3
                    and self.started and stats["streak"] < 4 and self.subs):
                job = asyncio.create_task(self.prepare())
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)
            stats["errors"] += 1
            stats["streak"] += 1
            self.note(name, event+" "+(str(e)[:60] if type(e) is ValueError else type(e).__name__))
            if stats["streak"] >= 5:
                row["enabled"] = False
                self.reindex()
                for stale in list(self.independent):
                    if not self.live(stale,self.generation):await self.drop_worker(stale)
                self.refresh_media()
                self.note(name, "连续异常 5 次，已停用")
                await self.store_config(self.config)
                if not self.subs:
                    if self.timer:
                        self.timer.cancel()
                        self.timer = None
                    await self.kill()
            return {}
        finally:
            stats["ms"] = round(1000*(time.monotonic()-started), 1)
            from .flow8.diagnostics import summary
            samples = self.__dict__.setdefault("_call_samples", {}).setdefault(name, [])
            samples.append(stats["ms"])
            del samples[:-64]
            stats["p95"] = summary(samples)["p95"]
            stats["slow"] = stats.get("slow", 0) + int(stats["ms"] >= 500)


    async def dispatch(self, event, uid, payload=None, only=None, media=None, *, command_sender=None):
        if event in v4.HOOKS and self.routes:
            choice=await self.hook(event,uid,payload or {})
            if choice is not None:
                return choice
        if event not in self.subs:
            return {}
        decision = event in DECISIONS or event in ("before_bait_plan","on_decide")
        # A bag decision follows OCR and can fault in a swapped-out worker.
        # Keep the original bite/reel limits and do not retry a plugin invocation.
        planning = event == "before_item_plan"
        limit = .85 if planning else .2 if decision else .6
        end = time.monotonic() + (.15 if event=="on_decide" and (payload or {}).get("feature") in ("bite","reel") else limit if decision else 2)
        generation = self.generation
        data = dict(payload or {})
        result = {}
        try:
            await asyncio.wait_for(self.lock.acquire(), .04 if decision else 1)
        except asyncio.TimeoutError:
            return {}
        try:
            if generation != self.generation:
                return {}
            for name in self.subs.get(event, ()):
                if name not in self.subs.get(event, ()):
                    continue
                if only and name != only or not self.active(name, uid):
                    continue
                m, row = self.entries[name], self.config[name]
                if event=="on_command" and data.get("group"):
                    if not self.command_permitted(name,uid,data["group"],data["command"],command_sender):
                        continue
                elif uid and data.get("group") and not self.permitted(name,uid,data["group"]):
                    continue
                if uid and event in DECISIONS and not data.get("group") and self.config[name].get("groups",{}).get(uid) is not None:
                    target=str(self.p._acc_get_for(uid,"group_b" if event=="before_cast" else "group_a",""))
                    if not target or not self.permitted(name,uid,target):
                        continue
                if event == "on_command" and data["command"] not in m["commands"]:
                    continue
                left = end - time.monotonic()
                if left < .01:
                    break
                if event=="on_command" and m["api_version"]>=2 and (row["mode"]=="observe" or "reply" not in m["permissions"]):
                    continue
                response = await self.invoke(name, event, uid, data, min(limit, left),media,
                                             **({"command_sender":command_sender} if command_sender else {}))
                if event in v4.EVENTS and only:
                    return response
                if event=="on_command" and m["api_version"]>=2 and "job" in response and not response.get("reply"):
                    return {"name":name,"queued":True}
                if not decision or row["mode"] == "observe" or not row["enabled"]:
                    continue
                permission = {"before_cast":"control_cast", "before_item_plan":"use_item","before_bait_plan":"control_bait",
                              "before_item_use":"use_item", "before_discard":"control_discard",
                              "before_offering":"control_offering", "on_command":"reply"}[event]
                if permission not in m["permissions"]:
                    continue
                action = response.get("action", "PASS")
                if action == "PASS":
                    continue
                if event == "on_command":
                    reply = response.get("reply")
                    if action == "HANDLED" and isinstance(reply, str) and 0 < len(reply.strip()) <= 500:
                        return {"reply":reply, "name":name}
                    continue
                if row["mode"] != "takeover" and not (action == "MODIFY" and event in ("before_item_plan","before_bait_plan","before_offering")):
                    continue
                if event == "before_cast" and action in ("DEFER", "BLOCK", "HANDLED"):
                    sec = response.get("seconds", 5)
                    require(type(sec) is int and 1 <= sec <= 300)
                    return {"delay":sec,"name":name}
                if event in ("before_discard","before_item_use") and action in ("BLOCK","HANDLED"):
                    return {"block":True, "name":name}
                if event in ("before_item_plan","before_bait_plan"):
                    if action == "BLOCK":
                        return {"items":[]}
                    if action in ("MODIFY","HANDLED"):
                        items = strings(response["items"], set(data["items"]))
                        data["items"] = items
                        result = {"items":items}
                        if action == "HANDLED":
                            return result
                if event == "before_offering" and action in ("MODIFY","HANDLED"):
                    answer = response["answer"]
                    require(isinstance(answer, str) and re.fullmatch(r"[\w \u4e00-\u9fff]{1,40}", answer)
                            and answer.strip(), "供奉词无效")
                    data["answer"] = answer
                    result = {"answer":answer}
                    if action == "HANDLED":
                        return result
            return result
        except Exception as exc:
            self.note("core", event + " 已回退 " + type(exc).__name__)
            return {}
        finally:
            self.lock.release()

    def emit(self, event, uid, only=None, **payload):
        if event=="on_catch" and "on_reel_success" in self.subs:
            self.emit("on_reel_success",uid,only,**payload)
        if event not in self.subs or len(self.jobs) >= 64:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        t = loop.create_task(self.dispatch(event, str(uid), payload, only))
        self.jobs.add(t)
        t.add_done_callback(self.jobs.discard)

    def lifecycle(self, event, name):
        if self.entries[name]["scope"] == "account":
            return self.config[name]["accounts"]
        return [""]

    async def periodic(self):
        while self.subs:
            now = time.monotonic()
            self.tick3(now)
            if self.engine.v5:
                from .flow8 import delivery
                try:
                    await delivery.pump(self)
                except Exception as exc:
                    self.note("core","投递调度异常 "+type(exc).__name__)
            if self.engine.v5 or self.engine.doc.get("updates"):
                try:self.engine.pump()
                except Exception as exc:self.note("core","调度暂停 "+type(exc).__name__)
            if ("on_image" in self.subs or "on_ocr" in self.subs) and now>=self.next_media_check:
                self.next_media_check=now+30
                self.refresh_media()
            for name in self.subs.get("on_timer", ()):
                if now >= self.timers.get(name, 0):
                    self.timers[name] = now + self.entries[name]["interval"]
                    for uid in self.lifecycle("on_timer", name):
                        self.emit("on_timer", uid, name)
            if "on_account_online" in self.subs or "on_account_offline" in self.subs or "on_online" in self.subs or "on_offline" in self.subs or "on_reconnect" in self.subs:
                for uid, hub in list(self.p.hubs.items()):
                    online = uid in getattr(hub, "_connections", {})
                    if self.online.get(uid) != online:
                        if online and self.online.get(uid) is False:
                            self.emit("on_reconnect",uid)
                        self.online[uid] = online
                        self.emit("on_online" if online else "on_offline", uid)
                        self.emit("on_account_online" if online else "on_account_offline", uid)
            await asyncio.sleep(2)

    async def warm(self):
        for n in {n for v in self.subs.values() for n in v}:
            if self.entries[n]["api_version"]>=3 and n not in self.independent:
                try:
                    proc=self.independent[n]=await self.new_worker()
                    await asyncio.wait_for(self.exchange(proc,{"evict":""}),5)
                except Exception:
                    await self.drop_worker(n)
                    self.note(n,"独立工作进程预热失败")
        if any(self.entries[n]["api_version"]<3 for v in self.subs.values() for n in v) and not self.proc:
            try:
                await asyncio.wait_for(self.rpc({"evict":""}), 5)
            except Exception as e:
                await self.kill()
                self.note("core", "工作进程预启动失败 "+type(e).__name__)

    async def prepare(self):
        async with self.lock:
            await self.warm()

    def start(self):
        self.started = True
        self.refresh_commands()
        if self.subs:
            self.refresh_media()
            job = asyncio.create_task(self.prepare())
            self.jobs.add(job)
            job.add_done_callback(self.jobs.discard)
        for name in self.subs.get("on_start", ()):
            for uid in self.lifecycle("on_start", name):
                self.emit("on_start", uid, name)
        if self.engine.v5 or self.engine.doc.get('updates') and self.subs or any(k in self.subs for k in ("on_flow","on_service","on_result","on_clock","on_signal","on_transaction","on_online","on_offline","on_timer","on_image","on_trigger","on_ocr","on_schedule","on_state_change","on_receipt","on_reconnect")):
            self.timer = asyncio.create_task(self.periodic())

    async def close(self):
        self.started = False
        await self.engine.stop()
        if self.scan_task and not self.scan_task.done():
            self.scan_window=None
            await asyncio.gather(self.scan_task,return_exceptions=True)
        await self.stop_jobs()
        if not (self.subs or self.proc or self.jobs or self.timer or self.independent):
            return
        self.generation += 1
        if self.timer:
            self.timer.cancel()
            await asyncio.gather(self.timer, return_exceptions=True)
            self.timer = None
        tasks = list(self.jobs)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            async def finish():
                for name in self.subs.get("on_stop", ()):
                    for uid in self.lifecycle("on_stop", name):
                        await self.dispatch("on_stop", uid, only=name)
            await asyncio.wait_for(finish(), 1.5)
        except asyncio.TimeoutError:
            pass
        async with self.lock:
            await self.kill()
        for n in list(self.independent):
            await self.drop_worker(n)
        self.history.clear()
        self.waits.clear()
        self.timers.clear()
        self.online.clear()
        self.deferred.clear()

    def view(self):
        active = {n for names in self.subs.values() for n in names}
        from .item_catalog import CATALOG
        accounts = [u for u in self.p._all_uins() if u.isdigit()]
        states = getattr(self.p, "_accounts", {})
        nicknames = {}
        for uid in accounts:
            alias = getattr(self.p, "_acc_get_for", lambda *args: "")(uid,"display_name","")
            nicknames[uid] = str(alias or states.get(uid,{}).get("nickname") or "").strip()[:48]
        view_entries = self.entries.copy()
        view_config = self.config.copy()
        if view_entries.get("auto_pond",{}).get("pond_ui"):
            m, cfg = view_entries["auto_pond"], view_config["auto_pond"]
            visible = ("pond_time","pond_blacklist")
            view_entries["auto_pond"] = dict(m,schema={k:m["schema"][k] for k in visible},
                ui=dict(m["ui"],groups=m["ui"]["groups"][:1]))
            view_config["auto_pond"] = dict(cfg,overrides={},settings={
                k:cfg["settings"].get(k,m["schema"][k]["default"]) for k in visible})
        return dict(execution=self.engine.report(),features=v4.FEATURES,providers=self.choices(),routes=self.routes,accounts=accounts,
                    nicknames=nicknames,items={str(k):v[0] for k,v in CATALOG.items()},
                    groups={u:sorted(self.groups(u)) for u in self.p._all_uins() if u.isdigit()},
                    plugins=[dict(manifest=m,ui=self.panel_data.get(k,{}) if k in active else {},widget=self.widgets.get(k,"") if k in active else "",previous=(self.root/(k+".previous")).is_file(),panel=self.cards.get(k,""), delivery=getattr(self,"delivery_progress",{}).get(k,""), queued=len(self.queues.get(k,())),
                                  busy=bool(k in self.runners and not self.runners[k].done()), config=view_config[k], stats=self.stats.get(k, {}),
                                  active=k in active, pending=k in self.pending_restart)
                             for k,m in view_entries.items()],
                    logs=list(self.logs), worker=bool(self.independent or self.proc and self.proc.returncode is None))

    async def change(self, body):
        async with self.changes:
            return await self._change(body)

    async def _change(self, body):
        action = body["action"]
        name = body.get("id")
        if (self.entries.get("auto_pond",{}).get("pond_ui") and self.pond_running
                and action not in ("pond_manual","inspect","disable_all")
                and not (action=="pond_save" and name=="auto_pond" and body.get("enabled") is False)
                and not (action=="save" and name=="auto_pond" and body.get("config",{}).get("enabled") is False)
                and not (action=="remove" and name=="auto_pond")):
            raise ValueError("查塘中，请先停止或等待查询完成")
        if action == "disable_all":
            for failed in self.unloaded.values():
                if isinstance(failed, dict):
                    failed["enabled"] = False
        if action in ("pond_save","pond_manual"):
            require(name=="auto_pond" and self.entries.get(name,{}).get("pond_bridge"), "需要原始签名版自动查鱼塘")
            row = self.config[name]
            require(body.get("confirm")==row["sha256"], "请重新确认插件")
            if action=="pond_manual":
                require(not self.entries[name].get("pond_ui"), "请使用新版主动查鱼塘操作")
                self.pond_start(manual=True)
                return self.view()
            enabled = body["enabled"]
            require(type(enabled) is bool)
            accounts = list(dict.fromkeys(u for u in row["accounts"]+list(self.p._all_uins()) if u in self.p._all_uins()))
            settings = dict(pond_time=body["time"],enabled_all=enabled,auto_switch=enabled,
                            pond_from=row["settings"].get("pond_from","") if row["enabled"] else v4.switch_clock()[0],
                            extra_groups=row["settings"].get("extra_groups",""),bot=row["settings"].get("bot",""))
            if self.entries[name].get("pond_ui"):
                if enabled and row["enabled"]:
                    accounts = [u for u in row["accounts"] if u in self.p._all_uins()]
                if enabled:
                    require(sorted(body.get("accounts",[]))==sorted(accounts), "账号已变化，请刷新并确认")
                settings = dict(pond_time=body["time"],pond_from=settings["pond_from"],bot="")
            if enabled:
                require(any(re.fullmatch(r"[1-9]\d{4,11}",str(self.p._acc_get_for(u,"game_bot_qq","") or settings["bot"]).strip())
                            for u in accounts),"请先在主程序配置钓鱼机器人 QQ")
                require(not self.pond_running,"查询中，请完成后再调整时间")
            if self.entries[name].get("pond_ui"):
                del settings["bot"]
            settings["pond_blacklist"] = "\n".join(pond_blacklist(
                body.get("pond_blacklist",row["settings"].get("pond_blacklist",""))))
            body = dict(body,config=dict(enabled=enabled,mode="enhance",accounts=accounts,settings=settings,overrides={},groups={}))
            action = "save"
            self.pond_retry = 0
        config = deepcopy(self.config)
        entries = self.entries.copy()
        pending = self.pending_restart.copy()
        inheriting=False
        old = None
        if action in ("inspect","install"):
            raw = base64.b64decode(body["zip"], validate=True)
            m = await asyncio.to_thread(self.inspect, raw)
            name = m["id"]
            if action == "inspect":
                return {"manifest":m, "exists":name in entries, "inherits":bool(v5.inherit(entries.get(name),m))}
            require(not m.get("compat_error"),m.get("compat_error",""))
            require(body.get("confirm") == m["sha256"], "请确认安装包摘要")
            require(len(entries) < 40 or name in entries, "最多安装 40 个插件")
            prev = config.get(name, {})
            if prev:
                old = self.path(prev)
            row = dict(enabled=False, priority=m["priority"], order=prev.get("order",len(entries)),
                       accounts=[], settings={}, overrides={}, mode=m["mode"], sha256=m["sha256"])
            if name in entries and entries[name]["scope"] == m["scope"]:
                inheriting = v5.inherit(entries[name],m)
                if body.get("automatic"):
                    require(inheriting and prev["sha256"]==body.get("previous") and self.engine.updatable(name),"更新期间授权或任务变化")
                if inheriting:
                    if "targets" in prev:
                        row["targets"]=prev["targets"]
                    if prev.get("auto_accounts"):
                        row.update(auto_accounts=True, seen_accounts=prev.get("seen_accounts",prev["accounts"]))
                    row["enabled"]=prev["enabled"]
                    row["mode"]=prev["mode"]
                for k in ("accounts", "priority", "settings", "overrides"):
                    row[k] = prev[k]
                # 旧版接管的开关仅迁移设置，不继承新增权限或自动启用。
                if entries[name].get("memory_binding") and m["bindings"].get("item_rules") == 2:
                    settings = row["settings"] = dict(prev["settings"])
                    active = settings.pop("install_patch", True)
                    paused = settings.pop("restore_patch", False)
                    if "paused" in m["schema"]:
                        settings["paused"] = bool(paused or not active)
                try:
                    self.validate(m, row, False)
                except (KeyError, TypeError, ValueError):
                    if inheriting:
                        raise ValueError("新包与当前设置不兼容，保留原版本")
                    row.update(settings={}, overrides={})
            if prev:
                row["groups"]={a:gs for a,gs in prev.get("groups",{}).items() if a in row["accounts"]}
                if old!=self.path(row) and old.is_file():
                    await asyncio.to_thread(save,self.root/(name+".previous"),old.read_bytes())
            entries[name], config[name] = m, row
            await asyncio.to_thread(save, self.path(row), raw)
            if not m["hot_reload"]:
                pending.add(name)
            else:
                pending.discard(name)
        elif action == "disable_all":
            for row in config.values():
                row["enabled"] = False
        elif action == "order":
            ids = strings(body["ids"])
            require(set(ids) == set(entries))
            for i,k in enumerate(ids):
                config[k]["order"] = i
        else:
            require(name in entries, "插件不存在")
            m, row = entries[name], config[name]
            if action == "remove":
                old = self.path(config.pop(name))
                del entries[name]
                pending.discard(name)
            elif action == "reload":
                require(m["hot_reload"], "该插件需要重启主程序")
                fresh = await asyncio.to_thread(self.inspect, self.path(row).read_bytes())
                require(fresh["sha256"] == row["sha256"] and fresh["id"] == name)
                if not fresh["trusted"]:
                    row["enabled"] = False
                entries[name] = fresh
            elif action == "save":
                options = body["config"]
                require(set(options) <= {"enabled","priority","accounts","settings","overrides","mode","groups","auto_accounts"})
                require(type(options.get("auto_accounts",False)) is bool)
                if m.get("pond_ui") and body["action"]=="save":
                    require(not self.pond_running or options.get("enabled") is False,"查询中，请完成后再调整")
                    if options.get("enabled",row["enabled"]):
                        require(options.get("mode",row["mode"])=="enhance" and not options.get("groups",row.get("groups")),
                                "查询只支持增强模式与完整授权群范围")
                        values = {k:v for k,v in options.get("settings",row["settings"]).items() if k=="pond_time"}
                        values["pond_blacklist"] = options.get("settings",{}).get(
                            "pond_blacklist",row["settings"].get("pond_blacklist",""))
                        values.setdefault("pond_time","00:00")
                        values["pond_from"] = row["settings"].get("pond_from","") if row["enabled"] else v4.switch_clock()[0]
                        options["settings"] = values
                        options["overrides"] = {}
                row.update(options)
                if row.get("auto_accounts"):
                    from .flow8.bundled import accounts as current_accounts
                    row["seen_accounts"] = sorted(set(row.get("seen_accounts", [])) | set(current_accounts(self)))
                if row["enabled"]:
                    require(body.get("confirm") == row["sha256"], "请确认授权")
                    fresh = await asyncio.to_thread(self.inspect, self.path(row).read_bytes())
                    require(fresh["sha256"] == row["sha256"])
                    entries[name] = m = fresh
                self.validate(m, row, editing=body.get("_bundled") is not self)
                if m["api_version"]==5 and row["enabled"] and "transfer_coins" in m["permissions"]:
                    row["targets"]={u:self.engine.target(u) for u in row["accounts"]}
            else:
                raise ValueError("操作无效")
        # Only a confirmed, explicit enable can turn off an existing plugin.
        # Both changes are staged in the same copy and validated before commit.
        replaced = set()
        if (action == "save" and body["config"].get("enabled") is True
                and not self.config[name]["enabled"] and config[name]["enabled"]):
            for other in entries[name].get("supersedes", ()):
                if other not in entries or not config[other]["enabled"]:
                    continue
                target = entries[other]
                require(name in target["conflicts"] and name not in target.get("supersedes", ()),
                        "目标插件未声明单向互斥，请手动停用 "+other)
                config[other]["enabled"] = False
                replaced.add(other)
        active = {k for k in entries if config[k]["enabled"]}
        if body.get("automatic"):
            require(action=="install" and inheriting)
        shops=[k for k in active if k=="auto_shop" or (entries[k]["api_version"]==5 and
               entries[k].get("requires_capabilities",{}).get("shop_plan") and "whitelist" in entries[k]["schema"])]
        require(len(shops)<=1,"请先停用已启用的购物插件")
        for k in active:
            meta = entries[k]
            missing = set(meta["requires"]) - active
            require(not missing, "缺少已启用依赖 "+",".join(sorted(missing)))
            for dep, v in meta["min_versions"].items():
                require(version(entries[dep]["version"]) >= version(v), "请先升级依赖 "+dep+" 至 "+v)
            for other in active - {k}:
                if set(config[k]["accounts"]) & set(config[other]["accounts"]):
                    require(not (set(meta["commands"])|set(meta.get("aliases",{}))) & (set(entries[other]["commands"])|set(entries[other].get("aliases",{}))), "指令冲突 "+other)
            conflicts = set(meta["conflicts"]) & active
            require(not conflicts, "与已启用插件冲突 "+",".join(sorted(conflicts)))
            require(not active.intersection(meta.get("supersedes", ())),
                    "请先停用 "+meta["name"]+" 再启用其替代的插件")
        checked = set()
        while checked != active:
            ready = {k for k in active - checked if set(entries[k]["requires"]) <= checked}
            require(ready, "插件依赖形成循环")
            checked.update(ready)
        require(len(encode(config)) <= 1024*1024)
        running = self.started
        was = set(n for names in self.subs.values() for n in names)
        changed = was if action == "disable_all" else ({name} if action != "order" else set())
        changed.update(replaced)
        if running:
            for n in changed & set(self.subs.get("on_stop", ())):
                for uid in self.lifecycle("on_stop", n):
                    await self.dispatch("on_stop", uid, only=n)
        async with self.lock:
            self.generation += 1
            await self.stop_jobs()
            for key in changed:
                self.cards.pop(key,None)
                self.panel_data.pop(key,None)
            self.history.clear()
            self.waits.clear()
            for n in changed:
                self.widgets.pop(n,None)
                self.notices.pop(n,None)
                await self.drop_worker(n)
            if action=="remove":
                (self.root/(name+".previous")).unlink(missing_ok=True)
            if action != "order":
                self.deferred.clear()
            for n in set(self.independent)-active:
                await self.drop_worker(n)
            if self.proc and changed:
                if not active:
                    await self.kill()
                else:
                    try:
                        await asyncio.wait_for(self.rpc({"evict":name}), .3)
                    except Exception:
                        await self.kill()
            if inheriting:
                old_hash=self.config[name]["sha256"]
                new_hash=config[name]["sha256"]
                routes=deepcopy(self.routes)
                for table in (routes,self.engine.doc["routes"]):
                    for values in table.values():
                        for field,target in list(values.items()):
                            if target.startswith(name+":") and target.endswith(":"+old_hash):
                                values[field]=target[:-64]+new_hash
                if routes!=self.routes:
                    await asyncio.to_thread(save,self.route_file,encode(routes))
                    self.routes=routes
                self.engine.save()
            if action=="remove" or (action=="install" and not inheriting):
                if self.engine.doc.get("updates",{}).pop(name,None):
                    self.engine.save()
            for t in self.engine.doc["transactions"].values():
                if t["stage"] not in ("rejected","complete","review","resolved"):
                    t.update(stage="review",reason="插件设置或授权变化")
                    self.engine.save()
            for t in self.engine.doc["pending"].values():
                if t["stage"]!="review":
                    t["stage"]="review"
                    self.engine.save()
            await self.store_config(config)
            if action == "install":
                self.unloaded.pop(name, None)
                self.load_errors.pop(name, None)
            self.config, self.entries, self.pending_restart = config, entries, pending
            if action in ("install","reload"):
                self.stats.pop(name, None)
                if action == "install":
                    self.load_state(name)
            if action == "remove":
                self.state.pop(name, None)
                self.stats.pop(name, None)
                if body.get("purge") is True:
                    try:
                        import shutil
                        if (self.data/name).is_dir():
                            await asyncio.to_thread(shutil.rmtree,self.data/name)
                    except OSError:
                        self.note(name, "数据清理失败")
            if old and (name not in config or self.path(config[name]) != old):
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    self.note(name, "旧插件包清理失败")
            self.note(name or "core", action)
            for other in sorted(replaced):
                self.note(other, "启用 "+entries[name]["name"]+" 后已自动停用，设置和数据已保留")
            self.reindex()
            if running:
                self.refresh_media()
                await self.warm()
                for n in self.subs.get("on_start", ()):
                    if n in changed or n not in was:
                        for uid in self.lifecycle("on_start", n):
                            self.emit("on_start", uid, n)
                periodic = bool(self.engine.v5 or self.engine.doc.get('updates') and self.subs) or any(k in self.subs for k in ("on_flow","on_service","on_result","on_clock","on_signal","on_transaction","on_online","on_offline","on_timer","on_image","on_trigger","on_ocr","on_schedule","on_state_change","on_receipt","on_reconnect"))
                if not periodic and self.timer:
                    self.timer.cancel()
                    self.timer = None
                if periodic and (not self.timer or self.timer.done()):
                    self.timer = asyncio.create_task(self.periodic())
        return self.view()

    async def api(self, request):
        from aiohttp import web
        from .webui.common import _check_token
        if not _check_token(self.p, request):
            raise web.HTTPForbidden()
        if request.method == "GET":
            if "file" in request.query:
                n=request.query.get("id")
                if n not in self.entries or "panel" not in self.entries[n]["permissions"]:
                    raise web.HTTPForbidden()
                try:
                    path=self.output_path(n,request.query["file"])
                    return web.Response(body=await asyncio.to_thread(path.read_bytes),content_type="image/png",
                                        headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})
                except (OSError,ValueError):
                    raise web.HTTPNotFound()
            return web.json_response(self.view(), headers={"Cache-Control":"no-store"})
        origin = request.headers.get("Origin")
        if origin and origin != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            buf=bytearray()
            async for chunk in request.content.iter_chunked(65536):
                require(len(buf)+len(chunk)<=BUNDLE*4//3+4096)
                buf.extend(chunk)
            data=json.loads(buf)
            require(isinstance(data, dict))
            if data.get("action") in ("action_start","action_stop","action_status"):
                return web.json_response(self.action_request(data))
            if data.get("action")=="execution":
                async with self.changes:
                    self.engine.configure(data)
                return web.json_response(self.view())
            if data.get("action")=="provider":
                return web.json_response(await self.select_provider(data,save,encode))
            if data.get("action") == "transfer_status":
                job = self.market_transfers.get(data.get("transfer"))
                return web.json_response(job[1] if job else {},headers={"Cache-Control":"no-store"})
            if data.get("action") in ("catalog","download","rollback"):
                return web.json_response(await self.tracked_market(data))
            if data.get("action") in ("page","history","replay","widgets"):
                return web.json_response(await self.extras(data))
            if data.get("action") in ("panel","files"):
                n=data["id"]
                require(n in self.entries and "panel" in self.entries[n]["permissions"])
                if data["action"]=="files":
                    folder=self.data/n/"files"/"reports"
                    files=await asyncio.to_thread(lambda: sorted(folder.glob("*.png"),key=lambda p:p.stat().st_mtime, reverse=True))
                    return web.json_response({"files":[p.name for p in files[:40]]})
                require(not self.entries[n].get("pond_ui"), "请使用独立的主动查鱼塘操作")
                if self.entries[n].get("pond_bridge") and self.pond_enabled():
                    self.pond_start(manual=True)
                    return web.json_response(self.view())
                uid=str(data.get("uid",""))
                require(uid and n in self.subs.get("on_panel",()) and self.active(n,uid))
                await self.dispatch("on_panel",uid,{},only=n)
                return web.json_response(self.view())
            return web.json_response(await self.change(data))
        except Exception as exc:
            text = str(exc)[:160] if type(exc) is ValueError else "插件包或配置无效，请检查格式、签名和权限"
            return web.json_response({"error": text}, status=400)



OBSERVED = {"record.snapshot":"on_record_update", "wave.change":"on_wave_change",
            "rare.queued":"on_rare", "hold.on":"on_shade_start", "hold.off":"on_shade_end",
            "cast.ack_timeout":"on_cast_timeout", "cast.timeout_reel":"on_cast_timeout"}


class PluginMixin(v4.StrategyMixin):
    def _log_event(self, text, evt=None, **fields):
        result = super()._log_event(text, evt, **fields)
        p = getattr(self, "plugins", None)
        if p and evt=="wave.verified" and (fields.get("layers") or 0)>3 and "on_rare_confirmed" in p.subs:
            p.emit("on_rare_confirmed", self._current_uin(),layers=fields["layers"])
        if p and evt in ("item.discard_done","item.discard_failed") and "on_item_result" in p.subs:
            p.emit("on_item_result", str(fields.get("uin") or self._current_uin()),action="discard",
                   item=str(fields.get("item","")),ok=evt!="item.discard_failed")
        if p and evt in OBSERVED and OBSERVED[evt] in p.subs:
            p.emit(OBSERVED[evt], str(fields.get("uin") or self._current_uin()))
        return result

    def _plugin_message(self, uid, event):
        token = self._UIN.set(uid)
        try:
            group = str(event.get_group_id() or "")
            if not group or group not in (self.group_a, self.group_b):
                return
            sender = str(event.get_sender_id() or "")
            text = str(event.message_str or "")[:1000]
            p = self.plugins
            mid = str(getattr(getattr(event, "message_obj", None), "message_id", "") or "")
            key = (uid, group, sender, mid, text)
            now = time.monotonic()
            if now - p.seen.get(key, -10) < 5:
                return
            if len(p.seen) >= 256:
                p.seen.pop(next(iter(p.seen)))
            p.seen[key] = now
            p.record(uid,event,group,sender,mid,text)
            p.emit("on_message", uid, text=text, group=group, sender=sender)
            if (sender == self.game_bot and group == self.group_b and ("on_catch" in p.subs or "on_reel_success" in p.subs)
                    and self._all_mentioned(event) == [uid] and re.search(r"成功钓到|钓到了|本次收获", text)):
                p.emit("on_catch", uid)
        except Exception:
            pass
        finally:
            self._UIN.reset(token)

    async def _plugin_command(self, uid, event, group, raw, *, shortcut=False):
        p = self.plugins
        parts = raw.split(maxsplit=1)
        if not parts:return False
        sender = str(event.get_sender_id() or "")
        parts[0] = parts[0].replace("\u200b","").lstrip("\ufeff")
        if parts[0].startswith("／"):
            parts[0] = "/" + parts[0][1:]
        names = [parts[0]]
        if shortcut:
            name = parts[0].lstrip("/／")
            names = ["/"+name, name]
        for word in names:
            for n in p.subs.get("on_command",()):
                command = p.entries[n].get("aliases",{}).get(word,word)
                if (command in p.entries[n]["commands"] and p.active(n,uid)
                        and p.command_permitted(n,uid,str(group),command,sender)):
                    parts[0] = command
                    break
            else:
                continue
            break
        else:
            return False
        if not self.enabled or self.dry_run or not self._console_allowed(event):
            return False
        if len(p.jobs) >= 64:
            return False
        if not self._command_seen(event, group, raw):
            return True
        job = self._background(self._plugin_reply(p.generation, uid, group, event, parts))
        p.jobs.add(job)
        job.add_done_callback(p.jobs.discard)
        return True

    async def _plugin_reply(self, generation, uid, group, event, parts):
        p = self.plugins
        if generation != p.generation:
            return
        sender = str(event.get_sender_id() or "")
        result = await p.dispatch("on_command", uid, {"command":parts[0], "args":parts[1][:300] if len(parts)>1 else "", "group":str(group), "message_id":str(event.message_obj.message_id or "")},
                                  command_sender=sender)
        if result.get("reply") and self.enabled and not self.dry_run and self._console_allowed(event):
            reply = " ".join(result["reply"].split()).replace("[", "［")
            end = time.monotonic()+300
            name = result["name"]
            while generation == p.generation and name in p.subs.get("on_command", ()):
                if (not self.enabled or self.dry_run or not self._console_allowed(event)
                        or not p.active(name, uid) or not p.command_permitted(name,uid,str(group),parts[0],sender)):
                    return False
                if self._profit_ready(group) and not self._pending_charm() and uid not in self._receipts:
                    ok = await self._send(group, "[插件] "+reply, with_at=False, reason="plugin.reply")
                    if not ok:
                        p.note(name, "指令回复未发出")
                    break
                if time.monotonic() >= end:
                    p.note(name, "指令回复过期")
                    break
                await asyncio.sleep(1)
            return True
        return False

    async def _plugin_delay(self, action):
        p, uid = self.plugins, self._current_uin()
        if uid in p.deferred:
            if time.monotonic() < p.deferred[uid]:
                return True
            del p.deferred[uid]
            return False
        def protected():
            return (self._pending_charm() or self._rare_cleanse_blocks_cast() or uid in self._using
                    or uid in self._receipts or self._pause_reason() or not self.enabled
                    or (self.cloud_updater and self.cloud_updater.draining))
        if protected():
            return False
        before = tuple(self._state.get(k) for k in ("phase","last_cast_ts","next_cast_at"))
        choice = await p.dispatch("before_cast", uid, {"action":action})
        if protected() or before != tuple(self._state.get(k) for k in ("phase","last_cast_ts","next_cast_at")):
            return True
        if choice.get("delay"):
            p.deferred[uid] = time.monotonic()+choice["delay"]
            p.note(choice["name"], "推迟抛竿 %d 秒" % choice["delay"])
            return True
        return False

    async def cmd_cast(self, reason="cast", action=None):
        ok = await super().cmd_cast(reason, action)
        if self.plugins.subs:
            self.plugins.emit("after_cast", self._current_uin(), ok=bool(ok), dry_run=self.dry_run)
        return ok

    async def cmd_reel(self, reason="reel"):
        if self.plugins.subs:
            if reason.startswith("auto.bite"):
                self.plugins.emit("on_bite", self._current_uin())
            self.plugins.emit("before_reel", self._current_uin())
        if reason.startswith("auto.") and not self.dry_run and self.plugins.provider("reel",self._current_uin(),self.group_b):
            ok=await self.run_reel(reason,super().cmd_reel)
        else:
            ok = await super().cmd_reel(reason)
        if self.plugins.subs:
            self.plugins.emit("after_reel", self._current_uin(), ok=bool(ok), dry_run=self.dry_run)
        if ok and self._state.get("pause_after_reel"):
            from .flow8 import controls
            controls.finish_pause(self, self._current_uin(), reeled=True)
        return ok

    async def cmd_use(self, item_id):
        ok = await super().cmd_use(item_id)
        if self.plugins.subs:
            self.plugins.emit("after_item_use" if ok else "on_item_failed", self._current_uin(),
                              item=str(item_id), dry_run=self.dry_run)
        return ok

    async def cmd_discard(self, item_id, count=1):
        if "before_discard" in self.plugins.subs and not self.dry_run:
            decision = await self.plugins.dispatch("before_discard", self._current_uin(),
                                                   {"item":str(item_id),"count":count})
            if decision.get("block"):
                return False
        return await super().cmd_discard(item_id, count)

    async def _handle_shortage(self, info):
        if self.plugins.subs:
            self.plugins.emit("on_stamina_low", self._current_uin())
        return await super()._handle_shortage(info)
