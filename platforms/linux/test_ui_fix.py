"""Run against a local Linux core zip and the standalone custom UI fix."""
import asyncio
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import zipfile


async def smoke():
    from aiohttp import web, FormData
    from aiohttp.test_utils import TestServer, TestClient
    from app import linux_access
    from app.webui import ui_api as ui, status_api
    app = web.Application()
    app["plugin"] = SimpleNamespace(_get=lambda k, d: "fake-token")
    ui.CUSTOM_DIR = Path.cwd() / "temp-themes"
    ui.ACTIVE_FILE = ui.CUSTOM_DIR / "active.json"
    app.router.add_get("/api/status", lambda r: web.json_response({}))
    app.router.add_get("/ui-{ui}.html", status_api.handle_ui)
    app.router.add_get("/ui-manager", status_api.handle_ui_manager)
    app.router.add_get("/api/ui/list", ui.handle_list)
    app.router.add_post("/api/ui/import", ui.handle_import)
    app.router.add_post("/api/ui/activate", ui.handle_activate)
    app.router.add_delete("/api/ui/{id}", ui.handle_delete)
    app.router.add_get("/custom/{id}/{file:.*}", ui.handle_static)
    with patch("ssl.SSLContext.load_cert_chain"):
        linux_access.secure(app)
    async with TestClient(TestServer(app)) as client:
        headers = {"X-Token": app["plugin"]._get("webui_token", ""), "X-Console-Login": "1"}
        async def login(expected=""):
            r = await client.get("/api/status", headers=headers)
            assert r.status == 200 and r.headers.get("X-Fish-UI", "") == expected
            return {"Cookie": "fish_page" + "=" + r.cookies["fish_page"].value}
        assert (await client.get("/api/ui/list")).status == 403
        cookie = await login()
        html = await (await client.get("/ui-12.html", headers=cookie)).text()
        assert 'data-act="import_ui"' in html and 'data-bind="storageLimit"' in html
        page = await (await client.get("/ui-manager", headers=cookie)).text()
        assert "fishing.token" in page and "X-Token" in page
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("index.html", "<h1>demo</h1>")
        form = FormData()
        form.add_field("file", buf.getvalue(), filename="demo.zip")
        r = await client.post("/api/ui/import", data=form, headers=headers)
        assert (await r.json())["id"] == "demo"
        preview = await (await client.get("/custom/demo/")).text()
        assert preview.startswith("<h1>demo</h1>") and "update-check.js" in preview
        async def activate(name):
            r = await client.post("/api/ui/activate", headers=headers, json={"id": name})
            assert (await r.json())["ok"]
        await activate("demo")
        await login("demo")
        await activate("")
        await login()
        await activate("demo")
        assert (await client.delete("/api/ui/demo", headers=headers)).status == 200
        await login()
        ui._set_active("missing")
        await login()
        print("UI routes OK")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d, zipfile.ZipFile(sys.argv[1]) as core, zipfile.ZipFile(sys.argv[2]) as fix:
        ns = {"__name__": "test"}
        exec(fix.read("__main__.py"), ns)
        channel = Path(d).resolve() / "data/linux-releases"
        channel.mkdir(parents=True)
        (channel / "active").write_text("8.0.7")
        base = channel / "8.0.7"
        core.extractall(base)
        page = base / "web/ui-manager.html"
        original = page.read_bytes()
        page.write_bytes(b"modified")
        try:
            ns["apply"](channel, fix)
        except SystemExit as exc:
            assert "ui-manager" in str(exc)
        else:
            raise AssertionError("overwrote modified file")
        page.write_bytes(original)
        ns["apply"](channel, fix)
        ns["apply"](channel, fix)
        assert len(list(channel.glob("backup-*"))) == 1
        sys.path.insert(0, str(base))
        cwd = Path.cwd()
        try:
            os.chdir(base)
            asyncio.run(smoke())
        finally:
            os.chdir(cwd)
