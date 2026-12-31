"""Console controls shared by installed platform shells."""
import asyncio
import json
from aiohttp import web

from ..state import PHASE_WAIT_BITE, PHASE_COOLDOWN
from .diagnostics import snapshot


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
        await asyncio.sleep(15)


def busy(p, uid):
    return (p._accounts.get(uid, {}).get("phase") == PHASE_WAIT_BITE
            or uid in p._bite_sending or uid in p._reeling)


def finish_pause(p, uid, *, reeled=False):
    state = p._accounts.get(uid, {})
    if not state.get("pause_after_reel") or (not reeled and busy(p, uid)):
        return False
    if reeled and state.get("phase") == PHASE_WAIT_BITE:
        state["phase"] = PHASE_COOLDOWN
    p._set_account_override(uid, "enabled", False)
    state.pop("pause_after_reel", None)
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
                if (body["action"] == "disable" and busy(p, uid)
                        and p._acc_get_for(uid, "enabled", False) and p._qq_online.get(uid) is not False):
                    state["pause_after_reel"] = True
                    p._save_state(force=True)
                    return web.json_response(dict(ok=True, uin=uid, action="disable",
                                                  pause_after_reel=True, message="本竿结束后暂停"))
                if state.pop("pause_after_reel", None):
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
                            if p._accounts.get(uid, {}).pop("pause_after_reel", None):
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
