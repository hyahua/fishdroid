"""Compatibility for known protocol builds. Never edit the runtime template."""
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile

LOG = logging.getLogger("fishing")
KNOWN = {
    "547fe2909be96bd3bbfe3a1f4740bfa45b28cacca4549748bfc0ef3a92f0aa27": (6701, "2ce9537b37c427ba0c0192efd0391cee8c5e5887abefb8775a6803277a63e2e8"),
    "f4c716a175918430fb6b161cf7404f880a62fb409044fa90a050f92318e75ffb": (6739, "1da1398f34334709fb2dff82524f4d00b4c410f3cf9ef74e2ac892f276e029a2"),
}
FILTER = r"""                const ownCommand = sender && sender === String(state.login.user_id || '');
                if (ownCommand) {
                  const text = HAT.textOf(m.elements).trim();
                  let allowed = /^[\/／]收益(?:\s|$)/u.test(text) ||
                    (gameBotGroups.has(gid) && /^[\/／](?:祭品|献祭|offer|offering)(?:\s|$)/iu.test(text));
                  if (!allowed && text) {
                    try {
                      const file = require('node:path').join(__dirname, '..', '.fish-commands.json');
                      const keys = JSON.parse(require('node:fs').readFileSync(file, 'utf8'));
                      allowed = Array.isArray(keys) && keys.includes(text);
                    } catch {}
                  }
                  if (!allowed) continue;
                } else if (!gameBotGroups.has(gid)) continue;
"""
MEDIA = """            const allowMedia = (!isGroup || !fwd.images.size || fwd.images.has(gid)) &&
              !(isGroup && fwd.groups.size && !fwd.groups.has(gid) && sender === String(state.login.user_id || ''));
"""


def _digest(data):
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        if tmp.read_bytes() != data:
            raise OSError("temporary file mismatch")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def prepare(home):
    path = home / "onebot.cjs"
    if not path.is_file() or home.is_symlink() or path.is_symlink():
        return "skip"
    original = path.read_bytes()
    key = _digest(original)
    if key not in KNOWN:
        return "current" if any(key == h for _, h in KNOWN.values()) else "skip"
    start, expected = KNOWN[key]
    lines = original.replace(b"\r\n", b"\n").splitlines(keepends=True)
    lines[start+6] = MEDIA.encode()
    lines[start-1:start+1] = [FILTER.encode()]
    result = b"".join(lines)
    if _digest(result) != expected:
        raise ValueError("unexpected filter digest")
    if path.read_bytes() != original:
        raise RuntimeError("account file changed")
    _atomic(path, result)
    try:
        if path.read_bytes() != result:
            raise OSError("filter verification failed")
    except Exception:
        _atomic(path, original)
        raise
    return "updated"


def bind(adapter):
    # Existing live processes keep their loaded code until a normal account restart.
    original = adapter.install_home

    def install_home(uin, *args, **kwargs):
        result = original(uin, *args, **kwargs)
        refresh(uin)
        return result

    def refresh(uin):
        if not str(uin).isascii() or not str(uin).isdigit():
            return
        try:
            state = prepare(adapter.home_dir(uin))
            LOG.info("evt=command.filter uin=%s state=%s", uin, state)
        except Exception as exc:
            LOG.warning("evt=command.filter_failed uin=%s error=%s", uin, type(exc).__name__)

    adapter.install_home = install_home
    return refresh


def sync(raw):
    from . import anchor as adapter
    from .commands import parse_sentence_map
    try:
        homes = adapter.HOMES_DIR
        homes.mkdir(parents=True, exist_ok=True)
        keys = list(parse_sentence_map(raw))
        _atomic(homes / ".fish-commands.json", json.dumps(keys, ensure_ascii=False).encode())
    except Exception as exc:
        LOG.warning("evt=command.alias_sync_failed error=%s", type(exc).__name__)
