from pathlib import Path


def run(ctx):
    if ctx.get("debug") or ctx.get("event")!="on_rare":
        return {}
    folder=Path(ctx["storage"])/"attachments"
    folder.mkdir(exist_ok=True)
    path=folder/"rare-demo.txt"
    if not path.exists():
        with path.open("x",encoding="utf8") as stream:
            stream.write("FishDroid 出红通知 · 文件接口测试")
    return {"deliver":[{"kind":"file","delivery_id":ctx["job"]["id"],
                        "to":"account_admins","file":path.name}]}
