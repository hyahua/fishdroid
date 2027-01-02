"""Build-time Linux overlays on the signed POSIX baseline."""
def integrate(files, base, patch, version):
    files['launcher.py']=(base/'launcher.py').read_bytes()
    files['app/linux_ops.py']=(base/'linux_ops.py').read_bytes()
    files['app/cloud_guard.py']=b'from .linux_ops import available_mb\n'
    assert f'VERSION = "{version}"'.encode() in files["app/main.py"]
    integrate_storage(files, base, patch, version)
    integrate_ui(files, base, patch)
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
    patch("app/runtime_"+version.replace(".", "_")+".py",'    async def _send(self, group_id, text, with_at, label=None, reason=""):','''    async def _send(self, group_id, text, with_at, label=None, reason=""):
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
    patch('test.py',"Main.VERSION=='7.1.1'",f"Main.VERSION=='{version}'")


def with_shared_qq_root(source, base):
    # The signed POSIX baseline can predate the shared QQ root permission checks.
    shared = (base.parents[1] / 'app/retention.py').read_text(encoding='utf-8')
    return (source[:source.index('def _qq_data_root(')]
            + shared[shared.index('def _qq_data_root('):shared.index('_QQ_USAGE_CACHE:')]
            + source[source.index('_QQ_USAGE_CACHE:'):])


def integrate_storage(files, base, patch, version):
    files['app/linux_media.py'] = (base / 'linux_media.py').read_bytes()
    name = 'app/retention.py'
    source = with_shared_qq_root(files[name].decode(), base)
    source = (source[:source.index('def qq_cache_usage(')]
              + 'from .linux_media import qq_cache_usage, cleanup_qq_media\n\n'
              + source[source.index('_STORAGE_CACHE:'):source.index('def _prune_qq_tree(')]
              + source[source.index('def run_retention('):])
    assert 'qq_media = cleanup_qq_media(' in source and 'def storage_usage(' in source
    files[name] = source.encode()
    patch('app/_conf_schema.json', '自动清理 QQ 内存/缓存', '自动清理 QQ 媒体缓存')
    patch('app/_conf_schema.json', '直接删除整个 nt_data 文件夹', '清理全部媒体分类和日志')
    patch('app/_conf_schema.json',
          '开启后不再按分类/保留天数筛选，直接把 <QQ数据根>/<QQ号>/nt_qq/nt_data 里的文件全部删除；聊天库 nt_db 不动。',
          '仅清理已核对账号的图片、表情、视频、语音和日志。保留近 10 分钟和检测到的在用文件，跳过数据库和登录数据。')
    patch(f'web/assets/console-{version}.js',
          '会直接清空每个账号的 nt_qq/nt_data（图片/表情/视频/语音/日志等缓存），',
          '将按当前规则清理已核对账号的媒体缓存和日志，')
    patch('web/assets/update-check.js', '清空全部账号的 nt_data，忽略保留时间和分类',
          '清理已核对账号的媒体和日志，保留近 10 分钟和正在使用的文件')
    patch('web/assets/update-check.js', '整目录清理会忽略分类和保留时间，清空所有账号的 nt_data 缓存。',
          'Linux 会清理已核对账号的图片、表情、语音、视频和日志，保留近 10 分钟和正在使用的文件。')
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
    patch(html, 'console-pc.js?v=5.22.25&amp;layout=2', f'console-pc.js?v=linux-{version}')
    js = f'web/assets/console-{version}.js'
    script = files[js].decode()
    a = script.index('      storageUsed:')
    b = script.index('      appVersion:', a)
    patch(js, script[a:b], '      ...linuxStorage(s.storage),\n')
    a = script.index('  function mbText(v) {')
    b = script.index('\n  }', a) + 4
    patch(js, script[a:b], (base / 'storage.js').read_text('utf8').rstrip())
    patch('web/assets/update-check.js', """const storeCard=one('[data-bind="storageFree"]')""",
          """const storeCard=one('[data-bind="storageLimit"]')""")


def integrate_ui(files, base, patch):
    """Keep the Linux storage section, insert the shared theme manager after it."""
    page = 'web/ui-12.html'
    shared = (base.parents[1] / page).read_text('utf8')
    start = shared.rindex('          <div class="card"', 0, shared.index('data-act="import_ui"'))
    card = shared[start:shared.index('\n          </div>', shared.index('data-list="custom_uis"'))] + '\n          </div>'
    html = files[page].decode()
    if 'data-act="import_ui"' not in html:
        offset = html.index('\n        </div>\n      </section>', html.index('data-act="qq_media_cleanup"'))
        files[page] = (html[:offset] + '\n' + card + html[offset:]).encode()
    html = files[page].decode()
    for marker in ('data-act="import_ui"', 'data-act="reset_ui"', 'data-list="custom_uis"',
                   'id="ui-zip"', 'id="ui-id"', 'data-bind="storageLimit"'):
        if html.count(marker) != 1:
            raise ValueError('Missing or duplicated Linux UI control: ' + marker)
    manager = 'web/ui-manager.html'
    files[manager] = (base.parents[1] / manager).read_bytes()
    files[manager] = files[manager].replace(b'fishdroid.token', b'fishing.token')
    patch(manager, "    var url = path + (path.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(token);",
          "    var url = path; opts.headers = Object.assign({}, opts.headers, {'X-Token': token});")
