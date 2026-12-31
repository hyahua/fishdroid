"""Reject known private file classes and identifiers in GitHub release payloads."""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

PRIVATE_PATH = re.compile(
    r"(?i)\.(?:key|pem|p12|jks|keystore|log|db|sqlite3?|apk|zip)$"
    r"|(?:^|/)(?:config|data|logs|local|runtime|_secrets)(?:/|$)"
    r"|(?:^|/)(?:anchor|napcat|snowluma)[^/]*(?:/|$)|(?:^|/)\.env",
)
PRIVATE_TEXT = re.compile(
    r"(?i)-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_[0-9a-z]{20,}|github_pat_[0-9a-z_]{30,}|AKIA[0-9A-Z]{16})\b"
    r"|https?://[^/@\s:]+:[^/@\s]+@"
    r"|anchor[-_./ ](?:runtime|homes|http_port|ws_port|api|cli|token|secret|auth|login)"
    r"|锚拍|锚实例|锚服务|snowluma|napcat",
)


def audit(entries: dict[str, bytes]) -> None:
    for name, data in entries.items():
        if PRIVATE_PATH.search(name) and not name.endswith("/assets/data/schema.json"):
            raise ValueError(f"Release 禁止收录此路径：{name}")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        # Only public UI labels/field names. Keep credential and file checks for all entries.
        if re.fullmatch(r"(?:fish-new/)?web/assets/console-(?:pc|\d+\.\d+\.\d+)\.js", name):
            text = re.sub(r"(?i)snowluma|\banchor_http_port\b", "", text)
        if re.fullmatch(r"(?:fish-new/)?app/flow(?:8|_\d+_\d+_\d+)/controls\.py", name):
            text = text.replace('"anchor_http_port"', '""')
        if PRIVATE_TEXT.search(text):
            raise ValueError(f"Release 内容需要脱敏：{name}")
        if name.endswith("/demo-data.js"):
            ids = re.findall(r"(?<![0-9])[0-9]{8,12}(?![0-9])", text)
            if any(not re.fullmatch(r"990000[0-9]{4}", item) for item in ids):
                raise ValueError(f"演示数据必须使用合成编号：{name}")
            if re.search(r'''(?i)"(?:webui_token|http_token|password)"\s*:\s*["'][^"']+''', text):
                raise ValueError(f"演示数据必须留空凭据：{name}")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        with zipfile.ZipFile(arg) as archive:
            if archive.testzip() or len(set(archive.namelist())) != len(archive.namelist()):
                raise ValueError(f"归档损坏或含重复条目：{arg}")
            audit({name: archive.read(name) for name in archive.namelist()})
        print(f"脱敏检查通过 {Path(arg).name}")
