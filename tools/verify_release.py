"""Verify the PC core, Android hotfix, and byte identity of their common engine."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509 import load_pem_x509_certificate

from build_release import APP_EXTENSIONS, LOCAL_REPLACEMENTS, PC_ONLY, ROOT, collect, engine_version, windows_core


def verify(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def read_zip(path: Path) -> dict[str, bytes]:
    sidecar = path.with_suffix(".zip.sha256").read_text(encoding="ascii").split()
    verify(sidecar == [hashlib.sha256(path.read_bytes()).hexdigest(), path.name], f"Checksum failed: {path}")
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        verify(len(names) == len(set(names)), f"Duplicate entries: {path}")
        verify(archive.testzip() is None, f"CRC check failed: {path}")
        return {name: archive.read(name) for name in names}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pc", type=Path)
    parser.add_argument("android", type=Path)
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument("--env-stamp", required=True)
    parser.add_argument("--min-app", type=int, required=True)
    args = parser.parse_args()

    sources = collect(ROOT / "app", "app", APP_EXTENSIONS)
    pc = read_zip(args.pc)
    verify(pc == windows_core(sources), "PC archive differs from the source checkout")
    android = read_zip(args.android)
    cert = load_pem_x509_certificate(args.certificate.read_bytes())
    key = cert.public_key()
    manifest_data = android.pop("manifest.json")
    key.verify(base64.b64decode(android.pop("manifest.sig")), manifest_data, ec.ECDSA(hashes.SHA256()))
    file_sig = base64.b64decode(android.pop("manifest-files.sig"))
    manifest = json.loads(manifest_data)
    verify(manifest["schema"] == 2, "Android requires manifest schema 2")
    verify(manifest["version"].startswith(engine_version(sources) + "-"), "Android engine version mismatch")
    verify(manifest["targetEnvStamp"] == args.env_stamp, "Android environment version mismatch")
    verify(manifest["minAppVersionCode"] == args.min_app, "Android App version mismatch")
    rows = sorted(manifest["files"], key=lambda row: row["path"])
    verify([row["path"] for row in rows] == sorted(android), "Manifest file list differs from ZIP")
    signed = "\n".join(f"{row['path']}\0{row['size']}\0{row['sha256']}" for row in rows).encode("utf-8")
    key.verify(file_sig, signed, ec.ECDSA(hashes.SHA256()))
    for row in rows:
        name = row["path"]
        data = android[name]
        verify(name.startswith(("fish-new/app/", "fish-new/web/")) and ".." not in name, name)
        verify(0 <= len(data) == row["size"] <= 8 * 1024 * 1024, f"File size: {name}")
        verify(hashlib.sha256(data).hexdigest() == row["sha256"], f"File hash: {name}")
    for name in ("fish-new/app/run.py", "fish-new/web/index.html"):
        verify(name in android, f"Missing Android entry point: {name}")
    verify(not any(f"fish-new/{name}" in android for name in PC_ONLY), "Android contains PC-only tools")
    common = sources.keys() - LOCAL_REPLACEMENTS - PC_ONLY
    for name in sorted(common):
        verify(android.get(f"fish-new/{name}") == pc[name], f"Shared file differs: {name}")
    print(f"PC {len(pc)} entries match sources")
    print(f"Android {len(android)} files, manifest and file signatures verified")
    print(f"{len(common)} shared app files are byte-identical")


if __name__ == "__main__":
    main()
