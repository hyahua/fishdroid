import uuid


def handle(ctx):
    if ctx.get("debug"):
        return {"panel":"调试模式不会创建或发送文件"}
    if ctx["event"]=="on_rare":
        return {"job":{"id":uuid.uuid4().hex}}
    if ctx["event"]=="on_delivery":
        d=ctx["data"]
        return {"panel":"%s · %s/%s · %s" % (d.get("status"),d.get("submitted"),d.get("total"),d.get("reason"))}
    return {"panel":"后台任务失败，请检查日志"}
