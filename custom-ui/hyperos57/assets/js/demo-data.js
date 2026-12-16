/* 离线演示数据：点连接页「先看离线演示」时载入，全程不发任何请求。
   字段名与 GET /api/config 响应一致；仅供界面预览。 */
window.DEMO_CONFIG = {
 "ok": true,
 "values": {
  "max_casts": 0,
  "admin_ids": "9900000001",
  "game_bot_name": "钓鱼助手",
  "stagger_accounts_per_tick": true,
  "boot_stagger_seconds": 3.5,
  "global_send_interval": 1.2,
  "cast_interval_seconds": 5.5,
  "min_send_interval": 1,
  "bag_refresh_seconds": 30,
  "bait_retry_seconds": 3,
  "bait_cast_timeout": 20,
  "item_blacklist": "破损的鱼竿\n神秘碎片",
  "auto_discard_transform": true,
  "discard_ids": "1001,1002",
  "auto_equip_bait": true,
  "bait_ids": "2001,2002",
  "item_discard_batch_max": 20,
  "signin_times": 1,
  "offering_min_stamina": 120,
  "offering_record": true,
  "offering_keep_days": 30,
  "offering_use_best": true,
  "offering_auto_reply": false,
  "auto_install_ocr": true,
  "ocr_pip_index": "",
  "ocr_threads": 2,
  "ocr_parallel": 1,
  "ocr_history_keep": 200,
  "debug_save_bag": false,
  "local_cleanup_enable": true,
  "auto_cleanup_after_shortage": true,
  "local_cleanup_keep_hours": 24,
  "qq_media_cleanup_enable": false,
  "qq_media_cleanup_delete_nt_data": false,
  "qq_media_cleanup_keep_hours": 12,
  "qq_media_cleanup_interval_hours": 6,
  "qq_media_cleanup_pic": true,
  "qq_media_cleanup_emoji": false,
  "qq_media_cleanup_video": true,
  "qq_media_cleanup_ptt": false,
  "qq_media_cleanup_log": false,
  "disk_cleanup_enable": true,
  "disk_cleanup_free_mb": 2048,
  "disk_cleanup_target_mb": 4096,
  "disk_cleanup_interval_minutes": 30,
  "disk_cleanup_keep_days": 7,
  "disk_cleanup_log_max_mb": 200,
  "disk_cleanup_export_keep_days": 3,
  "disk_cleanup_archive_enable": false,
  "disk_cleanup_archive_keep_days": 30,
  "disk_cleanup_max_total_mb": 1024,
  "webui_enable": true,
  "webui_host": "127.0.0.1",
  "webui_port": 8760,
  "webui_token": "",
  "log_level": "INFO",
  "log_file_level": "DEBUG",
  "log_max_mb": 10,
  "log_backup_count": 5,
  "export_format": "json",
  "reel_library": "收竿\n钓上来啦\n今天手感不错",
  "custom_sentence_map": "# 关键词=回复\n签到=签到成功，明天记得来～\n状态=我正在钓鱼，勿扰",
  "display_name": "",
  "item_use_enabled": true,
  "item_discard_enabled": true,
  "bait_dual_enabled": false,
  "enabled": false,
  "dry_run": true,
  "fishing_mode": "invert",
  "group_a": "",
  "group_b": "",
  "game_bot_qq": "",
  "admin_qq": "",
  "stamina_cost": 15,
  "stamina_regen_seconds": 360,
  "stamina_max": 0,
  "invert_min_cast_stamina": 0,
  "invert_ignore_stamina_gate": false,
  "refresh_every_casts": 20,
  "karma_cap": 1000,
  "spirit_cap": 1000,
  "blasphemy_enable": false,
  "blasphemy_threshold": 0,
  "blasphemy_discount": false,
  "rotate_harvest_cd_minutes": 60,
  "weave_stamina_cost": 60,
  "weave_harvest_cd_minutes": 0,
  "custom_cast_command": "抛竿",
  "custom_trigger_stamina": false,
  "custom_cast_cost": 0,
  "custom_interval_seconds": 300,
  "custom_wait_bite": false,
  "starhole_charm_rotate": "",
  "starhole_charm_invert": "",
  "starhole_return_stamina": 15,
  "pond_upgrade_enable": false,
  "pond_upgrade_amount": 2000,
  "offering_stats_enabled": false,
  "offering_skip_shade": false,
  "offering_custom_word": "",
  "stamina_overflow_enable": false,
  "stamina_overflow_max": 0,
  "reel_use_library": false,
  "reel_use_random": false
 },
 "accounts": [
  {
   "uin": "9900000001",
   "display_name": "演示账号甲",
   "fishing_mode": "invert",
   "stamina_cost": 15,
   "stamina_max": 240,
   "karma_cap": 1000,
   "group_a": "9900000002",
   "group_b": "",
   "enabled": true,
   "dry_run": false,
   "bait_dual_enabled": true,
   "overrides": {
    "group_a": "9900000002",
    "bait_dual_enabled": true
   },
   "sources": {
    "display_name": "account",
    "group_a": "account",
    "bait_dual_enabled": "account",
    "stamina_cost": "global",
    "fishing_mode": "global",
    "enabled": "account",
    "dry_run": "account"
   }
  },
  {
   "uin": "9900000003",
   "display_name": "演示账号乙",
   "fishing_mode": "rotate",
   "stamina_cost": 15,
   "stamina_max": 0,
   "karma_cap": 800,
   "group_a": "9900000002",
   "group_b": "9900000004",
   "enabled": true,
   "dry_run": true,
   "rotate_harvest_cd_minutes": 45,
   "overrides": {
    "fishing_mode": "rotate",
    "karma_cap": 800,
    "rotate_harvest_cd_minutes": 45,
    "group_b": "9900000004"
   },
   "sources": {
    "fishing_mode": "account",
    "karma_cap": "account",
    "rotate_harvest_cd_minutes": "account",
    "group_b": "account",
    "stamina_cost": "global",
    "display_name": "account"
   }
  },
  {
   "uin": "9900000005",
   "display_name": "演示账号丙",
   "fishing_mode": "weave",
   "stamina_cost": 60,
   "stamina_max": 0,
   "karma_cap": 1000,
   "group_a": "",
   "group_b": "9900000004",
   "enabled": false,
   "dry_run": true,
   "overrides": {
    "display_name": "演示账号丙",
    "stamina_cost": 60
   },
   "sources": {
    "display_name": "account",
    "stamina_cost": "account",
    "enabled": "account"
   }
  }
 ],
 "selected": "9900000001"
};

/* v2：运行态 / 日志 / 献祭演示数据（结构与 FishDroid /api/* 一致，仅本机预览） */
(function () {
  var today = new Date().toLocaleDateString('sv-SE');
  var now = Math.floor(Date.now() / 1000);
  var accs = [
    { uin: "9900000001", display_name: "演示账号甲", enabled: true, dry_run: false, hub_connected: true,
      phase: "fishing", stamina: 76, stamina_now: 76, stamina_max: 88, next_cast_at: now + 14,
      daily: { casts: 37, income: 1620 }, record_casts: 12480, mode: "invert", fishing_mode: "invert",
      group_a: "9900000002", group_b: "9900000006", group_name_a: "演示活动群", group_name_b: "演示钓鱼群",
      group_card_a: "演示账号甲", group_card_b: "演示账号甲", game_bot_qq: "9900000007", admin_qq: "9900000007",
      harvest_ready_at: now + 3600, offer_total: 6, buff: { name: "拾荒者的罗网", left: "18分" },
      history: [
        { ts: now - 45, text: "[抛竿提示] 已开始钓鱼，等咬钩" },
        { ts: now - 70, text: "[体力] 从消息更新 76/88" },
        { ts: now - 300, text: "[咬钩] 等了 179s（关键词）-> 已收竿，20s 后继续" },
        { ts: now - 360, text: "[献祭] 火精灵 供奉词=9 体力+14" },
        { ts: now - 900, text: "[收到·群9900000008] 线绷直了，发力！" }
      ] },
    { uin: "9900000009", display_name: "演示账号乙", enabled: false, dry_run: true, hub_connected: false,
      phase: "idle", stamina: 51, stamina_now: 51, stamina_max: 60, next_cast_at: 0,
      daily: { casts: 0, income: 0 }, record_casts: 2331, mode: "rotate", fishing_mode: "rotate",
      group_a: "9900000002", group_b: "", group_name_a: "演示活动群", group_name_b: "",
      group_card_a: "演示账号乙", group_card_b: "", game_bot_qq: "9900000007", admin_qq: "",
      harvest_ready_at: 0, offer_total: 0,
      history: [
        { ts: now - 2100, text: "[调度] 已暂停调度（干跑开启）" }
      ] }
  ];
  var lines = [
    "2025-01-01 05:25:10,331 [INFO] [fishing] evt=cast uin=9900000001 mode=invert stamina=76/88",
    "2025-01-01 05:25:09,022 [INFO] [send] 群9900000008 抛竿 → @钓鱼机器人",
    "2025-01-01 05:24:43,441 [INFO] [fishing] evt=bite item=银鳞鲈鱼 income=+45",
    "2025-01-01 05:24:00,118 [WARN] [timing] 抛竿间隔 5.5s 低于建议 6s，已自动回退",
    "2025-01-01 05:23:32,500 [INFO] [offering] 火精灵 供奉词=9 体力+14",
    "2025-01-01 05:20:12,404 [INFO] [fishing] evt=reel 收竿词=上钩吧，我可爱的观众",
    "2025-01-01 05:18:52,776 [INFO] [offering] 幽影 供奉词=2 灵视+5"
  ];
  window.DEMO_RICH = {
    status: { ok: true, now: now, uptime: 61234, version: "demo", selected: "9900000001",
      accounts: accs, uins: ["9900000001", "9900000009"],
      storage: { used_mb: 2184, total_mb: 5120, percent: 42.7 },
      offerings: { date: today, total: 3, groups: 2, manual: 0,
        variant: { fire: { n: 2 }, shade: { n: 1 } }, answers: ["9", "7"] } },
    accounts: { ok: true, accounts: [
      { uin: "9900000001", protocol: "external", port: 6199, connected: true },
      { uin: "9900000009", protocol: "external", port: 6200, connected: false }
    ] },
    offerings: { ok: true,
      summary: { date: today, total: 3, groups: 2, manual: 0,
        variant: { fire: { n: 2 }, shade: { n: 1 } }, answers: ["9", "7"] },
      rows: [
        { ts: now - 900, group: "9900000002", uin: "9900000001", answer: "9", kind: "fire", value: 14, manual: false },
        { ts: now - 2400, group: "9900000002", uin: "9900000009", answer: "7", kind: "shade", value: 9, manual: false },
        { ts: now - 5400, group: "9900000006", uin: "9900000001", answer: "9", kind: "fire", value: 12, manual: false }
      ],
      leaderboard: { boards: [
        { id: "fire", title: "火精灵 · 今日供奉榜", rows: [ { rank: 1, answer: "9", value: 14, n: 3 }, { rank: 2, answer: "7", value: 12, n: 2 } ] }
      ] } },
    logs: { ok: true, lines: lines }
  };
})();
