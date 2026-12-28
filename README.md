# FishMeow 与 FishDroid

[7.1.8 更新说明](docs/更新日志-7.1.8.md) · 修复双生冷却后的延期补发，优化道具计划与自动记录识别。

[Linux 7.1.8 安装与升级指南](platforms/linux/README.md) · Ubuntu 22.04 x86_64 独立测试版

[7.0.4 更新说明](docs/更新日志-7.0.4.md) · 限定自动商店购买时机，满包后等待正常背包刷新。

[7.0.3 更新说明](docs/更新日志-7.0.3.md) · 自动商店共享每日货架，记住玩家身份，复用正常背包识别结果。

[7.0.2 更新说明](docs/更新日志-7.0.2.md) · 自动商店复用钓鱼记录余额，修复身份查询反复重试。

**[群指令使用指南](docs/群指令使用指南.md)** · 查祭品和收益、切换账号模式、发送消息、使用 `/fish` 控制台、设置自定义口令。

Windows 和 Android 共用 `app/` 中的 Python 钓鱼引擎、账号状态、消息解析和控制台 API。Windows 使用 `web/` 中的默认控制台，Android 使用其发行包提供的页面。自定义 UI 源码存放在 `custom-ui/`。

## 运行 Windows 版

使用 Python 3.12 安装 `requirements.txt`，再运行 `python -m app.run`。解压 PC core 包后也可以双击 `start.bat`。默认控制台监听本机 6190 端口。本仓库的 PC core 是协议无关的共享核心开发包，不包含完整 PC 版的账号与协议适配层。PC 完整发行版须从本地部署覆盖层构建，以保留现有账号接入和协议能力。

从旧 PC 安装迁移时，建议先用独立目录启动并配置外部协议客户端。账号与状态文件仍采用 `config/` 和 `data/` 下的原格式。旧版导入的自定义 UI 会在首次启动时迁入 `data/custom-ui/`。

## 构建发行包

```powershell
python tools/build_release.py pc
python -m pip install cryptography
python tools/build_release.py android --env-stamp <环境版本> --min-app <App版本号> --key-file <本机签名私钥>
python tools/build_release.py cloud --key-file <本机签名私钥> --out dist/<版本>
```

PC core 和 Android 热更包都从当前 `app/` 取共享钓鱼逻辑，输出到 `dist/`，并生成 SHA-256 校验文件。Android 热更针对已有 APK，签名必须与目标 APK 内置的证书匹配。使用 `--local-overlay` 可以从仓库外提供平台启动、账号接入、协议适配和界面文件。平台连接组件、账号配置、签名材料和运行时不上传到公开仓库。

验证两份归档、共享核心及 Android 签名：

```powershell
python tools/verify_release.py <PC核心包> <Android热更包> --certificate <目标APK的发布证书> --env-stamp <环境版本> --min-app <App版本号>
```

`android-ui/` 保存可独立维护的 Android 界面资源。完整 APK 的启动器和运行环境仍由本地 Android 工程构建。账号配置、运行数据、日志、签名材料、平台运行环境和发行包保存在本机。

## GitHub 云端更新

- Windows 完整版请使用保留本机接入组件的更新器。安卓需先安装原签名的 v39 或更高版本启动器。共享热更不能作为完整包手动导入。
- 打开或刷新控制台时，每台设备每小时最多自动检测一次。点击「检测更新」可随时检查，也可访问 `/update`。客户端匿名访问 GitHub Releases，无需配置 GitHub 凭据。
- 发现新版后，选择「立即更新」才会下载。校验通过后等待各账号收竿再安装并重启。选择「稍后」会保留当前版本。
- 执行 `cloud` 构建后，创建 `v<引擎版本>` 的稳定 Release，上传 PC ZIP、安卓共享 ZIP、`update.json` 和 `update.sig`。签名私钥、本地覆盖层、完整安装包只保存在本机。

自定义界面的接口、导入示例和兼容规则见 [自定义 UI 指南](docs/自定义UI开发指南.md)。
