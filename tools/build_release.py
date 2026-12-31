"""Build the Windows core or a signed Android hotfix from this checkout."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

from audit_release import audit

ROOT = Path(__file__).resolve().parents[1]
APP_EXTENSIONS = {".py", ".json", ".pub"}
WEB_EXTENSIONS = {".html", ".css", ".js", ".json", ".svg", ".png", ".webp", ".ttf", ".txt"}
# Local deployment code may replace the bootstrap and account integration.
# The fishing engine must always come from app/.
LOCAL_REPLACEMENTS = {
    "app/run.py", "app/webui/accounts_api.py", "app/webui/config_api.py",
}
PC_ONLY = {
    "app/restart.py", "app/restart_helper.py", "app/webui/system_api.py",
    "app/webui/update_api.py", "app/cloud_install.py",
}


def collect(directory: Path, prefix: str, suffixes: set[str]) -> dict[str, bytes]:
    if not directory.is_dir():
        raise ValueError(f"Missing source directory {directory}")
    result = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if relative.parts[0] == "custom" or path.is_symlink() or not path.is_file():
            continue
        if path.suffix in suffixes:
            result[f"{prefix}/{relative.as_posix()}"] = path.read_bytes()
    return result


def engine_version(app: dict[str, bytes]) -> str:
    match = re.search(rb'^VERSION = "(\d+\.\d+\.\d+)"$', app["app/main.py"], re.M)
    if match is None:
        raise ValueError("Missing engine VERSION in app/main.py")
    return match[1].decode("ascii")


def windows_core(app: dict[str, bytes]) -> dict[str, bytes]:
    return app | collect(ROOT / "web", "web", WEB_EXTENSIONS) | {
        "web/pc-core": (ROOT / "web" / "pc-core").read_bytes(),
        "start.bat": (ROOT / "platforms" / "windows" / "start.bat").read_bytes(),
        "requirements.txt": (ROOT / "requirements.txt").read_bytes(),
    }


def android_files(app: dict[str, bytes], overlay: Path | None) -> dict[str, bytes]:
    app = {name: data for name, data in app.items() if name not in PC_ONLY}
    web = collect(ROOT / "custom-ui" / "dragon-tiger-legend", "web", WEB_EXTENSIONS)
    web["web/ui-manager.html"] = (ROOT / "web" / "ui-manager.html").read_bytes()
    web["web/cloud-update.html"] = (ROOT / "web" / "cloud-update.html").read_bytes()
    files = app | web
    if overlay is not None:
        local_app = collect(overlay / "app", "app", {".py"})
        replaced = (local_app.keys() & app.keys()) - LOCAL_REPLACEMENTS
        if replaced:
            raise ValueError("Local deployment would replace core files: " + ", ".join(sorted(replaced)))
        local_web = overlay / "web"
        if local_web.is_dir():
            files = app | collect(local_web, "web", WEB_EXTENSIONS)
            files["web/cloud-update.html"] = web["web/cloud-update.html"]
        files |= local_app
    required = {"app/run.py", "web/index.html"}
    if not required <= files.keys():
        raise ValueError("Missing Android entry points: " + ", ".join(sorted(required - files.keys())))
    return {f"fish-new/{name}": content for name, content in files.items()}


def signing_key(path: Path):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(private_key, ec.EllipticCurvePrivateKey) or not isinstance(private_key.curve, ec.SECP256R1):
        raise ValueError("Release signing requires an ECDSA P-256 key")
    expected = (ROOT / "app" / "update-public.pub").read_bytes()
    actual = private_key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    if actual != expected:
        raise ValueError("The private key does not match the installed release public key")
    return private_key


def signature(private_key, data: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    return base64.b64encode(private_key.sign(data, ec.ECDSA(hashes.SHA256()))) + b"\n"


def sign_hotfix(files: dict[str, bytes], version: str, args) -> dict[str, bytes]:
    private_key = signing_key(args.key_file)
    manifest_files = []
    signed_rows = []
    for name, data in sorted(files.items()):
        if ".." in name or len(data) > 8 * 1024 * 1024:
            raise ValueError(f"Android installer cannot accept {name}")
        digest = hashlib.sha256(data).hexdigest()
        manifest_files.append({"path": name, "size": len(data), "sha256": digest})
        signed_rows.append(f"{name}\0{len(data)}\0{digest}")
    manifest = json.dumps({
        "schema": 2,
        "version": version,
        "targetEnvStamp": args.env_stamp,
        "minAppVersionCode": args.min_app,
        "files": manifest_files,
    }, ensure_ascii=False, indent=2).encode("utf-8")

    return files | {
        "manifest.json": manifest,
        "manifest.sig": signature(private_key, manifest),
        "manifest-files.sig": signature(private_key, "\n".join(signed_rows).encode("utf-8")),
    }


def write_zip(destination: Path, entries: dict[str, bytes]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".zip.tmp")
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in sorted(entries.items()):
            archive.writestr(name, data)
    temp.replace(destination)
    sha = hashlib.sha256(destination.read_bytes()).hexdigest()
    destination.with_suffix(".zip.sha256").write_text(f"{sha}  {destination.name}\n", encoding="ascii")
    print(f"{destination}  ({len(entries)} entries)")
    print(f"SHA-256 {sha}")


def cloud_release(app: dict[str, bytes], version: str, args) -> None:
    from console_bundle import check
    check()
    key = signing_key(args.key_file)
    android_version = f"{version}-android-external.1"
    android_args = SimpleNamespace(key_file=args.key_file, env_stamp="fishdroid-v38", min_app=46)
    pc = windows_core(app)
    shared = {
        "app/casting.py",
        "app/cloud_update.py",
        "app/commands.py",
        "app/components.py",
        "app/config.py",
        "app/console.py",
        "app/daily_stats.py",
        "app/item_catalog.py",
        "app/item_policy.py",
        "app/loop.py",
        "app/main.py",
        "app/ocr.py",
        "app/ocr_bootstrap.py",
        "app/profit.py",
        "app/rare_effects.py",
        "app/runtime_524.py",
        "app/receiver_527.py",
        "app/plugin_api4.py",
        "app/plugin_api5.py",
        "app/plugin_install.py",
        "app/auto_shop.py",
        "app/fast_events.py",
        "app/item_extensions.py",
        "app/managed_items.py",
        "app/potion_batch.py",
        "web/assets/managed-items.js",
        "app/reel_words.py",
        "app/send_text.py",
        "app/snapshots.py",
        "app/update-public.pub",
        "app/webui/cloud_update_api.py",
        "web/assets/update-check.js",
        "web/cloud-update.html",
    }
    suffix = version.replace(".", "_")
    # Old Windows transactions copy local packages over the archive. Bind this
    # release's package before importing any of its submodules.
    for n in list(pc):
        if n.startswith("app/flow8/") and n.endswith(".py"):
            filename = n.replace("app/flow8/", f"app/flow_{suffix}/", 1)
            pc[filename] = pc.pop(n)
            shared.add(filename)
    pc["web/assets/item-list-5238.js"] = pc["web/assets/item-list.js"]
    shared.add("web/assets/item-list-5238.js")
    # Older installers overlay local offering.py after extraction. Load the signed
    # engine under a release-specific name so the previous copy cannot shadow it.
    module = "offering_" + version.replace(".", "_")
    path = f"app/{module}.py"
    pc[path] = pc["app/offering.py"]
    shared.add(path)
    original = b"from .offering import OfferingMixin"
    if pc["app/main.py"].count(original) != 1:
        raise ValueError("Unexpected offering import")
    pc["app/main.py"] = pc["app/main.py"].replace(
        original, f"from .{module} import OfferingMixin".encode()
    )
    item_module = "items_" + version.replace(".", "_")
    item_path = "app/" + item_module + ".py"
    pc[item_path] = pc["app/items.py"]
    shared.add(item_path)
    pc["app/main.py"] = pc["app/main.py"].replace(
        b"from .items import ItemsMixin", f"from .{item_module} import ItemsMixin".encode()
    )
    runtime = "runtime_" + version.replace(".", "_")
    runtime_path = f"app/{runtime}.py"
    pc[runtime_path] = pc["app/runtime_524.py"]
    shared.add(runtime_path)
    pc["app/main.py"] = pc["app/main.py"].replace(
        b"from .runtime_524 import RuntimeMixin", f"from .{runtime} import RuntimeMixin".encode()
    )
    module = "plugins_" + version.replace(".", "_")
    path = f"app/{module}.py"
    # Older platform installers may restore the previous unversioned API module.
    extension = "plugin_api4_" + version.replace(".", "_")
    extension_path = f"app/{extension}.py"
    pc[extension_path] = pc["app/plugin_api4.py"]
    shared.add(extension_path)
    pc[path] = pc["app/plugins_530.py"].replace(
        b"from . import plugin_api4 as v4", f"from . import {extension} as v4".encode()
    )
    shared.add(path)
    pc["app/main.py"] = pc["app/main.py"].replace(
        b"from .plugins_530 import", f"from .{module} import".encode()
    )
    # Older installers retain unversioned platform files, including previous manual patches.
    for basename in ("modes", "stamina", "messages", "records", "auto_shop", "fast_events", "item_extensions", "private_update", "plugin_install", "plugin_api5"):
        versioned = basename + "_" + version.replace(".", "_")
        filename = f"app/{versioned}.py"
        pc[filename] = pc[f"app/{basename}.py"]
        if basename == "plugin_api5":
            pc[path] = pc[path].replace(b"from . import plugin_api5 as",f"from . import {versioned} as".encode())
            shop = "app/auto_shop_" + version.replace(".", "_") + ".py"
            pc[shop] = pc[shop].replace(b"from .plugin_api5 import", f"from .{versioned} import".encode())
        if basename == "item_extensions":
            pc[filename] = pc[filename].replace(b"from .plugin_api4 import",f"from .{extension} import".encode())
        shared.add(filename)
        marker = f"from .{basename} import".encode()
        if pc["app/main.py"].count(marker) != 1:
            raise ValueError(f"Unexpected import for {basename}")
        pc["app/main.py"] = pc["app/main.py"].replace(marker, f"from .{versioned} import".encode())
    # Keep the installed platform transport and reply ABI; ship only command policy.
    source = pc["app/sender.py"].decode()
    name = "send_policy_" + version.replace(".", "_")
    target = "app/" + name + ".py"
    pc[target] = (source[:source.index("class SenderMixin:")] +
                  "from .sender import SenderMixin as Transport\nclass SenderMixin(Transport):\n" +
                  source[source.index("    async def _send("):source.index("    async def _reply(")]).encode()
    compile(pc[target],target,"exec")
    shared.add(target)
    pc["app/main.py"] = pc["app/main.py"].replace(b"from .sender import SenderMixin",
        f"from .{name} import SenderMixin".encode())
    # Older installers restore parser.py. Bind the signed parser before loading mixins.
    parser_name = "parser_" + version.replace(".", "_")
    parser_path = "app/" + parser_name + ".py"
    pc[parser_path] = pc["app/parser.py"]
    shared.add(parser_path)
    marker = b"from .item_extensions_"
    bootstrap = (f"import sys as _sys\nfrom . import {parser_name} as parser\n"
                 '_sys.modules[__package__ + ".parser"] = parser\n'
                 '_sys.modules[__package__].parser = parser\n\n').encode()
    # Existing installations can copy previous rule modules and UI back over
    # the archive. Bind the signed rules before plugin inspection and planning.
    bootstrap += (f"from . import flow_{suffix} as flow8\n"
                  '_sys.modules[__package__ + ".flow8"] = flow8\n'
                  '_sys.modules[__package__].flow8 = flow8\n').encode()
    for stem in ("managed_items", "potion_batch"):
        module = stem + "_" + suffix
        filename = f"app/{module}.py"
        pc[filename] = pc[f"app/{stem}.py"]
        shared.add(filename)
        bootstrap += (f"from . import {module} as {stem}\n"
                      f'_sys.modules[__package__ + ".{stem}"] = {stem}\n'
                      f'_sys.modules[__package__].{stem} = {stem}\n').encode()
    for stem in ("modes", "offering"):
        bootstrap += (f"from . import {stem}_{suffix} as {stem}\n"
                      f'_sys.modules[__package__ + ".{stem}"] = {stem}\n'
                      f'_sys.modules[__package__].{stem} = {stem}\n').encode()
    bootstrap += (f"from . import auto_shop_{suffix} as auto_shop\n"
                  '_sys.modules[__package__ + ".auto_shop"] = auto_shop\n'
                  '_sys.modules[__package__].auto_shop = auto_shop\n').encode()
    script = f"web/assets/managed-items-{version}.js"
    pc[script] = pc["web/assets/managed-items.js"]
    shared.add(script)
    binding = f"app/item_extensions_{suffix}.py"
    pc[binding] = pc[binding].replace(b"web/assets/managed-items.js", script.encode())
    assert marker in pc["app/main.py"]
    pc["app/main.py"] = pc["app/main.py"].replace(marker, bootstrap + marker, 1)
    console = f"web/assets/console-{version}.js"
    pc[console] = pc["web/assets/console-pc.js"]
    shared.add(console)
    android = {"fish-new/" + n: pc[n] for n in sorted(shared)}
    suffix = version.replace(".", "_")
    qr = ROOT / "platforms/windows/qr_compat.py"
    compile(qr.read_bytes(), str(qr), "exec")
    pc[f"app/qr_compat_{suffix}.py"] = qr.read_bytes()
    for platform, prefix, entries in (("windows", "", pc), ("android", "fish-new/", android)):
        for module, source in (
            ("guard_link", ROOT / "platforms/guard_link.py"),
            ("command_filter", ROOT / "platforms/command_filter.py"),
            ("process_guard", ROOT / "platforms" / platform / "process_guard.py"),
        ):
            data = source.read_bytes()
            compile(data, str(source), "exec")
            entries[f"{prefix}app/{module}_{suffix}.py"] = data
    packages = {
        "pc": (f"fish-meow-core-{version}.zip", pc),
        "android": (f"fishnew-hotfix-{android_version}.zip",
                    sign_hotfix(android, android_version, android_args)),
    }
    for _, entries in packages.values():
        audit(entries)
    specs = {}
    for platform, (name, contents) in packages.items():
        dest = args.out / name
        write_zip(dest, contents)
        contents = dest.read_bytes()
        specs[platform] = {"name": name, "size": len(contents), "sha256": hashlib.sha256(contents).hexdigest()}
    specs["android"].update(environment="fishdroid-v38", minAppVersionCode=android_args.min_app)
    signed = json.dumps({"schema": 1, "baseline": "6.3.0", "version": version, "assets": specs}, indent=2).encode("utf-8")
    (args.out / "update.json").write_bytes(signed)
    (args.out / "update.sig").write_bytes(signature(key, signed))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="target", required=True)
    pc = commands.add_parser("pc")
    android = commands.add_parser("android")
    cloud = commands.add_parser("cloud")
    for target in (pc, android, cloud):
        target.add_argument("--out", type=Path, default=ROOT / "dist")
    cloud.add_argument("--key-file", type=Path, required=True)
    android.add_argument("--key-file", type=Path, required=True)
    android.add_argument("--env-stamp", required=True)
    android.add_argument("--min-app", type=int, required=True)
    android.add_argument("--local-overlay", type=Path)
    args = parser.parse_args()

    app = collect(ROOT / "app", "app", APP_EXTENSIONS)
    version = engine_version(app)
    if args.target == "pc":
        write_zip(args.out / f"fish-meow-core-{version}.zip", windows_core(app))
    elif args.target == "android":
        if args.min_app < 1:
            parser.error("--min-app must be positive")
        label = "android.1" if args.local_overlay is not None else "android-external.1"
        release = f"{version}-{label}"
        files = android_files(app, args.local_overlay)
        write_zip(args.out / f"fishnew-hotfix-{release}.zip", sign_hotfix(files, release, args))
    else:
        import subprocess
        import sys
        subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT/"tools/market_check.py")],
                       cwd=ROOT, check=True)
        cloud_release(app, version, args)


if __name__ == "__main__":
    main()
