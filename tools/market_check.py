"""Release gate for the live signed catalog. Never install into a user's console."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
URL = "https://raw.githubusercontent.com/hyahua/fishdroid-plugins/main/"


def fetch(path, limit):
    with urlopen(URL + path, timeout=45) as response:
        data = response.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("Invalid marketplace response length")
    return data


def check(folder):
    raw = fetch("catalog.json", 2**20)
    doc = json.loads(raw)
    rows = doc["plugins"]
    if doc["schema_version"] != 1 or not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("Invalid marketplace catalog")
    seen = set()
    cache = ROOT / "dist" / "market-cache"
    cache.mkdir(parents=True, exist_ok=True)
    for row in rows:
        name, size, sha = row["id"], row["size"], row["sha256"]
        rel = "examples/plugins/" + name + ".zip"
        if (not re.fullmatch("[a-z][a-z0-9_]{1,39}", name) or name in seen
                or not re.fullmatch("[a-f0-9]{64}", sha) or row["url"] != URL + rel
                or type(size) is not int or not 0 < size <= 32*1024*1024):
            raise ValueError("Invalid marketplace entry")
        seen.add(name)
        entry = cache / (sha + ".zip")
        buf = entry.read_bytes() if entry.is_file() else b""
        if hashlib.sha256(buf).hexdigest() != sha:
            buf = fetch(rel, size)
        if len(buf) != size or hashlib.sha256(buf).hexdigest() != sha:
            raise ValueError("Marketplace digest mismatch for " + name)
        entry.write_bytes(buf)
        (folder / (name + ".zip")).write_bytes(buf)
    (folder / "catalog.json").write_bytes(raw)
    print("Market", len(rows), "catalog sha256", hashlib.sha256(raw).hexdigest(), flush=True)
    subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "unittest", "discover",
                    "-s", "tests", "-p", "test_market_compat.py", "-v"], cwd=ROOT,
                   env={**os.environ, "MARKET_CURRENT_DIR": str(folder)}, check=True)
    if fetch("catalog.json", 2**20) != raw:
        raise ValueError("Catalog changed while testing, rerun before signing")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
