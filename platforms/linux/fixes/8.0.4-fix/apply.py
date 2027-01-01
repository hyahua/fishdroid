"""Apply the 8.0.4 Linux media fix as the service user, with fishauto stopped."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

OLD = {
    "app/retention.py": "584168f85f6b5afb4ae87955b309cf4d8e22157030a3b332cc97946334439027",
    "app/linux_media.py": "1b489e872f09049a91394b63d59fe3e07ef43ab9aa8608656b391e60d5842411",
}
NEW = {
    "app/retention.py": "025af52a9d20efe8b50b37e5587509782aa66ff0d09269485373e4bd8a6e4dff",
    "app/linux_media.py": "d971528f7fd14156c3e2c9a8d88ed72df1529caf868e0f3856142709bf1ed75a",
}


def replace(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def apply(channel, package):
    if (channel / "active").read_text().strip() != "8.0.4":
        raise SystemExit("仅支持通过云更新安装的 Linux 8.0.4")
    base = channel / "8.0.4"
    pending = {}
    for name in OLD:
        path = base / name
        if path.resolve() != path or not path.is_file():
            raise SystemExit("程序路径异常 " + name)
        data = package.read(name)
        if hashlib.sha256(data).hexdigest() != NEW[name]:
            raise SystemExit("补丁校验失败 " + name)
        compile(data, name, "exec")
        old = path.read_bytes()
        digest = hashlib.sha256(old).hexdigest()
        if digest == NEW[name]:
            continue
        if digest != OLD[name]:
            raise SystemExit("文件已被其他补丁修改，未覆盖 " + name)
        pending[path] = old, data
    if not pending:
        print("已安装 8.0.4-fix")
        return
    backup = Path(tempfile.mkdtemp(prefix="backup-8.0.4-fix-", dir=channel))
    for path, (old, _) in pending.items():
        (backup / path.name).write_bytes(old)
    print("原文件备份", backup)
    changed = []
    try:
        for path, (_, data) in pending.items():
            replace(path, data)
            changed.append(path)
    except BaseException:
        for path in changed:
            replace(path, pending[path][0])
        raise
    print("已安装 8.0.4-fix，请启动 fishauto")


if __name__ == "__main__":
    import pwd
    if os.getuid() != pwd.getpwnam("fishauto").pw_uid:
        raise SystemExit("请使用 fishauto 账号运行补丁")
    state = subprocess.check_output(
        ["systemctl", "show", "fishauto.service", "-p", "ActiveState", "--value"], text=True)
    if state.strip() != "inactive":
        raise SystemExit("请先等全部账号收竿，停止 fishauto 后再安装")
    with zipfile.ZipFile(sys.argv[0]) as package:
        apply(Path("/opt/fishauto/data/linux-releases"), package)
