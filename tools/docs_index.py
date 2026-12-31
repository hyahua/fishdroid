"""Rebuild the release notes index, or check it without writing any files."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
INDEX = DOCS / "releases" / "README.md"
VERSION = re.compile(r"更新日志-(\d+\.\d+\.\d+)\.md")
# Early notes used the product version as the only heading.
TOPICS = {
    "7.0.2": "自动商店复用钓鱼记录余额",
    "7.0.3": "自动商店共享每日货架与身份识别",
    "7.0.4": "限制自动购买时机，满包后等待背包刷新",
}


def collect_notes():
    notes = {}
    for path in DOCS.rglob("更新日志-*.md"):
        match = VERSION.fullmatch(path.name)
        if not match:
            raise ValueError(f"更新日志文件名无效 {path.name}")
        version = match[1]
        if version in notes:
            raise ValueError(f"更新日志版本重复 {version}")
        if path.parent not in {DOCS, INDEX.parent / (version.split('.')[0] + '.x')}:
            raise ValueError(f"更新日志归档目录不匹配 {path.name}")
        lines = path.read_text("utf-8").splitlines()
        if not lines or not lines[0].startswith("# ") or not re.search(rf"(?<![\d.]){re.escape(version)}(?![\d.])", lines[0]):
            raise ValueError(f"更新日志标题缺少版本 {path.name}")
        title = lines[0].split(version, 1)[1].lstrip(" ·-")
        subtitle = next((s[3:] for s in lines if s.startswith("## ")), "")
        topic = TOPICS.get(version) or title or subtitle
        if not topic:
            raise ValueError(f"请补充标题或二级标题 {path.name}")
        link = "../" + path.name if path.parent == DOCS else path.relative_to(INDEX.parent).as_posix()
        notes[version] = (topic, link)
    return notes


def render(notes):
    lines = ["# 更新日志", "", "[项目首页](../../README.md) · [文档导航](../README.md) · "
             "[GitHub Releases](https://github.com/hyahua/fishdroid/releases)", "",
             "按版本号由新到旧排列。这里收录仓库内有独立说明的版本，所有发布附件请到 Releases 查看。"]
    group = None
    for version in sorted(notes, key=lambda v: tuple(map(int, v.split("."))), reverse=True):
        series = version.rsplit(".", 1)[0]
        if series != group:
            group = series
            lines.extend(["", f"## {group}.x", ""])
        title, link = notes[version]
        lines.append(f"- [{version}]({link})　{title}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查，不写入")
    args = parser.parse_args()
    notes = collect_notes()
    source = (ROOT / "app/main.py").read_text("utf-8")
    match = re.search(r'^VERSION = "([0-9]+[.][0-9]+[.][0-9]+)"$', source, re.M)
    if not match:
        sys.exit("无法读取 app/main.py 的 VERSION")
    version = match[1]
    if version not in notes or notes[version][1] != f"../更新日志-{version}.md":
        sys.exit(f"请在 docs 根目录保留当前版本更新日志 {version}")
    content = render(notes)
    if args.check:
        if not INDEX.is_file() or INDEX.read_text("utf-8") != content:
            sys.exit("请运行 python tools/docs_index.py 更新索引")
        for home in (ROOT / "README.md", DOCS / "README.md"):
            if f"更新日志-{version}.md)" not in home.read_text("utf-8"):
                sys.exit(f"{home.name} 未指向当前版本 {version}，请检查 {home.parent.name}")
    else:
        INDEX.parent.mkdir(exist_ok=True)
        INDEX.write_text(content, encoding="utf-8", newline="\n")
    print(f"{version} / {len(notes)} release notes")


if __name__ == "__main__":
    main()
