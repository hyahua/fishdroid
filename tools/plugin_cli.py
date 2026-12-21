"""Create, validate, build or replay a local plugin. Replay only your own trusted Python."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def build(folder):
    stream=io.BytesIO()
    helpers=(ROOT/"sdk/fish_plugin.py").read_bytes()
    with zipfile.ZipFile(stream,"w",zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(folder.rglob("*")):
            if path.is_dir():
                continue
            if path.resolve()!=path.absolute():
                raise ValueError("symlinks are not allowed")
            name=path.relative_to(folder).as_posix()
            if name not in ("manifest.json","main.py","task.py","config.schema.json","README.md","icon.png","page.html") and not name.startswith("resources/"):
                continue
            raw=path.read_bytes()
            if name in ("main.py","task.py"):
                raw=raw.replace(b"# include:fish_plugin",helpers)
                compile(raw,name,"exec")
            bundle.writestr(name,raw)
    return stream.getvalue()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["new","check","build","replay"])
    parser.add_argument("folder",type=Path)
    parser.add_argument("--event",type=Path)
    args=parser.parse_args()
    folder=args.folder.resolve()
    if args.action=="new":
        folder.mkdir()
        manifest=dict(id="daily_example",name="定时示例",version="1.0.0",api_version=5,min_core_version="7.0.0",
            scope="account",mode="enhance",events=["on_clock"],permissions=["workflow","panel"],
            requires_capabilities=dict(workflows=1),clocks=dict(daily="0 8 * * *"))
        (folder/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),"utf8")
        (folder/"main.py").write_text('# include:fish_plugin\n\ndef handle(c):\n    return dict(panel="定时检查完成", **workflow(wait(1), {"op":"checkpoint"}))\n',"utf8")
        return
    sys.path.insert(0,str(ROOT))
    from app.main import Main
    from app.plugins_530 import unpack
    raw=build(folder)
    with tempfile.TemporaryDirectory() as tmp:
        for platform in ("windows","android"):
            m=unpack(raw,Path(tmp),Main.VERSION,platform)
        if args.action=="build":
            out=folder.with_suffix(".zip")
            with out.open("xb") as f:
                f.write(raw)
        elif args.action=="replay":
            event=json.loads(args.event.read_bytes()) if args.event else dict(event=m["events"][0],data={})
            if event["event"] not in m["events"]:
                raise ValueError("undeclared event")
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                runner=z.read("main.py")+b"\nimport json,sys\nprint(json.dumps(handle(json.load(sys.stdin)),ensure_ascii=True))\n"
            (Path(tmp)/"replay.py").write_bytes(runner)
            subprocess.run([sys.executable,"-I","-B","replay.py"],cwd=tmp,check=True,timeout=5,
                input=json.dumps(dict(event,debug=True,state={},settings={},shared={},uid="demo",account={})).encode())
        print(m["id"],m["version"],"unsigned",m["sha256"])


if __name__=="__main__":
    main()
