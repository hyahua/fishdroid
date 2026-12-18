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


def version(v):
    require(isinstance(v, str) and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", v), "版本号格式应为 1.0.0")
    return tuple(map(int, v.split(".")))


def strings(values, allowed=None):
    require(isinstance(values, list) and all(isinstance(v, str) and len(v) <= 64 for v in values))
    require(len(values) == len(set(values)) and (allowed is None or set(values) <= allowed))
    return values


def unpack(raw, root, engine, platform):
    require(len(raw) <= MAX, "ZIP 超过 384 KiB")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        require(len(names) == len(set(names)) and {"manifest.json", "main.py"} <= set(names)
                <= {"manifest.json", "main.py", "config.schema.json", "README.md", "icon.png", "manifest.sig"},
                "ZIP 根目录需要 manifest.json 和 main.py，请检查多余文件或嵌套目录")
        require(sum(i.file_size for i in z.infolist()) <= MAX and all(
            not i.flag_bits & 1 and (i.external_attr >> 28) != 10 for i in z.infolist()))
        files = {n: z.read(n) for n in names}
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
    require(isinstance(m, dict) and ID.fullmatch(m["id"]) and m["api_version"] == 1, "插件 ID 或 API 版本无效")
    require(isinstance(m["name"], str) and 0 < len(m["name"]) <= 50)
    version(m["version"])
    require(version(m.get("min_core_version", "5.30.0")) <= version(engine), "请先升级核心")
    require(platform in strings(m.get("platforms", ["windows", "android"]), {"windows", "android"}), "平台不兼容")
    require(m["scope"] in ("global", "account", "hybrid"))
    require(m.setdefault("mode", "observe") in ("observe", "enhance", "takeover"))
    require(type(m.setdefault("priority", 500)) is int and 1 <= m["priority"] <= 1000)
    require(strings(m["events"], EVENTS), "未订阅事件")
    strings(m.setdefault("permissions", []), PERMS)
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
    m["schema"] = schema
    m["trusted"] = trusted
    m["signed"] = "manifest.sig" in files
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
                instances[key] = ns["handle"]
            result = instances[key](ctx)
            reply = encode(dict(result={} if result is None else result, state=ctx["state"],
                                shared=ctx.get("shared", {})))
            require(len(reply) < 48000)
        except BaseException as exc:
            reply = encode(dict(error=type(exc).__name__[:60]))
        out.write(reply+b"\n")


if __name__ == "__main__":
    worker()
    sys.exit(0)


class Plugins:
    def __init__(self, owner, root=ROOT):
        self.p = owner
        self.root = root / "plugins"
        self.data = root / "plugin-data"
        self.index = self.root / "installed.json"
        self.platform = "android" if os.environ.get("FISH_ANDROID_APP_CODE") or sys.platform.startswith("linux") else "windows"
        self.entries = {}
        self.config = {}
        self.stats = {}
        self.logs = deque(maxlen=200)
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
        if self.index.is_file():
            try:
                self.config = json.loads(self.index.read_bytes())
                require(isinstance(self.config, dict))
                for name, row in self.config.items():
                    try:
                        require(ID.fullmatch(name) and re.fullmatch("[0-9a-f]{64}", row["sha256"]))
                        m = self.inspect(self.path(row).read_bytes())
                        require(m["id"] == name and m["sha256"] == row["sha256"])
                        if not m["trusted"]:
                            row["enabled"] = False
                        self.validate(m, row, False)
                        self.entries[name] = m
                        self.load_state(name)
                    except Exception as e:
                        self.note(name, "加载失败 "+type(e).__name__)
                self.config = {k:self.config[k] for k in self.entries}
                self.reindex()
            except Exception:
                LOG.exception("插件索引不可用，继续运行核心")
                self.config, self.entries, self.subs = {}, {}, {}

    def inspect(self, raw):
        return unpack(raw, self.root, self.p.VERSION, self.platform)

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
        if row["enabled"]:
            require(m["trusted"], "未签名插件需要在设备上核准 SHA-256")
            require(accounts or m["scope"] == "global", "请先选择生效账号")
        require(isinstance(row["overrides"], dict) and set(row["overrides"]) <= set(accounts))
        require(not row["overrides"] or m["scope"] != "global")
        for uid, values in [("", row["settings"]), *row["overrides"].items()]:
            require(isinstance(values, dict))
            for k, v in values.items():
                spec = m["schema"][k]
                require(not uid or spec.get("scope") != "global")
                field(spec, v)

    def reindex(self):
        active = {k for k in self.entries if self.config[k]["enabled"] and k not in self.pending_restart}
        for _ in range(len(active)):
            for k in list(active):
                if (not set(self.entries[k]["requires"]) <= active
                        or any(version(self.entries[d]["version"]) < version(v)
                               for d,v in self.entries[k]["min_versions"].items())):
                    active.discard(k)
        self.subs = {}
        for k in sorted(active, key=lambda i: (-self.config[i]["priority"], self.config[i]["order"], i)):
            for evt in self.entries[k]["events"]:
                self.subs.setdefault(evt, []).append(k)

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

    async def invoke(self, name, event, uid, payload, limit):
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
            account.update({k:s.get(k) for k in ("phase", "cycle", "casts", "stamina", "last_cast_ts", "last_reel_ts")})
            if "read_bag" in perms and isinstance(s.get("items"),list):
                account["items"] = [{k:it.get(k) for k in ("id","name","held")} for it in (s.get("items") or [])[:300] if isinstance(it,dict)]
            if "read_effects" in perms:
                account["wave"] = s.get("rare_effect_layers", 0)
            if "read_stats" in perms:
                from .daily_stats import get_daily_stats
                account["today"] = get_daily_stats().today(uid)
        started = time.monotonic()
        stats = self.stats.setdefault(name, dict(calls=0, errors=0, streak=0, ms=0))
        stats["calls"] += 1
        try:
            msg = dict(instance=[name, uid if scope == "account" else "*"],
                       path=str(self.path(row)), sha256=row["sha256"], context=ctx)
            answer = await asyncio.wait_for(self.rpc(msg), timeout=limit)
            require("error" not in answer, answer.get("error", "执行异常"))
            result = answer["result"]
            require(isinstance(result, dict))
            action = result.get("action", "PASS")
            require(action in ("PASS","MODIFY","HANDLED","BLOCK","DEFER"), "返回值无效")
            if action == "MODIFY" or (action == "HANDLED" and event in ("before_item_plan","before_offering")):
                if event == "before_item_plan":
                    strings(result["items"], set(payload["items"]))
                elif event == "before_offering":
                    require(re.fullmatch(r"[\w ]{1,40}", result["answer"]) and result["answer"].strip())
                else:
                    raise ValueError("此事件不支持修改")
            if event == "before_cast" and action != "PASS":
                require(type(result.get("seconds",5)) is int and 1 <= result.get("seconds",5) <= 300)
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
            stats["streak"] = 0
            if result.get("log"):
                self.note(name, result["log"])
            return result
        except asyncio.CancelledError:
            await self.kill()
            raise
        except Exception as e:
            if not isinstance(e, (ValueError, KeyError, TypeError)) or isinstance(e, json.JSONDecodeError):
                await self.kill()
                if self.started and self.subs:
                    job = asyncio.create_task(self.prepare())
                    self.jobs.add(job)
                    job.add_done_callback(self.jobs.discard)
            stats["errors"] += 1
            stats["streak"] += 1
            self.note(name, event+" "+(str(e)[:60] if type(e) is ValueError else type(e).__name__))
            if stats["streak"] >= 5:
                row["enabled"] = False
                self.reindex()
                self.note(name, "连续异常 5 次，已停用")
                await asyncio.to_thread(save, self.index, encode(self.config))
                if not self.subs:
                    if self.timer:
                        self.timer.cancel()
                        self.timer = None
                    await self.kill()
            return {}
        finally:
            stats["ms"] = round(1000*(time.monotonic()-started), 1)


    async def dispatch(self, event, uid, payload=None, only=None):
        if event not in self.subs:
            return {}
        decision = event in DECISIONS
        end = time.monotonic() + (.2 if decision else 2)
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
                if event == "on_command" and data["command"] not in m["commands"]:
                    continue
                left = end - time.monotonic()
                if left < .01:
                    break
                response = await self.invoke(name, event, uid, data, min(.2 if decision else .6, left))
                if not decision or row["mode"] == "observe" or not row["enabled"]:
                    continue
                permission = {"before_cast":"control_cast", "before_item_plan":"use_item",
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
                if row["mode"] != "takeover" and not (action == "MODIFY" and event in ("before_item_plan","before_offering")):
                    continue
                if event == "before_cast" and action in ("DEFER", "BLOCK", "HANDLED"):
                    sec = response.get("seconds", 5)
                    require(type(sec) is int and 1 <= sec <= 300)
                    return {"delay":sec,"name":name}
                if event in ("before_discard","before_item_use") and action in ("BLOCK","HANDLED"):
                    return {"block":True, "name":name}
                if event == "before_item_plan":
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
            for name in self.subs.get("on_timer", ()):
                if now >= self.timers.get(name, 0):
                    self.timers[name] = now + self.entries[name]["interval"]
                    for uid in self.lifecycle("on_timer", name):
                        self.emit("on_timer", uid, name)
            if "on_online" in self.subs or "on_offline" in self.subs:
                for uid, hub in list(self.p.hubs.items()):
                    online = uid in getattr(hub, "_connections", {})
                    if self.online.get(uid) != online:
                        self.online[uid] = online
                        self.emit("on_online" if online else "on_offline", uid)
            await asyncio.sleep(2)

    async def warm(self):
        if self.subs and not self.proc:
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
        if self.subs:
            job = asyncio.create_task(self.prepare())
            self.jobs.add(job)
            job.add_done_callback(self.jobs.discard)
        for name in self.subs.get("on_start", ()):
            for uid in self.lifecycle("on_start", name):
                self.emit("on_start", uid, name)
        if any(k in self.subs for k in ("on_online","on_offline","on_timer")):
            self.timer = asyncio.create_task(self.periodic())

    async def close(self):
        self.started = False
        if not (self.subs or self.proc or self.jobs or self.timer):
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
        self.timers.clear()
        self.online.clear()
        self.deferred.clear()

    def view(self):
        active = {n for names in self.subs.values() for n in names}
        return dict(accounts=[u for u in self.p._all_uins() if u.isdigit()],
                    plugins=[dict(manifest=m, config=self.config[k], stats=self.stats.get(k, {}),
                                  active=k in active, pending=k in self.pending_restart)
                             for k,m in self.entries.items()],
                    logs=list(self.logs), worker=bool(self.proc and self.proc.returncode is None))

    async def change(self, body):
        async with self.changes:
            return await self._change(body)

    async def _change(self, body):
        action = body["action"]
        name = body.get("id")
        config = deepcopy(self.config)
        entries = self.entries.copy()
        pending = self.pending_restart.copy()
        old = None
        if action in ("inspect","install"):
            raw = base64.b64decode(body["zip"], validate=True)
            m = await asyncio.to_thread(self.inspect, raw)
            name = m["id"]
            if action == "inspect":
                return {"manifest":m, "exists":name in entries}
            require(body.get("confirm") == m["sha256"], "请确认安装包摘要")
            require(len(entries) < 40 or name in entries, "最多安装 40 个插件")
            prev = config.get(name, {})
            if prev:
                old = self.path(prev)
            row = dict(enabled=False, priority=m["priority"], order=prev.get("order",len(entries)),
                       accounts=[], settings={}, overrides={}, mode=m["mode"], sha256=m["sha256"])
            if name in entries and entries[name]["scope"] == m["scope"]:
                for k in ("accounts", "priority", "settings", "overrides"):
                    row[k] = prev[k]
                try:
                    self.validate(m, row, False)
                except (KeyError, TypeError, ValueError):
                    row.update(settings={}, overrides={})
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
                require(set(options) <= {"enabled","priority","accounts","settings","overrides","mode"})
                row.update(options)
                if row["enabled"]:
                    require(body.get("confirm") == row["sha256"], "请确认授权")
                    fresh = await asyncio.to_thread(self.inspect, self.path(row).read_bytes())
                    require(fresh["sha256"] == row["sha256"])
                    entries[name] = m = fresh
                self.validate(m, row)
            else:
                raise ValueError("操作无效")
        active = {k for k in entries if config[k]["enabled"]}
        for k in active:
            meta = entries[k]
            missing = set(meta["requires"]) - active
            require(not missing, "缺少已启用依赖 "+",".join(sorted(missing)))
            for dep, v in meta["min_versions"].items():
                require(version(entries[dep]["version"]) >= version(v), "请先升级依赖 "+dep+" 至 "+v)
            for other in active - {k}:
                if set(config[k]["accounts"]) & set(config[other]["accounts"]):
                    require(not set(meta["commands"]) & set(entries[other]["commands"]), "指令冲突 "+other)
            conflicts = set(meta["conflicts"]) & active
            require(not conflicts, "与已启用插件冲突 "+",".join(sorted(conflicts)))
        checked = set()
        while checked != active:
            ready = {k for k in active - checked if set(entries[k]["requires"]) <= checked}
            require(ready, "插件依赖形成循环")
            checked.update(ready)
        require(len(encode(config)) <= 1024*1024)
        running = self.started
        was = set(n for names in self.subs.values() for n in names)
        changed = was if action == "disable_all" else ({name} if action != "order" else set())
        if running:
            for n in changed & set(self.subs.get("on_stop", ())):
                for uid in self.lifecycle("on_stop", n):
                    await self.dispatch("on_stop", uid, only=n)
        async with self.lock:
            self.generation += 1
            if action != "order":
                self.deferred.clear()
            if self.proc and changed:
                if not active:
                    await self.kill()
                else:
                    try:
                        await asyncio.wait_for(self.rpc({"evict":name}), .3)
                    except Exception:
                        await self.kill()
            await asyncio.to_thread(save, self.index, encode(config))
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
                        (self.data/name/"state.json").unlink(missing_ok=True)
                    except OSError:
                        self.note(name, "数据清理失败")
            if old and (name not in config or self.path(config[name]) != old):
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    self.note(name, "旧插件包清理失败")
            self.note(name or "core", action)
            self.reindex()
            if running:
                await self.warm()
                for n in self.subs.get("on_start", ()):
                    if n in changed or n not in was:
                        for uid in self.lifecycle("on_start", n):
                            self.emit("on_start", uid, n)
                periodic = any(k in self.subs for k in ("on_online","on_offline","on_timer"))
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
            return web.json_response(self.view(), headers={"Cache-Control":"no-store"})
        origin = request.headers.get("Origin")
        if origin and origin != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            data = await request.json()
            require(isinstance(data, dict))
            return web.json_response(await self.change(data))
        except Exception as exc:
            text = str(exc)[:160] if type(exc) is ValueError else "插件包或配置无效，请检查格式、签名和权限"
            return web.json_response({"error": text}, status=400)



OBSERVED = {"record.snapshot":"on_record_update", "wave.change":"on_wave_change",
            "rare.queued":"on_rare", "hold.on":"on_shade_start", "hold.off":"on_shade_end",
            "cast.ack_timeout":"on_cast_timeout", "cast.timeout_reel":"on_cast_timeout"}


class PluginMixin:
    def _log_event(self, text, evt=None, **fields):
        result = super()._log_event(text, evt, **fields)
        p = getattr(self, "plugins", None)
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
            p.emit("on_message", uid, text=text, group=group, sender=sender)
            if (sender == self.game_bot and group == self.group_b and "on_catch" in p.subs
                    and self._all_mentioned(event) == [uid] and re.search(r"成功钓到|钓到了|本次收获", text)):
                p.emit("on_catch", uid)
        except Exception:
            pass
        finally:
            self._UIN.reset(token)

    async def _plugin_command(self, uid, event, group, raw):
        p = self.plugins
        parts = raw.split(maxsplit=1)
        if not any(parts[0] in p.entries[n]["commands"] and p.active(n, uid)
                   for n in p.subs.get("on_command", ())):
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
        result = await p.dispatch("on_command", uid, {"command":parts[0], "args":parts[1][:300] if len(parts)>1 else ""})
        if result.get("reply") and self.enabled and not self.dry_run and self._console_allowed(event):
            reply = " ".join(result["reply"].split()).replace("[", "［")
            end = time.monotonic()+300
            name = result["name"]
            while generation == p.generation and name in p.subs.get("on_command", ()):
                if (not self.enabled or self.dry_run or not self._console_allowed(event)
                        or not p.active(name, uid) or group not in (self.group_a, self.group_b)):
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
        ok = await super().cmd_reel(reason)
        if self.plugins.subs:
            self.plugins.emit("after_reel", self._current_uin(), ok=bool(ok), dry_run=self.dry_run)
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
