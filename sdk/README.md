# API 5 本地开发

在主仓库根目录使用安装了本体依赖的 Python 执行以下命令。

```powershell
python tools/plugin_cli.py new MyPlugin
python tools/plugin_cli.py check MyPlugin
python tools/plugin_cli.py replay MyPlugin
python tools/plugin_cli.py build MyPlugin
```

- `new` 在空目录创建一个北京时间每天 8 点执行的示例。修改 ID、版本和权限后再分发。
- `check` 编译 Python 并检查 Windows 和 Android 通用清单。单平台专用包请在目标平台检查。
- `replay --event event.json` 调用一次自己的 handle 函数。输入示例为 `{"event":"on_clock","data":{"key":"daily"}}`。仅查看返回值，不执行计划。回放依然会运行插件 Python，只测试可信代码。
- `build` 在同级目录生成未签名 ZIP，不覆盖已有文件。项目签名由维护者另行完成。本地信任绑定生成包的 SHA-256。重新构建后请以新包为准。
- 在 main.py 或 task.py 独占一行写 `# include:fish_plugin` 引入 [SDK](fish_plugin.py)。使用 `supports(c, workflows=1)` 检查能力。工作流可返回 `workflow(wait(2), command("query", page=1))`，前提是已在清单声明相应权限与模板。
- 后台任务可在自己的数据目录创建 `Storage(directory)`。用 `migrate([upgrade1, upgrade2])` 顺序迁移 SQLite，函数接收连接并在本次事务内执行 SQL。历史函数保持顺序，只在尾部追加。用 `cache("key", data, ttl=300)` 和 `get("key")` 控制临时缓存，用完调用 `close()`。存储目录、数据表和业务迁移由作者负责。
- [金币分配示例](funding_plan.py) 只提供纯函数，放入商店插件并在收到 shop_funding_plan 时调用。不要在回调里自己发命令。

参阅[插件开发指南](../docs/插件开发指南.md)和[测试样例](../tests/test_api5.py)。
