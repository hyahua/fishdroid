"""Single-use QR requests for older Windows account adapters."""
from contextvars import ContextVar
from functools import wraps
import json
import logging
import time

from aiohttp import web

LOG = logging.getLogger("fishing")
_requested = ContextVar("explicit_qr_account", default="")
OLD = "c73673e0ab1e1858bce50c6e2c1696b697e31d1e613a96a888fff46e1374847d"
CURRENT = "3ee93b647c971d072fda5a6ca91186f4e906aad54676f5743c226249e08d57f9"

# These additions only apply to a verified revision in the local account directory.
# Do not change the installation template, stored credentials or automatic startup.
_ONCE = """  // 仅消费这次由用户明确发起的扫码请求。普通重启仍使用已有登录态。
  let directQr = false;
  const once = path.join(DIR, '.fish-qr-once.json');
  if (fs.existsSync(once)) {
    const ticket = JSON.parse(fs.readFileSync(once, 'utf8'));
    fs.unlinkSync(once);
    const remaining = Number(ticket.until) - Date.now();
    directQr = !!uin && ticket.account === uin && remaining > 0 && remaining <= 120000;
    if (directQr) log('[login] 用户请求直接扫码');
  }
  try { fs.unlinkSync(path.join(DIR, '扫码.png')); } catch (_) {}
"""
_IDENTITY = """    if (uin && ref.value.uin && String(ref.value.uin) !== uin) {
      log('[login] 扫码账号不匹配，取消接入');
      return { attempted: true, ok: false };
    }
"""


def prepare(home, files):
    path = home / "lib.cjs"
    if home.is_symlink() or path.is_symlink() or not path.is_file():
        return False
    src = path.read_bytes()
    digest = files._digest(src)
    if digest != OLD:
        return digest == CURRENT
    lines = src.replace(b"\r\n", b"\n").splitlines(keepends=True)
    for index in (1728, 1810):
        lines[index] = lines[index].replace(b") {", b" && !directQr) {")
    lines[1907] = lines[1907].replace(b" = ", b" = directQr || (", 1).replace(b";", b");")
    lines.insert(1949, _IDENTITY.encode())
    lines.insert(1488, _ONCE.encode())
    data = b"".join(lines)
    if files._digest(data) != CURRENT or path.read_bytes() != src:
        raise RuntimeError("扫码组件校验未通过，请使用本地升级包")
    files._atomic(path, data)
    return True


@web.middleware
async def explicit_qr(request, handler):
    # The existing account handlers still authenticate and validate the request.
    if request.method != "POST" or not request.path.startswith("/api/accounts"):
        return await handler(request)
    uid = str(request.match_info.get("uin") or "")
    if request.path != "/api/accounts/" + uid + "/force_qr":
        if request.path not in ("/api/accounts", "/api/accounts/" + uid + "/password"):
            return await handler(request)
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            return await handler(request)
        if not isinstance(data, dict):
            return await handler(request)
        add = request.path == "/api/accounts" and data.get("op") == "add"
        if request.path == "/api/accounts" and not add:
            return await handler(request)
        if str(data.get("login_mode") or ("qr" if add else "password")).strip().lower() != "qr":
            return await handler(request)
        if add:
            uid = str(data.get("uin") or "").strip()
    token = _requested.set(uid)
    try:
        return await handler(request)
    finally:
        _requested.reset(token)


def bind(adapter, files):
    if hasattr(adapter, "request_qr_once") or not getattr(adapter, "_shared_guard_bound", False):
        return None
    if getattr(adapter, "_qr_bound", False):
        return explicit_qr
    original_start = adapter.start
    original_login = adapter.login_state
    last = {}

    @wraps(original_start)
    def start(uin, **kw):
        uid = str(uin)
        if uid == _requested.get() and uid.isascii() and uid.isdigit():
            home = adapter.home_dir(uid)
            if home.resolve().parent != adapter.HOMES_DIR.resolve():
                raise ValueError("无效的账号目录")
            if not adapter.running(uid) and prepare(home, files):
                # Old force-QR handlers clear the account before restarting.
                if not adapter.read_config(uid).get("uin"):
                    adapter.set_uin(uid, uid)
                if str(adapter.read_config(uid).get("uin")) != uid:
                    raise RuntimeError("扫码账号与配置不一致")
                (home / "扫码.png").unlink(missing_ok=True)
                marker = home / ".fish-qr-once.json"
                ticket = {"account": uid, "until": int(time.time() * 1000) + 120000}
                files._atomic(marker, json.dumps(ticket).encode())
                LOG.info("evt=login.direct_qr uin=%s", uid)
                try:
                    return original_start(uin, **kw)
                except Exception:
                    marker.unlink(missing_ok=True)
                    raise
            LOG.info("evt=login.keep_adapter uin=%s", uid)
        return original_start(uin, **kw)

    @wraps(original_login)
    def login(uin, *args, **kw):
        result = original_login(uin, *args, **kw)
        state = result.get("state")
        signals = result.get("signals") or {}
        crashes = (signals.get("guard") or {}).get("crashes", 0)
        if state not in ("online", "online_no_hub", "stopped"):
            lines = "\n".join(adapter.tail_log(uin, 200))
            offset = max(lines.rfind(s) for s in ("] 启动协议", "==== 独立进程模式启动", "==== 真登录开始"))
            recent = lines[max(0, offset):]
            stages = {
                "waiting_qr": ("二维码图已存", "二维码链接："),
                "scanned": ("已扫码，等确认", "正在等手机确认"),
                "qr_retry": ("扫码会话失败", "轮的码没用了", "请求二维码失败", "存二维码图失败"),
                "connecting": ("==== 登录成功", "扫码登录成功"),
                "failed": ("独立进程：没登上", "不出二维码", "密码登录抛了", "需要人工"),
            }
            pos, step = max((recent.rfind(k), v) for v, keys in stages.items() for k in keys)
            if "扫码账号不匹配" in recent:
                state = "failed"
            elif pos >= 0 and not result.get("verify"):
                state = step
            elif state == "starting" and crashes:
                state = "retrying"
            if state == "waiting_qr" and result.get("qr"):
                try:
                    result["qr"]["rev"] = str(adapter.qr_file(uin).stat().st_mtime_ns)
                except (AttributeError, OSError):
                    result["qr"] = None
            else:
                result["qr"] = None
            result["state"] = state
        if last.get(uin) != (state, crashes):
            last[uin] = (state, crashes)
            LOG.info("evt=login.stage uin=%s state=%s crashes=%s", uin, state, crashes)
        return result

    adapter.start = start
    adapter.login_state = login
    adapter._qr_bound = True
    return explicit_qr


def console(text):
    return (text.replace('Math.floor((st.qr.age || 0) / 30)', 'encodeURIComponent(st.qr.rev || Math.floor((st.qr.age || 0) / 30))')
            .replace(' + st.qr.link + "</div>"', ' + escText(st.qr.link) + "</div>"')
            .replace('if (st && String(st.state || "").indexOf("online") === 0)', 'if (st && st.state === "online")')
            .replace('const LOGIN_TEXT = {', 'const LOGIN_TEXT = {scanned:"已扫码，请在手机 QQ 确认",connecting:"已确认，等待连接",qr_retry:"正在换码",retrying:"守护正在重试",'))
