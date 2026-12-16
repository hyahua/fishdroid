# FishMeow 与 FishDroid

Windows 和 Android 共用 `app/` 中的 Python 钓鱼引擎、账号状态、消息解析和控制台 API。Windows 使用 `web/` 中的默认控制台，Android 使用其发行包提供的页面。自定义 UI 源码存放在 `custom-ui/`。

## 运行 Windows 版

使用 Python 3.12 安装 `requirements.txt`，再运行 `python -m app.run`。解压 PC core 包后也可以双击 `start.bat`。默认控制台监听本机 6190 端口。在「账号 → 添加账号」生成连接参数，然后从外部 OneBot 11 客户端连接该账号的反向 WebSocket。

从旧 PC 安装迁移时，建议先用独立目录启动并配置外部协议客户端。账号与状态文件仍采用 `config/` 和 `data/` 下的原格式。旧版导入的自定义 UI 会在首次启动时迁入 `data/custom-ui/`。

## 构建发行包

```powershell
python tools/build_release.py pc
python -m pip install cryptography
python tools/build_release.py android --env-stamp <环境版本> --min-app <App版本号> --key-file <本机签名私钥>
python tools/build_release.py cloud --key-file <本机签名私钥> --out dist/<版本>
```

PC core 和 Android 热更包都从当前 `app/` 取文件，输出到 `dist/`，并生成对应的 SHA-256 校验文件。Android 热更针对已有 APK，签名必须与目标 APK 内置的证书匹配。使用 `--local-overlay` 可以从仓库外提供已有安装依赖的启动、账号接入和界面文件。覆盖层只在本机构建时读取，且不能替换钓鱼逻辑。

验证两份归档、共享核心及 Android 签名：

```powershell
python tools/verify_release.py <PC核心包> <Android热更包> --certificate <目标APK的发布证书> --env-stamp <环境版本> --min-app <App版本号>
```

`android-ui/` 保存可独立维护的 Android 界面资源。完整 APK 的启动器和运行环境仍由本地 Android 工程构建。账号配置、运行数据、日志、签名材料、平台运行环境和发行包保存在本机。

## GitHub 云端更新

- Windows 首次手动安装支持云端更新的 core，并使用本次 `requirements.txt` 安装依赖。安卓先覆盖安装原签名的 v38 启动器。
- 启动钓鱼服务后打开「云端更新」，为当前设备配置只读的 GitHub 凭据。Windows 也可通过进程环境变量 `FISH_GITHUB_UPDATE_TOKEN` 提供凭据。控制台不会返回保存的凭据。
- 选中「收竿后自动安装」后，运行中的服务会定期检查 GitHub。留空时可以主动检查或点击「下载并安装」。安装会等现有竿结束，更新失败时启动上一版。
- 在本机执行 `cloud` 构建后，在私有仓库创建 `v<引擎版本>` 的稳定 Release。上传 PC ZIP、安卓通用 ZIP、`update.json` 和 `update.sig`。两个平台使用同一清单，各自下载对应包。供签名使用的密钥、带本地覆盖层的兼容包和 APK 保存在本机。

自定义界面的接口、导入示例和兼容规则见 [自定义 UI 指南](docs/自定义UI开发指南.md)。
