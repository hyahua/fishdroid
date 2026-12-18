def handle(ctx):
    items = ctx["data"]["items"]
    shared = ctx["shared"]
    shared["count"] = shared.get("count", 0) + 1
    ctx["state"]["last"] = items
    result = {"log": f"第 {shared['count']} 次计划，候选道具 {items}"}
    if ctx["settings"]["skip25"]:
        result.update(action="MODIFY", items=[item for item in items if item != "25"])
    return result
