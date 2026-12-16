window.SCHEMA_DATA = {
  "_comment": "FishDroid 自定义 UI 字段元数据。description=字段标题，hint=帮助说明，type=bool|int|float|string，input=text|textarea|secret。若后端 GET /api/config 返回 schema，则运行时以后端为准，本文件仅作离线兜底。",
  "schema": {
    "enabled": {
      "description": "总开关：是否允许自动发指令",
      "type": "bool",
      "default": false,
      "hint": "关闭时插件只记录、绝不发送。默认关闭。"
    },
    "dry_run": {
      "description": "干跑模式（只记录不发送）",
      "type": "bool",
      "default": true,
      "hint": "开启时所有指令只写日志和面板，不会真的发到群里。"
    },
    "group_a": {
      "description": "群 A（需要 @ 机器人的群）",
      "type": "string",
      "default": "",
      "hint": "指令1/2/3 在这个群使用。"
    },
    "group_b": {
      "description": "群 B（不需要 @ 的群）",
      "type": "string",
      "default": "",
      "hint": "签到 / 抛竿 / 收竿 在这个群使用。"
    },
    "game_bot_qq": {
      "description": "钓鱼机器人 QQ",
      "type": "string",
      "default": "",
      "hint": "只接收、只响应这个 QQ 的消息。"
    },
    "game_bot_name": {
      "description": "游戏机器人昵称（显示用）",
      "type": "string",
      "default": "",
      "hint": "献祭统计里 @机器人 的显示名，例如 钓鱼机器人；留空显示 @bot。"
    },
    "stamina_cost": {
      "description": "单次抛竿体力消耗（仅倒转模式）",
      "type": "int",
      "default": 15,
      "hint": "倒转模式下每竿扣多少体力"
    },
    "invert_min_cast_stamina": {
      "description": "倒转起抛体力（0=仅要求够一次抛竿消耗）",
      "type": "int",
      "default": 0,
      "hint": "仅倒转模式：体力达到该值才抛竿；填 0 时仍要求至少够一次 stamina_cost 消耗。免消耗药生效时不看这个门槛。"
    },
    "invert_ignore_stamina_gate": {
      "description": "倒转完全交给游戏（忽略本地体力门槛）",
      "type": "bool",
      "default": false,
      "hint": "开启后不再按本地估算拦抛竿，一直抛到游戏明确提示体力不足；适合已经确认游戏会自己兜底的号。"
    },
    "refresh_every_casts": {
      "description": "每 N 杆完整刷新链（0=关闭）",
      "type": "int",
      "default": 20,
      "hint": "每成功抛出 N 杆，强制走一次钓鱼记录→背包→道具，避免长时间不刷新导致道具/体力状态过期。账号可覆盖。"
    },
    "stamina_regen_seconds": {
      "description": "体力回复速度（秒 / 点）",
      "type": "int",
      "default": 360,
      "hint": "默认 6 分钟回 1 点，即 360。"
    },
    "stamina_max": {
      "description": "体力上限",
      "type": "int",
      "default": 0,
      "hint": "0 表示未知/不限制；填了会用于判断溢出。OCR 误读上限时（如把 88 读成 15），填真实上限作为锚点。"
    },
    "fishing_mode": {
      "description": "钓鱼模式",
      "type": "string",
      "default": "invert",
      "hint": "invert=倒转（抛竿→等咬钩→收竿）；rotate=轮转（抛竿 丰收，直接上鱼，用后进 CD，CD 期间不抛竿）；weave=编织（抛竿 丰收 编织 双生，默认耗 60 体力）；custom=自定义（发 custom_cast_command 里的任意文字，可选按时间或按体力发）；starhole=星孔（倒转→体力耗尽发护符切轮转→体力达标发护符切回倒转）。可填中文：倒转/轮转/编织/自定义/星孔。"
    },
    "custom_cast_command": {
      "description": "自定义模式抛竿指令",
      "type": "string",
      "default": "抛竿",
      "hint": "自定义模式每次发送的文字，任意内容（如「抛竿 xxx」「抛竿 丰收 编织」或其它指令）。仅钓鱼模式=自定义时生效。"
    },
    "custom_trigger_stamina": {
      "description": "自定义模式：按体力发（关=按时间发）",
      "type": "bool",
      "default": false,
      "hint": "开启=体力推算值达到「体力门槛」才发，不足时自动吃药/排期；关闭=不看体力，按「发送间隔」轮发。"
    },
    "custom_cast_cost": {
      "description": "自定义模式体力门槛（按体力发时）",
      "type": "int",
      "default": 0,
      "hint": "仅「按体力发」时生效：体力达到该值才发，应 ≥ 单次实际消耗。按时间发时忽略此值。"
    },
    "custom_interval_seconds": {
      "description": "自定义模式发送间隔（按时间发时，秒）",
      "type": "int",
      "default": 300,
      "hint": "仅「按时间发」时生效：每隔这么多秒发送一次指令。"
    },
    "custom_wait_bite": {
      "description": "自定义模式发送后等咬钩",
      "type": "bool",
      "default": false,
      "hint": "开启后发送指令会进等咬钩状态并自动收竿（同倒转）；默认关闭=发完进冷却按策略轮发。"
    },
    "rotate_record_every": {
      "description": "轮转每 N 杆丰收查一次记录（0=关闭）",
      "type": "int",
      "hint": "轮转/星孔轮转按丰收杆数计：每抛 N 杆丰收查一次钓鱼记录，避免频繁查记录拖慢游戏服务器。0=关闭（沿用 refresh_every_casts）。账号可覆盖。",
      "default": 0
    },
    "rotate_harvest_cd_minutes": {
      "description": "轮转模式丰收 CD（分钟）",
      "type": "int",
      "default": 60,
      "hint": "发过「抛竿 丰收」后立即进 CD，需等这么久才再次抛竿；收到游戏「丰收cd N秒」提示会自动校准。编织不再用它兜底，改由背包芯片/游戏回执决定。"
    },
    "weave_stamina_cost": {
      "description": "编织模式单次抛竿体力消耗",
      "type": "int",
      "default": 60,
      "hint": "「抛竿 丰收 编织 双生」的体力消耗。编织模式普通抛竿仍按 stamina_cost 计算。"
    },
    "weave_harvest_cd_minutes": {
      "description": "编织 CD 兜底（分钟，0=只信游戏回执）",
      "type": "int",
      "default": 0,
      "hint": "编织模式以背包芯片/游戏回执为准；0 表示不预设 CD，只在完全没有回执时按体力恢复排期。填大于 0 的值作为无回执时的兜底等待。"
    },
    "starhole_charm_rotate": {
      "description": "星孔：切轮转的护符参数",
      "type": "string",
      "default": "",
      "hint": "体力耗尽后在群 A 发「@bot 护符 <此参数>」进入轮转。可填任意文本；留空则只发「护符」。"
    },
    "starhole_charm_invert": {
      "description": "星孔：切倒转的护符参数",
      "type": "string",
      "default": "",
      "hint": "轮转阶段体力达到阈值后，在群 A 发「@bot 护符 <此参数>」回到倒转。留空则只发「护符」。"
    },
    "starhole_return_stamina": {
      "description": "星孔：切回倒转的体力阈值",
      "type": "int",
      "default": 15,
      "hint": "轮转阶段每次丰收后查记录，体力达到该值就发送护符切回倒转。"
    },
    "karma_cap": {
      "description": "业力上限",
      "type": "int",
      "default": 1000,
      "hint": "接近上限时触发渎神等策略"
    },
    "spirit_cap": {
      "description": "灵视上限",
      "type": "int",
      "default": 1000,
      "hint": "灵视资源的容量上限"
    },
    "signin_times": {
      "description": "签到时间点",
      "type": "string",
      "default": "01:00,13:00",
      "hint": "24 小时制，逗号分隔，本机时区。"
    },
    "item_blacklist": {
      "description": "禁用道具 ID（逗号分隔）",
      "type": "string",
      "input": "textarea",
      "default": "20,50,52,53,67,102,103,104",
      "hint": "这些 ID 绝不会被发「使用」。红色/高风险道具建议留在这里。"
    },
    "auto_discard_transform": {
      "description": "自动丢弃转化类消耗品",
      "type": "bool",
      "default": true,
      "hint": "自动丢弃「非鱼类转化为鱼类」的消耗品（34 引渡、36 衔尾、91 透镜光），在群 A 发「@机器人 丢弃 ID」。鱼饵/护符不动。"
    },
    "discard_ids": {
      "description": "额外自动丢弃的道具 ID（逗号分隔）",
      "type": "string",
      "default": "",
      "hint": "例如 12,45,81。留空则只丢转化类消耗品；填了的 ID 也会禁止被自动使用/装饵。"
    },
    "max_casts": {
      "description": "单轮最大连续抛竿次数",
      "type": "int",
      "default": 0,
      "hint": "0 = 不限制（默认）。抛竿节奏由 cast_interval_seconds 控制。"
    },
    "cast_interval_seconds": {
      "description": "两次抛竿之间的间隔（秒）",
      "type": "float",
      "default": 5.0,
      "hint": "收竿后隔多久再抛。别太低，容易被风控。"
    },
    "bag_refresh_seconds": {
      "description": "背包快照有效期（秒）",
      "type": "int",
      "default": 120,
      "hint": "超过这个时间，用道具前会先查一次背包，避免拿旧快照点菜。"
    },
    "auto_install_ocr": {
      "description": "自动安装 OCR 依赖",
      "type": "bool",
      "default": true,
      "hint": "首次识别图片时若缺 rapidocr，会自动 pip 安装（约 250 MB，只需一次）。"
    },
    "ocr_pip_index": {
      "description": "OCR 安装用的 PyPI 源",
      "type": "string",
      "default": "https://pypi.tuna.tsinghua.edu.cn/simple",
      "hint": "国内建议保持清华源；留空则用 pip 默认源。"
    },
    "auto_equip_bait": {
      "description": "饵仓空了自动装饵",
      "type": "bool",
      "default": true,
      "hint": "识别到背包「鱼饵」分栏后，装第一个可用鱼饵。"
    },
    "bait_ids": {
      "description": "鱼饵 ID 列表",
      "type": "string",
      "default": "",
      "hint": "留空即可：默认用背包里「鱼饵」分栏的道具。只有分栏识别不到时才手填，填错会把消耗品当饵用掉。"
    },
    "bait_retry_seconds": {
      "description": "装饵重试间隔（秒）",
      "type": "int",
      "default": 600,
      "hint": "装饵失败后多久再试，避免刷屏。"
    },
    "min_send_interval": {
      "description": "两次发送的最小间隔（秒）",
      "type": "float",
      "default": 3.0,
      "hint": "防风控，别调太小。"
    },
    "admin_ids": {
      "description": "控制台额外管理员 QQ",
      "type": "string",
      "default": "",
      "hint": "逗号分隔。本账号自己永远可用；要给别的号用就填这里。"
    },
    "webui_enable": {
      "description": "启用配置网页",
      "type": "bool",
      "default": true,
      "hint": "插件自带的配置页面，和 AstrBot 的插件管理无关。"
    },
    "webui_host": {
      "description": "网页监听地址",
      "type": "string",
      "default": "127.0.0.1",
      "hint": "只有局域网访问才改成 0.0.0.0，注意安全。"
    },
    "webui_port": {
      "description": "网页监听端口",
      "type": "int",
      "default": 6190,
      "hint": "修改后需重启插件"
    },
    "webui_token": {
      "description": "网页访问口令",
      "type": "string",
      "input": "secret",
      "default": "",
      "hint": "留空则本地直接可访问；暴露到局域网时建议设置。"
    },
    "log_level": {
      "description": "终端控制台日志级别",
      "type": "string",
      "default": "INFO",
      "hint": "只影响 start.bat 终端窗口的显示；落盘级别由「日志文件级别」单独控制。可填 DEBUG/INFO/WARNING。WebUI 日志页有独立的“全部/仅关键/仅献祭/仅发送/仅错误”显示筛选。"
    },
    "export_format": {
      "description": "日志导出格式",
      "type": "string",
      "default": "zip",
      "hint": "zip（默认，打包成压缩包）或 log（纯文本）。"
    },
    "bait_cast_timeout": {
      "description": "饵空后等多久再抛竿（秒）",
      "type": "float",
      "default": 20.0,
      "hint": "饵用完时先查背包补饵；到了这个时间还没补上，就空仓继续抛竿。"
    },
    "debug_save_bag": {
      "description": "保存每次背包原图（排查用）",
      "type": "bool",
      "default": false,
      "hint": "开启后每次解析背包都会留一份 OCR 记录（图片+文本），只保留最近 N 条。"
    },
    "ocr_history_keep": {
      "description": "OCR 记录保留条数",
      "type": "int",
      "default": 10,
      "hint": "exports/ocr/ 下的图片和识别文本，只保留最近这么多条。"
    },
    "ocr_threads": {
      "description": "OCR 线程数",
      "type": "int",
      "default": 2,
      "hint": "0 = 不限（最快但吃满 CPU）；弱设备建议 1-2，避免识别时整机卡顿。"
    },
    "offering_stats_enabled": {
      "description": "允许本账号 /祭品 统计指令",
      "type": "bool",
      "default": false,
      "hint": "账号级开关，默认关闭；新账号在账号配置里打开后才能发 /祭品、/献祭 统计。只影响统计发送，不影响献祭记录和自动上供；管理员 /fish 献祭 不受此开关限制。"
    },
    "offering_skip_shade": {
      "description": "跳过幽影（不自动上供）",
      "type": "bool",
      "default": false,
      "hint": "账号级：遇到「幽影」献祭提示时不回复供奉词，并暂停该账号全部发送（自动和手动），等游戏超时（什么也没有发生/幽影消散）；幽影会扣体力换灵视，超时后才恢复。关闭则照常自动上供。"
    },
    "auto_cleanse_giant_wave": {
      "description": "手感火热且巨浪超过3层时自动使用104",
      "type": "bool",
      "hint": "账号级开关。检测到手感火热且巨浪超过3层时，确认上次背包快照仍有104后，在下一次抛竿前尝试使用一次。",
      "default": false
    },
    "forward_rare_catch_images": {
      "description": "将红色效果窗口截图私聊给管理员",
      "type": "bool",
      "hint": "账号级开关。手感火热且巨浪超过3层时，背包或抛竿提示确认后，将上次收竿至确认之间游戏机器人的图片和“出红啦出红啦”私聊给账号与全局管理员。每轮只通知一次。",
      "default": false
    },
    "stamina_overflow_enable": {
      "description": "允许体力药溢出",
      "type": "bool",
      "default": false,
      "hint": "开启后体力药可以把体力顶到上限以上；一次溢出用药后锁定，直到抛竿消耗完、游戏提示体力不足，才允许下一次溢出。默认关闭，保持绝不溢出。"
    },
    "stamina_overflow_max": {
      "description": "体力药最大溢出点数",
      "type": "int",
      "default": 0,
      "hint": "按超过体力上限的点数计算，由用户自己填；0 = 不允许溢出。例如上限 88、填 100，最终最多到 188。仅在「允许体力药溢出」开启时生效。"
    },
    "offering_record": {
      "description": "记录献祭数据",
      "type": "bool",
      "default": true,
      "hint": "采集群里每一次「献上贡品」的提示、供奉词和结算奖励，用于统计哪种回复体力收益最高。只记录，不发消息。"
    },
    "offering_auto_reply": {
      "description": "自动上供（回复献上贡品事件）",
      "type": "bool",
      "default": true,
      "hint": "游戏触发「献上贡品」@你 时，自动引用那条消息回复供奉词。关闭后只采集与统计、不自动回复（总开关 enabled 仍要开）。注意献祭有代价，可能扣体力换灵视/业力。"
    },
    "offering_keep_days": {
      "description": "献祭每日汇总保留天数",
      "type": "int",
      "default": 30,
      "hint": "每天 0 点把前一天的统计归档到 offering_daily.json，只保留最近这么多天。"
    },
    "offering_use_best": {
      "description": "献祭自动用当天最优供奉词",
      "type": "bool",
      "default": true,
      "hint": "开启后优先用当天收益最高的词：火精灵看体力、幽影看灵视，并保留第二名保险；当天无样本/不达标时才用最近 7 天平均最高兜底。"
    },
    "offering_min_stamina": {
      "description": "献祭最低回复体力阈值（0=不限）",
      "type": "int",
      "default": 0,
      "hint": "全局设置。大于 0 时，当天候选按当日最高体力过滤；当天不达标才用最近 7 天平均最高且达标的词尝试；历史也不达标才用随机词。0 = 保持现有逻辑。"
    },
    "pond_upgrade_enable": {
      "description": "每天升级鱼塘",
      "type": "bool",
      "default": false,
      "hint": "开启后每天第一次抛竿前，在不需 @ 的群发一次「升级鱼塘 数值」。关掉就不发。"
    },
    "pond_upgrade_amount": {
      "description": "升级鱼塘数值",
      "type": "int",
      "default": 2000,
      "hint": "「升级鱼塘」后面跟的数字，默认 2000。改大记得先确认游戏里的上限。"
    },
    "reel_library": {
      "description": "收竿自定义词库",
      "type": "string",
      "input": "textarea",
      "default": "",
      "hint": "一行一个词。收竿时随机抽取一条；词库为空则仍发默认「收竿」。可在控制台快速添加、批量添加或导入 JSON/TXT 文件。"
    },
    "custom_sentence_map": {
      "description": "句子指令映射",
      "type": "string",
      "input": "textarea",
      "default": "",
      "hint": "一行一条：触发句子=指令;回复:回复词。自定义句子全群可触发，执行时按映射指令校验权限。QQ 参数支持 @s（当前号）、@a（全部账号）、111,222（列表），[QQ号] 等价当前号。支持 发送/切换/fish/收益/祭品；新写法不写回复词默认不额外回复，旧写法 指令:切换 保留原默认提示。"
    },
    "reel_use_library": {
      "description": "收竿启用自定义词库",
      "type": "bool",
      "default": false,
      "hint": "开启后收竿从全局词库随机抽一条。与随机钓鱼词同时开启时，两者各 50% 概率。"
    },
    "reel_use_random": {
      "description": "收竿启用随机钓鱼词",
      "type": "bool",
      "default": false,
      "hint": "开启后收竿生成 1~24 字随机词（字母/数字/符号/汉字随机组合）。与自定义词库同时开启时，两者各 50% 概率。"
    },
    "stagger_accounts_per_tick": {
      "description": "每 tick 处理的账号数（0=全部）",
      "type": "int",
      "default": 0,
      "hint": "多账号错峰：每 5 秒只处理 N 个账号，轮转窗口推进。3 个账号建议 1。"
    },
    "boot_stagger_seconds": {
      "description": "启动时账号错峰间隔（秒）",
      "type": "int",
      "default": 0,
      "hint": "bootstrap 时每个账号之间等待，避免同时初始化。3 个账号建议 8 秒。"
    },
    "ocr_parallel": {
      "description": "OCR 同时推理数",
      "type": "int",
      "default": 2,
      "hint": "低配云服务器设为 1，避免 2~3 个账号同时 OCR 抢占 CPU/内存。"
    },
    "global_send_interval": {
      "description": "跨账号全局发送间隔（秒，0=不启用）",
      "type": "float",
      "default": 0,
      "hint": "所有账号共用发送锁；避免多账号同时发消息。低配建议 2。"
    },
    "item_discard_batch_max": {
      "description": "每轮自动丢弃上限",
      "type": "int",
      "default": 20,
      "hint": "单个账号一次 tick 最多发多少条丢弃；低配云服务器建议 3，避免长时间阻塞调度。"
    },
    "log_file_level": {
      "description": "日志文件级别",
      "type": "string",
      "default": "INFO",
      "hint": "backend.log 的落盘级别。默认 INFO（只记关键事件与错误）；需要逐条排障时改成 DEBUG，磁盘和 CPU 占用会明显上升。"
    },
    "log_max_mb": {
      "description": "单个日志文件大小上限（MB）",
      "type": "int",
      "default": 16,
      "hint": "低配云服务器建议 8；默认 16。"
    },
    "log_backup_count": {
      "description": "日志轮转保留份数",
      "type": "int",
      "default": 5,
      "hint": "低配云服务器建议 3；默认 5。"
    },
    "disk_cleanup_enable": {
      "description": "启用存储自动清理",
      "type": "bool",
      "default": false,
      "hint": "低配云服务器开启；只清图片/日志/缓存/备份，不动 state/config/收益/祭品记录。"
    },
    "disk_cleanup_free_mb": {
      "description": "磁盘低于该值时触发清理（MB）",
      "type": "int",
      "default": 2048,
      "hint": "剩余空间低于该值开始清理"
    },
    "disk_cleanup_target_mb": {
      "description": "清理目标可用空间（MB）",
      "type": "int",
      "default": 4096,
      "hint": "清理到该剩余空间为止"
    },
    "disk_cleanup_interval_minutes": {
      "description": "存储清理检查间隔（分钟）",
      "type": "int",
      "default": 30,
      "hint": "磁盘水位检查周期"
    },
    "disk_cleanup_keep_days": {
      "description": "图片/日志/备份保留天数",
      "type": "int",
      "default": 7,
      "hint": "早于该天数的日志/导出可被删"
    },
    "disk_cleanup_log_max_mb": {
      "description": "运行日志单文件上限（MB）",
      "type": "int",
      "default": 64,
      "hint": "超出后按时间删旧日志"
    },
    "local_cleanup_enable": {
      "description": "启用本地聊天缓存清理",
      "type": "bool",
      "default": true,
      "hint": "只清理 fish-meow 的旧图片/导出/非收益献祭日志/原始消息缓存，不删除 QQ nt_msg.db。"
    },
    "auto_cleanup_after_shortage": {
      "description": "体力耗尽且记录/背包快照保存后自动清理",
      "type": "bool",
      "default": false,
      "hint": "只清本地缓存；不自动停 QQ、不删除 QQ 聊天数据库。"
    },
    "local_cleanup_keep_hours": {
      "description": "本地临时文件保留小时数",
      "type": "int",
      "default": 1,
      "hint": "图片/导出/非收益献祭日志超过该小时数清理；快照只留最新一份。"
    },
    "qq_media_cleanup_enable": {
      "description": "自动清理 QQ 内存/缓存",
      "type": "bool",
      "default": true,
      "hint": "默认直接清空每个账号的 nt_qq/nt_data（图片/表情/视频/语音/日志等缓存）；不删 nt_qq/nt_db、nt_msg.db、登录态和配置。"
    },
    "qq_media_cleanup_delete_nt_data": {
      "description": "直接删除整个 nt_data 文件夹",
      "type": "bool",
      "default": true,
      "hint": "开启后不再按分类/保留天数筛选，直接把 <QQ数据根>/<QQ号>/nt_qq/nt_data 里的文件全部删除；聊天库 nt_db 不动。"
    },
    "qq_media_cleanup_keep_hours": {
      "description": "QQ 媒体缓存保留小时数",
      "type": "int",
      "default": 12,
      "hint": "只删除修改时间早于该小时数的图片/表情/视频/语音/日志缓存；默认 12 小时。"
    },
    "qq_media_cleanup_interval_hours": {
      "description": "QQ 媒体缓存自动清理间隔（小时）",
      "type": "int",
      "default": 6,
      "hint": "避免每次体力耗尽都扫描上万文件；手动按钮不受此限制。"
    },
    "qq_media_cleanup_pic": {
      "description": "清理 QQ 图片缓存 Pic",
      "type": "bool",
      "default": true,
      "hint": "image 目录"
    },
    "qq_media_cleanup_emoji": {
      "description": "清理 QQ 表情缓存 Emoji",
      "type": "bool",
      "default": true,
      "hint": "emoji 目录"
    },
    "qq_media_cleanup_video": {
      "description": "清理 QQ 视频缓存 Video",
      "type": "bool",
      "default": true,
      "hint": "video 目录"
    },
    "qq_media_cleanup_ptt": {
      "description": "清理 QQ 语音缓存 Ptt",
      "type": "bool",
      "default": true,
      "hint": "ptt 目录"
    },
    "qq_media_cleanup_log": {
      "description": "清理 QQ 日志缓存 log/log-cache",
      "type": "bool",
      "default": true,
      "hint": "log 目录"
    },
    "display_name": {
      "description": "账号显示名称（模板）",
      "type": "string",
      "default": "",
      "hint": "WebUI 控制面板显示名；账号可单独覆盖。"
    },
    "item_use_enabled": {
      "description": "允许自动使用道具（含鱼饵）",
      "type": "bool",
      "default": true,
      "hint": "账号未覆盖时继承此模板开关。"
    },
    "item_discard_enabled": {
      "description": "允许自动丢弃道具",
      "type": "bool",
      "default": true,
      "hint": "账号未覆盖时继承此模板开关。"
    },
    "bait_dual_enabled": {
      "description": "尝试使用双鱼饵（鱼竿 Lv≥24）",
      "type": "bool",
      "default": false,
      "hint": "账号未覆盖时继承此模板开关。"
    },
    "admin_qq": {
      "description": "账号级管理员 QQ",
      "type": "string",
      "default": "",
      "hint": "可填多个，逗号分隔；账号可单独覆盖。跨账号管理员请用 admin_ids。"
    },
    "blasphemy_enable": {
      "description": "自动渎神（业力高于阈值时抛竿追加）",
      "type": "bool",
      "default": false,
      "hint": "账号未覆盖时继承此模板开关。"
    },
    "blasphemy_threshold": {
      "description": "渎神业力阈值（> 该值）",
      "type": "int",
      "default": 0,
      "hint": "只有当前业力严格大于该值才追加「渎神」。"
    },
    "blasphemy_discount": {
      "description": "渎神减耗（扣 300 而非 600）",
      "type": "bool",
      "default": false,
      "hint": "账号未覆盖时继承此模板开关。"
    },
    "offering_custom_word": {
      "description": "自定义献祭词（当天无 +30 时优先）",
      "type": "string",
      "default": "",
      "hint": "账号未覆盖时继承此模板。"
    },
    "disk_cleanup_max_total_mb": {
      "description": "App 总占用上限（MB，0=不限）",
      "type": "int",
      "default": 5120,
      "hint": "设置运行目录总占用上限，超过后触发旧缓存清理。"
    },
    "disk_cleanup_export_keep_days": {
      "description": "钓鱼导出保留天数",
      "type": "int",
      "default": 30,
      "hint": "exports 目录保留时长"
    },
    "disk_cleanup_archive_enable": {
      "description": "每日打包献祭/收益数据",
      "type": "bool",
      "default": true,
      "hint": "生成 data/exports/data-export-YYYYMMDD.zip；原 offerings.jsonl、offering_daily.json、fishing_daily.json 不删。"
    },
    "disk_cleanup_archive_keep_days": {
      "description": "数据归档保留天数",
      "type": "int",
      "default": 30,
      "hint": "归档包的保留时长"
    }
  },
  "groups": [
    {
      "id": "run",
      "label": "运行",
      "keys": [
        "max_casts",
        "admin_ids",
        "game_bot_name",
        "stagger_accounts_per_tick",
        "boot_stagger_seconds",
        "global_send_interval"
      ]
    },
    {
      "id": "timing",
      "label": "节奏与发送",
      "keys": [
        "cast_interval_seconds",
        "min_send_interval",
        "bag_refresh_seconds",
        "bait_retry_seconds",
        "bait_cast_timeout"
      ]
    },
    {
      "id": "items",
      "label": "道具列表",
      "keys": [
        "item_blacklist",
        "auto_discard_transform",
        "discard_ids",
        "auto_equip_bait",
        "bait_ids",
        "item_discard_batch_max"
      ]
    },
    {
      "id": "signin",
      "label": "签到",
      "keys": [
        "signin_times"
      ]
    },
    {
      "id": "offering",
      "label": "献祭采集",
      "keys": [
        "offering_min_stamina",
        "offering_record",
        "offering_keep_days",
        "offering_use_best",
        "offering_auto_reply"
      ]
    },
    {
      "id": "ocr",
      "label": "OCR",
      "keys": [
        "auto_install_ocr",
        "ocr_pip_index",
        "ocr_threads",
        "ocr_parallel",
        "ocr_history_keep",
        "debug_save_bag"
      ]
    },
    {
      "id": "maintenance",
      "label": "存储维护",
      "keys": [
        "local_cleanup_enable",
        "auto_cleanup_after_shortage",
        "local_cleanup_keep_hours",
        "qq_media_cleanup_enable",
        "qq_media_cleanup_delete_nt_data",
        "qq_media_cleanup_keep_hours",
        "qq_media_cleanup_interval_hours",
        "qq_media_cleanup_pic",
        "qq_media_cleanup_emoji",
        "qq_media_cleanup_video",
        "qq_media_cleanup_ptt",
        "qq_media_cleanup_log",
        "disk_cleanup_enable",
        "disk_cleanup_free_mb",
        "disk_cleanup_target_mb",
        "disk_cleanup_interval_minutes",
        "disk_cleanup_keep_days",
        "disk_cleanup_log_max_mb",
        "disk_cleanup_export_keep_days",
        "disk_cleanup_archive_enable",
        "disk_cleanup_archive_keep_days",
        "disk_cleanup_max_total_mb"
      ]
    },
    {
      "id": "console",
      "label": "控制台",
      "keys": [
        "webui_enable",
        "webui_host",
        "webui_port",
        "webui_token",
        "log_level",
        "log_file_level",
        "log_max_mb",
        "log_backup_count",
        "export_format"
      ]
    },
    {
      "id": "reel",
      "label": "收竿随机词",
      "keys": [
        "reel_library"
      ]
    },
    {
      "id": "commands",
      "label": "群指令",
      "keys": [
        "custom_sentence_map"
      ]
    },
    {
      "id": "account_template",
      "label": "账号模板（默认）",
      "keys": [
        "display_name",
        "item_use_enabled",
        "item_discard_enabled",
        "bait_dual_enabled",
        "enabled",
        "dry_run",
        "fishing_mode",
        "group_a",
        "group_b",
        "game_bot_qq",
        "admin_qq",
        "stamina_cost",
        "invert_min_cast_stamina",
        "invert_ignore_stamina_gate",
        "refresh_every_casts",
        "stamina_regen_seconds",
        "stamina_max",
        "karma_cap",
        "spirit_cap",
        "blasphemy_enable",
        "blasphemy_threshold",
        "blasphemy_discount",
        "rotate_harvest_cd_minutes",
        "rotate_record_every",
        "weave_stamina_cost",
        "weave_harvest_cd_minutes",
        "custom_cast_command",
        "custom_trigger_stamina",
        "custom_cast_cost",
        "custom_interval_seconds",
        "custom_wait_bite",
        "starhole_charm_rotate",
        "starhole_charm_invert",
        "starhole_return_stamina",
        "pond_upgrade_enable",
        "pond_upgrade_amount",
        "offering_stats_enabled",
        "offering_skip_shade",
        "offering_custom_word",
        "auto_cleanse_giant_wave",
        "forward_rare_catch_images",
        "stamina_overflow_enable",
        "stamina_overflow_max",
        "reel_use_library",
        "reel_use_random"
      ]
    }
  ],
  "enums": {
    "fishing_mode": [
      {
        "value": "invert",
        "label": "倒转 invert"
      },
      {
        "value": "rotate",
        "label": "轮转 rotate"
      },
      {
        "value": "weave",
        "label": "编织 weave"
      },
      {
        "value": "starhole",
        "label": "星孔 starhole"
      },
      {
        "value": "custom",
        "label": "自定义 custom"
      }
    ],
    "log_level": [
      {
        "value": "DEBUG",
        "label": "DEBUG"
      },
      {
        "value": "INFO",
        "label": "INFO"
      },
      {
        "value": "WARNING",
        "label": "WARNING"
      },
      {
        "value": "ERROR",
        "label": "ERROR"
      }
    ],
    "export_format": [
      {
        "value": "json",
        "label": "JSON"
      },
      {
        "value": "csv",
        "label": "CSV"
      }
    ]
  }
};
