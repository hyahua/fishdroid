"""道具规则第 2 版。使用本体道具表及固定技能动作，不从插件包加载可执行代码。"""
import re
import sys
import time
from copy import deepcopy

MODES = {"": "无", "invert": "倒转", "rotate": "轮转", "weave": "编织",
         "starhole": "星孔", "custom": "自定义"}
LIMITS = dict(reserve=99999, wave=20, energy=99999, daily=99999, cooldown=86400, age=1440)


OPTIONS = (set(MODES) - {""}) | {"weave_first", "weave_drain", "starhole_invert", "starhole_rotate"}


DEFAULT_OPTIONS = [
    {"id":"invert", "label":"倒转"}, {"id":"rotate", "label":"轮转"},
    {"id":"weave", "label":"编织", "children":[
        {"id":"weave_first", "label":"编织·第一竿"}, {"id":"weave_drain", "label":"编织·倒转阶段"}]},
    {"id":"starhole", "label":"星孔", "children":[
        {"id":"starhole_invert", "label":"星孔倒转"}, {"id":"starhole_rotate", "label":"星孔轮转"}]},
    {"id":"custom", "label":"自定义"},
]


def compile_options(options):
    """Only primitive mode/stage predicates. No expressions or recursive references."""
    invalid = ValueError("道具模式声明无效，请检查 ID、名称、分组与匹配条件")
    if not isinstance(options, list) or not 1 <= len(options) <= 32:
        raise invalid
    matches = {}

    def visit(row, nested=False):
        if not isinstance(row, dict) or row.keys() - {"id", "label", "children", "any_of"}:
            raise invalid
        key, label = row.get("id"), row.get("label")
        if (not isinstance(key, str) or not re.fullmatch("[a-z][a-z0-9_]{0,39}", key)
                or key in matches or key in ("constructor", "prototype") or len(matches) >= 64
                or not isinstance(label, str) or not label.strip() or len(label) > 32
                or not label.isprintable() or label.strip() == "不限"):
            raise invalid
        matches[key] = None
        if "children" in row:
            children = row["children"]
            if nested or "any_of" in row or not isinstance(children, list) or not 1 <= len(children) <= 16:
                raise invalid
            values = frozenset().union(*(visit(child, True) for child in children))
            if key in OPTIONS and (key not in ("weave","starhole") or
                    values != {v for v in OPTIONS if v.startswith(key + "_")}):
                raise invalid
        else:
            atoms = row.get("any_of", [key])
            if (not isinstance(atoms, list) or not 1 <= len(atoms) <= len(OPTIONS)
                    or not all(isinstance(a, str) and a in OPTIONS for a in atoms)
                    or len(set(atoms)) != len(atoms) or key in OPTIONS and atoms != [key]):
                raise invalid
            values = frozenset(atoms)
        if key in ("weave", "starhole"):
            values = frozenset([key])  # Preserve whole-mode matching in a rest phase.
        matches[key] = values
        return values

    for entry in options:
        visit(entry)
    return matches


DEFAULT_MATCHES = compile_options(DEFAULT_OPTIONS)


def catalog(host, uid):
    if uid == "*":
        all_opts = [catalog(host, u) for u in host.item_sources
                    if host.managed_source(u) is sys.modules[__name__]]
        if all_opts and any(o != all_opts[0] for o in all_opts):
            # Only identical rows across all owners can be set as a shared default.
            return [r for r in all_opts[0] if all(r in opts for opts in all_opts[1:])]
        return all_opts[0] if all_opts else DEFAULT_OPTIONS
    name = host.item_sources.get(uid, ("",))[0]
    return getattr(host, "entries", {}).get(name, {}).get("item_rules", {}).get("mode_options", DEFAULT_OPTIONS)


def validate_toolbar(actions):
    error = ValueError("请检查批量道具规则的名称、范围和数量")
    seen = set()
    if not isinstance(actions, list) or not 1 <= len(actions) <= 6:
        raise error
    for a in actions:
        if (not isinstance(a, dict) or a.keys() != {"id","label","categories","field","offset","minimum"}
                or not isinstance(a["id"], str) or not re.fullmatch("[a-z][a-z0-9_]{0,31}", a["id"])
                or a["id"] in seen or not isinstance(a["label"], str) or not a["label"].strip()
                or not a["label"].isprintable() or len(a["label"]) > 16
                or a["field"] != "reserve" or type(a["offset"]) is not int or not -99999 <= a["offset"] <= 0
                or type(a["minimum"]) is not int or not 0 <= a["minimum"] <= 99999
                or not isinstance(a["categories"], list) or not 1 <= len(a["categories"]) <= 3
                or not all(x in ("consumable","bait","charm") for x in a["categories"])
                or len(set(a["categories"])) != len(a["categories"])):
            raise error
        seen.add(a["id"])


def toolbar(host, uid):
    # Shared defaults require matching support on every managed owner.
    if uid == "*":
        choices = [toolbar(host,u) for u in host.item_sources if host.managed_source(u)]
        return choices[0] if choices and all(x == choices[0] for x in choices) else []
    if host.managed_source(uid) is not sys.modules[__name__]:
        return []
    name = host.item_sources[uid][0]
    return host.entries[name]["item_rules"].get("reserve_actions", [])


def discard_reserve(p, iid):
    from .item_policy import get_item_policy
    host = getattr(p, "plugins", None)
    uid = p._current_uin()
    if not host or not hasattr(host, "managed_source") or not toolbar(host, uid):
        return 0
    value = rule(get_item_policy(p), uid, iid).get("reserve", 0)
    return value if type(value) is int and value >= 0 else 99999


def inventory(state):
    from .item_catalog import HOLD_LIMITS
    page = state.get("bag_page") or {}
    rows = [{k:r.get(k) for k in ("id","name","held","equipped")}
            for r in (state.get("items") or [])[:300] if isinstance(r, dict)]
    complete = (page.get("partial") is False and page.get("used") == len(rows)
                and all(type(r["held"]) is int for r in rows))
    return dict(version=1, timestamp=state.get("last_bag_ts",0), complete=complete,
                page={k:page.get(k) for k in ("current","total","used","capacity","merged","partial","ranges")},
                recognized=len(rows), items=rows, limits={str(k):v for k,v in HOLD_LIMITS.items()})


def predicates(host, uid):
    options = catalog(host, uid)
    return DEFAULT_MATCHES if options is DEFAULT_OPTIONS else compile_options(options) if options else {}


def valid_modes(value, matches=DEFAULT_MATCHES):
    if isinstance(value, str):
        return not value or value in matches
    return (isinstance(value, list) and len(value) <= len(matches)
            and all(isinstance(k, str) and k in matches for k in value)
            and len(set(value)) == len(value))


def current_stage(p, mode):
    if mode == "weave":
        phase = p.weave_phase() if hasattr(p, "weave_phase") else p._state.get("weave_phase", "weave")
        return {"weave":"weave_first", "drain":"weave_drain"}.get(phase)
    if mode == "starhole":
        phase = p.starhole_phase() if hasattr(p, "starhole_phase") else p._state.get("starhole_phase", "invert")
        return {"invert":"starhole_invert", "rotate":"starhole_rotate"}.get(phase)
    return None


def mode_matches(only, mode, stage, matches=DEFAULT_MATCHES):
    if not valid_modes(only, matches):
        return False
    keys = [only] if isinstance(only, str) else only
    return not only or any(mode in matches[k] or stage in matches[k] for k in keys)


def passes(rule, mode, held, stage=None, matches=DEFAULT_MATCHES):
    if not mode_matches(rule.get("only", ""), mode, stage, matches):
        return False
    return not rule.get("reserve") or (type(held) is int and held > rule["reserve"])


def enabled(p, uid=None):
    host = getattr(p, "plugins", None)
    return bool(host and host.item_source(uid or p._current_uin()) is sys.modules[__name__])


def can_cast(p, uid):
    if not p.group_b or not enabled(p, uid):
        return False
    host = p.plugins
    owner = host.item_sources[uid][0]
    return host.permitted(owner, uid, str(p.group_b))


def validate(items, matches=DEFAULT_MATCHES, charms=False):
    from . import item_catalog
    for key, change in items.items():
        if not isinstance(change, dict) or "better" not in change:
            continue
        r = change["better"]
        row = item_catalog.get(key)
        if (not row or row[1] not in ("consumable","bait","charm") or not isinstance(r, dict)
                or (row[1] == "charm" and (not charms or r.get("reserve") not in (0,1)
                    or r.get("only") != "" or any(r.get(k) for k in LIMITS if k != "reserve")))
                or r.keys() != set(LIMITS) | {"only", "overflow"}
                or not valid_modes(r["only"], matches)
                or type(r["overflow"]) is not bool or (r["overflow"] and row[2] != "restore_stamina")
                or any(type(r[k]) is not int or not 0 <= r[k] <= lim for k, lim in LIMITS.items())):
            raise ValueError("请检查道具的模式、数量或溢出设置")


def rule(store, uid, iid):
    key = str(iid)
    local = store._account_items(uid).get(key, {}) if uid != "*" else {}
    default = store.default_items().get(key, {})
    if "better" in local:
        return local["better"]
    if "better" in default:
        return default["better"]
    old = store.plugin._policy(uid)["items"].get(key, {})
    return dict({k: old.get(k, 0) for k in LIMITS}, only="", overflow=False)


def panel(p, uid):
    from .item_policy import get_item_policy, UI_ITEM_IDS
    if not enabled(p, uid):
        return {}
    token = p._UIN.set(uid)
    try:
        store = get_item_policy(p)
        from . import item_catalog
        mode = p.fishing_mode()
        stage = current_stage(p, mode)
        options = catalog(p.plugins, uid)
        matches = predicates(p.plugins, uid)
        labels = {node["id"]: node["label"] for root in options for node in [root, *root.get("children", [])]}
        extended = options is not DEFAULT_OPTIONS
        rules = {}
        for iid in UI_ITEM_IDS:
            row = dict(rule(store, uid, iid))
            only = row["only"]
            if only or not valid_modes(only, matches):
                keys = only if isinstance(only, list) else [only]
                row["mode_blocked"] = not mode_matches(only, mode, stage, matches)
                if extended or isinstance(only, list) or only not in MODES:
                    row["only"] = ""
                    row["mode_options"] = [k for k in keys if isinstance(k, str) and k in labels]
                if not valid_modes(only, matches):
                    row["mode_invalid"] = True
            rules[str(iid)] = row
        return dict(fishing=mode, stage=stage, names={str(i):item_catalog.get(i)[0] for i in UI_ITEM_IDS},
                    better_rules=rules, mode_labels=labels, batch=p._batch_info())
    finally:
        p._UIN.reset(token)


def allowed(p, iid, usage, now):
    from .item_policy import get_item_policy
    r = rule(get_item_policy(p), p._current_uin(), iid)
    item = p._find_item(str(iid)) or {}
    mode = p.fishing_mode()
    if not passes(r, mode, item.get("held"), current_stage(p, mode), predicates(p.plugins, p._current_uin())):
        return False
    s = p._state
    if any(r[k] for k in LIMITS):
        if not 0 <= now - (s.get("last_bag_ts") or 0) <= (r["age"] or 60)*60:
            return False
        if (s.get("rare_effect_layers") or 0) < r["wave"] or now - usage.get("last", 0) < r["cooldown"]:
            return False
        if r["energy"]:
            energy = p._estimated_stamina()
            if energy is None or energy > r["energy"]:
                return False
        if r["daily"] and usage.get("day") == time.strftime("%Y-%m-%d") and usage.get("count", 0) >= r["daily"]:
            return False
    return True


def allows_overflow(p, iid):
    from .item_policy import get_item_policy
    return rule(get_item_policy(p), p._current_uin(), iid)["overflow"]


TWIN_KEY = "better_guiyuan_twin"
# 被明确拒绝的抛竿不消耗本地计数。仅回滚本次抛竿写入且未再次变化的字段。
CAST_TRACK = ("karma", "karma_changed_ts", "item_uses", "free_cast", "free_cast_item_id",
              "free_cast_scope", "free_cast_exhausted_ts", "free_try_ts",
              "last_cast_group", "last_cast_ts", "cast_started_ts", "last_harvest_send_ts",
              "rotate_harvests_since_record", "harvest_ready_until", "harvest_bag_pending",
              "harvest_bag_ts", "weave_last_cast_ts", "weave_fallback_cd", "weave_phase", "next_weave_at",
              "casts", "casts_since_refresh")


def validate_rows(items, matches=DEFAULT_MATCHES, charms=False):
    plain = {}
    for key, entry in items.items():
        r = entry.get("better") if isinstance(entry, dict) else None
        if isinstance(r, dict):
            for field, iid in (("twin","48"), ("wangji","20")):
                if field in r and (str(key) != iid or type(r[field]) is not bool):
                    raise ValueError("请检查归元或忘机的追加设置")
            entry = dict(entry, better={k:v for k,v in r.items() if k not in ("twin","wangji")})
        plain[key] = entry
    validate(plain, matches, charms)


def twin_on(p):
    from .item_policy import get_item_policy
    if not enabled(p):
        return False
    uid = p._current_uin()
    return (rule(get_item_policy(p),uid,48).get("twin") is True
            and can_cast(p, uid))


def arm_twin(p, credit_stamina=True):
    if p.dry_run or not twin_on(p):
        return
    if not (p._state.get(TWIN_KEY) or {}).get("wangji"):
        p._state[TWIN_KEY] = dict(stage="armed",uid=p._current_uin(),group=str(p.group_b))
    if credit_stamina:
        p._apply_cooldown_skip(7200)
    else:
        p._apply_cooldown_skip(7200, credit_stamina=False)
    p._log_event("[归元] 使用成功，下一次抛竿追加双生")
    p._save_state()


def twin_job(p):
    state = p._state
    job = state.get(TWIN_KEY)
    if not job:
        return None
    allowed = wangji_authorized(p) if job.get("wangji") else twin_on(p)
    if (not allowed or job["uid"] != p._current_uin() or job["group"] != str(p.group_b)
            or (job.get("wangji") and job["mode"] != p.fishing_mode())
            or (job["stage"] in ("sent","sending") and time.time()-job["ts"]>60)
            or (job["stage"]=="retry" and job["mode"]!=p.fishing_mode())):
        state.pop(TWIN_KEY,None)
        p._save_state()

        return None
    return job


def twin_wait(p):
    job = twin_job(p)
    if not job or job["stage"] != "retry":
        return False
    now = time.time()
    ready = job["ready"]
    if ready > now:
        if (p._state.get("next_cast_at") or 0) < ready:
            p._state["next_cast_at"] = ready
        return True
    return False


def twin_before(p, cmd, act, reason):
    job = twin_job(p)
    if not job or p.dry_run or not cmd.startswith("抛竿"):
        return cmd, None
    if job["stage"]=="sending" or twin_wait(p):
        return "", None
    if job["stage"]=="sent":
        p._state.pop(TWIN_KEY,None)
        return cmd, None
    retry = job["stage"]=="retry"
    if job.get("wangji") and reason != "auto.cast":
        return "", None
    if retry:
        if job["act"] != act or ("渎神" in job["cmd"] and not p._can_pay_blasphemy()):
            p._state.pop(TWIN_KEY,None)
            p._log_event("[归元] 动作改变或业力不足，取消双生补发")
            return cmd, None
        cmd = job["cmd"]
    elif job.get("wangji"):
        parts = [word for word in cmd.split() if word not in ("编织","双生","渎神")]
        parts.extend(("编织","双生"))
        if p.blasphemy_enabled and karma_ready(p):
            parts.append("渎神")
        cmd = " ".join(parts)
    elif "双生" not in cmd:
        cmd = cmd.rstrip()+" 双生"
    job.update(stage="sending",retry=retry,mode=p.fishing_mode(),act=act,cmd=cmd,
               ts=time.time(),auto=reason=="auto.cast",
               before={k:deepcopy(p._state[k]) for k in CAST_TRACK if k in p._state})
    return cmd, job


def twin_sent(p, job, ok):
    if not job or job is not p._state.get(TWIN_KEY):
        return
    if not ok:
        job["stage"]="retry" if job["retry"] else "armed"
        job.pop("early",None)
        job.pop("before",None)
        return
    job["stage"]="sent"
    job["after"]={k:deepcopy(p._state.get(k)) for k in CAST_TRACK}
    job["last"]=p._state.get("last_cast_ts")
    if "early" in job:
        reject_twin(p, job, job.pop("early"))
    p._save_state()


def twin_seconds(text):
    text = text.translate(str.maketrans("０１２３４５６７８９：","0123456789:"))
    # 从技能名本身开始解析，避免把丰收剩余时间当成双生。
    for hit in re.finditer(r"双生([^丰编双\n]{0,80})",text):
        part = hit[1]
        if not re.search(r"冷却|CD|剩余|等待|秒后",part,re.I):
            continue
        clock = re.search(r"(?<!\d)(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)(?!\d)",part)
        if clock:
            h,m,s = (int(x or 0) for x in clock.groups())
            return max(1,h*3600+m*60+s)
        units = re.findall(r"(\d{1,6})\s*(小时|时|分(?:钟)?|秒|[hms])",part,re.I)
        if units:
            return max(1,sum(int(n)*(3600 if u.lower() in ("时","小时","h") else
                                   60 if u.startswith("分") or u.lower()=="m" else 1) for n,u in units))
        if re.search(r"冷却中|CD中|尚未冷却|(?:仍|还)?在\s*(?:冷却|CD)|未就绪",part,re.I):
            return 0
    return None


def twin_reply(p,event,group,sender,text):
    if "双生" not in text or sender != p.game_bot or group != p.group_b or p.dry_run:
        return False
    job = twin_job(p)
    if not job or job["stage"] not in ("sending","sent","retry"):
        return False
    if (p._all_mentioned(event) != [p._current_uin()] or
            not int(job["ts"]) <= p._rare_time(event) <= time.time()+5):
        return False
    if job["stage"] == "sent" and (job["last"] != p._state.get("last_cast_ts")
            or (p._state.get("cast_started_ts") or 0) >= job["last"]
            or (p._state.get("last_reel_ts") or 0) >= job["last"]):
        return False
    from . import parser
    if parser.is_cast_notice(text):
        return False
    secs=twin_seconds(text)
    if secs is None:
        return False
    if job["stage"] == "retry":
        # A second protocol copy must not start the generic CD refresh chain.
        return p._rare_time(event) <= int(job.get("rejected_at", 0))
    now=time.time()
    ready=now+secs+2 if secs else float((p._state.get("cd_ready") or {}).get("双生") or 0)
    if ready<=now:
        # 没有秒数时请求背包校准，避免轮询式重复发竿。
        ready=now+7202
        p._state["harvest_bag_pending"]=True
        job["need_bag"]=True
    if job["stage"]=="sending":
        job["early"]=ready
    else:
        reject_twin(p,job,ready)
    return True


def reject_twin(p,job,ready):
    state=p._state
    for key, value in job["after"].items():
        if state.get(key)==value:
            if key in job["before"]:
                state[key]=job["before"][key]
            else:
                state.pop(key,None)
    state.pop("item_cast_pending", None)
    state.setdefault("cd_ready",{})["双生"]=ready
    state.update(phase="cooldown",cast_pending=True,next_cast_at=ready,
                 last_twin_reject_ts=time.time(),
                 twin_reject_seq=state.get("twin_reject_seq", 0)+1)
    if job.get("need_bag"):
        state["harvest_bag_pending"]=True
    if job["retry"]:
        state.pop(TWIN_KEY,None)
        p._log_event("[追加双生] 补发仍遇双生冷却，不再追加重试")
    else:
        job.update(stage="retry",ready=ready,rejected_at=state["last_twin_reject_ts"])
        for key in ("before","after","last"):
            job.pop(key,None)
        p._log_event(f"[追加双生] 双生冷却，等待 {max(1,int(ready-time.time()))} 秒后补发一次")
    p._save_state(force=True)


def twin_bag(p,cds):
    if wangji_on(p):
        seconds = cds.get("双生") or 0
        p._state[WJ_CD] = time.time()+seconds+2 if seconds > 0 else 0
        wangji_reschedule(p)
    job=p._state.get(TWIN_KEY)
    if job and job["stage"]=="retry" and job.get("need_bag") and "双生" in cds:
        job["ready"]=time.time()+max(0,cds["双生"])+2
        job.pop("need_bag",None)
        p._state["next_cast_at"]=job["ready"]
        p._save_state()


def twin_counted(p):
    job=p._state.get(TWIN_KEY)
    if job and job["stage"]=="sent" and job["auto"] and job["last"]==p._state.get("last_cast_ts"):
        for key in ("casts","casts_since_refresh","harvest_ready_until","weave_last_cast_ts"):
            job["after"][key]=p._state.get(key)


def guiyuan_needed(p):
    job=twin_job(p)
    if job and job["stage"] in ("armed","sending","retry"):
        return False
    return p._cooldown_skip_needed() or (p.effective_mode()=="rotate" and
        (p._state.get("harvest_ready_until") or 0)-time.time() >= 600)


# 忘机追加只在明确的体力不足流程中预约。抛竿前才使用，不提前写入免耗次数。
WJ_KEY = "better_wangji_pending"
WJ_CD = "better_wangji_cd"


def wangji_on(p):
    from .item_policy import get_item_policy
    return enabled(p) and rule(get_item_policy(p),p._current_uin(),20).get("wangji") is True


def wangji_authorized(p):
    return wangji_on(p) and can_cast(p, p._current_uin())


def karma_ready(p):
    if not p.blasphemy_enabled:
        return True
    return p._can_pay_blasphemy() and int(p._state["karma"]) > p.blasphemy_threshold


def wangji_available(p):
    if (not wangji_authorized(p) or p.dry_run or not p.item_use_enabled
            or p.effective_mode()=="rotate" or p._item_mode(20)!="use"
            or not p._item_allowed("20") or p._active_free_cast_id()):
        return False
    item = p._find_item("20")
    return bool(item and (item.get("held") or 0)>0 and not p._guard_active(20))


def other_stamina(p):
    if any(str(x["id"])!="20" and not p._guard_active(x["id"])
           for x in p._free_cast_items()):
        return True
    return bool(p._best_stamina_item(p._state.get("items") or [],p._estimated_stamina(),
                p._effective_stamina_max(),p._cast_cost()))


def wangji_plan(p):
    s = p._state
    event = s.get("stamina_shortage_ts")
    if (not event or not wangji_on(p) or event == s.get("better_wj_checked")
            or p._cast_cost() <= 0 or not wangji_available(p)
            or other_stamina(p) or not karma_ready(p)):
        return
    s["better_wj_checked"] = event
    s[WJ_KEY] = dict(base=s.get("next_cast_at") or time.time(),uid=p._current_uin(),
                     group=str(p.group_b),mode=p.fishing_mode(),event=event)
    wangji_reschedule(p)
    p._log_event("[忘机] 其他体力道具不可用，已安排下一竿追加编织和双生")
    p._save_state()


def wangji_reschedule(p, skip=0):
    s = p._state
    if skip and s.get(WJ_CD):
        s[WJ_CD] = max(0,s[WJ_CD]-skip)
    job = s.get(WJ_KEY)
    if not job:
        return
    at = max(job["base"],s.get(WJ_CD,0))
    job["due"] = at
    s["next_cast_at"] = at


def wangji_cancel(p, reason):
    s = p._state
    job = s.pop(WJ_KEY,None)
    if job:
        if s.get("next_cast_at") == job["due"]:
            s["next_cast_at"] = job["base"]
        p._log_event("[忘机] "+reason+"，恢复原抛竿流程")
        p._save_state()


def _refresh_wangji_base(p, job):
    """新记录达标后只提前体力预约，真实的双生冷却仍由 reschedule 合并。"""
    s = p._state
    record = float(s.get("last_record_ts") or 0)
    now = time.time()
    if not (max(job["event"], s.get("last_cast_ts") or 0) < record <= now < job["base"]):
        return
    # 晚到的记录可能只更新统计，未被采纳为体力基线。
    if ((s.get("stamina_ts") or 0) < record
            or float(s.get("accepted_record_ts") or record) <= job["event"]):
        return
    cost = p._cast_cost()
    required = cost
    if p.fishing_mode() == "invert" and not s.get("invert_burst"):
        cap = p._effective_stamina_max()
        gate = p.invert_min_cast_stamina
        required = max(cost, min(gate, int(cap)) if cap else gate)
    if p.fishing_mode() == "weave" and p.weave_phase() in ("weave", "rest"):
        required = p.weave_gate_cost()
        if max(s.get("next_weave_at") or 0, s.get("weave_ready_until") or 0) > now:
            return
    if s.get("stamina") is None or s["stamina"] < required:
        return
    job["base"] = now
    wangji_reschedule(p)
    p._log_event(f"[忘机] 新记录体力 {s['stamina']} 已达 {required}，取消旧体力等待，"
                 f"双生剩余 {max(0, int(job['due']-now))} 秒")
    p._save_state()


def wangji_gate(p):
    s = p._state
    job = s.get(WJ_KEY)
    if not job:
        return False
    if (job["uid"] != p._current_uin() or job["group"] != str(p.group_b)
            or job["mode"] != p.fishing_mode() or not wangji_authorized(p)
            or not p.item_use_enabled or p._item_mode(20)!="use"
            or job["event"] != s.get("stamina_shortage_ts")):
        wangji_cancel(p,"预约条件已改变")
        return False
    _refresh_wangji_base(p, job)
    if time.time() < job["due"]:
        s["next_cast_at"] = job["due"]
        return True
    if not karma_ready(p) or not wangji_available(p) or other_stamina(p):
        wangji_cancel(p,"使用条件不满足")
    return False


async def wangji_use(p, cmd, reason):
    s = p._state
    job = s.get(WJ_KEY)
    if not job or reason != "auto.cast":
        return True
    if not cmd.startswith("抛竿"):
        wangji_cancel(p,"当前指令不是抛竿")
        return True
    async with p._item_lock():
        if s.get(WJ_KEY) is not job or wangji_gate(p) or not s.get(WJ_KEY):
            return False
        if s.get("refresh_stage") or p._current_uin() in p._using:
            return False
        item = p._find_item("20")
        # 发出后立即认领这次预约，避免迟到回执、并发 tick 或重启重复消耗。
        s.pop(WJ_KEY)
        p._save_state()
        if not await p.cmd_use("20") or p._last_use_failed:
            p._log_event("[忘机] 未收到使用成功回执，本次不追加")
            return False
        if (item.get("held") or 0)>0:
            item["held"] -= 1
        s.update(free_cast=True,free_cast_item_id="20",free_cast_scope="both",
                 last_item_use_ts=time.time(),cast_pending=True)
        p._set_item_uses(20,1)
        p._clear_stamina_shortage()
        s[TWIN_KEY]=dict(stage="armed",wangji=True,uid=job["uid"],group=job["group"],mode=job["mode"])
        p._save_state()
        p._log_event("[忘机] 使用成功，下一竿追加编织和双生")
        return bool(twin_job(p))
