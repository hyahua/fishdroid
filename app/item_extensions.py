"""Account-scoped item contracts. Bind after package validation, never edit the installation."""
from __future__ import annotations

import ast
import contextvars
import hashlib
import io
import json
from pathlib import Path
import sys
import time
from types import ModuleType
import zipfile

from . import item_catalog, managed_items

ROOT = Path(__file__).resolve().parents[1]
LEGACY = "better_items"
# Exactly the reviewed, project-signed distribution. A name, local approval, or
# even a new signed release alone must never confer in-process execution.
REVIEWED = "4aeebacff7e00bf5b58488411e705830e37b1cac499466ac3c48df18ed444899"
BOUNDS = dict(reserve=99999, wave=20, energy=99999, daily=99999, cooldown=86400, age=1440)
from .plugin_api4 import CAPABILITIES
REVIEWED_PACKAGES = {
    "9d7230570211f6ebc700ac68e76c1cc44f4b8735077c3c2d2ef62a7ab61134a5",  # 1.4.1
    "a2e47d8dcda3c52e2c2fcc8e0b3d5de27d58eb40a81cfb1268d5dd19117691a1",  # 1.4.0
    REVIEWED,"b21e03314bd1c3e0c5e2bb25e4259cb2fc82c10b96e7010f8125b1ff260d5b83","897e6be71d4dbb44cae8f40416293958acbd6002f071f44b68d12011184f7f6b"}
_VALIDATOR = contextvars.ContextVar("item_validator", default=None)
MODES = {"", "invert", "rotate", "weave", "starhole", "custom"}


def isolate_retired_imports():
    # Older platform overlays can retain imports in messages, records and WebUI.
    # Never import a leftover executable helper, even if the ZIP was removed.
    # Retired file-based hooks can still be referenced by retained platform modules.
    old = ModuleType(__package__ + ".better_wangji")
    old.WJ_CD = "better_wangji_cd"
    old.wangji_on = old.wangji_plan = lambda *args: False
    sys.modules[old.__name__] = old
    setattr(sys.modules[__package__], "better_wangji", old)
    stub = ModuleType(__package__ + "." + LEGACY)
    stub.twin_reply = stub.twin_bag = lambda *args, **kwargs: False
    def enabled(p, uid=None):
        host = getattr(p, "plugins", None)
        return bool(host and hasattr(host, "managed_source") and host.managed_source(uid or p._current_uin()))
    stub.enabled = enabled
    stub.rule = lambda store, *args: store.plugin.plugins.managed_source(args[0]).rule(store, *args)
    def validate_rows(items):
        validator = _VALIDATOR.get()
        if validator is None:
            raise ValueError("道具规则尚未授权")
        validator(items)
    stub.validate_rows = validate_rows
    sys.modules[stub.__name__] = stub
    setattr(sys.modules[__package__], LEGACY, stub)


def resolve_rules(m, settings):
    source = m["item_rules"]
    perms = set(m["permissions"])
    if (m["api_version"] < 4 or m["mode"] != "takeover" or m["scope"] == "global"
            or not {"read_bag", "use_item"} <= perms or m.get("install_patch")
            or tuple(map(int, m.get("min_core_version", "0").split("."))) < (6, 2, 0)
            or not isinstance(source, dict) or not 1 <= len(source) <= 256):
        raise ValueError("道具规则需要 6.2.0 以上、账号授权、接管模式及背包与道具权限")
    result = {}
    for key, spec in source.items():
        if not isinstance(key, str) or not key.isascii() or not key.isdigit() or len(key) > 6:
            raise ValueError("道具编号无效")
        row = item_catalog.get(key)
        if (not row or str(int(key)) != key or key == "104" or row[1] == "charm"
                or (item_catalog.is_bait(key) and "control_bait" not in perms)
                or not isinstance(spec, dict) or not spec or set(spec) - BOUNDS.keys() - {"only", "overflow"}):
            raise ValueError("道具规则的编号、字段或权限不符合要求")
        rule = result[key] = {}
        for field, value in spec.items():
            if isinstance(value, str) and value.startswith("$"):
                value = settings.get(value[1:])
            if field == "overflow":
                valid = type(value) is bool and row[2] == "restore_stamina" and "control_stamina" in perms
            elif field == "only":
                valid = isinstance(value, str) and value in MODES
            else:
                valid = type(value) is int and 0 <= value <= BOUNDS[field]
            if not valid:
                raise ValueError(f"道具 {key} 的 {field} 值或权限无效")
            rule[field] = value
    return result


def legacy_ui(z):
    # Read only the literal JS edits. Never run install.py, its version check,
    # restart logic, file writes, lifecycle code or arbitrary AST expressions.
    tree = ast.parse(z.read("resources/host/install.py"))
    edits = next(f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "changes").body[0].value
    rows = next(v for k, v in zip(edits.keys, edits.values) if k.value == "web/assets/item-list.js")
    assets = ROOT / "web/assets"
    path = assets / "item-list-5238.js"
    if not path.is_file():
        path = assets / "item-list.js"
    text = path.read_text("utf-8-sig")
    controls = z.read("resources/host/controls.js").decode("utf8")
    if controls in text and "better_active" in text:
        return text
    for row in rows.elts:
        old, new, *counts = row.elts
        old = ast.literal_eval(old)
        new = controls + ast.literal_eval(new.right) if isinstance(new, ast.BinOp) else ast.literal_eval(new)
        count = ast.literal_eval(counts[0]) if counts else 1
        if old not in text or (count and text.count(old) != count):
            raise ValueError("道具页面结构有冲突")
        text = text.replace(old, new)
    return text


def bind_legacy(host, m):
    raw = host.path(host.config[LEGACY]).read_bytes()
    if (hashlib.sha256(raw).hexdigest() != m["sha256"] or m["sha256"] not in REVIEWED_PACKAGES
            or not m["signed"] or not m["trusted"]):
        raise ValueError("插件签名或摘要不匹配")
    # Locate capabilities on the running mixins, including versioned cloud imports.
    for method in ("_item_allowed", "_can_auto_use", "_best_stamina_item", "_apply_bag_cds",
                   "cmd_cast", "_tick_one", "_process_received", "_item_extension"):
        if not callable(getattr(host.p, method, None)):
            raise ValueError("缺少本体接口 " + method)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        script = legacy_ui(z)
        rules = ModuleType(__package__ + "._reviewed_rules")
        rules.__package__ = __package__
        source = z.read("main.py") + b"\n\n" + z.read("resources/host/twin.py")
        exec(compile(source, "<reviewed item rules>", "exec", dont_inherit=True), vars(rules))
    return rules, script


def managed(m):
    return m.get("bindings", {}).get("item_rules") == 2


class ItemBindings:
    def __init__(self, *args, **kwargs):
        self.item_sources = {}
        self.item_status = {}
        self.legacy = self.item_script = None
        super().__init__(*args, **kwargs)

    def inspect(self, raw):
        m = super().inspect(raw)
        m.pop("memory_binding", None)
        if m["id"] == LEGACY and m["sha256"] in REVIEWED_PACKAGES and m["signed"]:
            # These labels are presentation metadata. Do not edit the signed ZIP.
            m.pop("compat_error", None)
            m["bindings"]["item_rules"] = 1
            m["memory_binding"] = True
            m["install_patch"] = False
            m["schema"]["install_patch"]["label"] = "自动接入道具规则（无需改写文件）"
            m["schema"]["restore_patch"]["label"] = "暂停接管并恢复内置策略"
        if "item_rules" in m and not managed(m):
            if m.get("compat_error"):
                raise ValueError(m["compat_error"])
            resolve_rules(m, {k:v["default"] for k,v in m["schema"].items()})
        return m

    def validate(self, m, row, editing=True):
        super().validate(m, row, editing)
        if "item_rules" in m and not managed(m):
            base = {k:v["default"] for k,v in m["schema"].items()}
            base.update(row["settings"])
            for overrides in [{}, *row["overrides"].values()]:
                resolve_rules(m, {**base, **overrides})

    def start(self):
        # run.py registers the active accounts after constructing Main.
        self.reindex()
        super().start()

    def reindex(self):
        super().reindex()
        self.item_sources = {}
        self.item_status = {}
        self.legacy = self.item_script = None
        candidates = {}
        active = {n for names in self.subs.values() for n in names}
        for name, m in self.entries.items():
            legacy = m.get("memory_binding")
            if not legacy and "item_rules" not in m:
                continue
            row = self.config[name]
            if name not in active or row["mode"] != "takeover":
                self.item_status[name] = "未接管，使用内置规则"
                continue
            if managed(m) and row["settings"].get("paused"):
                self.item_status[name] = "已暂停，使用内置规则"
                continue
            if legacy and (row["settings"].get("restore_patch") or not row["settings"].get("install_patch", True)):
                self.item_status[name] = "已暂停，使用内置规则"
                continue
            try:
                accounts = [uid for uid in row["accounts"] if self.active(name, uid) and self.authorized_a(name, uid)]
                if not accounts:
                    self.item_status[name] = "等待账号及群 A 授权"
                    continue
                if legacy:
                    self.legacy, self.item_script = bind_legacy(self, m)
                for uid in accounts:
                    if managed(m):
                        rules = managed_items
                    else:
                        rules = None if legacy else resolve_rules(m, self.options(name, uid))
                    candidates.setdefault(uid, []).append((name, rules))
                self.item_status[name] = "已接入本体道具接口"
            except Exception as exc:
                error = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                self.item_status[name] = "兼容检查失败，已回退内置策略 · " + error[:90]
                self.note(name, self.item_status[name])
        for uid, owners in candidates.items():
            if len(owners) == 1:
                self.item_sources[uid] = owners[0]
            else:
                for name, _ in owners:
                    self.item_status[name] = "道具规则接管冲突，重叠账号已回退内置策略"
                    self.note(name, self.item_status[name])

    def authorized_a(self, name, uid):
        group = str(self.p._acc_get_for(uid, "group_a", "") or "")
        return bool(group and self.permitted(name, uid, group))

    def item_source(self, uid):
        name, rules = self.item_sources.get(uid, ("", None))
        if (name and self.live(name, self.generation) and self.active(name, uid)
                and self.authorized_a(name, uid) and self.config[name]["mode"] == "takeover"):
            return self.legacy if rules is None else rules
        return None

    def managed_source(self, uid):
        if uid == "*":
            sources = [self.item_source(u) for u in self.item_sources]
            if managed_items in sources:
                return managed_items
            return next((src for src in sources if isinstance(src, ModuleType)), None)
        src = self.item_source(uid)
        return src if isinstance(src, ModuleType) else None

    def validate_item_changes(self, uid, items):
        source = self.managed_source(uid)
        if source is managed_items:
            source.validate_rows(items, managed_items.predicates(self, uid), bool(managed_items.toolbar(self, uid)))
        elif source:
            source.validate_rows(items)
        else:
            raise ValueError("账号未接管")

    def legacy_active(self, uid):
        if uid == "*":
            return any(self.legacy_active(u) for u in self.item_sources)
        return self.legacy is not None and self.item_source(uid) is self.legacy

    def view(self):
        result = super().view()
        for row in result["plugins"]:
            name = row["manifest"]["id"]
            if name in self.item_status:
                row["item_status"] = self.item_status[name]
        result["item_api"] = {"version": 2, "fields": [*BOUNDS, "only", "overflow"],
                              "mode_options": sorted(managed_items.OPTIONS)}
        result["capabilities"] = dict(CAPABILITIES)
        return result

    async def invoke(self, name, event, uid, payload, limit, media=None, **kwargs):
        manifest = self.entries[name]
        if managed(manifest) and event == "on_panel":
            payload = managed_items.panel(self.p, uid) if self.item_sources.get(uid, ("",))[0] == name else {}
        if event == "before_item_plan" and managed(manifest):
            if not self.item_source(uid) or self.item_sources.get(uid, ("",))[0] != name:
                return {}
            token = self.p._UIN.set(uid)
            try:
                from .item_policy import UI_ITEM_IDS
                from .item_catalog import name_of
                active = [str(i) for i in UI_ITEM_IDS if self.p._is_active_now({"id":i, "name":name_of(i)})]
                payload = dict(payload, item_owner=True, active_items=active,
                               linked_cast=bool(self.p._item_hook("twin_on")))
            finally:
                self.p._UIN.reset(token)
        if manifest.get("memory_binding"):
            if event == "on_start" or not self.legacy_active(uid):
                self.cards[name] = self.item_status.get(name, "未接管")
                return {}
            if event == "on_panel":
                payload = self.legacy.panel(self.p, uid)
        item_event = (event in ("before_item_plan", "before_bait_plan", "before_item_use")
                      or event == "on_decide" and payload.get("feature") in ("item", "use", "bait", "stamina"))
        if uid and item_event and "item_rules" in manifest and self.item_source(uid) is None:
            return {}
        if (uid and item_event and "item_context" in (manifest.get("requires_capabilities") or {})
                and self.authorized_a(name, uid)):
            state = self.p._accounts.get(uid, {})
            used = state.get("usage_524", {})
            token = self.p._UIN.set(uid)
            try:
                snapshot = dict(version=1, mode=self.p.fishing_mode(), bag_ts=state.get("last_bag_ts", 0),
                                overflow_used=bool(state.get("stamina_overflow_used")),
                                usage={str(k):{f:row.get(f) for f in ("last","day","count","blocked_until")}
                                       for k,row in used.items() if isinstance(row, dict) and str(k).isdigit()})
                if manifest["requires_capabilities"]["item_context"] >= 2:
                    snapshot.update(version=2, stage=managed_items.current_stage(self.p, snapshot["mode"]),
                                    batch=self.p._batch_info())
                payload = dict(payload, item_context=snapshot)
            finally:
                self.p._UIN.reset(token)
        return await super().invoke(name, event, uid, payload, limit, media, **kwargs)

    def fail_items(self, uid, exc):
        name, _ = self.item_sources.pop(uid, ("", None))
        if name:
            self.item_status[name] = "道具规则异常，当前账号已回退内置策略 · " + type(exc).__name__
            self.note(name, self.item_status[name])

    def bind_items_ui(self, app):
        from aiohttp import web
        from .webui.common import _check_token
        from .item_policy import get_item_policy

        @web.middleware
        async def item_ui(request, handler):
            if (request.path == "/assets/item-list.js" and request.method in ("GET", "HEAD")
                    and self.managed_source("*") is managed_items):
                return web.FileResponse(ROOT / "web/assets/managed-items.js",
                                        headers={"Cache-Control": "no-store"})
            if request.path == "/assets/item-list.js" and request.method in ("GET", "HEAD") and self.item_script and self.legacy_active("*"):
                return web.Response(text=self.item_script, content_type="application/javascript",
                                    headers={"Cache-Control":"no-store"})
            if request.path != "/api/items" or not _check_token(self.p, request):
                return await handler(request)
            if request.method == "POST":
                try:
                    body = await request.json()
                except Exception:
                    return await handler(request)
                if isinstance(body, dict) and isinstance(body.get("items"), dict):
                    items = body["items"]
                    if any(isinstance(v, dict) and "better" in v for v in items.values()):
                        uid = "*" if body.get("scope") == "default" else str(body.get("uin") or self.p._default_uin or "")
                        source = self.managed_source(uid)
                        if not source or (uid == "*" and body.get("scope") != "default"):
                            return web.json_response(dict(ok=False, error="此账号未接管，请刷新页面"), status=409)
                        try:
                            self.validate_item_changes(uid, items)
                        except (ValueError, TypeError, KeyError):
                            return web.json_response(dict(ok=False, error="道具规则无效或含失效的模式，请刷新后重新选择"), status=400)
            scope_uid = "*"
            if request.method == "POST" and isinstance(body, dict) and body.get("scope") != "default":
                scope_uid = str(body.get("uin") or self.p._default_uin or "")
            marker = _VALIDATOR.set(lambda rows: self.validate_item_changes(scope_uid, rows))
            try:
                response = await handler(request)
            finally:
                _VALIDATOR.reset(marker)
            if request.method == "GET" and response.status == 200:
                data = json.loads(response.body)
                uid = "*" if data["scope"] == "default" else data["uin"]
                source = self.managed_source(uid)
                if source:
                    store = get_item_policy(self.p)
                    for row in data["items"]:
                        key = str(row["id"])
                        row.update(better=source.rule(store, uid, key), baseBetter=source.rule(store, "*", key),
                                   ownBetter=uid != "*" and "better" in store._account_items(uid).get(key, {}))
                    if source is managed_items:
                        data["mode_options"] = managed_items.catalog(self, uid)
                        data["reserve_actions"] = managed_items.toolbar(self, uid)
                        if uid != "*":
                            data["inventory"] = managed_items.inventory(getattr(self.p, "_accounts", {}).get(uid, {}))
                    data["better_active"] = True
                    response.text = json.dumps(data, ensure_ascii=False)
            return response
        app.middlewares.append(item_ui)


class ItemExtensionMixin:
    async def _handle_shortage(self, info):
        if self._item_hook("wangji_on"):
            self._state["better_wangji_cd"] = 0
        return await super()._handle_shortage(info)

    def _has_usable_stamina_items(self):
        return super()._has_usable_stamina_items() or bool(
            self._item_hook("wangji_on") and self._item_hook("wangji_available")
            and self._item_hook("karma_ready"))

    def _schedule_next_cast(self, rec, cast_now=False, action=None, respect_stamina=False):
        result = super()._schedule_next_cast(rec, cast_now, action, respect_stamina)
        if respect_stamina and not cast_now and not self._state.get("refresh_stage"):
            self._item_hook("wangji_plan")
        return result

    def _item_extension(self):
        host = getattr(self, "plugins", None)
        return host.item_source(self._current_uin()) if getattr(host, "item_sources", None) else None

    def _item_hook(self, method, *args, default=None):
        extension = self._item_extension()
        if isinstance(extension, ModuleType):
            try:
                handler = getattr(extension, method, None)
                if handler is None and method.startswith("wangji_"):
                    return default
                return handler(self, *args)
            except Exception as exc:
                self.plugins.fail_items(self._current_uin(), exc)
        return default

    def _missing_item_mode(self, iid):
        # A removed option must not silently become unrestricted on pause or rollback.
        if str(iid) == "104" or self._item_extension() is managed_items:
            return False
        from .item_policy import get_item_policy
        store, uid, key = get_item_policy(self), self._current_uin(), str(iid)
        local = store._account_items(uid).get(key, {})
        row = local.get("better", store.default_items().get(key, {}).get("better"))
        return isinstance(row, dict) and not managed_items.valid_modes(row.get("only", ""))

    def _extension_allowed(self, iid, usage, now):
        if str(iid) == "104":
            # The dedicated cleanse switch owns 104. Only the stock floor applies.
            reserve = managed_items.discard_reserve(self, iid)
            if reserve:
                held = (self._find_item("104") or {}).get("held")
                if type(held) is not int or held <= reserve:
                    return False
            return None
        source = self._item_extension()
        if isinstance(source, ModuleType):
            return self._item_hook("allowed", iid, usage, now)
        rule = source and source.get(str(iid))
        if not rule:
            return None
        if rule.get("only") and self.fishing_mode() != rule["only"]:
            return False
        if any(rule.get(k) for k in BOUNDS):
            held = (self._find_item(str(iid)) or {}).get("held")
            if (type(held) is not int or held <= rule.get("reserve", 0)
                    or not 0 <= now - (self._state.get("last_bag_ts") or 0) <= (rule.get("age") or 60)*60
                    or (self._state.get("rare_effect_layers") or 0) < rule.get("wave", 0)
                    or now - usage.get("last", 0) < rule.get("cooldown", 0)
                    or (rule.get("daily") and usage.get("day") == time.strftime("%Y-%m-%d")
                        and usage.get("count", 0) >= rule["daily"])):
                return False
            if rule.get("energy"):
                stamina = self._estimated_stamina()
                if stamina is None or stamina > rule["energy"]:
                    return False
        # Declarative restrictions supplement the local policy. Never lift a local block.
        return None

    def _extension_overflow(self, iid):
        source = self._item_extension()
        if isinstance(source, dict):
            return source.get(str(iid), {}).get("overflow")
        return self._item_hook("allows_overflow", iid) if source else None

    def _apply_bag_cds(self, cds):
        super()._apply_bag_cds(cds)
        self._item_hook("twin_bag", cds)
