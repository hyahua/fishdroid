"""Runtime registrations. No installer tasks or service restarts."""
import time


class InstallHooks:
    def __init__(self, *args, **kwargs):
        self.console_start = time.time_ns()
        self.patch_pending = {}  # read-only legacy status
        super().__init__(*args, **kwargs)

    async def _change(self, body):
        if body.get("action") == "install_patch":
            raise ValueError("已停用源码补丁，请使用版本化功能接口")
        return await super()._change(body)

    def registration(self, row):
        m, cfg = row["manifest"], row["config"]
        name = m["id"]
        result = dict(enabled=cfg["enabled"], registered=False, accounts=[], takeover=[],
                      bindings=m["bindings"], features={}, reason="")

        def status(code, reason):
            return dict(result, state=code, reason=reason)

        if m["integrated"]:
            return status("integrated", "已集成，无需启用")
        if m.get("compat_error"):
            return status("incompatible", m["compat_error"])
        if not cfg["enabled"]:
            return status("disabled", "未启用")
        if row["pending"]:
            return status("pending", "等待重启")
        if not self.live(name, self.generation):
            return status("waiting", "等待依赖或服务启动")
        result["registered"] = True
        for uid in cfg["accounts"]:
            if not self.active(name, uid):
                continue
            groups = self.groups(uid)
            if not groups or not any(self.permitted(name, uid, g) for g in groups):
                continue
            result["accounts"].append(uid)
        accounts = result["accounts"]
        if not accounts and m["scope"] != "global":
            return status("waiting", "等待有效账号和群授权")
        if m.get("pond_bridge"):
            if not self.pond_enabled() and not self.switch_owner():
                return status("waiting", "等待切群设置或授权")
        rules = m.get("memory_binding") or "item_rules" in m
        features = {s["feature"] for s in m.get("providers", {}).values()}
        flows={k:v for k,v in m.get("flows",{}).items() if v["stage"]=="replace"} if m["api_version"]==5 else {}
        if not rules and not features and not flows:
            return status("registered", "已注册")
        for uid in accounts:
            bound = []
            if (rules and self.item_sources.get(uid, (None,))[0] == name
                    and self.item_source(uid) is not None):
                bound.append("item_rules")
            if features:
                token = self.p._UIN.set(uid)
                try:
                    for feature in sorted(features):
                        if any((self.provider(feature, uid, g) or (None,))[0] == name
                               for g in self.groups(uid)):
                            bound.append(feature)
                finally:
                    self.p._UIN.reset(token)
            if flows and cfg["mode"]=="takeover":
                routes=self.engine.doc["routes"].get(uid,{})
                for key,spec in flows.items():
                    if routes.get(spec["point"])==name+":"+key+":"+m["sha256"]:
                        bound.append(spec["point"])
            if bound:
                result["features"][uid] = bound
                result["takeover"].append(uid)
        count = len(result["takeover"])
        if count:
            return status("bound" if count == len(cfg["accounts"]) else "partial",
                          f"已接管 {count}/{len(cfg['accounts'])} 个账号")
        if rules:
            reason = self.item_status.get(name, "")
            if "失败" in reason or "异常" in reason or "冲突" in reason:
                return status("fallback", reason)
            return status("unbound", "已启用，未接管道具")
        return status("unbound", "已启用，未接管，请检查功能选择与当前模式")

    def view(self):
        result = super().view()
        for row in result["plugins"]:
            row["registration"] = self.registration(row)
        result["load_errors"] = dict(self.load_errors)
        return dict(result, console_start=str(self.console_start), restart_pending=False)
