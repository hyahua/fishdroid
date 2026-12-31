# FishMeow 与 FishDroid 自定义 UI 开发指南

## 7.1.3 运行统计

读取已有 resources.ocr_stats 时可选展示 crop_hits（复用文字框数）和 prewarmed（成功预热次数）。两者均为进程累计值。旧端缺字段时隐藏该项。cache 表示整图缓存命中，两种命中数的单位不同。日志里的 reel.timing 和 reel.miss 字段含义见 [7.1.3 更新说明](releases/7.x/更新日志-7.1.3.md)。缺失耗时显示为未知，避免将协议事件秒级估值显示为精确网络延迟。

## 访问方式

PC 和安卓共用 WebUI API。自定义 UI 是通过控制台同源访问的静态网页。更新引擎使用「云端更新」，导入或替换主题使用「导入 UI」或 `/ui-manager`。

## 6.2.0 道具接口与兼容状态

- 通过 `GET /api/plugins` 读取 `capabilities.item_rules`、`capabilities.item_context` 和 `item_api.fields`。数值 1 表示支持第一版接口。旧控制台缺少这些字段时隐藏对应入口。
- 插件行的 `item_status` 是本体生成的接管、暂停、冲突或回退提示，用文本节点显示。`active` 只表示插件已运行。对于 `manifest.memory_binding` 为真的安装包，不调用旧安装任务，授权后刷新页面即可。
- 从 `/api/plugins` 读取 `manifest.bindings.item_rules === 2` 和 `registration.takeover`。按已接管账号展示「道具管理」，暂停或撤销后刷新。不要依赖包名、摘要或旧的 `memory_binding` 标记判断新版接管。
- `/api/automation` 的 `managed_items` 列出已接管完整道具表的账号（包括 7.0.1 的 item_rules v2 和兼容旧包）。请求 `GET /api/items?uin=账号` 或 `?scope=default`，仅在 `better_active` 为真时显示扩展字段。每行的 `better`、`baseBetter`、`ownBetter` 分别为生效规则、默认规则和是否有单号覆盖。
- 7.1.13 起，`item_api.mode_options` 列出新版道具表支持的模式值。使用「更好的道具」2.2.0 时，`better.only` 可传字符串（兼容单选）或不重复的数组（多选）。空字符串和空数组均不限。整组用 `weave` 和 `starhole`，编织第一竿、编织倒转、星孔倒转和星孔轮转分别用 `weave_first`、`weave_drain`、`starhole_invert` 和 `starhole_rotate`。普通 `invert`、`rotate` 和 `custom` 只匹配对应的独立模式。若只选阶段，使用数组，例如 `["weave_first"]`。旧版没有此字段时继续用单选。
- 保存到 `POST /api/items` 时按 ID 提交完整的 `better` 对象，保留未显示的字段。HTTP 409 表示授权或接管状态已变化，重新读取后再编辑。普通声明式插件使用现有插件配置表单即可，无需写入这些兼容字段。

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

## 5.29.0 总览和快捷操作

默认总览使用已有状态接口，自定义主题可以自行安排布局。建议将「尚未取到状态」「请求失败」「成功读取但账号为空」分别处理。只有最后一种情况显示首次添加账号引导。登录和账号编辑请沿用当前平台的入口。

- 在线状态取自 `hub_connected`，自动运行取自 `enabled`，模拟运行取自 `dry_run`。账号在线时仍可能已暂停或只在模拟运行。展示阶段时结合 `phase` 和实际等待条件。
- 体力优先显示 `stamina_now`，其次为 `stamina`。缺少数据时显示「—」。下一竿按服务器的 `next_cast_at - now` 计算剩余秒数，本地更新倒计时即可。等咬钩期间不展示旧排期。
- 账号切换与手动操作应使用同一个选中账号。切换后重新确认显示名和账号 ID，断线时避免提交旧状态下的指令。多账号发送消息使用单独的勾选列表。
- PC 宽屏优先并排展示账号状态和操作区。窄屏将导航移到顶部，给长账号名、表格和日志设置换行或局部滚动。不要在自定义主题中依赖内置页面的布局类名。

## 默认界面和配置兼容

默认界面的全局策略位于「设置 → 钓鱼默认值」，账号策略位于「账号 → 编辑」。旧链接 `#automation` 跳转到默认值。策略接口沿用 `/api/automation`，全局用 `*`，账号用字符串账号 ID。未编辑策略时不要写入覆盖。联动保存时先确认策略保存成功，再提交配置。两次请求各自生效，配置写入失败时要单独提示。恢复继承与保存空配置需要明确区分。

- 收竿方式用 `reel_use_library`、`reel_use_random` 两个布尔值表示。均关为普通收竿，均开为各 50%。两个字段来源不同时保留各自的继承选项。
- 体力药溢出设为 0 时同时关闭 `stamina_overflow_enable`。正整数写入 `stamina_overflow_max` 并启用。倒转忽略本地门槛时隐藏起抛阈值，保留原值。
- 道具模式由 `/api/items` 管理，额外限制在托管策略的 `items` 字段中。读取 `GET /api/automation` 的 `discard_batch_max` 可显示当前每轮自动丢弃上限，写入 `/api/config` 时用 `item_discard_batch_max`。旧道具 ID 和旧装饵开关仅供迁移。
- `purge_qq_history` 和 `qq_media_cleanup_delete_nt_data` 默认关闭。升级保留已写入的布尔值，旧版保存的 true 仍会生效。整目录清理不使用分类和保留时长。确认前先用 `dry_run` 预览，检查返回的 `whole`，只在用户确认后按相同范围执行。按平台能力展示清理选项。
- 完整日志 ZIP 含账号、群号、消息 ID 及已采集的消息文本。筛选诊断 TXT 保留实际账号、事件、时间和接收状态。只提供本地下载，不自动上传或转发，对外分享前自行检查隐私。

## 5.27.0 群消息接收与延迟

从已有的 `GET /api/automation` 结果读取 `accounts[uin].receiver`。旧版缺少该对象时隐藏整块诊断。沿用现有刷新频率，无须额外查询游戏或请求图片。

| 字段 | 展示方式 |
| --- | --- |
| `primary`、`backup` | 当前担任主接收和备用接收的群数。启动后通过群消息逐步学习，0 不代表离线。 |
| `lag_ms` | 最近一条带时间戳的游戏消息距处理时刻的毫秒数。`null` 显示“暂无样本”。协议时间可能只有秒级精度，设备时钟差和本地排队都会影响结果。 |
| `backlog` | 当前协议接收队列长度。发送队列仍看 `accounts[uin].queue`。 |
| `stale`、`skipped` | 本次启动后拦下的过期或不可信消息数、跳过的副本等消息数。不能据此计算空竿率。 |
| `isolated` | 为真时显示“暂停跨号接收”。本号回执仍可处理。 |

普通公共消息由主接收处理，主接收未及时到达时其他副本可在约 120 毫秒后补位。明确指向本地账号的咬钩和抛竿提示走轮次校验，无需等待主接收。献祭提示保留各协议的引用编号。底层连接仍会收到群消息。

延迟达到 2 秒时降低主接收优先级，连续 3 次达到 5 秒或单次超过 10 秒会隔离，连续 4 次低于 2 秒后恢复。以上状态只读。展示账号名时使用文本节点，公开截图与诊断导出须隐藏真实账号和群号。

## 5.26.0 的巨浪与自动策略

账号设置中的 `auto_cleanse_giant_wave` 与 `forward_rare_catch_images` 默认均关闭，支持分别覆盖和恢复继承。两者只看巨浪，不要求手感火热。背包读取剩余层数，抛竿提示按每层 5% 换算。未知层数不当作清零。例子中 3 → 4 → 4 → 7 → 5 → 6 依次在 4、7、6 层触发。成功使用 104 后从零重新判断，失败不会清零。启用净化还需允许自动道具、上次背包有库存且满足使用限制，下一竿等待游戏回执。

在统计页按账号显示待确认的管理员数量。用户确认后才发送 `{"action":"retry_images","uin":"账号字符串"}` 到 `POST /api/automation`，仅补发最早一批中尚未确认且仍有权限的收件人。返回成功代表已排队，稍后重新读取状态。私聊接口的成功回执不代表已读，丢失回执时补发可能重复。5.26.0 起，未确认批次可在重启后手动补发。界面仅在用户确认后提交。已撤销权限的管理员会被跳过。

默认界面分为总览、账号、统计、日志和设置。自定义主题可以自行安排入口。建议把钓鱼默认值与托管规则放在同一页，仍分别保存到 `/api/config` 和 `/api/automation`。账号接入继续使用部署端原有的账号管理页面，避免假定两端具备相同的接入选项。

### 云端内存保护

现有记录和背包识别在启用云端内存保护时会检查模型加载前后的可用内存。低于设备配置的阈值时，同一张图最多等 90 秒，期间暂停本账号的常规调度，咬钩和 104 等待仍可处理。超时或原请求已被替换时放弃本次处理，由原有刷新流程决定后续操作。自定义 UI 不应自动补发查询。

### 战报与送达记录

`GET /api/automation?days=7` 和 `?days=30` 分别汇总截至今天的近 7 天和 30 天数据。无参数或 `days=1` 保留今日视图，`reports` 为空对象。其他天数返回 400。旧版本没有 `reports` 时隐藏周期切换。

- `reports[uin]` 的 `days` 是有记录的天数，`casts` 和 `income` 只累加这些天。`trend` 按本地日期从早到晚列出每日收益，缺测为 `null`，实际零收益为 0。切换周期后 `totals` 仍是今日值，跨账号汇总应使用 `reports`。
- `accounts[uin].deliveries` 按批次提供时间戳 `ts`（秒）、未读到的图片数 `missing`、已确认的收件人列表 `delivered` 和未确认的 `pending`。仅在受保护的控制台展示，公开演示不得使用真实账号，私有诊断可保留账号以便定位。图片读取失败且所有收件人都已确认时，补发无法恢复缺图。
- `cycle` 是该账号的抛竿序号，结合事件的 `values.cycle` 查看抛竿、回执、正常收竿或体力不足清线。`samples` 是最近正常咬钩收竿样本数，最多 12 个。`retry_seconds` 是调度异常后距离重试的秒数，等待咬钩与净化回执仍会优先处理。

### 读取和保存

`GET /api/automation` 返回以下字段。旧版返回 404 时隐藏相关控件，保留原有钓鱼功能。403 表示访问被拒绝，应提示用户重新打开带有正确令牌的控制台。

| 字段 | 内容 |
| --- | --- |
| `defaults` | 内置默认值。时间为空，数字为 0，通知关闭，规则表为空。 |
| `rules` | 以字符串账号为键，`"*"` 为全局覆盖。缺少某键时继承上层。 |
| `accounts` | 活动账号的运行摘要，按账号字符串索引。 |
| `catalog` | 道具 ID 到名称的映射，用于选择器，不表示持有或允许使用。 |
| `totals` | 合计 `casts`、`income`、`rare`、`pending_admins`。`measured` 为有收益记录的账号数。 |
| `resources` | 后台任务 `jobs`、在处理图片的云端账号数 `image_handlers`、识别任务 `ocr_tasks`、识别缓存条数 `ocr_cache`、通知缓存字节 `image_bytes`。 |
| `events` | 本次进程最近最多 500 组诊断事件，按时间升序。 |

按 `defaults → rules["*"] → rules[uin]` 浅合并。一个账号显式保存 `items` 后会替换整张全局道具表。省略 `items` 会继承全局表，传入 `items: {}` 会清空该账号继承的道具限制。保留字段的数字、布尔类型。

`POST /api/automation` 必须同源，使用 `Content-Type: application/json`。成功时返回与 GET 相同的结构。400 表示字段值、账号或操作无效，415 表示请求类型不正确。不要假定错误响应总是 JSON。

```js
// 与上面的最小示例共用 headers，所有写操作均由用户点击触发。
async function automation(body) {
  const response = await fetch("/api/automation", {
    method: body ? "POST" : "GET",
    cache: "no-store",
    headers: { ...headers, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined
  });
  if (!response.ok) throw Error("策略接口 " + response.status);
  return response.json();
}
async function setSchedule(uin, start, end) {
  const data = await automation();
  if (!data.accounts[uin]) throw Error("请选择活动账号");
  // save 替换这个范围的全部覆盖。只合并原有覆盖，避免把继承值写死。
  const rules = { ...data.rules[uin], start, end };
  return automation({ action: "save", uin, rules });
}
```

以下示例只使用合成账号。实际界面请从 `accounts` 选择账号，禁止自动套用示例。

```json
{
  "action": "save",
  "uin": "10001",
  "rules": {
    "start": "21:00",
    "end": "02:00",
    "pause": 5,
    "resume": 30,
    "income": 0,
    "failures": 3,
    "notify": true,
    "report": "23:55",
    "items": {
      "104": { "reserve": 1, "daily": 2, "cooldown": 300, "age": 60 }
    }
  }
}
```

| 字段 | 规则 |
| --- | --- |
| `start`、`end` | 运行设备本地时间，HH:MM，包含开始、不含结束。允许跨午夜。两项都空关闭，非空时两项须不同。 |
| `pause`、`resume` | 估算体力 ≤ 暂停值时休息，≥ 恢复值时继续。要求 0 < 暂停值 < 恢复值，或两者均为 0。 |
| `income` | 以当天已有钓鱼记录的收益为准，达到目标暂停，0 关闭。没有可用记录时显示未知。 |
| `failures`、`notify` | 连续异常达到正整数阈值后暂停，0 关闭。开启布尔通知后，在进入异常暂停时私聊管理员。 |
| `report` | 到指定 HH:MM 后每天尝试一次当日收益私聊，空串关闭。重启后当天已登记的不再重发。 |
| `items` | 最多 128 项，以图鉴 ID 字符串为键。只限制已有自动使用流程。104 仍需专用净化开关且巨浪超过 3 层。 |
| `wave`、`energy` | 巨浪最低层数 0–20、体力上限 0–99999，0 或省略关闭该限制。多项同时生效，体力未知时不通过体力限制。 |
| `reserve`、`daily` | 最低保留数量和每日成功使用上限，整数 0–99999，0 表示不限。 |
| `cooldown`、`age` | 使用冷却为 0–86400 秒。快照有效期为 0–1440 分钟，0 或省略按 60 分钟。规则所需快照缺失或过期时跳过，不额外查询。 |

- 清除账号覆盖用 `{"action":"save","uin":"10001","rules":{}}`。清除全局覆盖时将账号换成 `"*"`，操作前应二次确认。
- 单独移除一项覆盖时，在已读取的当前范围对象上删除对应属性，再将其余属性保存。
- 清除连续异常用 `{"action":"resume","uin":"10001"}`，不改变运行时段、收益、体力和其他限制。下一轮调度将重新评估状态。
- 普通道具等候有效游戏回执按近期回执延迟等待 20–45 秒，未确认时暂停该道具重试 120 秒。104 超时只告警并继续等回执，不应由 UI 自动解除。已经抛出的竿仍允许收竿。
- 策略不能解除全局道具禁用。护符默认关闭，用户明确选为丢弃后由后端核对二次确认，主题不要模拟发送“是”。

### 统计、出红与诊断

`accounts[uin]` 提供 `paused`（暂停原因）、`errors`（连续异常次数）、`queue`（含执行中发送的队列深度）、`waiting`（等待的道具 ID、护符或空串）、`income`、`casts` 和 `rare`。5.25.0 还返回巨浪层数 `wave`、近期平均回执耗时 `reply_ms`（0 表示暂无样本）、待确认人次 `pending_admins`。兼容旧版时隐藏缺失字段及补发入口。收益或抛竿数为 `null` 时显示“暂无记录”。`rare` 是当天进入出红通知流程的次数，不能作为确认稀有鱼数量。

出红图片按账号和时间窗采集，多图随标题一起合并转发。只对未获成功回执的管理员追加最多两次重试。下次完整送达后释放上次成功批次。未确认批次暂存到本机 `data/rare-pending`，包含原图和收件人信息，请勿随诊断包导出。全部收件人确认后删除磁盘副本，最近成功的一批只在内存中保留。每账号最多 3 批，最多保留 24 小时，跨账号留存上限 64 MiB。每轮最多 16 张、单张 8 MiB、整轮 16 MiB。不会清理协议端原始媒体。没有图片馆接口，请勿轮询图片、触发额外背包查询或新增 OCR。

`events[]` 包含秒级时间戳 `ts`、账号 `uin`、分类 `category`（`run`、`offer`、`error`、`debug`）、说明 `code`、合并次数 `count` 和辅助数值 `values`。同账号同类重复事件在 60 秒内合并。使用 `new Date(event.ts * 1000)` 显示时间。导出时用临时编号代替账号，只保留时间、分类、预定义说明、次数和数值。不要拼入原始聊天、图片链接、配置或令牌。

详细日志可通过 `GET /api/logs?source=backend&preset=local&lines=200` 获取，支持 `uin`、`evt`、`q` 和 `after` 筛选。其他来源有 `profit` 和 `offering`。用 `GET /api/stats/daily` 获取历史收益，`GET /api/offerings` 获取祭品统计。后台标签页停止轮询，前台轻量状态建议至少间隔 5 秒，策略、统计和日志在进入页面时再加载。避免刷新覆盖未保存的编辑。

### 云更新交互

优先复用 `data-fish-update` 按钮。自行设计时使用 `GET /api/update/cloud` 读取状态，POST 同一路径传 `{"action":"refresh"}` 或 `{"action":"check"}`。前者受一小时冷却限制，返回 `skipped` 时无需弹窗。仅当 `state` 为 `available` 且用户确认后，才发送 `{action:"install", version:结果.detail, confirmed:true}`。遇到 409 重新检测，不要重复提交。下载重试与同一次下载内的断点续传由后端处理，UI 不自行下载或解压。

状态依次可能出现 `checking`、`downloading`、`waiting`、`installing`。重启后读取 `current` 核对目标版本，`failed` 或 `deferred` 时展示 `detail`。5.25.0 起下载重试耗尽后保留签名清单中对应包的部分内容，再次安装同一包可续传，完成后仍校验完整哈希。从 5.24.0 发起后续安装时会在本机保存最近一次配置备份，勿将其作为诊断附件导出。

## 安卓启动器外观

ZIP 根目录可带 `launcher.json`，用于控制启动器配色与圆角。可参考 `custom-ui/hyperos58/launcher.json` 中的 `name`、`bg`、`card`、`ink`、`accent` 和 `cardRadius`。Web CSS 在 PC 和安卓浏览器均可使用，启动器外观字段由安卓读取。

云端更新入口为 `/update`，客户端匿名访问 GitHub。控制台会为导入的主题加载 `/assets/update-check.js`，在入口页放置 `<button type="button" data-fish-update>检测更新</button>` 即可接入。刷新自动检测有一小时冷却，手动检测不受限制。仅在弹窗确认后下载，收竿后安装。自定义主题调用本机 API 时通过 `X-Token` 发送 WebUI 令牌。演示数据应使用合成账号和群号，示例中令牌留空。

## 发布前验证

- 用测试账号验证跨午夜、暂停后收竿、规则继承、网络中断和过期快照。检查导出文件没有账号、令牌和原始消息。

- 检查桌面宽度和手机宽度，确认小屏上的账号编辑、深浅色主题和长名称可用。
- 用测试账号验证开关关闭、模板继承、恢复默认和日志刷新。
- 从 ZIP 导入、启用、切回默认，再恢复旧主题。检查所有资源从主题目录正常加载。

## 5.30.0 插件管理

默认 UI 使用独立对话框，自定义 UI 可按需接入。GET /api/plugins 返回 accounts、plugins、logs、worker。每个插件有 manifest、config、stats、active 和 pending。按 config.priority 降序、config.order 升序呈现。旧版若返回 404，应隐藏此入口。请求沿用 X-Token，同源 POST 发送 application/json。所有插件名称、设置和日志都应作为纯文本渲染。

| POST 的 action | 参数 |
| --- | --- |
| inspect | zip 为原始 ZIP 的 Base64，返回 manifest 和 exists |
| install | zip、confirm，后者为预览返回的 manifest.sha256，覆盖也会停用 |
| save | id、config，启用时需展示权限并提供 confirm 摘要 |
| order | ids 为全部插件 ID 排列，仅影响同优先级顺序 |
| reload / remove | id，卸载可传 purge 为 true 清理状态 |
| disable_all | 停用全部插件 |

config 允许 enabled、mode、priority、accounts、settings、overrides。overrides 按账号 ID 存储差异值，删除字段即恢复继承。global 不支持单号覆盖。导入配置先停用并核对当前账号。错误时显示返回的 error。请区分 enabled、active 和 pending，安装并不代表已经运行。更多说明见[插件开发指南](插件开发指南.md)。

## 5.32.0 插件扩展

沿用 POST /api/plugins。配置新增 groups，键为账号 ID，值为该账号允许的群 ID 字符串数组。省略账号时继承其群配置。编辑旧配置时保留未识别字段。插件条目新增 panel、widget、queued 和 previous。日志导出前提醒用户检查其中的账号和消息。

| action | 参数与返回 |
| --- | --- |
| widgets | 返回 has_widgets 和 widgets。存在已启用挂件时每分钟刷新，页面隐藏时暂停 |
| catalog | 保留 entries ID 列表。5.32.1 起另返回 plugins 数组，含 id、name、version、api_version、min_core_version、compatible、size、sha256。传 refresh=true 可跳过 5 分钟本机缓存。只在展开市场时请求，版本按三段数字比较 |
| download、rollback | 传 id 获取 manifest，向用户展示权限和摘要，确认后再次提交 id 和 confirm，值为 manifest.sha256 |
| page | 传 id 获取 html、panel 和 widget。参照默认 UI 的 CSP 和 sandbox，仅允许脚本，禁止同源权限。不要向页面传入控制台令牌 |
| history | 传 id、uid，返回 events。仅授权期间本地缓存 |
| replay | 传 id、uid、events，每项有 event 和 data，一次最多 20 条。只允许用户主动触发可信插件的回放 |

[插件开发指南](插件开发指南.md)提供事件清单和调试示例。

## 6.0.0 通用插件接口

GET /api/plugins 读取 features 功能名映射、providers 可选策略数组和 routes 按账号保存的绑定。策略含 key、plugin、feature、label、accounts、replaces。控件以服务端声明为准，旧版缺少这些字段时隐藏接管入口。以下操作均向 POST /api/plugins 提交 JSON。

| action | 参数与行为 |
|---|---|
| provider | uid 为账号字符串或全局 *，feature 为功能键。key 原样使用服务端返回值，空字符串强制内置，null 删除覆盖。摘要变化后需重新选择 |
| action_start | 使用插件 id、actions 中的 key、confirm 为当前包 sha256、accounts 为保存的授权账号列表。单号按钮还需 uid，accounts 只含该账号 |
| action_status | 传 id。读取 running、stage、current、total 和 rows，每项可含 uid、message、patch |
| action_stop | 传 id。停止后续处理，已发送的查询无法撤回 |
| widgets | 附带 notices 通知数组，按 id 和 time 去重并以纯文本显示 |

根据清单 actions 逐项生成按钮。展示 label、hint、查询类别、账号范围、policy 和 write 写入范围，用户保存配置并确认后才能启动。默认界面从 6.0.1 起在宽度不超过 760 像素时将操作按钮、进度和停止入口移至插件管理标题下方。插件卡片收起时也能操作。宽屏保留卡片内的入口。旋转屏幕时移动现有控件，避免重复创建任务。全局同时只有一个操作队列。任务结束后重新加载账号覆盖值。禁止在初始化或轮询中调用 action_start。navigation 使用原有插件页面的隔离容器，保持沙箱限制。

详见[插件开发指南](插件开发指南.md)。

## 下载进度

- 热更安装请求接受后，轮询 GET /api/update/cloud。target 为目标版本。state 为 downloading 时读取 progress.received、progress.total 和 progress.attempt，分别表示已收字节、包大小和本次尝试序号。断点续传含上次保留的字节。服务器若改为返回完整包，已收字节会重新计数。
- verifying 表示校验更新包，waiting 表示等账号收竿，installing 表示安装中。重启后以 current 与目标版本相同为成功依据。failed 或 deferred 时展示 detail 并关闭进度条。勿把下载完成当作安装成功。
- POST /api/plugins 的 catalog、download、rollback 请求可以附加 transfer，每个请求使用独立的 32 位小写十六进制随机字符串。原请求继续返回原有结果。插件检查与确认安装分两次请求，各使用独立的 transfer。
- 原请求执行期间向同一接口提交 `{"action":"transfer_status","transfer":"对应的任务标识"}`，返回 stage 和可用的 received、total。阶段包括 connecting、catalog、downloading、verifying 和 installing。total 缺失或为零时使用不定进度条。任务未登记或已经结束时返回空对象，以原请求判定成败。在原请求结束后停止轮询。默认界面每 400 毫秒查询一次，空闲时不轮询。
- 完整日志与报告图片可以读取浏览器响应流。响应经过压缩时勿用压缩后的 Content-Length 除解压后的字节数。浏览器另存文件的落盘进度由浏览器管理。

## 6.1.0 自定义条件与插件结果共享

在安装确认和已安装插件详情中查看 manifest 的可选字段。image_filter 显示群角色和窗口，custom_api 显示条件名。api_exports 显示输出名、接收插件列表和有效秒数。api_imports 显示依赖插件及结果键。字段缺失时隐藏对应说明，渲染时使用纯文本。运行时结果仅通过授权事件交付，不在控制台公开共享值。可在现有插件日志筛选和导出中查看图片订阅未命中、候选数、重复图片、读取异常、排队与耗时等记录。新增图片统计按插件和阶段限频，不包含图片路径或账号标识，插件自身输出的其他日志仍需妥善保管。

## 6.3.0 fishauto协议端更新

GET /api/update/private 继续使用已有路径。public 为 true 时显示公开更新入口，移除 GitHub 令牌表单。仍按控制台登录方式提供 X-Token。POST 仅发送同源 JSON，请勿携带 token。若连接旧版服务端，提示用户先安装新基线。

检查传 action=check。available 时显示 target.tag 和 target.size，确认后传 action=install、confirmed=true、digest=target.sha256。回退传 action=rollback、confirmed=true 和 current。任务运行期间每 0.5 至 2 秒查询一次 GET。下载显示 progress.received / progress.total。waiting 等待收竿，installed 表示模板已切换，账号实例下次启动生效。409 时重新读取状态，不重复提交安装。

插件状态中的 capabilities 提供接口版本。插件自身计算的接口只在订阅事件上下文可见，授权和作用范围沿用该插件设置。

## 6.4.0 插件中心

沿用 GET /api/plugins。顶层 nicknames 将账号标识映射到备注或昵称，items 将道具编号映射到名称。两个字段仅供显示，未返回时回退到账号尾号和手填编号。授权、请求、存储仍用原始标识。config.groups 中缺少账号键代表继承，空数组表示不开放群。切换全选或取消选择时先保留草稿，仅在确认保存时清除未授权账号的覆盖。

manifest.ui 为布局声明。plugins 数组每项的 ui 保存该插件最近一次通过校验的面板数据。支持 stats、chart、progress，具体结构见[插件开发指南](插件开发指南.md)。先检查 capabilities.plugin_ui，再显示增强组件。未声明布局时以 schema、actions、permissions 为准。manifest.integrated 为 true 时展示已集成提示，禁用旧补丁的启用和安装入口。market 的 catalog 结果同样提供 integrated。

快捷操作仍走 action_start、action_status 和 action_stop。执行前列出授权目标、群消息与写入范围并确认。任务期间禁止保存冲突配置，完成后重新读取服务端配置和 overrides。panel 查询传已授权 uid。files 列表只用于请求同源受控图片，沿用管理鉴权。以纯文本显示所有来自插件的数据，自定义 HTML 使用受限 iframe 和原有内容安全策略。

保存只传可写配置。确认启用或修改权限范围时展示当前包的权限、账号、群、模式和风险。即使常规保存不再弹窗，启用状态仍须附当前包的 SHA-256。功能接管须通过 provider 单独确认。开发者模式只控制调试控件可见性，不改变服务端核准流程。

## 6.4.1 文字身份查询

GET /api/plugins 返回 capabilities.query_identity 为 1，且已安装插件的操作声明 query 为 identity 时，展示插件提供的按钮名称，并把 query_identity 权限标为「查游戏昵称和 ID」。确认框需列明将由所选账号在群 A 逐个 @ 游戏机器人发送「我是谁」以及允许写入的字段。沿用 action_start、action_status 和 action_stop。发送后显示「等待文字回复」。完成后重新读取账号覆盖，保留字符串 ID 的前导零。旧核心缺少该能力时提示升级，不要改发其他指令。

## 6.5.0 插件运行状态

当 GET /api/plugins 的 capabilities.host_bindings 为 1 时，读取每一项的 registration。enabled 为保存的开关，registered 表示已加入调度，accounts 为仍在本机且有有效群授权的账号。takeover 只列出当前已绑定道具规则或独占提供器的账号，features 按账号给出实际功能键。bindings 是已通过检查的接口版本表。不要把已注册显示为所有账号已接管。

state 可取 disabled、pending、waiting、registered、bound、partial、unbound、fallback、incompatible 或 integrated。优先显示 reason，并在详情里按账号展示 features。使用 textContent 显示所有文字。加载失败且无法解析清单的项目列在顶层 load_errors 中。发生冲突、模式变化或授权撤回后重新读取最新状态。

移除补丁安装与重启轮询。manifest.compat_error 非空时提示迁移，禁用安装与启用。integrated 为真时只提供移除旧包的选项。旧界面的 install_patch 请求会被拒绝。仍按原有摘要确认流程安装、启用与选择功能接管。

## 7.0.0 协作与任务

调用同源 GET /api/plugins，检测 execution.version 等于 5 后显示扩展。保留旧版 registration 的注册、授权账号、实际接管和回退提示。显示账号优先用 nicknames。execution.targets 为各号 A 群和机器人，首次或变更授权时明确列出目标。groups 为手动覆盖的协作范围，limits 为账号额度，amounts 包含预留和今天已核对收支，routes 为账号的点位选择，updates 为插件自动更新开关。服务发现使用 services 和 dependencies。

通过同源 POST /api/plugins 提交 JSON，例如 `{"action":"execution","kind":"limit","confirmed":true,"uid":"账号","value":{"daily":3000}}`。返回新视图，刷新前处理未保存的草稿。

| kind | 补充参数 |
|---|---|
| domain | value 为不超过 30 字的组名，留空恢复按机器人分组 |
| limit | value 为 once、daily、count 组成的对象，省略不限，0 禁止 |
| route | point 与 key，key 由插件 ID、flows 键和包摘要用英文冒号连接，空串回退 |
| updates | plugin 为插件 ID，value 为布尔值。全插件开关，uid 使用当前有效账号 |
| pause / resume / cancel | id 为 jobs 中的任务 ID。只恢复 paused 任务 |
| resolve | transactions 用付款方 uid 和 id，pending 用 uid 和 token。仅 review 可手动核对 |

当 broken 为真时提示暂停并核对备份。不要自动调用 resolve。展示 trace 时只取最近记录并用文本节点渲染。widgets 操作返回 slots，每项包含 id、key、slot、label。映射到当前主题已有页面，触发时通过原有动作确认或隔离页加载流程。自定义 UI 不应直接执行插件提供的脚本或使用未经检查的外链。

## 8.0.0 运行诊断与背包开关

- 在原状态请求中附加 `tasks=1`，如 `GET /api/status?light=1&tasks=1`。账号的 `runtime` 包含当前任务 task、下一步 next、当前竿次 cycle 和队列长度 queue。旧版本缺少该对象时沿用原阶段显示。
- 展开诊断时以相同令牌调用 `GET /api/diagnostics?uin=<账号>`。响应含上述字段及 potion、discard、events、metrics、ocr、plugins、conflicts。时间线最多 160 条，时间戳 ts 为 Unix 秒，耗时单位毫秒。metrics 为进程级指标，plugins 为各插件汇总。切换账号后丢弃旧响应。使用 textContent 渲染，避免把动态文字作为 HTML。
- 在账号模板和覆盖编辑器中展示布尔字段 `bag_auto_page`。默认开启，关闭后未读页库存未知，恢复继承请移除该账号的覆盖值。
- 默认控制台监听 `fish-status` 事件，复用已有刷新结果。按 uin 保留未变化的卡片，避免重置下拉框。不要假定每次刷新都会替换整个列表。
- 默认界面源码位于 [ui/console](../ui/console)，运行 `python tools/console_bundle.py` 生成兼容资源，运行 `python tools/console_bundle.py --check` 核对。自定义 UI 可以直接使用 JSON 接口。
