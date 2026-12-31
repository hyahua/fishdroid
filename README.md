# FishAuto · FishMeow / FishDroid

Windows、Android 和 Linux 共用一套钓鱼核心，支持多账号调度、背包和钓鱼记录识别、道具管理、收益统计与插件扩展。

**8.0.2** 修复 Linux QQ 缓存清理，优化小内存服务器的 OCR 回收，快捷暂停等待精灵结算。[本次更新](docs/更新日志-8.0.2.md) · [历次更新](docs/releases/README.md) · [文档导航](docs/README.md)

## 安装与更新

| 平台 | 首次使用 | 已有控制台 |
| --- | --- | --- |
| Windows · FishMeow | 使用带运行环境和账号接入组件的 Windows 完整版 | [Windows 热更](https://github.com/hyahua/fishdroid/releases/latest) |
| Android · FishDroid | 使用原签名的 ARM64 APK，当前云更新要求启动器版本码至少为 46 | [Android 热更](https://github.com/hyahua/fishdroid/releases/latest) |
| Linux · 测试版 | Ubuntu 22.04 x86_64，按 [Linux 安装与迁移指南](platforms/linux/README.md) 准备 7.1.2 启动器 | [Linux 8.0.2 热更](https://github.com/hyahua/fishdroid/releases/tag/linux-v8.0.2) |

在控制台点击「检测更新」，或访问本机控制台的 `/update`。打开或刷新控制台时，每台设备每小时最多自动检测一次。确认更新后，客户端会下载对应平台的包、校验签名并等待收竿后安装。访问公开更新无需 GitHub 凭据。

热更 ZIP 供已有安装使用。首次安装请先准备对应平台的运行环境和启动器。升级前建议备份配置和历史数据。请保管好控制台地址中的访问令牌。

## 常用功能

| 我想做什么 | 从这里开始 |
| --- | --- |
| 查收益、查祭品、切换模式或自定义指令 | [群指令使用指南](docs/群指令使用指南.md) |
| 核对背包上限、设置保留数量 | [道具持有上限](docs/道具持有上限.md) · [更好的道具](https://github.com/hyahua/fishdroid-plugins/tree/main/examples/plugins/better_items) |
| 安装或升级扩展 | [插件市场](https://github.com/hyahua/fishdroid-plugins) |
| 制作主题 | [自定义 UI 指南](docs/自定义UI开发指南.md) · [主题源码](custom-ui/) |
| 开发插件 | [插件开发指南](docs/插件开发指南.md) · [SDK](sdk/README.md) · [示例](examples/plugins/) |

使用「全收集」时，先将本体更新到 7.1.17 或更高版本，再安装「更好的道具」2.3.1 或更高版本。在「道具管理」中选择作用范围，点击排序右侧的「全收集」，核对后保存。插件可执行代码，请只安装可信来源的插件并核对账号与群授权。

## 参与维护

[控制台模块与排查指南](docs/控制台维护指南.md) · [本地运行、测试与发行](docs/构建与验证.md)

| 目录 | 内容 |
| --- | --- |
| [app](app/) · [app/webui](app/webui/) | 共享核心、账号状态、消息、调度、OCR 和控制台 API |
| [web](web/) · [android-ui](android-ui/) · [custom-ui](custom-ui/) | 默认网页、Android 原生资源和独立主题 |
| [platforms](platforms/) | 各平台守护与适配、Linux 构建和安装 |
| [tools](tools/) · [tests](tests/) | 构建、签名、校验工具及回归用例 |
| [sdk](sdk/) · [examples/plugins](examples/plugins/) | 插件开发工具和随仓示例 |
| [docs](docs/README.md) | 使用指南、开发说明和版本记录 |

[协议组件](https://github.com/hyahua/fishauto-protocol/releases)和[插件市场](https://github.com/hyahua/fishdroid-plugins)单独维护。请勿提交账号目录、日志、令牌、私钥、运行时或本地发行包。
