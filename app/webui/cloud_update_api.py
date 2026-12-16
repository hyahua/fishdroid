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
        command = await request.json()
        action = command["action"]
        if action == "settings":
            enabled = command["enabled"]
            token = command.get("github_token")
            if type(enabled) is not bool or (token is not None and
                    (not isinstance(token, str) or len(token) > 256 or any(ch.isspace() for ch in token))):
                raise ValueError
            updater.save(enabled, token)
        elif action in {"check", "install"}:
            if updater.install_lock.locked():
                return web.json_response({"error": "正在手动导入更新包"}, status=409)
            updater.check(install=action == "install")
        else:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return web.json_response({"error": "更新设置无效"}, status=400)
    return web.json_response(updater.status(), headers={"Cache-Control": "no-store"})
