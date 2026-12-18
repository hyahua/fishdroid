def handle(ctx):
    totals = ctx["data"]["income"]
    return {"log": f"已授权 {len(totals)} 个账号，今日收益合计 {sum(totals.values())}"}
