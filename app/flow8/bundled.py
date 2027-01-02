"""First-install defaults for the signed packages shipped with the console."""
import base64
import hashlib

from .bundled_data import PACKAGES


def accounts(host):
    return sorted({a for a in host.p._all_uins() if a.isascii() and a.isdigit()})


async def initialize(host):
    # An existing index, even {}, represents the operator's own choices.
    if not host.index.exists() and not host.entries and not host.unloaded:
        for name, archive in PACKAGES.items():
            try:
                raw = base64.b64decode(archive, validate=True)
                manifest = host.inspect(raw)
                if manifest["id"] != name or not manifest["signed"] or not manifest["trusted"]:
                    raise ValueError("内置插件签名校验失败")
                sha = hashlib.sha256(raw).hexdigest()
                await host.change(dict(action="install", zip=archive, confirm=sha))
                await host.change(dict(action="save", id=name, confirm=sha,
                                       config=dict(enabled=True, auto_accounts=True, accounts=accounts(host))))
            except Exception as exc:
                host.note(name, "内置插件初始化失败 " + type(exc).__name__)
    await sync(host)


async def sync(host):
    for name in PACKAGES:
        row = host.config.get(name)
        if not row or not row.get("enabled") or not row.get("auto_accounts"):
            continue
        try:
            async with host.changes:
                row = host.config.get(name)
                if not row or not row.get("enabled") or not row.get("auto_accounts"):
                    continue
                current = accounts(host)
                new = set(current) - set(row.get("seen_accounts", row["accounts"]))
                if not new:
                    continue
                # Explicit exclusions stay excluded. Preserve account overrides.
                allowed = set(row["accounts"]) | new
                await host._change(dict(action="save", id=name, confirm=row["sha256"],
                                        config=dict(accounts=sorted(allowed)), _bundled=host))
                host.note(name, f"已自动授权 {len(new)} 个新增账号")
        except Exception as exc:
            host.note(name, "自动授权暂缓 " + type(exc).__name__)
