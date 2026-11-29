#!/usr/bin/env python3
"""Build the portable single-file release: dist/continuity-ledger-<version>.pyz

The .pyz is a Python zip application holding Continuity Ledger and its only
dependency, openpyxl (with et_xmlfile). It runs with any Python 3.11+:

    ./continuity-ledger-0.1.0.pyz tools
    python3 continuity-ledger-0.1.0.pyz audit ...

ffprobe (from FFmpeg) is not bundled; install it with the system package manager.
`continuity-ledger-<version>.pyz gui` opens the GUI when Qt for Python (PySide6) is installed;
the AppImage and Windows zip (tools/build_bundle.py) include Qt and ffprobe.

Usage: python3 tools/build_pyz.py [--out DIR] [--deps DIR]
  --deps DIR   use already-downloaded dependency packages instead of running pip
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import zipapp
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Pinned so every build of a version contains the same code.
DEPENDENCIES = ["openpyxl==3.1.5", "et_xmlfile==2.0.0"]

MAIN = '''"""Entry point of the Continuity Ledger zip application."""
import sys

if sys.version_info < (3, 11):
    sys.exit("Continuity Ledger needs Python 3.11 or newer (this is %d.%d)." % sys.version_info[:2])

from continuity_ledger.cli.main import main

raise SystemExit(main())
'''


def version() -> str:
    namespace: dict = {}
    exec((ROOT / "src" / "continuity_ledger" / "__init__.py").read_text(), namespace)
    return namespace["__version__"]


def build(out_dir: Path, deps: Path | None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"continuity-ledger-{version()}.pyz"
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / "app"
        if deps:
            shutil.copytree(deps, staging)
        else:
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                            "--no-deps", "--only-binary=:all:", "--target", str(staging), *DEPENDENCIES],
                           check=True)
        # The GUI code is included for "continuity-ledger gui"; it is only imported when asked
        # for, and needs Qt for Python (PySide6) installed separately. The CLI never needs Qt.
        shutil.copytree(ROOT / "src" / "continuity_ledger", staging / "continuity_ledger")
        shutil.copy(ROOT / "LICENSE", staging / "LICENSE")
        (staging / "__main__.py").write_text(MAIN)
        for junk in list(staging.rglob("__pycache__")) + list(staging.rglob("*.pyc")):
            if junk.is_dir():
                shutil.rmtree(junk, ignore_errors=True)
            elif junk.exists():
                junk.unlink()
        if target.exists():
            target.unlink()
        zipapp.create_archive(staging, target, interpreter="/usr/bin/env python3", compressed=True)
    return target


def write_checksums(paths: list[Path], out: Path) -> None:
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in sorted(paths)]
    out.write_text("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--deps", type=Path, help="folder with openpyxl and et_xmlfile already installed")
    parser.add_argument("--checksums", action="store_true",
                        help="also write SHA256SUMS for every file in the output folder")
    args = parser.parse_args()
    target = build(args.out, args.deps)
    print(f"Built {target} ({target.stat().st_size // 1024} KB)")
    if args.checksums:
        files = [p for p in args.out.iterdir() if p.is_file() and p.name != "SHA256SUMS"]
        write_checksums(files, args.out / "SHA256SUMS")
        print(f"Wrote {args.out / 'SHA256SUMS'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
