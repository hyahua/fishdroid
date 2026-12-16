"""Authenticated console controls for the local cloud updater."""
from aiohttp import web

from .common import WEB_DIR, _check_token


async def handle_cloud_page(request: web.Request) -> web.StreamResponse:
    if not _check_token(request.app["plugin"], request):
        raise web.HTTPForbidden()
    return web.FileResponse(WEB_DIR / "cloud-update.html", headers={"Cache-Control": "no-store"})


async def handle_cloud_update(request: web.Request) -> web.Response:
    plugin = request.app["plugin"]
    if not _check_token(plugin, request):
        raise web.HTTPForbidden()
    updater = plugin.cloud_updater
    if updater is None:
        raise web.HTTPNotFound()
    if request.method == "GET":
        return web.json_response(updater.status(), headers={"Cache-Control": "no-store"})
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    origin = request.headers.get("Origin")
    if origin and origin != f"{request.scheme}://{request.host}":
        raise web.HTTPForbidden()
    try:
        body = await request.json()
        action = body["action"]
        if action not in ("refresh", "check", "install"):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise web.HTTPBadRequest()
    import asyncio
    if updater.install_lock.locked() or getattr(plugin, "_restart_requested", False):
        return web.json_response({"error":"正在更新，请稍后再试"}, status=409)
    busy = updater.task and not updater.task.done()
    if action == "install":
        if (busy or updater.state != "available" or not updater.offer
                or body.get("version") != updater.offer["version"]
                or body.get("confirmed") is not True):
            return web.json_response({"error":"版本已变化，请重新检测"}, status=409)
        updater.task = asyncio.create_task(updater._update(True))
        return web.json_response({"state":"installing"})
    if busy:
        if action == "refresh" or updater.state != "checking":
            return web.json_response({"skipped":True, "state":updater.state})
    else:
        now = __import__("time").time()
        from ..cloud_update import read_json, atomic_json, CHECK_INTERVAL
        stamp = updater.folder / "last-check.json"
        previous = read_json(stamp).get("time")
        if (action == "refresh" and isinstance(previous, (int, float))
                and 0 <= now - previous < CHECK_INTERVAL):
            return web.json_response({"skipped":True})
        updater.folder.mkdir(parents=True, exist_ok=True)
        atomic_json(stamp, {"time":now})
        updater.offer = None
        updater.state = "checking"
        updater.task = asyncio.create_task(updater._update(False))
    await asyncio.shield(updater.task)
    return web.json_response(updater.status(), headers={"Cache-Control":"no-store"})
