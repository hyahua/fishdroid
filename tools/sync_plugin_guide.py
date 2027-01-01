"""Compare published guides, or fast-forward the plugin copy from published core docs."""
import argparse
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
GUIDE = "docs/插件开发指南.md"
CORE = "https://github.com/hyahua/fishdroid.git"
PLUGINS = "https://github.com/hyahua/fishdroid-plugins.git"


def git(cwd, *args):
    return subprocess.check_output(["git", "-C", str(cwd), *args]).decode("utf-8").strip()


def sync(source, target, apply):
    current = git(source, "rev-parse", "HEAD:" + GUIDE)
    previous = git(target, "rev-parse", "HEAD:" + GUIDE)
    if current == previous:
        print("Plugin guide matches", current)
        return
    if not apply:
        raise SystemExit("Plugin guide differs. Review before running with --push.")
    # Refuse to overwrite edits made independently in the plugin repository.
    for commit in git(source, "log", "--format=%H", "HEAD", "--", GUIDE).splitlines():
        if git(source, "rev-parse", commit + ":" + GUIDE) == previous:
            break
    else:
        raise SystemExit("Plugin guide has independent edits. Merge them in the core guide first.")
    if git(target, "status", "--porcelain"):
        raise SystemExit("Destination must be clean.")
    data = subprocess.check_output(["git", "-C", str(source), "show", "HEAD:" + GUIDE])
    (target / GUIDE).write_bytes(data)
    git(target, "add", "--", GUIDE)
    if git(target, "rev-parse", ":" + GUIDE) != current:
        raise SystemExit("Staged guide differs from the source.")
    git(target, "-c", "user.name=hyahua", "-c", "user.email=hyahua@users.noreply.github.com",
        "commit", "-m", "同步主程序插件开发指南 " + current[:10], "--", GUIDE)
    git(target, "push", "origin", "HEAD:main")
    print("Synced plugin guide", current)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--push", action="store_true", help="Publish the committed guide only")
    args = parser.parse_args()
    head = git(ROOT, "rev-parse", "HEAD")
    if git(ROOT, "ls-remote", CORE, "refs/heads/main").split()[0] != head:
        raise SystemExit("Use the published main commit as the source.")
    if git(ROOT, "status", "--porcelain", "--", GUIDE):
        raise SystemExit("Commit and publish the core guide before syncing.")
    with tempfile.TemporaryDirectory(prefix="plugin-guide-") as directory:
        dest = Path(directory) / "plugins"
        git(ROOT, "clone", "--depth=1", "--branch=main", "--sparse",
            "--filter=blob:none", PLUGINS, str(dest))
        git(dest, "sparse-checkout", "set", "docs")
        sync(ROOT, dest, args.push)


if __name__ == "__main__":
    main()
