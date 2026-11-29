#!/usr/bin/env python3
"""Build the packaged GUI release for this platform, with Qt and ffprobe included.

  Linux:    dist/continuity-ledger-gui-<version>-x86_64.AppImage
  Windows:  dist/continuity-ledger-gui-<version>-windows-x64.zip   (portable, no installer)

Both hold the GUI and the CLI, so nothing else needs installing: not Python, not Qt, not FFmpeg.
The release workflow runs this on a Debian 12 container (AppImage) and a Windows runner (zip).

Needs: Python 3.11+ with PySide6-Essentials, openpyxl and pyinstaller installed, and network access
for the ffprobe download (or --ffprobe-archive). On Linux also appimagetool (downloaded if missing).

Usage: python3 tools/build_bundle.py [--out DIR] [--ffprobe-archive FILE | --no-ffprobe]
                                     [--appimagetool PATH] [--keep-folder]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as metadata
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
WINDOWS = sys.platform == "win32"

# Static, LGPL builds of FFmpeg's release branch, rebuilt regularly by BtbN/FFmpeg-Builds.
# Only ffprobe and FFmpeg's license are taken from the archive.
FFMPEG_RELEASE = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
FFMPEG_ARCHIVE = ("ffmpeg-n8.1-latest-win64-lgpl-8.1.zip" if WINDOWS
                  else "ffmpeg-n8.1-latest-linux64-lgpl-8.1.tar.xz")
APPIMAGETOOL = ("https://github.com/AppImage/appimagetool/releases/download/continuous/"
                "appimagetool-x86_64.AppImage")
BUNDLED_PACKAGES = ["PySide6_Essentials", "shiboken6", "openpyxl", "et_xmlfile"]
# The PySide6 wheels carry no license files, so packaging/licenses/ adds the LGPL v3 and the GPL v3
# it builds on.


def version() -> str:
    namespace: dict = {}
    exec((ROOT / "src" / "continuity_ledger" / "__init__.py").read_text(), namespace)
    return namespace["__version__"]


def download(url: str, target: Path) -> Path:
    print(f"Downloading {url}")
    with urllib.request.urlopen(url, timeout=300) as response, open(target, "wb") as out:
        shutil.copyfileobj(response, out)
    return target


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch_ffmpeg(work: Path) -> Path:
    """Download the FFmpeg archive and check it against the release's checksums file."""
    archive = download(FFMPEG_RELEASE + FFMPEG_ARCHIVE, work / FFMPEG_ARCHIVE)
    sums = download(FFMPEG_RELEASE + "checksums.sha256", work / "ffmpeg-checksums.sha256").read_text()
    expected = {line.split()[-1].lstrip("*"): line.split()[0] for line in sums.splitlines() if line.strip()}
    if expected.get(FFMPEG_ARCHIVE) != sha256(archive):
        sys.exit(f"Checksum of {FFMPEG_ARCHIVE} does not match the release's checksums.sha256")
    return archive


def add_ffprobe(archive: Path, app: Path, licenses: Path) -> str:
    """Copy ffprobe into <app>/tools/ and FFmpeg's license into licenses/. Returns a note for THIRD-PARTY."""
    exe = "ffprobe.exe" if WINDOWS else "ffprobe"
    tools = app / "tools"
    tools.mkdir(exist_ok=True)
    found = {}
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for name in zf.namelist():
                base = name.rsplit("/", 1)[-1]
                if (name.endswith("/bin/" + exe) or base == "LICENSE.txt") and base not in found:
                    found[base] = zf.read(name)
    else:
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                base = member.name.rsplit("/", 1)[-1]
                if member.isfile() and (member.name.endswith("/bin/" + exe) or base == "LICENSE.txt") \
                        and base not in found:
                    found[base] = tf.extractfile(member).read()
    if exe not in found:
        sys.exit(f"{exe} not found in {archive.name}")
    target = tools / exe
    target.write_bytes(found[exe])
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if "LICENSE.txt" in found:
        (licenses / "FFmpeg-LICENSE.txt").write_bytes(found["LICENSE.txt"])
    return f"{archive.name} (sha256 {sha256(archive)})"


def render_icons(work: Path) -> tuple[Path, Path]:
    """PNG for the AppImage and ICO for Windows, drawn from packaging/icon.svg with Qt."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication, QIcon

    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841 (needed for QIcon)
    icon = QIcon(str(PACKAGING / "icon.svg"))
    png = work / "continuity-ledger.png"
    ico = work / "continuity-ledger.ico"
    if not icon.pixmap(256, 256).save(str(png)) or not icon.pixmap(256, 256).save(str(ico)):
        sys.exit("Could not render the icon (Qt image plugins missing?)")
    return png, ico


def write_licenses(licenses: Path, ffmpeg_note: str | None) -> None:
    shutil.copy(ROOT / "LICENSE", licenses / "Continuity-Ledger-LICENSE.txt")
    for text in (PACKAGING / "licenses").iterdir():
        shutil.copy(text, licenses / text.name)
    lines = [
        "Third-party software in this package",
        "====================================",
        "",
        "Continuity Ledger itself is MIT licensed (Continuity-Ledger-LICENSE.txt).",
        "",
    ]
    for package in BUNDLED_PACKAGES:
        try:
            dist = metadata.distribution(package)
        except metadata.PackageNotFoundError:
            continue
        license_text = dist.metadata.get("License-Expression") or dist.metadata.get("License") or "see files"
        lines.append(f"- {dist.metadata['Name']} {dist.version}: {license_text.splitlines()[0]}")
        for file in dist.files or []:
            if file.name.upper().startswith(("LICEN", "COPYING", "NOTICE")):
                src = Path(file.locate())
                if src.is_file():
                    shutil.copy(src, licenses / f"{dist.metadata['Name']}-{file.name}")
    lines += [
        "",
        "Qt and Qt for Python (PySide6, shiboken6) are used under the LGPL v3. They are included",
        "unmodified as separate shared libraries (the PySide6 folder inside the application folder),",
        "so they can be replaced with another build of the same version (LGPL-3.0.txt, GPL-3.0.txt).",
        "Source code:",
        "https://code.qt.io and https://download.qt.io/official_releases/QtForPython/",
        "",
    ]
    if ffmpeg_note:
        lines += [
            "ffprobe is from FFmpeg (https://ffmpeg.org), LGPL v2.1 or later build, unmodified, from",
            f"https://github.com/BtbN/FFmpeg-Builds: {ffmpeg_note}.",
            "FFmpeg source code: https://github.com/FFmpeg/FFmpeg (the release/8.1 branch).",
            "It is run as a separate program (tools/ffprobe). Set CONTINUITY_LEDGER_FFPROBE to use another.",
            "",
        ]
    (licenses / "THIRD-PARTY.txt").write_text("\n".join(lines), encoding="utf-8")


def pyinstaller(work: Path, ico: Path) -> Path:
    env = dict(os.environ, CL_BUNDLE_ICON=str(ico if WINDOWS else ""))
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--distpath", str(work / "dist"), "--workpath", str(work / "pyinstaller"),
                    str(PACKAGING / "continuity-ledger.spec")], check=True, env=env)
    return work / "dist" / "continuity-ledger"


def build_appimage(app: Path, png: Path, out: Path, work: Path, tool: str | None) -> Path:
    appdir = work / "AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    (appdir / "usr" / "lib").mkdir(parents=True)
    shutil.copytree(app, appdir / "usr" / "lib" / "continuity-ledger", symlinks=True)
    shutil.copy(PACKAGING / "AppRun", appdir / "AppRun")
    (appdir / "AppRun").chmod(0o755)
    shutil.copy(PACKAGING / "continuity-ledger.desktop", appdir / "continuity-ledger.desktop")
    shutil.copy(png, appdir / "continuity-ledger.png")
    shutil.copy(png, appdir / ".DirIcon")
    icons = appdir / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps"
    icons.mkdir(parents=True)
    shutil.copy(png, icons / "continuity-ledger.png")
    if not tool:
        tool = shutil.which("appimagetool")
    if not tool:
        tool = str(download(APPIMAGETOOL, work / "appimagetool"))
        os.chmod(tool, 0o755)
    target = out / f"continuity-ledger-gui-{version()}-x86_64.AppImage"
    env = dict(os.environ, ARCH="x86_64", APPIMAGE_EXTRACT_AND_RUN="1")  # no FUSE needed to build
    subprocess.run([tool, "--no-appstream", str(appdir), str(target)], check=True, env=env)
    return target


def build_zip(app: Path, out: Path) -> Path:
    top = f"continuity-ledger-gui-{version()}-windows-x64"
    target = out / f"{top}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(app.rglob("*")):
            if path.is_file():
                zf.write(path, f"{top}/{path.relative_to(app).as_posix()}")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--work", type=Path, default=ROOT / "build" / "bundle")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--ffprobe-archive", type=Path, help="use this FFmpeg archive instead of downloading it")
    source.add_argument("--no-ffprobe", action="store_true", help="leave ffprobe out (for local tests)")
    parser.add_argument("--appimagetool", help="appimagetool to use (default: on PATH, else downloaded)")
    parser.add_argument("--keep-folder", action="store_true",
                        help="only build the application folder (in the work folder), no AppImage or zip")
    args = parser.parse_args()
    if platform.machine().lower() not in ("x86_64", "amd64"):
        sys.exit("Only x86-64 builds are set up so far.")

    shutil.rmtree(args.work, ignore_errors=True)
    args.work.mkdir(parents=True)
    args.out.mkdir(parents=True, exist_ok=True)
    png, ico = render_icons(args.work)
    app = pyinstaller(args.work, ico)
    licenses = app / "licenses"
    licenses.mkdir(exist_ok=True)
    note = None
    if not args.no_ffprobe:
        archive = args.ffprobe_archive or fetch_ffmpeg(args.work)
        note = add_ffprobe(archive, app, licenses)
    write_licenses(licenses, note)
    shutil.copy(PACKAGING / "README.txt", app / "README.txt")
    if args.keep_folder:
        print(f"Built {app}")
        return 0
    target = build_zip(app, args.out) if WINDOWS else build_appimage(app, png, args.out, args.work, args.appimagetool)
    print(f"Built {target} ({target.stat().st_size // (1024 * 1024)} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
