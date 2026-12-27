"""Build-time Linux overlays on the signed POSIX baseline."""
def integrate(files, base, patch):
    files['launcher.py']=(base/'launcher.py').read_bytes()
    files['app/linux_ops.py']=(base/'linux_ops.py').read_bytes()
    files['app/cloud_guard.py']=b'from .linux_ops import available_mb\n'
    patch('app/main.py','VERSION = "7.1.1"','VERSION = "7.1.2"')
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
    patch('app/runtime_7_1_1.py','    async def _send(self, group_id, text, with_at, label=None, reason=""):','''    async def _send(self, group_id, text, with_at, label=None, reason=""):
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
    patch('test.py',"Main.VERSION=='7.1.1'","Main.VERSION=='7.1.2'")
