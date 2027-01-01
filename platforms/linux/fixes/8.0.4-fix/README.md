# FishAuto Linux 8.0.4-fix

修复新装控制台尚未生成 QQ 数据目录时，缓存统计访问受限目录引发的 HTTP 500 和“控制台断开”误报。无法读取的目录会被跳过，保留服务权限隔离。只替换两个 Python 文件，不调整账号、登录数据或钓鱼策略。

**仅适用于通过云更新安装的 Linux 8.0.4**，默认路径为 `/opt/fishauto`。已手动修好的实例无需重复安装。Windows、安卓和其他版本请跳过。启动器只识别三段数字版本号，因此这次需要手动安装，成功后控制台仍显示 8.0.4，后续可正常升级到更高版本。

## 安装

从本次发布下载 ZIP 和同名的 `.sha256` 文件，放在同一目录。另附 ZIP 的独立签名 `.sig`。请勿使用 GitHub 自动生成的 Source code，也不要把补丁导入控制台。

暂停自动抛竿，等待全部账号收竿和回执处理完成。在下载目录运行以下命令。校验失败会在停服前退出。安装器会检查当前版本和文件摘要，遇到其他修改时保留原文件。

```bash
(
  set -eu
  file=fishauto-linux-8.0.4-fix.zip
  sha256sum -c "$file.sha256"
  tmp=$(mktemp -d /tmp/fishauto-fix.XXXXXXXX)
  trap 'rm -f "$tmp/$file"; rmdir "$tmp"' EXIT
  install -m 644 "$file" "$tmp/$file"
  chmod 711 "$tmp"
  sudo systemctl stop fishauto
  trap 'sudo systemctl start fishauto; rm -f "$tmp/$file"; rmdir "$tmp"' EXIT
  sudo -u fishauto python3 -I -B "$tmp/$file"
)
```

服务启动后刷新总览，确认存储信息正常显示，等待 30 秒再检查一次。原文件备份位置会打印在终端。如需回退，停服后由 fishauto 用户将该备份中的原文件复制回 `/opt/fishauto/data/linux-releases/8.0.4/app/`，再启动服务。
