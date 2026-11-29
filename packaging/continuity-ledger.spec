# PyInstaller spec for the packaged GUI builds (AppImage, Windows zip). Run it through
# tools/build_bundle.py, which also adds ffprobe and the license files.
#
# One folder, two executables sharing it:
#   continuity-ledger-gui   the GUI (no console window on Windows)
#   continuity-ledger       the CLI (console); "continuity-ledger gui" also opens the GUI
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
ICON = os.environ.get("CL_BUNDLE_ICON") or None

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    datas=[(str(ROOT / "src" / "continuity_ledger" / "gui" / "icon.svg"), "continuity_ledger/gui")],
    hiddenimports=collect_submodules("continuity_ledger"),
    # Not used, and large; keeps the bundle to what the GUI needs.
    excludes=["tkinter", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf",
              "PySide6.QtMultimedia", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore"],
    noarchive=False,
)
pyz = PYZ(a.pure)

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="continuity-ledger-gui",
          console=False, icon=ICON, strip=False, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="continuity-ledger",
          console=True, icon=ICON, strip=False, upx=False)

COLLECT(gui, cli, a.binaries, a.datas, name="continuity-ledger", strip=False, upx=False)
