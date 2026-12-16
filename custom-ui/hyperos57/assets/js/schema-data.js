/* 由 build.py 从 assets/data/schema.json 生成，勿手改；字段源数据以 assets/data/schema.json 为准 */
window.SCHEMA_DATA = {
 "schema": {
  "max_casts": {
   "description": "单轮最大抛竿次数",
   "type": "int",
   "default": 0,
   "hint": "0 表示不限制，一直抛到体力不足"
  },
  "admin_ids": {
   "description": "管理员 QQ",
   "type": "string",
   "default": "",
   "hint": "多个用中英文逗号分隔"
  },
  "game_bot_name": {
   "description": "游戏机器人名称",
   "type": "string",
   "default": "",
   "hint": "用于消息识别"
  },
  "stagger_accounts_per_tick": {
   "description": "多账号错峰",
   "type": "bool",
   "default": false,
   "hint": "同一 tick 内错开各账号发送，降低风控"
  },
  "boot_stagger_seconds": {
   "description": "启动错峰秒数",
   "type": "float",
   "default": 0,
   "hint": "各账号启动间隔，秒"
  },
  "global_send_interval": {
   "description": "全局发送间隔",
   "type": "float",
   "default": 0,
   "hint": "任意两次发送之间的最小间隔，0=不限"
  },
  "cast_interval_seconds": {
   "description": "抛竿间隔（秒）",
   "type": "float",
   "default": 5.5,
   "hint": "两次抛竿之间的基础等待"
  },
  "min_send_interval": {
   "description": "最小发送间隔（秒）",
   "type": "float",
   "default": 1.0,
   "hint": "防刷屏硬下限"
  },
  "bag_refresh_seconds": {
   "description": "背包刷新间隔（秒）",
   "type": "float",
   "default": 30,
   "hint": "多久重新识别一次背包"
  },
  "bait_retry_seconds": {
   "description": "鱼饵重试间隔（秒）",
   "type": "float",
   "default": 3,
   "hint": "上饵失败后的重试等待"
  },
  "bait_cast_timeout": {
   "description": "上饵后抛竿超时（秒）",
   "type": "float",
   "default": 20,
   "hint": "超时视为未咬钩，进入下一轮"
  },
  "item_blacklist": {
   "description": "道具黑名单",
   "type": "string",
   "input": "textarea",
   "default": "",
   "hint": "一行一个道具名或 ID，命中的道具不使用不丢弃"
  },
  "auto_discard_transform": {
   "description": "自动丢弃兑换物",
   "type": "bool",
   "default": true,
   "hint": "可兑换的冗余道具自动丢弃"
  },
  "discard_ids": {
   "description": "丢弃道具 ID",
   "type": "string",
   "default": "",
   "hint": "逗号分隔的道具 ID"
  },
  "auto_equip_bait": {
   "description": "自动装备鱼饵",
   "type": "bool",
   "default": true,
   "hint": "背包有鱼饵时自动上饵"
  },
  "bait_ids": {
   "description": "鱼饵道具 ID",
   "type": "string",
   "default": "",
   "hint": "逗号分隔，按优先级使用"
  },
  "item_discard_batch_max": {
   "description": "单批丢弃上限",
   "type": "int",
   "default": 20,
   "hint": "一次丢弃指令最多处理的道具数"
  },
  "signin_times": {
   "description": "每日签到次数",
   "type": "int",
   "default": 1,
   "hint": "多号签到时的重复次数"
  },
  "offering_min_stamina": {
   "description": "献祭最低体力",
   "type": "int",
   "default": 0,
   "hint": "低于该体力不参与献祭采集"
  },
  "offering_record": {
   "description": "记录献祭数据",
   "type": "bool",
   "default": true,
   "hint": "落盘献祭流水，供 /祭品 统计"
  },
  "offering_keep_days": {
   "description": "献祭记录保留天数",
   "type": "int",
   "default": 30,
   "hint": "0=永久保留"
  },
  "offering_use_best": {
   "description": "优先使用最佳祭品",
   "type": "bool",
   "default": true,
   "hint": "按评分挑最优祭品上供"
  },
  "offering_auto_reply": {
   "description": "自动回复献祭播报",
   "type": "bool",
   "default": false,
   "hint": "把献祭结果回发到群里"
  },
  "auto_install_ocr": {
   "description": "自动安装 OCR",
   "type": "bool",
   "default": true,
   "hint": "缺依赖时自动安装 OCR 组件"
  },
  "ocr_pip_index": {
   "description": "OCR pip 源索引",
   "type": "string",
   "default": "",
   "hint": "留空使用默认源"
  },
  "ocr_threads": {
   "description": "OCR 线程数",
   "type": "int",
   "default": 2,
   "hint": "单账号 OCR 并发线程"
  },
  "ocr_parallel": {
   "description": "OCR 账号并发数",
   "type": "int",
   "default": 1,
   "hint": "同时识别的账号数量"
  },
  "ocr_history_keep": {
   "description": "OCR 历史保留条数",
   "type": "int",
   "default": 200,
   "hint": "0=不限制"
  },
  "debug_save_bag": {
   "description": "保存背包截图",
   "type": "bool",
   "default": false,
   "hint": "调试用，会把背包图落盘"
  },
  "local_cleanup_enable": {
   "description": "启用本地清理",
   "type": "bool",
   "default": true,
   "hint": "清理本机产生的临时文件"
  },
  "auto_cleanup_after_shortage": {
   "description": "空间不足时自动清理",
   "type": "bool",
   "default": true,
   "hint": "写入失败触发一次紧急清理"
  },
  "local_cleanup_keep_hours": {
   "description": "本地文件保留小时",
   "type": "float",
   "default": 24,
   "hint": "早于该时长的临时文件可被删除"
  },
  "qq_media_cleanup_enable": {
   "description": "启用 QQ 媒体清理",
   "type": "bool",
   "default": false,
   "hint": "清理 QQ 接收的图片/视频等缓存"
  },
  "qq_media_cleanup_delete_nt_data": {
   "description": "连 NT 数据一起删",
   "type": "bool",
   "default": false,
   "hint": "危险：会删除 NT_QQ 数据目录内容"
  },
  "qq_media_cleanup_keep_hours": {
   "description": "QQ 媒体保留小时",
   "type": "float",
   "default": 12,
   "hint": "小于该时长的文件不动"
  },
  "qq_media_cleanup_interval_hours": {
   "description": "QQ 清理间隔（小时）",
   "type": "float",
   "default": 6,
   "hint": "轮回清理周期"
  },
  "qq_media_cleanup_pic": {
   "description": "清理图片",
   "type": "bool",
   "default": true,
   "hint": "image 目录"
  },
  "qq_media_cleanup_emoji": {
   "description": "清理表情",
   "type": "bool",
   "default": false,
   "hint": "emoji 目录"
  },
  "qq_media_cleanup_video": {
   "description": "清理视频",
   "type": "bool",
   "default": true,
   "hint": "video 目录"
  },
  "qq_media_cleanup_ptt": {
   "description": "清理语音",
   "type": "bool",
   "default": false,
   "hint": "ptt 目录"
  },
  "qq_media_cleanup_log": {
   "description": "清理日志缓存",
   "type": "bool",
   "default": false,
   "hint": "log 目录"
  },
  "disk_cleanup_enable": {
   "description": "启用磁盘水位清理",
   "type": "bool",
   "default": false,
   "hint": "按剩余空间触发清理"
  },
  "disk_cleanup_free_mb": {
   "description": "触发剩余空间（MB）",
   "type": "int",
   "default": 2048,
   "hint": "剩余空间低于该值开始清理"
  },
  "disk_cleanup_target_mb": {
   "description": "目标剩余空间（MB）",
   "type": "int",
   "default": 4096,
   "hint": "清理到该剩余空间为止"
  },
  "disk_cleanup_interval_minutes": {
   "description": "检查间隔（分钟）",
   "type": "int",
   "default": 30,
   "hint": "磁盘水位检查周期"
  },
  "disk_cleanup_keep_days": {
   "description": "数据保留天数",
   "type": "int",
   "default": 7,
   "hint": "早于该天数的日志/导出可被删"
  },
  "disk_cleanup_log_max_mb": {
   "description": "日志目录上限（MB）",
   "type": "int",
   "default": 200,
   "hint": "超出后按时间删旧日志"
  },
  "disk_cleanup_export_keep_days": {
   "description": "导出文件保留天数",
   "type": "int",
   "default": 3,
   "hint": "exports 目录保留时长"
  },
  "disk_cleanup_archive_enable": {
   "description": "启用归档压缩",
   "type": "bool",
   "default": false,
   "hint": "清理前先打包归档"
  },
  "disk_cleanup_archive_keep_days": {
   "description": "归档保留天数",
   "type": "int",
   "default": 30,
   "hint": "归档包的保留时长"
  },
  "disk_cleanup_max_total_mb": {
   "description": "插件占用上限（MB）",
   "type": "int",
   "default": 1024,
   "hint": "插件目录总大小硬上限，0=不限"
  },
  "webui_enable": {
   "description": "启用 Web 控制台",
   "type": "bool",
   "default": true,
   "hint": "关闭后 HTTP 接口不再监听"
  },
  "webui_host": {
   "description": "监听地址",
   "type": "string",
   "default": "0.0.0.0",
   "hint": "0.0.0.0 表示全网卡，建议仅内网"
  },
  "webui_port": {
   "description": "监听端口",
   "type": "int",
   "default": 8760,
   "hint": "修改后需重启插件"
  },
  "webui_token": {
   "description": "访问令牌",
   "type": "string",
   "input": "secret",
   "default": "",
   "hint": "留空由服务端生成；修改后要同步更新前端保存的 token"
  },
  "log_level": {
   "description": "控制台日志级别",
   "type": "string",
   "default": "INFO",
   "hint": "DEBUG/INFO/WARNING/ERROR"
  },
  "log_file_level": {
   "description": "文件日志级别",
   "type": "string",
   "default": "DEBUG",
   "hint": "落盘日志的详细程度"
  },
  "log_max_mb": {
   "description": "单日志文件上限（MB）",
   "type": "int",
   "default": 10,
   "hint": "超出后滚动切分"
  },
  "log_backup_count": {
   "description": "日志备份个数",
   "type": "int",
   "default": 5,
   "hint": "保留的历史日志文件数"
  },
  "export_format": {
   "description": "导出格式",
   "type": "string",
   "default": "json",
   "hint": "json / csv"
  },
  "reel_library": {
   "description": "收竿自定义词库",
   "type": "string",
   "input": "textarea",
   "default": "",
   "hint": "一行一个词，收竿时按概率替换"
  },
  "custom_sentence_map": {
   "description": "群指令映射",
   "type": "string",
   "input": "textarea",
   "default": "",
   "hint": "每行一条：指令=回复内容"
  },
  "display_name": {
   "description": "账号显示名称",
   "type": "string",
   "default": "",
   "hint": "控制台展示名，也用于昵称匹配"
  },
  "item_use_enabled": {
   "description": "允许自动使用道具（含鱼饵）",
   "type": "bool",
   "default": true,
   "hint": "关闭后只识别不使用"
  },
  "item_discard_enabled": {
   "description": "允许自动丢弃道具",
   "type": "bool",
   "default": true,
   "hint": "关闭后背包满时可能卡住"
  },
  "bait_dual_enabled": {
   "description": "尝试使用双鱼饵（鱼竿 Lv≥24）",
   "type": "bool",
   "default": false,
   "hint": "鱼竿等级不足时无效"
  },
  "enabled": {
   "description": "总开关：是否允许自动发指令",
   "type": "bool",
   "default": false,
   "hint": "关闭后该账号只监控不发送"
  },
  "dry_run": {
   "description": "干跑模式（只记录不发送）",
   "type": "bool",
   "default": true,
   "hint": "调试期建议保持开启"
  },
  "fishing_mode": {
   "description": "钓鱼模式",
   "type": "string",
   "default": "invert",
   "hint": "invert 倒转 / rotate 轮转 / weave 编织 / starhole 星孔 / custom 自定义"
  },
  "group_a": {
   "description": "群 A（需要 @ 机器人的群）",
   "type": "string",
   "default": "",
   "hint": "发送时自动 @游戏机器人"
  },
  "group_b": {
   "description": "群 B（不需要 @ 的群）",
   "type": "string",
   "default": "",
   "hint": "直接发送指令"
  },
  "game_bot_qq": {
   "description": "钓鱼机器人 QQ",
   "type": "string",
   "default": "",
   "hint": "多个用中英文逗号分隔"
  },
  "admin_qq": {
   "description": "账号级管理员 QQ",
   "type": "string",
   "default": "",
   "hint": "多个用中英文逗号分隔"
  },
  "stamina_cost": {
   "description": "单次抛竿体力消耗（仅倒转模式）",
   "type": "int",
   "default": 15,
   "hint": "倒转模式下每竿扣多少体力"
  },
  "stamina_regen_seconds": {
   "description": "体力回复速度（秒 / 点）",
   "type": "int",
   "default": 360,
   "hint": "每回复 1 点体力所需秒数"
  },
  "stamina_max": {
   "description": "体力上限",
   "type": "int",
   "default": 0,
   "hint": "0=未知，由游戏回执自动学习"
  },
  "invert_min_cast_stamina": {
   "description": "倒转起抛体力",
   "type": "int",
   "default": 0,
   "hint": "0=仅要求够一次抛竿消耗"
  },
  "invert_ignore_stamina_gate": {
   "description": "倒转忽略本地体力门槛",
   "type": "bool",
   "default": false,
   "hint": "完全交给游戏判断体力"
  },
  "refresh_every_casts": {
   "description": "每 N 杆完整刷新链",
   "type": "int",
   "default": 20,
   "hint": "0=关闭周期刷新"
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
  "blasphemy_enable": {
   "description": "自动渎神",
   "type": "bool",
   "default": false,
   "hint": "业力高于阈值时抛竿追加渎神"
  },
  "blasphemy_threshold": {
   "description": "渎神业力阈值",
   "type": "int",
   "default": 0,
   "hint": "业力大于该值才触发"
  },
  "blasphemy_discount": {
   "description": "渎神减耗",
   "type": "bool",
   "default": false,
   "hint": "扣 300 而非 600"
  },
  "rotate_harvest_cd_minutes": {
   "description": "轮转模式丰收 CD（分钟）",
   "type": "int",
   "default": 60,
   "hint": "轮转收割后的冷却"
  },
  "weave_stamina_cost": {
   "description": "编织模式单次抛竿体力消耗",
   "type": "int",
   "default": 60,
   "hint": "编织模式每竿消耗"
  },
  "weave_harvest_cd_minutes": {
   "description": "编织 CD 兜底（分钟）",
   "type": "int",
   "default": 0,
   "hint": "0=只信游戏回执"
  },
  "custom_cast_command": {
   "description": "自定义模式抛竿指令",
   "type": "string",
   "default": "抛竿",
   "hint": "原样发送到群里的文本"
  },
  "custom_trigger_stamina": {
   "description": "自定义模式：按体力发",
   "type": "bool",
   "default": false,
   "hint": "关闭则按时间间隔发送"
  },
  "custom_cast_cost": {
   "description": "自定义模式体力门槛",
   "type": "int",
   "default": 0,
   "hint": "按体力发时的起抛门槛"
  },
  "custom_interval_seconds": {
   "description": "自定义模式发送间隔（秒）",
   "type": "int",
   "default": 300,
   "hint": "按时间发时的间隔"
  },
  "custom_wait_bite": {
   "description": "自定义模式发送后等咬钩",
   "type": "bool",
   "default": false,
   "hint": "等待咬钩回执再发下一竿"
  },
  "starhole_charm_rotate": {
   "description": "星孔：切轮转的护符参数",
   "type": "string",
   "default": "",
   "hint": "切换到轮转模式时使用的护符"
  },
  "starhole_charm_invert": {
   "description": "星孔：切倒转的护符参数",
   "type": "string",
   "default": "",
   "hint": "切换回倒转模式时使用的护符"
  },
  "starhole_return_stamina": {
   "description": "星孔：切回倒转的体力阈值",
   "type": "int",
   "default": 15,
   "hint": "体力回落到该值时切回倒转"
  },
  "pond_upgrade_enable": {
   "description": "每天升级鱼塘",
   "type": "bool",
   "default": false,
   "hint": "每日首次运行时执行升级"
  },
  "pond_upgrade_amount": {
   "description": "升级鱼塘数值",
   "type": "int",
   "default": 2000,
   "hint": "每次升级的投入数值"
  },
  "offering_stats_enabled": {
   "description": "允许本账号 /祭品 统计指令",
   "type": "bool",
   "default": false,
   "hint": "账号级开关，默认关闭"
  },
  "offering_skip_shade": {
   "description": "跳过幽影（不自动上供）",
   "type": "bool",
   "default": false,
   "hint": "遇到幽影事件直接跳过"
  },
  "offering_custom_word": {
   "description": "自定义献祭词",
   "type": "string",
   "default": "",
   "hint": "当天无 +30 时优先使用"
  },
  "stamina_overflow_enable": {
   "description": "允许体力药溢出",
   "type": "bool",
   "default": false,
   "hint": "体力可超过上限"
  },
  "stamina_overflow_max": {
   "description": "体力药最大溢出点数",
   "type": "int",
   "default": 0,
   "hint": "0=不限制由游戏决定"
  },
  "reel_use_library": {
   "description": "收竿启用自定义词库",
   "type": "bool",
   "default": false,
   "hint": "与随机钓鱼词同开时各 50% 概率"
  },
  "reel_use_random": {
   "description": "收竿启用随机钓鱼词",
   "type": "bool",
   "default": false,
   "hint": "与自定义词库同开时各 50% 概率"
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
    "stamina_regen_seconds",
    "stamina_max",
    "invert_min_cast_stamina",
    "invert_ignore_stamina_gate",
    "refresh_every_casts",
    "karma_cap",
    "spirit_cap",
    "blasphemy_enable",
    "blasphemy_threshold",
    "blasphemy_discount",
    "rotate_harvest_cd_minutes",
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
