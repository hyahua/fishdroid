def handle(ctx):
    if ctx["event"] == "on_timer":
        income = ctx["data"].get("income", {})
        text = f"今日收益合计 {sum(income.values()):,} · 已授权 {len(income)} 个账号"
        return {"widget": text, "panel": text}
    today = ctx["account"].get("today") or {}
    text = f"账号尾号 {ctx['uid'][-4:]} · 今日收益 {int(today.get('income') or 0):,}"
    if ctx["event"] == "on_command":
        return {"action": "HANDLED", "reply": text}
    return {"panel": text}
