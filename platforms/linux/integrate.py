"""Build-time Linux overlays on the signed POSIX baseline."""
def integrate(files, base, patch):
    files['launcher.py']=(base/'launcher.py').read_bytes()
    files['app/linux_ops.py']=(base/'linux_ops.py').read_bytes()
    files['app/cloud_guard.py']=b'from .linux_ops import available_mb\n'
    # Linux-only release over the signed 7.1.3 core. Keep guard imports on its ABI.
    patch('app/main.py','VERSION = "7.1.3"', 'VERSION = "7.1.4"')
    patch('app/main.py','suffix = VERSION.replace(".", "_")', 'suffix = "7_1_3"')
    integrate_storage(files, base, patch)
    patch('app/run.py','    await plugin.on_loaded()', '''    await plugin.on_loaded()
    from app import linux_ops
    if os.getenv("FISH_GUARD_SOCKET") and not getattr(plugin, "_web_runner", None):
        raise RuntimeError("Linux 控制台未能启动")''')
    patch('app/run.py','    stop = asyncio.Event()','''    stop = asyncio.Event()
    monitor = asyncio.create_task(linux_ops.watch(plugin,stop))''')
    patch('app/run.py','        await plugin.on_unloaded()', '''        monitor.cancel()
        await plugin.on_unloaded()''')
    patch('app/run.py','            await asyncio.to_thread(anchor.install_home, uin)', '''            if os.getenv("FISH_GUARD_SOCKET") and anchor.running(uin):
                plugin.anchor_states[uin] = {"ok":True,"note":"已复用协议实例"}
                continue
            await asyncio.to_thread(anchor.install_home, uin)''')
    patch('app/run.py','                res = await asyncio.to_thread(anchor.start, uin)','''                if os.getenv("FISH_GUARD_SOCKET"):
                    await asyncio.sleep(1)
                res = await asyncio.to_thread(anchor.start, uin)''')
    patch('app/ocr.py','if age < 180:', 'if age < 45:')
    patch('app/ocr.py','0 < available_mb() < 180','0 < available_mb() < 210')
    patch('app/runtime_7_1_3.py','    async def _send(self, group_id, text, with_at, label=None, reason=""):','''    async def _send(self, group_id, text, with_at, label=None, reason=""):
        from .linux_ops import timed
        op = self._linux_send(group_id,text,with_at,label,reason)
        return await timed(op) if reason=="reel.auto.bite" else await op

    async def _linux_send(self, group_id, text, with_at, label=None, reason=""):''')
    n='app/cloud_update.py'
    s=files[n].decode()
    a=s.index('    async def latest(')
    b=s.index('    @staticmethod',a)
    s=s[:a]+'''    async def latest(self, session):
        rows = await self._metadata(session, "?per_page=30")
        linux = [x for x in rows if not x.get("draft") and
                 re.fullmatch(r"linux-v[0-9]+[.][0-9]+[.][0-9]+", x.get("tag_name",""))
                 and {"linux.json","linux.sig"} <= {a["name"] for a in x["assets"]}]
        if not linux:
            raise ValueError("尚无可用的 Linux 签名版本")
        return max(linux,key=lambda row:version_tuple(row["tag_name"][7:]))

'''+s[b:]
    a=s.index('            if self.platform == "pc":')
    b=s.index('        except (aiohttp.',a)
    s=s[:a]+'''            from .linux_ops import switch
            (self.folder/"linux.json").write_bytes(data)
            (self.folder/"linux.sig").write_bytes(sig)
            switch()
            await asyncio.sleep(90)
            raise ValueError("Linux 服务未完成更新交接")
'''+s[b:]
    files[n]=s.encode()
    patch(n,'RELEASE_FILE = "update.json"','RELEASE_FILE = "linux.json"')
    patch(n,'RELEASE_SIGNATURE = "update.sig"','RELEASE_SIGNATURE = "linux.sig"')
    patch(n,'self.platform = "android" if os.getenv("FISH_CLOUD_ANDROID") else "pc"','self.platform = "linux"')
    patch(n,'tag != f"v{version}"','tag != f"linux-v{version}"')
    patch(n,'name = f"fish-meow-core-{version}.zip"','''name = f"fishauto-linux-core-{version}.zip"
    if platform!="linux" or spec.get("environment")!="ubuntu22-amd64-v1":
        raise ValueError("Linux 更新包平台不符")''')
    patch(n,'tag.startswith("v")','tag.startswith("linux-v")')
    patch(n,'version_tuple(tag[1:])','version_tuple(tag[7:])')
    files['web/assets/update-check.js']+=b'\n;'+(base/'monitor.js').read_bytes()
    patch('test.py',"Main.VERSION=='7.1.1'","Main.VERSION=='7.1.4'")


def integrate_storage(files, base, patch):
    files['app/linux_storage.py'] = (base / 'linux_storage.py').read_bytes()
    name = 'app/storage_maintenance.py'
    source = files[name].decode()
    start = source.index('def storage_status(')
    assert source[start:].strip().endswith('return result') and source.count('def storage_status(') == 1
    files[name] = (source[:start] + 'from .linux_storage import storage_status\n').encode()
    # The full /api/status path already uses to_thread. Offload both manual paths too.
    for path in ('app/webui/action_api.py', 'app/webui/maintenance_api.py'):
        if path.endswith('action_api.py'):
            patch(path, '    if action == "storage_status":', '    if action == "storage_status":\n        import asyncio')
        patch(path, 'storage_status(plugin)', '(await asyncio.to_thread(storage_status, plugin))')

    html = 'web/ui-12.html'
    page = files[html].decode()
    a = page.index('<h2>存储 <small>当前机器磁盘</small></h2>')
    b = page.index('<div class="acts"', a)
    patch(html, page[a:b], (base / 'storage.html').read_text('utf8'))
    patch(html, 'console-pc.js?v=5.22.25&amp;layout=2', 'console-pc.js?v=linux-7.1.4')
    js = 'web/assets/console-pc.js'
    script = files[js].decode()
    a = script.index('      storageUsed:')
    b = script.index('      appVersion:', a)
    patch(js, script[a:b], '      ...linuxStorage(s.storage),\n')
    a = script.index('  function mbText(v) {')
    b = script.index('\n  }', a) + 4
    patch(js, script[a:b], (base / 'storage.js').read_text('utf8').rstrip())
    patch('web/assets/update-check.js', """const storeCard=one('[data-bind="storageFree"]')""",
          """const storeCard=one('[data-bind="storageLimit"]')""")
