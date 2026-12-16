# FishMeow 与 FishDroid 自定义 UI 开发指南

PC 和安卓共用 WebUI API。自定义 UI 是通过控制台同源访问的静态网页。更新引擎使用「云端更新」，导入或替换主题使用「导入 UI」或 `/ui-manager`。

## 制作和导入

1. 在 ZIP 根目录放 `index.html`，脚本、图片和 CSS 用相对路径引用，例如 `assets/app.js`。也可在 ZIP 里放一个包含这些文件的项目目录。避免系统隐藏目录和多个平级根目录。
2. Windows 在默认控制台中选择导入，安卓可从启动器选主题，也可在 WebUI 打开 `/ui-manager`。通过 WebUI 导入时在列表中选择启用。
3. 测试新版时使用新的界面 ID，保留上一版 ZIP。管理页可以重新启用旧版或切回默认界面。主题文件和启用状态保存在 `data/custom-ui/`，引擎更新后仍会继续使用。

WebUI 支持最多 20 MiB 的 ZIP、500 个文件和单文件 10 MiB。允许 HTML、CSS、JS、JSON、图片和字体等静态资源。界面 ID 使用小写字母、数字、连字符和下划线。

### 最小示例

```html
<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>钓鱼状态</title>
<p id="status">正在读取状态</p>
<script>
const token = new URLSearchParams(location.search).get("token") || "";
const headers = token ? { "X-Token": token } : {};
fetch("/api/status", { headers })
  .then(response => {
    if (!response.ok) throw new Error("连接失败");
    return response.json();
  })
  .then(data => document.getElementById("status").textContent = "引擎版本 " + data.version)
  .catch(error => document.getElementById("status").textContent = error.message);
</script>
</html>
```

## 常用接口

| 方法和路径 | 用途 |
| --- | --- |
| `GET /api/status` | 读取版本、账号与钓鱼状态。轻量轮询可传 `light=1`。 |
| `GET /api/accounts` | 读取本地账号列表。按部署端返回的字段渲染连接信息。 |
| `GET /api/config` | 读取配置值、字段定义、账号模板、账号覆盖及来源。 |
| `POST /api/config` | 只提交修改项。账号覆盖写入 `accounts`，恢复继承使用 `account_reset`。 |
| `POST /api/action` | 执行抛竿、收竿等操作。操作当前账号时传 `uin`。 |
| `GET /api/bag`、`GET /api/record` | 展示账号背包和钓鱼记录。 |
| `GET /api/items`、`GET /api/logs` | 展示道具配置和运行日志。 |
| `GET /api/ui/list` | 读取主题列表和正在使用的主题。 |
| `POST /api/ui/import` | 用 multipart 的 `file` 字段上传 ZIP。 |
| `POST /api/ui/activate` | JSON 传主题 ID，空串恢复默认界面。 |

配置页以服务端的 Schema 和账号字段为准，保留布尔值 `false`、数字 `0` 和空串。账号模板提供默认设置，账号覆盖只写这一号单独配置的字段。通过 `account_reset` 删除覆盖后，界面应重新显示继承后的值和来源。巨浪净化和出红通知是两项独立开关。

## 安卓启动器外观

ZIP 根目录可带 `launcher.json`，用于控制启动器配色与圆角。可参考 `custom-ui/hyperos58/launcher.json` 中的 `name`、`bg`、`card`、`ink`、`accent` 和 `cardRadius`。Web CSS 在 PC 和安卓浏览器均可使用，启动器外观字段由安卓读取。

云端更新入口为 `/update`，客户端匿名访问 GitHub。控制台会为导入的主题加载 `/assets/update-check.js`，在入口页放置 `<button type="button" data-fish-update>检测更新</button>` 即可接入。刷新自动检测有一小时冷却，手动检测不受限制。仅在弹窗确认后下载，收竿后安装。自定义主题调用本机 API 时通过 `X-Token` 发送 WebUI 令牌。演示数据应使用合成账号和群号，示例中令牌留空。

## 发布前验证

- 检查桌面宽度和手机宽度，确认小屏上的账号编辑、深浅色主题和长名称可用。
- 用测试账号验证开关关闭、模板继承、恢复默认和日志刷新。
- 从 ZIP 导入、启用、切回默认，再恢复旧主题。检查所有资源从主题目录正常加载。
