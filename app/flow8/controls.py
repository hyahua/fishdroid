"""Console controls shared by installed platform shells."""
import asyncio
import json
import time
from aiohttp import web

from ..state import PHASE_WAIT_BITE, PHASE_COOLDOWN
from .diagnostics import snapshot

GRACE_SECONDS = 5
SETTLEMENT_SECONDS = 30


def probe(port):
    # get_login_info continues to return the last account after QQ logs out.
    from .. import anchor
    result = anchor.http_json(port, "/get_status", timeout=2)
    if not isinstance(result, dict) or result.get("retcode", 0) != 0:
        return None
    data = result.get("data")
    if isinstance(data, dict) and type(data.get("online")) is bool:
        return data["online"]
    return None


async def check_login(p, uid):
    entry = getattr(p, "anchor_entries", {}).get(uid) or {}
    if entry.get("protocol") != "anchor":
        p._qq_online.pop(uid, None)
        return
    try:
        port = int(entry.get("anchor_http_port") or 3000)
        online = await asyncio.to_thread(probe, port)
    except (ImportError, AttributeError, TypeError, ValueError, OSError):
        return
    if online is not None and p.anchor_entries.get(uid) is entry:
        p._qq_online[uid] = online


async def monitor(p):
    while True:
        entries = getattr(p, "anchor_entries", {}) or {}
        for uid in list(p._qq_online):
            if uid not in entries:
                p._qq_online.pop(uid, None)
        await asyncio.gather(*(check_login(p, uid) for uid in list(entries)))
        from . import bundled
        await bundled.sync(p.plugins)
        await asyncio.sleep(15)


def busy(p, uid):
    return (p._accounts.get(uid, {}).get("phase") == PHASE_WAIT_BITE
            or uid in p._bite_sending or uid in p._reeling)


def cancel_pause(p, uid):
    timer = p._pause_timers.pop(uid, None)
    if timer:
        timer.cancel()
    state = p._accounts.get(uid, {})
    state.pop("pause_wait", None)
    return state.pop("pause_after_reel", False)


def _schedule(p, uid, wait):
    # Use one timer per waiting account. Persist the deadline so a restart or
    # a late timer can also be handled by the ordinary account tick.
    old = p._pause_timers.pop(uid, None)
    if old:
        old.cancel()

    def expire():
        p._pause_timers.pop(uid, None)
        if p._accounts.get(uid, {}).get("pause_wait") is wait:
            finish_pause(p, uid)

    p._pause_timers[uid] = asyncio.get_running_loop().call_later(
        max(0, wait["until"] - time.time()), expire)


def _wait(p, uid, group, stage, until):
    wait = dict(group=str(group), stage=stage, until=until)
    p._accounts[uid]["pause_wait"] = wait
    _schedule(p, uid, wait)
    p._save_state(force=True)


def offering_prompt(p, uid, group, variant):
    state = p._accounts.get(uid, {})
    if not state.get("pause_after_reel"):
        return
    wait = state.get("pause_wait") or {}
    if str(group) != str(wait.get("group") or p._acc_get_for(uid, "group_b", "")):
        return
    # A prompt can arrive before the reel send coroutine returns. Do not
    # extend the timeout for a duplicate delivered by another protocol.
    if not wait and uid not in p._reeling and uid not in p._bite_sending:
        return
    if wait and wait["until"] <= time.time():
        finish_pause(p, uid)
        return
    if wait and wait["stage"] != "grace":
        return
    hold = state.get("shade_hold") or {}
    if variant == "shade" and hold.get("group") == str(group) and hold.get("until", 0) > time.time():
        _wait(p, uid, group, "skip", hold["until"])
    else:
        _wait(p, uid, group, variant, time.time() + SETTLEMENT_SECONDS)


def offering_end(p, uid, group, variant=None):
    wait = p._accounts.get(uid, {}).get("pause_wait") or {}
    if (wait.get("stage") not in ("fire", "shade", "skip") or wait["group"] != str(group)
            or variant and variant != wait["stage"]):
        return
    if wait["stage"] == "skip" and p._accounts[uid].get("shade_hold"):
        return
    wait.update(stage="done", until=time.time())
    finish_pause(p, uid)


def finish_pause(p, uid, *, reeled=False):
    """Return true if this tick must not start more work for the account."""
    state = p._accounts.get(uid, {})
    if not state.get("pause_after_reel"):
        return False
    if reeled and state.get("phase") == PHASE_WAIT_BITE:
        state["phase"] = PHASE_COOLDOWN
    wait = state.get("pause_wait")
    if reeled and not wait:
        group = state.get("last_reel_group") or p._acc_get_for(uid, "group_b", "")
        hold = state.get("shade_hold") or {}
        if hold.get("group") == str(group) and hold.get("until", 0) > time.time():
            _wait(p, uid, group, "skip", hold["until"])
        else:
            _wait(p, uid, group, "grace", time.time() + GRACE_SECONDS)
        return True
    # The outer bite handler still owns its lock when cmd_reel reports success.
    # A fast bot may already have settled the offering during that send.
    if not reeled and (uid in p._reeling or uid in p._bite_sending):
        return True
    if not wait and state.get("phase") == PHASE_WAIT_BITE:
        return False
    if wait and wait["until"] > time.time():
        if uid not in p._pause_timers:
            _schedule(p, uid, wait)
        return True
    p._set_account_override(uid, "enabled", False)
    cancel_pause(p, uid)
    stage = (wait or {}).get("stage")
    reason = {"grace": "未遇到精灵", "fire": "等待火精灵结算超时",
              "shade": "等待幽影结算超时", "skip": "幽影保护到期",
              "done": "献祭流程结束"}.get(stage, "本竿结束")
    p._log_event_for(uid, f"[暂停] {reason}，已停止自动钓鱼")
    p._save_state(force=True)
    return True


def annotate(p, row):
    uid = str(row.get("uin") or "")
    row["pause_after_reel"] = bool(p._accounts.get(uid, {}).get("pause_after_reel"))
    if uid in p._qq_online:
        row["qq_online"] = p._qq_online[uid]
        if not p._qq_online[uid]:
            row["hub_connected"] = False
            if "connected" in row:
                row["connected"] = False


def middleware(p):
    from ..webui.common import _check_token

    @web.middleware
    async def controls(request, handler):
        path = request.path
        body = {}
        if request.method == "POST" and path in ("/api/action", "/api/config"):
            if not _check_token(p, request):
                return await handler(request)
            try:
                body = await request.json()
            except (ValueError, TypeError):
                return await handler(request)
            if not isinstance(body, dict):
                return await handler(request)
            if path == "/api/action" and body.get("action") in ("enable", "disable"):
                uid = str(body.get("uin") or request.query.get("uin") or p._default_uin)
                state = p._accounts.get(uid, {})
                if (body["action"] == "disable" and (busy(p, uid) or state.get("pause_after_reel"))
                        and p._acc_get_for(uid, "enabled", False) and p._qq_online.get(uid) is not False):
                    state["pause_after_reel"] = True
                    p._save_state(force=True)
                    return web.json_response(dict(ok=True, uin=uid, action="disable",
                                                  pause_after_reel=True, message="本竿结束后暂停"))
                if cancel_pause(p, uid):
                    p._save_state(force=True)
                    if body["action"] == "enable":
                        return web.json_response(dict(ok=True, uin=uid, action="enable", message="已取消暂停"))
        response = await handler(request)
        if response.status != 200:
            return response
        if path == "/api/config" and request.method == "POST":
            for key in ("accounts", "account_reset"):
                changes = body.get(key)
                if isinstance(changes, dict):
                    for uid, fields in changes.items():
                        if isinstance(fields, (dict, list)) and "enabled" in fields:
                            if cancel_pause(p, uid):
                                p._save_state(force=True)
        elif path in ("/api/status", "/api/accounts") and request.method == "GET":
            result = json.loads(response.body)
            for row in result.get("accounts", []):
                annotate(p, row)
                if path == "/api/status" and request.query.get("tasks") == "1":
                    row["runtime"] = snapshot(p, str(row["uin"]))
            if path == "/api/status":
                annotate(p, result)
                for row in result.get("hubs", []):
                    annotate(p, row)
            response.text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        elif path.startswith("/api/accounts/") and path.endswith(("/login", "/restart", "/force_qr")):
            uid = str(request.match_info.get("uin") or "")
            await check_login(p, uid)
            result = json.loads(response.body)
            if p._qq_online.get(uid) is False and result.get("state") in ("online", "online_no_hub"):
                result["state"] = "offline"
                result["qq_online"] = False
                response.text = json.dumps(result, ensure_ascii=False)
        return response
    return controls
