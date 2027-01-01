"""Version 4 contract. Plugins supply decisions, the host owns delivery and receipts."""
import asyncio
import contextvars
import math
import json
import io
import re
import time
from copy import deepcopy

EVENTS = {"on_action","on_query","on_decide","on_recovery","on_raw_message"}
PERMS = {"query_identity","query_record","query_bag","write_settings","control_reel","control_mode",
         "control_bite","control_recovery","control_command","read_raw","control_account","control_stamina","control_shade","read_policy","write_policy","notify"}
POLICIES = {"item_use_enabled","item_discard_enabled","bait_dual_enabled","offering_skip_shade","offering_stats_enabled"}
FEATURES = {"account":"账号运行计划","stamina":"体力恢复","shade":"幽影等待","reel":"收竿策略","mode":"钓鱼模式","bite":"咬钩识别","recovery":"超时恢复",
            "command":"指令接管","item":"道具计划","bait":"鱼饵计划","offering":"献祭选择",
            "discard":"丢弃判断","use":"道具使用","cast":"抛竿时机"}
HOOKS = {"before_item_plan":"item","before_bait_plan":"bait","before_offering":"offering",
         "before_discard":"discard","before_item_use":"use","before_cast":"cast"}
RIGHTS = dict(item="use_item",bait="control_bait",offering="control_offering",
              discard="control_discard",use="use_item",cast="control_cast")
QUERIES = {"identity":"我是谁","record":"钓鱼记录","bag":"背包"}
MODES = {"invert","rotate","weave","custom","starhole"}
KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")
PLAN = contextvars.ContextVar("plugin_plan",default=None)
REEL = contextvars.ContextVar("plugin_reel",default=None)


def check(ok, message="插件扩展声明无效"):
    if not ok:
        raise ValueError(message)


# Plugin-local, bounded queries. No evaluation of Python or object attributes in the host.
ACCOUNT_FIELDS = ("phase", "cycle", "casts", "stamina", "last_cast_ts", "last_reel_ts")
IMAGE_EVENTS = {"on_image", "on_ocr"}
_MISSING = object()


def validate_sharing(m):
    for field in ("api_exports", "api_imports"):
        if field not in m:
            continue
        bindings = m[field]
        check(m["api_version"] >= 4 and "bus" in m["permissions"] and isinstance(bindings, dict)
              and 1 <= len(bindings) <= 16, "自定义接口共享需要 API 4 和 bus 权限")
        for key, spec in bindings.items():
            check(KEY.fullmatch(key) and isinstance(spec, dict))
            if field == "api_exports":
                check(set(spec) == {"ttl", "to"} and type(spec["ttl"]) is int and 1 <= spec["ttl"] <= 3600)
                peers = spec["to"]
                check(isinstance(peers, list) and 1 <= len(peers) <= 16 and
                      all(isinstance(n, str) and KEY.fullmatch(n) and n != m["id"] for n in peers))
            else:
                check(set(spec) == {"plugin", "key"} and spec["plugin"] in m["requires"]
                      and isinstance(spec["key"], str) and KEY.fullmatch(spec["key"]))


def validate_custom_api(m):
    rules = m["custom_api"]
    check(m["api_version"] >= 4 and isinstance(rules, dict) and 0 < len(rules) <= 16,
          "custom_api 需要 API 4，支持 1 到 16 个定义")

    def field(path, event):
        check(isinstance(path, str) and re.fullmatch(r"[a-z_]+\.[A-Za-z0-9_]{1,64}", path),
              "自定义 API 字段路径无效")
        scope, key = path.split(".")
        allowed = {
            "account": ACCOUNT_FIELDS,
            "settings": m["schema"],
            "imports": m.get("api_imports", {}),
            "meta": {"group_a", "group_b", "reel_to_cast"},
        }
        if scope == "data":
            if event == "before_image":
                check(key in ("timestamp", "group", "mentioned"))
        else:
            check(key in allowed.get(scope, ()), "自定义 API 字段未开放")

    for name, spec in rules.items():
        check(KEY.fullmatch(name) and isinstance(spec, dict))
        check(set(spec) <= {"event", "all", "any", "filter"} and ("all" in spec) != ("any" in spec))
        event = spec.get("event")
        check(isinstance(event, str) and (event in m["events"] or
              (event == "before_image" and IMAGE_EVENTS.intersection(m["events"]))),
              "自定义 API 只能绑定已订阅的事件")
        check(type(spec.get("filter", False)) is bool)
        conditions = spec.get("all", spec.get("any"))
        check(isinstance(conditions, list) and 1 <= len(conditions) <= 8)
        for condition in conditions:
            check(isinstance(condition, list) and len(condition) == 3)
            left, op, right = condition
            field(left, event)
            check(op in ("eq", "ne", "gt", "ge", "lt", "le", "contains"))
            if isinstance(right, dict):
                check(set(right) == {"ref"})
                field(right["ref"], event)
            else:
                check(type(right) in (bool, int, float, str) and len(str(right)) <= 160)
                check(not isinstance(right, float) or math.isfinite(right))


def matches(left, op, right):
    if left is _MISSING or right is _MISSING or left is None or right is None:
        return False
    if op == "contains":
        return isinstance(left, str) and isinstance(right, str) and right in left
    numeric = type(left) in (int, float) and type(right) in (int, float)
    if not numeric and not (type(left) is type(right) and type(left) in (bool, str)):
        return False
    if op == "eq":
        return left == right
    if op == "ne":
        return left != right
    if not numeric:
        return False
    return {"gt": left > right, "ge": left >= right, "lt": left < right, "le": left <= right}[op]


def reel_window(state, group, stamp):
    try:
        reel = float(state.get("last_reel_ts") or 0)
        cast = float(state.get("last_cast_ts") or 0)
        return bool(group and state.get("last_reel_group") == group and reel > cast
                    and stamp and 0 < int(reel) <= stamp <= time.time()+1)
    except (TypeError, ValueError, OverflowError):
        return False


def custom_results(host, name, event, uid, data, settings, imports=None):
    """Evaluate only the plugin's own bindings. None suppresses this subscriber only."""
    results = {}
    rules = host.entries[name].get("custom_api", {})
    if not rules:
        return results
    state = host.p._accounts.get(uid, {}) if uid else {}
    if imports is None:
        imports = host.api_inputs(name, uid, data)
    group = str(data.get("group") or "")
    def read(path):
        scope, key = path.split(".")
        if scope == "meta":
            if not uid or not group:
                return _MISSING
            if key == "reel_to_cast":
                stamp = data.get("timestamp") if event == "before_image" else time.time()
                return reel_window(state, group, stamp)
            return group == str(host.p._acc_get_for(uid, key, ""))
        return {"account":state, "settings":settings, "data":data, "imports":imports}[scope].get(key, _MISSING)

    for key, rule in rules.items():
        if rule["event"] != event:
            continue
        conditions = rule.get("all", rule.get("any"))
        combine = all if "all" in rule else any
        results[key] = combine(matches(read(left), op, read(right["ref"]) if isinstance(right, dict)
                                       else right) for left, op, right in conditions)
        if rule.get("filter") and not results[key]:
            return None
    return results



# Scalar definitions operate only on already-authorized event snapshots.
CAPABILITIES = {"supersedes":1, "account_task":1, "receipt_state":1, "snapshot_scheduler":1, "host_bindings":1, "query_identity":1,"item_rules":2, "item_mode_options":1, "item_reserve":1, "item_inventory":1, "item_context":2, "custom_api":1, "api_sharing":1,
                "image_filter":1, "threshold_fallback":1, "group_reply_v2":2,
                "report_targets_v3":3, "encounters":1, "group_switch":1, "shop_plan":1,
                "api_definitions":1, "api_providers":1, "plugin_ui":1}
_ARITY = {"coalesce":(1,8), "sum":(1,8), "min":(1,8), "max":(1,8),
          "sub":(2,2), "mul":(2,2), "div":(2,2), "count":(1,1), "choose":(3,3),
          "eq":(2,2), "gt":(2,2), "ge":(2,2), "contains":(2,2)}

def validate_definitions(m):
    defs = m.get("api_definitions", {})
    if "api_definitions" not in m:
        return
    check(m["api_version"] >= 4 and isinstance(defs, dict) and 1 <= len(defs) <= 24)
    prior = set(m.get("custom_api", {}))
    for key, spec in defs.items():
        check(KEY.fullmatch(key) and key not in prior and key not in CAPABILITIES
              and isinstance(spec, dict) and set(spec) == {"event","op","args","version"})
        check(spec["event"] in m["events"] and type(spec["version"]) is int and 1 <= spec["version"] <= 99)
        check(isinstance(spec["op"],str) and spec["op"] in _ARITY)
        lo, hi = _ARITY[spec["op"]]
        check(isinstance(spec["args"],list) and lo <= len(spec["args"]) <= hi)
        for val in spec["args"]:
            if not isinstance(val, dict):
                check(type(val) in (bool,int,float,str) and len(str(val)) <= 160
                      and (not isinstance(val,float) or math.isfinite(val)))
                continue
            check(set(val)=={"ref"} and isinstance(val["ref"],str))
            path = val["ref"].split(".")
            check(2 <= len(path) <= 6 and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_]{0,63}",p) for p in path))
            scope, field = path[:2]
            check(scope in ("data","settings","account","imports","api"))
            if scope == "settings":
                check(field in m["schema"])
            if scope == "imports":
                check(field in m.get("api_imports",{}))
            if scope == "api":
                check(field in prior and defs.get(field,m.get("custom_api",{}).get(field))["event"] == spec["event"])
            if scope == "account" and field not in ACCOUNT_FIELDS:
                need = {"items":"read_bag","wave":"read_effects","today":"read_stats","policy":"read_policy"}.get(field)
                check(need and need in m["permissions"])
        prior.add(key)

def _scalar(value):
    if isinstance(value,str) and len(value) <= 1024 or type(value) is bool:
        return value
    if type(value) in (float,int) and abs(value) <= 1e15:
        return value
    return None

def _compute(op, args):
    if op == "count":
        return len(args[0]) if isinstance(args[0], (str,list,dict)) else None
    a = [_scalar(v) for v in args]
    if op == "coalesce":
        return next((v for v in a if v is not None), None)
    if op == "choose":
        return (a[1] if a[0] else a[2]) if type(a[0]) is bool else None
    if op in ("eq","ge","gt","contains"):
        return matches(a[0],op,a[1])
    if not all(type(v) in (int,float) for v in a):
        return None
    if op in ("min","max","sum"):
        return _scalar({"min":min,"max":max,"sum":sum}[op](a))
    if op == "div":
        return _scalar(a[0]/a[1]) if a[1] else None
    return _scalar(a[0]-a[1] if op=="sub" else a[0]*a[1])

def resolve_definitions(m, ctx):
    if not m.get("api_definitions"):
        return
    def resolve(arg):
        if not isinstance(arg,dict):
            return arg
        value = ctx
        for field in arg["ref"].split("."):
            if isinstance(value,dict):
                value = value.get(field)
            elif isinstance(value,list) and field.isdigit() and int(field)<len(value):
                value = value[int(field)]
            else:
                return None
        return value
    versions = ctx.setdefault("api_versions",{})
    values = ctx.setdefault("api",{})
    for key,spec in m["api_definitions"].items():
        if spec["event"] == ctx["event"]:
            values[key] = _compute(spec["op"], [resolve(arg) for arg in spec["args"]])
            versions[key] = spec["version"]
            if key not in ctx["capabilities"]:
                ctx["capabilities"].append(key)



def switch_clock():
    now = time.time()+28800
    return time.strftime("%Y%m%d",time.gmtime(now)), now % 86400

def choose_group(scores, previous):
    if not isinstance(scores,dict):
        return None
    valid = {g:v for g,v in scores.items() if isinstance(g,str) and re.fullmatch(r"[1-9][0-9]{4,11}",g)
             and isinstance(v,list) and len(v)==2 and isinstance(v[0],str) and type(v[1]) is int and 0<v[1]<=99}
    return max(valid, default=None, key=lambda g:(valid[g][0]=="宝涡",valid[g][1],g==previous,-int(g)))

def validate_ui(m):
    """Declarative presentation only. Actions still use the normal host checks."""
    if "ui" not in m:
        return
    ui = m["ui"]
    check(m["api_version"] >= 4 and isinstance(ui, dict) and type(ui.get("version")) is int
          and ui["version"] == 1 and set(ui) <= {"version","description","fields","groups","quick"})
    schema = m["schema"]
    def text(v, limit=48):
        check(isinstance(v,str) and 0 < len(v.strip()) <= limit)
    if "description" in ui:
        text(ui["description"],160)
    fields = ui.get("fields",{})
    check(isinstance(fields,dict))
    kinds = {"time":"string","hour":"integer","account":"string","items":"string","style":"select"}
    for key, layout in fields.items():
        check(key in schema and isinstance(layout,dict)
              and set(layout) <= {"label","hint","control","when"})
        if "label" in layout:
            text(layout["label"])
        if "hint" in layout:
            text(layout["hint"],160)
        if "control" in layout:
            kind = layout["control"]
            check(isinstance(kind,str) and kinds.get(kind)==schema[key]["type"])
            if kind=="hour":
                check(schema[key].get("min")==0 and schema[key].get("max")==23)
        if "when" in layout:
            cond = layout["when"]
            check(isinstance(cond,dict) and set(cond)=={"key","equals"} and
                  isinstance(cond["key"],str) and cond["key"] in schema and cond["key"]!=key)
            other = schema[cond["key"]]
            value = cond["equals"]
            check(type(value) is type(other["default"]) and
                  (other["type"]!="select" or value in other["options"]))
    groups = ui.get("groups",[])
    check(isinstance(groups,list) and len(groups)<=12)
    seen = set()
    for g in groups:
        check(isinstance(g,dict) and set(g)<={"title","fields","advanced"}
              and type(g.get("advanced",False)) is bool)
        text(g.get("title"))
        check(isinstance(g.get("fields"),list) and g["fields"])
        for k in g["fields"]:
            check(isinstance(k,str) and k in schema and k not in seen)
            seen.add(k)
    quick = ui.get("quick",[])
    check(isinstance(quick,list) and len(quick)<=6)
    seen.clear()
    for k in quick:
        check(isinstance(k,str) and k not in seen and (k in m.get("actions",{}) or
              (k=="$panel" and "panel" in m["permissions"]) or
              (k=="$page" and "custom_page" in m["permissions"])))
        seen.add(k)


def panel_ui(m, payload):
    check(m["api_version"]>=4 and "panel" in m["permissions"] and isinstance(payload,dict)
          and set(payload)<={"stats","chart","progress"}, "插件面板格式或权限无效")
    for key, limit in (("stats",6),("chart",16)):
        rows=payload.get(key,[])
        check(isinstance(rows,list) and len(rows)<=limit)
        for r in rows:
            check(isinstance(r,dict) and set(r)=={"label","value"} and isinstance(r["label"],str)
                  and 0<len(r["label"])<=40)
            val=r["value"]
            check((type(val) in (int,float) and abs(val)<=1e12) or
                  (key=="stats" and isinstance(val,str) and len(val)<=48))
    if "progress" in payload:
        n=payload["progress"]
        check(type(n) in (int,float) and 0<=n<=100)
    return deepcopy(payload)



def register_bindings(m):
    """Capabilities express requirements. Bindings describe executable, validated hooks."""
    for k in ("memory_binding","integrated","compat_error","report_bridge","pond_bridge","pond_ui"):
        m.pop(k, None)
    native = {}
    if m.get("api_version",0) >= 4:
        if "item_rules" in m:
            rule = m["item_rules"]
            rev = m.get("requires_capabilities", {}).get("item_rules", 1)
            if isinstance(rule, dict) and "version" in rule:
                expected = {"version": 2, "source": "item_policy", "restore": "smallest_first",
                            "followups": ["guiyuan_twin", "wangji_weave_twin"]}
                if "reserve_actions" in rule:
                    from .managed_items import validate_toolbar
                    check(m["requires_capabilities"].get("item_reserve") == 1, "请声明 item_reserve 1")
                    validate_toolbar(rule["reserve_actions"])
                    expected["reserve_actions"] = rule["reserve_actions"]
                if "mode_options" in rule:
                    from .managed_items import compile_options
                    check(m["requires_capabilities"].get("item_mode_options") == 1,
                          "自定义模式需要声明 item_mode_options 1")
                    compile_options(rule["mode_options"])
                    expected["mode_options"] = rule["mode_options"]
                check(m["api_version"] == 5 and rev == 2 and type(rule["version"]) is int
                      and rule == expected and isinstance(m.get("host_bindings"), dict)
                      and m["host_bindings"].get("item_rules") == 2
                      and m["scope"] == "account" and m["mode"] == "takeover"
                      and not m.get("install_patch") and "on_panel" in m["events"]
                      and {"panel", "read_bag", "use_item", "control_bait",
                           "control_stamina", "control_cast"} <= set(m["permissions"]),
                      "道具管理需要完整的 item_rules v2 声明及接管权限")
                pause = m["schema"].get("paused")
                check(not pause or (pause["type"] == "boolean" and pause.get("scope") == "global"))
                native["item_rules"] = 2
            else:
                check(rev == 1, "道具规则版本与声明不符")
                native["item_rules"] = 1
        if "item_reserve" in m.get("requires_capabilities", {}):
            check(native.get("item_rules") == 2 and "reserve_actions" in m["item_rules"],
                  "批量保留仅支持道具接管插件")
        if "item_mode_options" in m.get("requires_capabilities", {}):
            check(native.get("item_rules") == 2 and "mode_options" in m["item_rules"],
                  "模式选项只允许由道具接管插件声明")
        for spec in m.get("providers", {}).values():
            native["provider." + spec["feature"]] = 1
        for event in m["events"]:
            native["event." + event] = 1
        if m["api_version"]==5:
            for key, spec in m.get("services",{}).items():
                native["service."+key]=spec["version"]
            for key in m.get("flows",{}):
                native["flow."+key]=1
        for key, spec in m.get("api_providers", {}).items():
            native["api." + key] = spec["version"]
    if "host_bindings" in m:
        required = m["host_bindings"]
        check(m.get("api_version",0)>=4 and isinstance(required,dict) and 0<len(required)<=64,
              "host_bindings 需要 API 4 和非空接口版本表")
        check(m.get("requires_capabilities",{}).get("host_bindings")==1,
              "请声明 requires_capabilities.host_bindings 为 1")
        for key, rev in required.items():
            check(type(rev) is int and 1<=rev<=native.get(key,0),
                  "缺少对应声明或功能版本不兼容 · "+key[:60])
    m["bindings"] = native


def validate_manifest(m):
    validate_definitions(m)
    if "group_reply_setting" in m:
        key = m["group_reply_setting"]
        check(m["api_version"]>=4 and "reply" in m["permissions"] and "on_command" in m["events"]
              and isinstance(key,str) and m["schema"].get(key,{}).get("type")=="boolean"
              and m["schema"][key]["default"] is False)

    validate_sharing(m)
    if "custom_api" in m:
        validate_custom_api(m)
    if m["api_version"] < 4:
        m.pop("actions",None)
        m.pop("providers",None)
        return
    perms = set(m["permissions"])
    events = set(m["events"])
    if "on_raw_message" in events:
        check({"read_raw","read_messages"} <= perms)
    if m.get("navigation"):
        check("custom_page" in perms and clean_text(m["navigation"],12))
    if m.get("ocr_region") is not None:
        box=m["ocr_region"]
        check("shared_ocr" in perms and isinstance(box,list) and len(box)==4)
        check(all(type(v) in (float,int) and 0<=v<=1 for v in box) and box[0]<box[2] and box[1]<box[3])
    for field in ("actions","providers"):
        specs = m.setdefault(field,{})
        check(isinstance(specs,dict) and len(specs)<=20)
        for key,spec in specs.items():
            check(KEY.fullmatch(key) and isinstance(spec,dict))
            check(isinstance(spec.get("label"),str) and 0<len(spec["label"].strip())<=36)
            if field=="actions":
                check("on_action" in events and "panel" in perms and m["mode"]!="observe")
                if spec.get("policy"):
                    check(spec["policy"] in POLICIES and "write_policy" in perms and spec.get("scope")=="account")
                if spec.get("hint"):
                    check(clean_text(spec["hint"],150))
                query = spec.get("query")
                if query:
                    check(query in QUERIES and "query_"+query in perms and "on_query" in events)
                    check(m["scope"]=="hybrid")
                    if query == "identity":
                        needs = m.get("requires_capabilities")
                        check(isinstance(needs,dict) and needs.get("query_identity")==1,
                              "文字身份查询需要声明 query_identity 能力版本 1")
                    else:
                        check({"read_images","shared_ocr"}<=perms)
                keys = spec.get("write",[])
                check(isinstance(keys,list) and all(k in m["schema"] and
                      m["schema"][k].get("scope")!="global" for k in keys))
                check(not keys or ("write_settings" in perms and m["scope"]!="global"))
                check(spec.get("scope","accounts") in ("account","accounts"))
            else:
                f=spec.get("feature")
                check(f in FEATURES and m["mode"]=="takeover" and "on_decide" in events)
                check(RIGHTS.get(f,"control_"+f) in perms,"接管权限不完整")
                check(not spec.get("replaces") or spec["replaces"] in MODES)
                if f in ("bite","command","shade"):
                    check("read_messages" in perms)
                if f=="command":
                    commands=spec.get("commands")
                    check(isinstance(commands,list) and 0<len(commands)<=20 and "reply" in perms
                          and all(re.fullmatch(r"/?[\w-]{1,30}",c) for c in commands))


def clean_text(text,limit):
    return isinstance(text,str) and 0<len(text.strip())<=limit and not re.search(r"[\x00-\x1f\[\]]",text)


def validate_decision(data,result):
    feature=data["feature"]
    if result.get("action","PASS")=="PASS":
        return
    check(result.get("action")=="HANDLED","接管结果需要 HANDLED 或 PASS")
    allowed = {
        "account":{"pause"}, "shade":{"seconds"}, "stamina":{"item"},
        "reel":{"text","delay_ms","retry_seconds"}, "bite":{"bite"},
        "mode":{"mode","command","interval","cost","wait_bite"} if result.get("mode","custom")=="custom" else {"mode"},
        "recovery":{"ack_timeout","bite_timeout"}, "command":{"reply"},
        "item":{"items"}, "bait":{"items"}, "offering":{"answer"},
        "discard":{"block"}, "use":{"block"}, "cast":{"delay"},
    }
    check(set(result)<=allowed[feature]|{"action","log","panel","widget","notify"},"接管结果含未授权字段")
    if feature=="account":
        check(type(result.get("pause")) is bool)
    elif feature=="shade":
        check(type(result.get("seconds")) is int and 1<=result["seconds"]<=300)
    elif feature=="stamina":
        check(result.get("item") in data["candidates"] or result.get("item")=="skip")
    elif feature=="reel":
        check(clean_text(result.get("text","收竿"),40))
        check(type(result.get("delay_ms",0)) is int and 0<=result.get("delay_ms",0)<=2000)
        check(type(result.get("retry_seconds",5)) is int and 2<=result.get("retry_seconds",5)<=60)
    elif feature=="mode":
        check(result.get("mode","custom") in MODES)
        if result.get("mode","custom")=="custom":
            check(clean_text(result.get("command"),100) and result["command"].startswith("抛竿"))
            check(type(result.get("interval",300)) is int and 1<=result.get("interval",300)<=86400)
            check(type(result.get("cost",0)) is int and 0<=result.get("cost",0)<=10000)
            check(type(result.get("wait_bite",True)) is bool)
    elif feature=="bite":
        check(type(result.get("bite")) is bool)
    elif feature=="recovery":
        for key in ("ack_timeout","bite_timeout"):
            check(type(result.get(key,120)) is int and 10<=result.get(key,120)<=900)
    elif feature=="command":
        check(clean_text(result.get("reply"),500))
    elif feature in ("item","bait"):
        items=result.get("items")
        check(isinstance(items,list) and len(items)==len(set(items)) and set(items)<=set(data["items"]))
    elif feature=="offering":
        check(re.fullmatch(r"[\w ]{1,40}",result.get("answer","")) and result["answer"].strip())
    elif feature in ("discard","use"):
        check(type(result.get("block")) is bool)
    elif feature=="cast":
        check(type(result.get("delay")) is int and 0<=result["delay"]<=300)


class Extensions:
    scan_task=None
    scan_window=None
    identity_inbox=None
    scan_timeout=40
    scan_gap=3
    scan_idle=45

    @staticmethod
    def region_image(raw,box):
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as im:
            check(im.width*im.height<=30000000)
            area=im.crop(tuple(round(v*(im.width if j%2==0 else im.height)) for j,v in enumerate(box)))
            buf=io.BytesIO()
            area.save(buf,format="PNG")
            return buf.getvalue()

    def api_inputs(self, name, uid, data):
        group = data.get("group")
        values = {}
        if (not uid or not group or not self.live(name,self.generation)
                or not self.active(name,uid) or not self.permitted(name, uid, group)):
            return values
        now = time.monotonic()
        for alias, spec in self.entries[name].get("api_imports", {}).items():
            src, key = spec["plugin"], spec["key"]
            if not self.live(src, self.generation) or not self.active(src, uid) or not self.permitted(src, uid, group):
                continue
            export = self.entries[src].get("api_exports", {}).get(key)
            if not export or name not in export["to"]:
                continue
            ident = (src, uid, group, key)
            if ident in self.api_values:
                until, value = self.api_values[ident]
                if now < until:
                    values[alias] = deepcopy(value)
                else:
                    del self.api_values[ident]
        return values

    def publish_values(self, name, uid, data, values):
        now = time.monotonic()
        for key, value in values.items():
            ident = (name, uid, data["group"], key)
            self.api_values.pop(ident, None)
            if value is not None:
                if len(self.api_values) >= 512:
                    del self.api_values[next(iter(self.api_values))]
                ttl = self.entries[name]["api_exports"][key]["ttl"]
                self.api_values[ident] = (now + ttl, deepcopy(value))

    def init_extensions(self):
        self.api_values={}
        self.notices={}
        self.routes={}
        self.route_file=self.root/"providers.json"
        if self.route_file.is_file():
            try:
                doc=json.loads(self.route_file.read_bytes())
                check(isinstance(doc,dict))
                for uid,row in doc.items():
                    check(isinstance(row,dict) and set(row)<=FEATURES.keys())
                    check(all(isinstance(v,str) and (not v or len(v.split(":"))==3) for v in row.values()))
                self.routes=doc
            except Exception:
                self.note("core","功能接管配置不可读，使用内置策略")

    def choices(self):
        return [dict(key=n+":"+key+":"+m["sha256"],plugin=n,label=m["name"]+" · "+spec["label"],
                     feature=spec["feature"],accounts=self.config[n]["accounts"],replaces=spec.get("replaces",""))
                for n,m in self.entries.items() if self.live(n,self.generation) and self.config[n]["mode"]=="takeover"
                for key,spec in m.get("providers",{}).items()]

    async def select_provider(self,body,save,encode):
        uid,feature,key=body["uid"],body["feature"],body["key"]
        async with self.changes:
            check(uid=="*" or uid in self.p._all_uins())
            check(feature in FEATURES)
            if key not in ("",None):
                check(any(row["key"]==key and row["feature"]==feature and
                          (uid=="*" or uid in row["accounts"]) for row in self.choices()),"请先启用并授权对应插件")
            updated=deepcopy(self.routes)
            row=updated.setdefault(uid,{})
            if key is None:
                row.pop(feature,None)
            else:
                row[feature]=key
            await asyncio.to_thread(save,self.route_file,encode(updated))
            self.routes=updated
            self.note("core",feature+" 接管设置已变更")
        return self.view()

    def provider(self,feature,uid,group):
        if not self.routes or not self.started or self.p.dry_run or not self.p.enabled:
            return None
        key=self.routes.get(uid,{}).get(feature,self.routes.get("*",{}).get(feature))
        if not key:
            return None
        name,mode,sha=key.split(":")
        if not self.live(name,self.generation) or not self.active(name,uid):
            return None
        m=self.entries[name]
        spec=m.get("providers",{}).get(mode)
        if not spec or m["sha256"]!=sha or spec["feature"]!=feature or self.config[name]["mode"]!="takeover":
            return None
        if not group or not self.permitted(name,uid,group):
            return None
        if spec.get("replaces") and spec["replaces"]!=self.p.base_mode():
            return None
        return name,mode

    async def decide(self,feature,uid,group,**data):
        choice=self.provider(feature,uid,group)
        if not choice:
            return {}
        name,mode=choice
        generation=self.generation
        if feature=="command" and data["command"] not in self.entries[name]["providers"][mode]["commands"]:
            return {}
        payload=dict(data,feature=feature,provider=mode,group=group,base_mode=self.p.base_mode())
        result=await self.dispatch("on_decide",uid,payload,only=name)
        if (result.get("action")!="HANDLED" or generation!=self.generation
                or self.provider(feature,uid,group)!=choice):
            return {}
        return dict(result,name=name)

    def action_request(self,body):
        name=body["id"]
        check(name in self.entries)
        status=getattr(self,"action_status",{})
        running=bool(self.scan_task and not self.scan_task.done())
        if body["action"]=="action_start":
            check(not running,"已有任务在执行")
            check(self.live(name,self.generation) and self.config[name]["mode"]!="observe","请先启用并保存插件")
            m=self.entries[name]
            key=body["key"]
            spec=m["actions"][key]
            accounts=list(dict.fromkeys(self.config[name]["accounts"]))
            if spec.get("scope")=="account":
                check(body.get("uid") in accounts)
                accounts=[body["uid"]]
            check(accounts and body.get("confirm")==m["sha256"] and sorted(body.get("accounts",[]))==sorted(accounts),
                  "账号或插件已变更，请刷新后确认")
            check(any(self.action_enabled(uid) for uid in accounts),"授权账号均未启用或处于干跑模式")
            status=self.action_status=dict(id=name,key=key,gen=self.generation,total=len(accounts),
                                           rows=[],current="",stage="准备执行")
            self.scan_task=asyncio.create_task(self.run_actions(name,accounts,spec,status))
            running=True
        if status.get("id")!=name or status.get("gen")!=self.generation:
            return dict(running=False,rows=[])
        if body["action"]=="action_stop" and running:
            status["stop"]=True
            status["stage"]="正在停止"
            self.scan_window=None
        return dict(status,running=running)

    def action_enabled(self,uid):
        mark=self.p._UIN.set(uid)
        try:
            return self.p.enabled and not self.p.dry_run
        finally:
            self.p._UIN.reset(mark)

    def action_live(self,name,status):
        return (not status.get("stop") and self.live(name,status["gen"]))

    def query_ready(self,uid,group,*,before_record=False):
        p=self.p
        return (p._stats_ready(group) and (before_record or not p._state.get("refresh_stage"))
                and not p._expect and uid not in p._receipts and uid not in p._reeling
                and uid not in getattr(p, "_potion_batches", {})
                and uid not in p._bite_sending and not p._pending_charm()
                and not p._state.get("giant_wave_cleanse_inflight")
                and time.time()-float(p._state.get("last_send_ts") or 0)>=p.min_interval)

    def query_priority(self,name,uid):
        # Keep the saved account order within each priority. Never switch identity across an await.
        p=self.p
        mark=p._UIN.set(uid)
        try:
            hub=p.hubs.get(uid)
            if (not hub or (hasattr(hub,"_connections") and uid not in hub._connections)
                    or not p.enabled or p.dry_run or not self.active(name,uid)
                    or not self.permitted(name,uid,p.group_a)):
                return 1
            if self.query_ready(uid,p.group_a):
                return 0
            return 2
        finally:
            p._UIN.reset(mark)

    async def run_actions(self,name,accounts,spec,status):
        pending=list(accounts)
        try:
            while pending and self.action_live(name,status):
                uid=pending[0]
                timed_out=False
                if spec.get("query") and len(pending)>1:
                    deadline=time.monotonic()+self.scan_idle
                    while True:
                        priority,_,uid=min((self.query_priority(name,u),i,u)
                                           for i,u in enumerate(pending))
                        if priority<2:
                            break
                        left=deadline-time.monotonic()
                        if left<=0:
                            timed_out=True
                            break
                        status.update(current="",stage="等待空闲账号")
                        await asyncio.sleep(min(1,left))
                        if not self.action_live(name,status):
                            return
                pending.remove(uid)
                status.update(current=uid,stage="执行中")
                mark=self.p._UIN.set(uid)
                try:
                    if timed_out:
                        result=dict(message="忙碌，已跳过")
                    else:
                        result=await self.run_action(name,uid,spec,status)
                except Exception as exc:
                    result=dict(message="操作失败 "+type(exc).__name__)
                finally:
                    self.p._UIN.reset(mark)
                    self.scan_window=None
                    self.identity_inbox=None
                status["rows"].append(dict(uid=uid,**result))
                self.note(name,spec["label"]+" · 尾号 "+uid[-4:]+" · "+result["message"])
                if spec.get("query") and pending and self.action_live(name,status):
                    status.update(current="",stage="等待下一账号")
                    await asyncio.sleep(self.scan_gap)
        finally:
            status.update(current="",stage="已完成" if self.action_live(name,status) else "已停止")

    async def run_action(self,name,uid,spec,status):
        p=self.p
        group,bot=p.group_a,p.game_bot
        query=spec.get("query")
        def valid():
            return (self.action_live(name,status) and self.action_enabled(uid) and self.active(name,uid) and
                    (not query or self.permitted(name,uid,group) and p.group_a==group and p.game_bot==bot))
        if not valid() or query and (not group.isdecimal() or not bot.isdecimal()):
            return dict(message="账号或查询群未授权")
        data=dict(key=status["key"])
        if query:
            data["group"]=group
        result=await self.dispatch("on_action",uid,data,only=name)
        if query and result.get("query")==query:
            hub=p.hubs.get(uid)
            if not hub or (hasattr(hub,"_connections") and uid not in hub._connections):
                return dict(message="账号离线")
            def ready():
                return valid() and self.query_ready(uid,group)
            status.update(stage="等待空闲")
            deadline=time.monotonic()+self.scan_idle
            while not ready():
                if not valid() or time.monotonic()>=deadline:
                    return dict(message="忙碌或已停止，跳过")
                await asyncio.sleep(1)
            future=asyncio.get_running_loop().create_future()
            inbox = asyncio.Queue(maxsize=8) if query == "identity" else None
            def sending():
                if not ready():
                    return False
                self.scan_window=(name,uid,group,int(time.time()),future)
                self.identity_inbox=inbox
                return True
            content=[dict(type="at",data=dict(qq=bot)),dict(type="text",data=dict(text=" "+QUERIES[query]))]
            if not await p._plugin_send_group(uid,group,content,sending):
                return dict(message="发送失败或账号忙碌")
            status["stage"]="等待文字回复" if query=="identity" else "等待回图"
            deadline=time.monotonic()+self.scan_timeout
            while not future.done():
                if not valid() or time.monotonic()>=deadline:
                    return dict(message="未收到可确认的文字回复" if query=="identity" else "未收到可确认的回图")
                remaining = max(0, min(1, deadline-time.monotonic()))
                if inbox is None:
                    await asyncio.wait([future],timeout=remaining)
                    continue
                # Serialize text replies only after a successful send. Duplicated
                # deliveries must not start competing plugin callbacks.
                try:
                    text = await asyncio.wait_for(inbox.get(), timeout=remaining)
                except asyncio.TimeoutError:
                    continue
                window = self.scan_window
                if window and window[4] is future and valid() and time.monotonic()<deadline:
                    await self.query_reply(window, text, [])
            result=future.result()
        if not valid():
            return dict(message="已停止")
        patch=result.get("settings_patch",{})
        check(isinstance(patch,dict) and set(patch)<=set(spec.get("write",[])))
        check(not set(patch).intersection({"funding_member","funding_enabled","funding_mode"}))
        if "policy_value" in result:
            check(not patch,"请分开修改账号策略和插件设置")
            check(spec.get("policy") in POLICIES and type(result["policy_value"]) is bool)
            async with self.changes:
                check(valid())
                p._set_account_override(uid,spec["policy"],result["policy_value"])
        if patch:
            async with self.changes:
                async with self.lock:
                    check(valid())
                    updated=deepcopy(self.config)
                    updated[name]["overrides"].setdefault(uid,{}).update(patch)
                    self.validate(self.entries[name],updated[name])
                    await self.store_config(updated)
                    self.config=updated
        return dict(message=str(result.get("message","已执行" if result else "插件未响应"))[:100],patch=patch)

    async def query_reply(self,window,text,boxes):
        name,uid,group,_,future=window
        if window is not self.scan_window or future.done():
            return False
        status=self.action_status
        reply=await self.dispatch("on_query",uid,dict(key=status["key"],group=group,text=text[:6000],boxes=boxes[:150]),only=name)
        if not reply.get("accepted") or window is not self.scan_window or future.done():
            return False
        future.set_result(reply)
        return True


    async def hook(self,event,uid,data):
        feature=HOOKS[event]
        group=data.get("group") or str(self.p._acc_get_for(uid,"group_b" if feature=="cast" else "group_a",""))
        answer=await self.decide(feature,uid,group,**{k:v for k,v in data.items() if k!="group"})
        if answer:
            return {k:v for k,v in answer.items() if k in ("items","block","answer","delay","name")}
        return None


class StrategyMixin:
    def base_mode(self):
        return super().fishing_mode()

    def _plan(self):
        plan=PLAN.get()
        if plan and plan[0] is self and plan[1]==self._current_uin() and plan[2] is asyncio.current_task():
            return plan[3]
        return {}

    def fishing_mode(self):
        return self._plan().get("mode") or self.base_mode()

    def custom_cast_command(self):
        return self._plan().get("command") or super().custom_cast_command()

    def custom_trigger_stamina(self):
        plan=self._plan()
        return bool(plan.get("cost")) if "command" in plan else super().custom_trigger_stamina()

    def custom_cast_cost(self):
        return self._plan().get("cost",super().custom_cast_cost())

    def custom_interval_seconds(self):
        return self._plan().get("interval",super().custom_interval_seconds())

    def custom_wait_bite(self):
        return self._plan().get("wait_bite",super().custom_wait_bite())

    async def _tick_one(self):
        host=self.plugins
        uid=self._current_uin()
        if not host.routes or self.dry_run or not self.enabled:
            return await super()._tick_one()
        stamp=self._state.get("last_cast_ts")
        phase=self._state.get("phase")
        data={}
        if phase in ("idle","cooldown") and not self._expect and not self._state.get("refresh_stage"):
            account=await host.decide("account",uid,self.group_b,stamina=self._estimated_stamina())
            if account.get("pause") and not self._pending_charm() and not self._state.get("giant_wave_cleanse_inflight"):
                return
        if phase=="wait_bite":
            data=await host.decide("recovery",uid,self.group_b,waited=max(0,time.time()-(stamp or time.time())),
                                   ack=self._state.get("cast_started_ts",0),samples=self._state.get("bite_samples",[])[-12:])
        elif (phase in ("idle","cooldown") and time.time()>=float(self._state.get("next_cast_at") or 0)
              and not self._pause_reason() and not self._expect):
            data=await host.decide("mode",uid,self.group_b,stamina=self._estimated_stamina(),
                                   cycle=self._state.get("cycle",0))
            if data:
                data.setdefault("mode","custom")
                if data["mode"]=="custom":
                    data.setdefault("wait_bite",True)
                    data.setdefault("interval",300)
                    data.setdefault("cost",0)
        if phase!=self._state.get("phase") or stamp!=self._state.get("last_cast_ts"):
            return
        token=PLAN.set((self,uid,asyncio.current_task(),data))
        try:
            return await super()._tick_one()
        finally:
            PLAN.reset(token)

    def _bite_deadline(self,minimum):
        return self._plan().get("bite_timeout") or super()._bite_deadline(minimum)

    async def _send(self,group_id,text,with_at,label=None,reason=""):
        ticket=REEL.get()
        if (ticket and ticket[0] is self and reason.startswith("reel.")
                and ticket[1]==self._current_uin()):
            if self._state.get("last_cast_ts")!=ticket[2]:
                return False
            if ticket[3] and self.plugins.provider("reel",ticket[1],group_id)==ticket[4]:
                text=ticket[3]
        return await super()._send(group_id,text,with_at,label,reason)

    async def run_reel(self,reason,send):
        p=self.plugins
        uid=self._current_uin()
        state=self._state
        cast=state.get("last_cast_ts")
        active=getattr(self,"_active_plugin_reels",None)
        if active is None:
            self._active_plugin_reels=active={}
        if uid in active:
            return False
        if cast and (state.get("last_reel_ts") or 0)>=cast and state.get("last_reel_group")==self.group_b:
            return False
        active[uid]=cast
        try:
            route=p.provider("reel",uid,self.group_b)
            result=await p.decide("reel",uid,self.group_b,reason=reason,
                                  waited=time.time()-(cast or time.time()),at_count=state.get("at_count",0),
                                  samples=state.get("bite_samples",[])[-12:])
            if result.get("delay_ms"):
                await asyncio.sleep(result["delay_ms"]/1000)
            if (self._state is not state or state.get("last_cast_ts")!=cast or not self.enabled
                    or self.dry_run or uid!=self._current_uin()):
                return False
            token=REEL.set((self,uid,cast,result.get("text"),route))
            try:
                ok=await send(reason)
            finally:
                REEL.reset(token)
            if not ok and result.get("retry_seconds") and state.get("last_cast_ts")==cast:
                state["reel_retry_at"]=time.time()+result["retry_seconds"]
            return ok
        finally:
            active.pop(uid,None)

    def _set_shade_hold(self,uin,group_id,target=None,**kwargs):
        hold=super()._set_shade_hold(uin,group_id,target,**kwargs)
        owner=str(target or uin or "")
        host=getattr(self,"plugins",None)
        if hold and host and host.routes and "on_decide" in host.subs and len(host.jobs)<64:
            async def adjust():
                token=self._UIN.set(owner)
                try:
                    decision=await host.decide("shade",owner,str(group_id),text=hold["prompt_tail"],
                                                seconds=int(hold["until"]-hold["prompt_ts"]))
                    if decision and self._state.get("shade_hold") is hold:
                        hold["until"]=hold["prompt_ts"]+decision["seconds"]
                        self._save_state(force=True)
                finally:
                    self._UIN.reset(token)
            try:
                loop=asyncio.get_running_loop()
            except RuntimeError:
                return hold
            task=loop.create_task(adjust())
            host.jobs.add(task)
            task.add_done_callback(host.jobs.discard)
        return hold

    async def _dispatch_received(self,event):
        host=self.plugins
        if host.routes and self.enabled and not self.dry_run:
            uid=str(event.get_self_id())
            group=str(event.get_group_id())
            text=str(event.message_str or "").strip()
            sender=str(event.get_sender_id())
            if group and text and sender!=self.game_bot and host.provider("command",uid,group) and self._console_allowed(event):
                text = self._command_input(event, text)
                if not text:
                    return await super()._dispatch_received(event)
                parts=text.split(maxsplit=1)
                choice=await host.decide("command",uid,group,command=parts[0],args=parts[1][:300] if len(parts)>1 else "")
                if choice and len(host.jobs)<64:
                    if self._command_seen(event,group,text):
                        task=self._background(self.extension_reply(uid,group,choice,host.generation))
                        host.jobs.add(task)
                        task.add_done_callback(host.jobs.discard)
                    return
            if (text and sender==self.game_bot and group==self.group_b and host.provider("bite",uid,group)
                    and self._state.get("phase")=="wait_bite" and self._all_mentioned(event)==[uid]
                    and self._router.valid_cycle(event,uid) and not self._shade_hold_active(group_id=group)):
                from .components import Image
                cast=self._state.get("last_cast_ts") or 0
                kind=self._router.kind(text)
                if (kind in ("bite","") and cast and time.time()-cast>=1.5
                        and not any(isinstance(c,Image) for c in event.get_messages())):
                    choice=await host.decide("bite",uid,group,text=text[:1000],builtin=kind=="bite",waited=time.time()-cast)
                    if choice and self._state.get("last_cast_ts")==cast and self._state.get("phase")=="wait_bite":
                        if not choice["bite"] and kind=="bite":
                            return
                        if choice["bite"] and not kind and self._router.valid_cycle(event,uid):
                            self._bite_sending.add(uid)
                            try:
                                ok=await self.cmd_reel("auto.bite")
                                if ok and self._state.get("last_cast_ts")==cast:
                                    self._state.update(phase="cooldown",cast_pending=True,next_cast_at=time.time()+self.cast_interval)
                                    self._save_state()
                            finally:
                                self._bite_sending.discard(uid)
                            return
        return await super()._dispatch_received(event)

    async def extension_reply(self,uid,group,result,gen):
        host=self.plugins
        for _ in range(300):
            if not host.live(result["name"],gen) or not self.enabled or self.dry_run:
                return
            if self._profit_ready(group) and not self._pending_charm() and uid not in self._receipts:
                await self._send(group,"[插件] "+result["reply"],with_at=False,reason="plugin.reply")
                return
            await asyncio.sleep(1)
