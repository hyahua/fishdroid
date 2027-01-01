"""Assemble the shared script used by existing Windows and mobile launchers."""
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ("transfers", "updates", "settings", "overview", "plugins", "components", "ocr")
DEST = ROOT / "web/assets/update-check.js"


def bundle():
    return "\n".join((ROOT / "ui/console" / (key+".js")).read_text("utf8").rstrip()+"\n"
                     for key in PARTS).encode("utf8")


def check():
    if bundle() != DEST.read_bytes():
        raise ValueError("Run python tools/console_bundle.py before building")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--check", action="store_true")
    if args.parse_args().check:
        check()
    else:
        DEST.write_bytes(bundle())
