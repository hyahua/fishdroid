# FishAuto 7.1.1 Linux 测试版

适用于 Ubuntu 22.04 x86_64、systemd 和全新安装。安装程序遇到已有账号 fishauto、服务或安装目录会退出。请勿覆盖正在使用的实例。Linux 使用独立发行包，暂不支持从控制台安装安卓或 Windows 热更。

1. 从 [Linux 发行页](https://github.com/hyahua/fishdroid/releases/tag/linux-v7.1.1) 下载 ZIP 和同名 .sha256 校验文件。执行下面第一组命令。
2. 请自行从 [QQ 官网](https://im.qq.com/linuxqq/index.shtml) 获取 amd64 版 deb，命名为 linuxqq.deb，放进解压目录。程序需要该包中的 wrapper.node。发行包没有附带 QQ。
3. 在解压目录执行第二组命令，将示例地址换成浏览器访问的服务器 IPv4。安装会联网获取系统依赖和锁定版本的 Python 包，创建独立服务账号、随机访问令牌和一年有效的自签名证书。默认没有账号，干跑开启。

```sh
sha256sum -c FishAuto-7.1.1-Linux-x86_64.zip.sha256
unzip FishAuto-7.1.1-Linux-x86_64.zip -d fishauto-install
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
