"""Bounded process metrics and per-account events. No chat bodies or credentials."""
import math
import time
from collections import defaultdict, deque

_samples = defaultdict(lambda: deque(maxlen=128))


def observe(name, duration):
    _samples[name].append(duration)


def summary(values):
    rows = sorted(values)
    return dict(n=len(rows), p50=rows[(len(rows)-1)//2], p95=rows[math.ceil(.95*len(rows))-1],
                maximum=rows[-1]) if rows else dict(n=0)


def record(host, uid, event, **fields):
    if not uid or not hasattr(host, "_traces"):
        return
    state = host._accounts.get(uid, {})
    row = dict(ts=round(time.time(), 3), cycle=state.get("cycle", 0), event=event, **fields)
    history = host._traces.setdefault(uid, deque(maxlen=160))
    history.append(row)


def task(p, uid, s, now):
    retry = p._tick_errors.get(uid, (0, 0))[1]-time.monotonic()
    if getattr(p, "_qq_online", {}).get(uid) is False:
        return "QQ 已掉线", "打开登录窗口重新连接"
    if uid in p._offline:
        return "协议离线", "等待重连"
    if not p.enabled:
        return "已暂停", "开启钓鱼后继续"
    if s.get("pause_after_reel"):
        wait = s.get("pause_wait") or {}
        if wait.get("stage") == "grace":
            return "等待精灵提示", "收竿后观察 5 秒，期间不再抛竿"
        if wait.get("stage") == "skip":
            return "等待幽影消散", "保护结束后暂停"
        if wait.get("stage") in ("fire", "shade"):
            return "等待献祭结算", "结算或超时后暂停"
        return "收竿后暂停", "本竿结束后不再抛竿"
    if uid in p._reeling or uid in p._bite_sending:
        return "收竿中", "等待结算"
    if s.get("phase") == "wait_bite":
        return "等待咬钩", "收到本人提示后收竿"
    if (s.get("shade_hold") or {}).get("until", 0) > now:
        return "幽影保护", "等待幽影解除"
    if s.get("pause_reason"):
        return "暂停托管", "检查托管暂停条件"
    if getattr(getattr(p, "cloud_updater", None), "draining", False):
        return "准备升级", "收竿后重启"
    if uid in p._receipts or s.get("giant_wave_cleanse_inflight"):
        return "道具等待回执", "确认后重新判断抛竿"
    if uid in p._charm_requests:
        return "护符待确认", "核对本次丢弃"
    if uid in p._processing_images:
        return "识别图片", "校验并更新快照"
    if retry > 0:
        return "调度异常", f"{math.ceil(retry)} 秒后重试"
    check = getattr(getattr(p, "_shop", None), "wait", None)
    if check and check["uid"] == uid:
        return "商店处理中", "等待核对游戏回执"
    if s.get("expect") or s.get("refresh_stage"):
        kind = s.get("expect") or s["refresh_stage"]
        if kind == "bag":
            scan = getattr(p, "_bag_scans", {}).get(uid, {})
            return "等待背包", f"读取第 {scan.get('number', 1)} 页"
        return "刷新记录", "等待记录回执"
    if p.max_casts and (s.get("casts") or 0) >= p.max_casts:
        return "已达竿数限制", "等待调整限制"
    if (s.get("next_cast_at") or 0) > now:
        for row in reversed(p._traces.get(uid, ())):
            if row["cycle"] != s.get("cycle", 0):
                break
            if row["event"] == "cast.gate" and "required" in row:
                return "等待体力恢复", f"上次起抛检查需要 {row['required']} 点体力"
            if row["event"] in ("cast.gate_invalid", "道具已确认"):
                break
        return "等待排期", "到时复核冷却与体力"
    return "等待调度", "核对起抛条件"


def snapshot(p, uid, detailed=False):
    token = p._UIN.set(uid)
    try:
        s = p._accounts.get(uid, {})
        current, after = task(p, uid, s, time.time())
        lane = p._lanes.get(uid)
        out = dict(task=current, next=after, cycle=s.get("cycle", 0),
                   queue=len(lane.waiting) if lane else 0)
        if detailed:
            page = s.get("bag_page") or {}
            out["discard"] = ("自动丢弃已关闭" if not p.item_discard_enabled else
                              "背包不完整，暂停丢弃" if page.get("partial") else
                              "尚无库存快照" if not s.get("last_bag_ts") else "按道具策略与保留量检查")
            out["potion"] = ("自动使用已关闭" if not p.item_use_enabled else
                             "轮转阶段不使用体力药" if p.effective_mode() == "rotate" else
                             "用药冷却中" if time.time()-(s.get("potion_try_ts") or 0) < 120 else
                             "尚无库存快照" if not s.get("last_bag_ts") else
                             "按体力缺口、保留量与溢出上限检查")
            check = s.get("potion_check") or {}
            if p.item_use_enabled and check.get("cycle") == out["cycle"]:
                out["potion"] = "上次检查 · "+check["reason"]
            out["events"] = list(p._traces.get(uid, ()))
            if p.item_discard_enabled and s.get("last_bag_ts"):
                if not s.get("discard_bag_verified"):
                    out["discard"] = "背包来源、时效或生效区未通过校验"
                for row in reversed(out["events"]):
                    if row["ts"] < s["last_bag_ts"]:
                        break
                    if row["event"].startswith("[丢弃]") and "跳过" in row["event"]:
                        out["discard"] = row["event"][4:]
                        break
        return out
    finally:
        p._UIN.reset(token)


def report(p, uid):
    from .. import ocr
    host = p.plugins
    info = snapshot(p, uid, True)
    info["metrics"] = {k:summary(v) for k,v in _samples.items()}
    info["ocr"] = dict(ocr.metrics, busy=ocr._busy, queued=len(ocr._waiters),
                       parallel=ocr.concurrency())
    info["plugins"] = {name:dict(stats) for name,stats in host.stats.items() if name in host.entries}
    info["conflicts"] = {}
    engine = getattr(host, "engine", None)
    for point, hooks in getattr(engine, "hooks", {}).items():
        owners = [n for n, _, spec in hooks if spec["stage"] == "replace"
                  and host.config[n]["mode"] == "takeover" and host.active(n, uid)]
        if len(set(owners)) > 1:
            route = engine.doc["routes"].get(uid, {}).get(point, "")
            info["conflicts"][point] = dict(candidates=owners, selected=route.split(":")[0])
    return info


async def endpoint(p, request):
    from aiohttp import web
    from ..webui.common import _check_token
    if not _check_token(p, request):
        raise web.HTTPForbidden()
    uid = request.query.get("uin", "")
    if not uid.isdigit() or uid not in p._all_uins():
        raise web.HTTPNotFound()
    return web.json_response(report(p, uid), headers={"Cache-Control":"no-store"})


def extend(data, host, uid, manifest):
    needs = manifest.get("requires_capabilities", {})
    perms = manifest["permissions"]
    if "account_task" in needs and "read_stats" in perms and uid in host._accounts:
        data["runtime"] = snapshot(host, uid)
    if "receipt_state" in needs and "read_bag" in perms and uid in host._accounts:
        pending = host._receipts.get(uid)
        data["receipt"] = dict(waiting=bool(pending), item=str(pending[0]) if pending else "",
                               sent_at=pending[3] if pending else None,
                               last=dict(host._last_receipt.get(uid, {})))
