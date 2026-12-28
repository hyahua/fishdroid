  function linuxStorage(s) {
    s = s || {};
    function size(mib) {
      if (!Number.isFinite(mib)) return "—";
      return mib >= 1024 ? (mib / 1024).toFixed(2) + " GiB" : mib.toFixed(1) + " MiB";
    }
    const valid = Number.isFinite(s.percent);
    return {
      storageUsed: size(s.used_mb),
      storageTotal: size(s.total_mb),
      storageFree: size(s.free_mb),
      storageReserved: size(s.reserved_mb),
      storagePercent: valid ? s.percent + "%" : "—",
      storageBar: valid ? Math.min(100, Math.max(0, s.percent)) : 0,
      storageRuntime: size(s.runtime_mb),
      storageFm: size(s.data_mb + s.logs_mb),
      storageSnapshots: size(s.snapshots_mb),
      storageQq: size(s.qq_mb),
      storageMedia: size(s.protocol_media_mb),
      storageLimit: s.limit_mb === 0 ? "不限制" : size(s.limit_mb),
      storageTrigger: size(s.trigger_mb),
      storageEnabled: s.enabled == null ? "—" : s.enabled ? "已开启" : "已关闭",
    };
  }
