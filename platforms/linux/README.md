# FishAuto 8.1.1 Linux 测试版

适用于 Ubuntu 22.04 x86_64 和 systemd。Linux 继续复用 8.1.1 钓鱼核心与 POSIX 协议，新增 OCR 四档设置和插件任务诊断，沿用 7.1.2 启动器。全新安装和首次迁移请先使用下方 7.1.2 安装包，再到控制台检查更新。

## 扫码后仍显示断开

若日志显示扫码成功，但 session 等待 70 秒仍未就绪，先检查服务用户能否写入 QQ 数据目录。8.1.0 起，源码的全新安装脚本会预建私有的 .config。早期安装包可能缺少该目录，普通控制台热更没有权限创建安装根目录下的文件夹。

仅适用于标准安装且 .config 尚不存在的主机。管理员执行以下命令后，在控制台逐个重启离线实例再扫码。勿删除已有的登录数据库，也不要递归更改整个安装目录的所有者。

~~~sh
sudo bash -eu -c '
cd /opt/fishauto
test ! -L .config
if test ! -e .config; then install -d -m 700 -o fishauto -g fishauto .config; fi
runuser -u fishauto -- test -w .config
'
~~~

## 手动导入更新

在已提供导入功能的控制台中，打开「设置 → 维护与界面 → 导入更新」。选择原名为 `fishauto-linux-core-X.Y.Z.zip` 的较新 Linux 热更包。联网时控制台会获取对应的签名清单。离线时在同一文件选择框中同时选择 ZIP、`linux.json` 和 `linux.sig`，三个文件应来自同一次 Linux 发布。

控制台会核对签名、平台、版本、文件大小和摘要，等各账号收竿后再交给 Linux 守护程序切换。导入旧版热更会替换整个控制台，目标版本没有的界面功能也会随之消失。带有此入口的本地修复版已经包含 8.0.7-fix 自定义界面修复，无需再安装这个补丁。独立脚本修复包请按各自发布说明安装。

## 从 Linux 7.1.1 迁移

首次换守护必须停服，建议先在控制台暂停自动抛竿，等待所有账号收竿、回执和查询完成，备份配置与数据。下载并校验 Linux ZIP，解压后执行下面的命令。仅适用于原版 /opt/fishauto 布局，保留现有 QQ、运行环境、证书和账号目录。服务恢复后检查在线状态，再恢复原策略。QQ 登录过期仍需本人扫码。

~~~sh
sudo systemctl stop fishauto
sudo bash upgrade.sh
~~~

## 7.1.2 及之后

- 控制台使用原有检查更新、确认和收竿等待流程。Linux 从同一 GitHub 仓库读取最近 30 条发行记录里的 linux-v 标签，校验 linux.json、linux.sig、平台、版本和包摘要。只升级本体和网页。启动器、系统环境和 QQ 仍需单独维护。Windows 和安卓继续使用原稳定通道。
- 新版在 data/linux-releases 独立目录启动，首次就绪才切换。首次启动失败或 90 秒内未就绪会回到上一个程序版本。回退不撤销已发生的游戏操作或配置变化。
- 守护进程独立保持协议连接，控制台异常退出会重拉。连续 180 秒无心跳会重启控制台。协议进程退出由共享守护退避重试。系统重启或首次迁移仍可能中断会话。
- 总览底部查看 CPU、可用内存、Swap、OCR 队列和最近 100 次成功咬钩收竿发送的中位数、P95。计时从本体开始发送到执行返回，包含本地排队，不含上游消息延迟和机器人回执。
- 低内存时限制为单并发，队列等待时仍受最低内存和原有过期检查约束。模型低内存空闲 45 秒后可释放。恢复阈值高于降级阈值，3 GiB 以下保持单并发。
- 每小时清理超过七天的轮转诊断日志，保留当前日志、收益和献祭记录。监控接口 GET /api/linux/metrics 需要控制台令牌。

## 存储显示

在「设置 → 维护」查看数据目录所在文件系统的已用、总量、可用和保留空间。使用率按 Linux `df` 计算，分母为已用加可用，不包含保留空间。磁盘读取失败时显示「—」。

程序明细按文件大小统计，数据包含快照，排除 data/linux-releases 下的版本副本。运行环境包括当前 app、web、Python 环境、QQ 和协议运行库。协议媒体与 QQ 缓存分列。目录统计在后台线程进行，常规轮询缓存 5 分钟，首次完整状态即可获取。磁盘和配置数值每次完整状态请求重新读取。

清理阈值沿用原配置及计算范围，达到其中任一条件可触发原有维护流程。它们不限制系统盘容量。

## 全新安装

安装程序遇到已有账号 fishauto、服务或安装目录会退出。请勿覆盖正在使用的实例。Linux 使用独立发行包，暂不支持从控制台安装安卓或 Windows 热更。

1. 从 [Linux 发行页](https://github.com/hyahua/fishdroid/releases/tag/linux-v7.1.2) 下载 ZIP 和同名 .sha256 校验文件。执行下面第一组命令。
2. 请自行从 [QQ 官网](https://im.qq.com/linuxqq/index.shtml) 获取 amd64 版 deb，命名为 linuxqq.deb，放进解压目录。程序需要该包中的 wrapper.node。发行包没有附带 QQ。
3. 在解压目录执行第二组命令，将示例地址换成浏览器访问的服务器 IPv4。安装会联网获取系统依赖和锁定版本的 Python 包，创建独立服务账号、随机访问令牌和一年有效的自签名证书。默认没有账号，干跑开启。

```sh
sha256sum -c FishAuto-7.1.2-Linux-x86_64.zip.sha256
unzip FishAuto-7.1.2-Linux-x86_64.zip -d fishauto-install
cd fishauto-install
```

```sh
sudo bash setup.sh 192.0.2.1
sudo systemctl status fishauto
sudo openssl x509 -in /etc/fishauto/tls.crt -noout -fingerprint -sha256
sudo python3 -c 'import json;print(json.load(open("/opt/fishauto/config/plugin.json"))["webui_token"])'
```

用浏览器打开 https://192.0.2.1:6190/ 并核对证书指纹后输入令牌。浏览器会记住令牌，请只在私人设备登录。建议防火墙仅允许可信来源访问 6190。也可用 SSH 转发服务器回环端口 6191，通过本机浏览器访问。

如需停服，执行 `sudo systemctl stop fishauto`。重启后个别账号可能需要重新扫码。日志在 /opt/fishauto/logs。配置、数据和登录目录包含隐私，请勿公开。

协议端基于岸（An）的锚 2.5.30 修改，沿用 POSIX 组件接口，仅限非商业使用。许可、署名和第三方声明见内包 anchor-runtime 下的 LICENSE、USAGE.md 和 THIRD-PARTY-NOTICES.md。
