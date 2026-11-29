#!/usr/bin/env python3
"""Render the README screenshots of the GUI from the built-in demo catalog (invented shows only).

Needs PySide6 and a display; on a headless machine run it under Xvfb, for example:

    QT_SCALE_FACTOR=2 xvfb-run -a -s "-screen 0 3000x1800x24" python3 tools/screenshot_gui.py

It writes docs/images/gui-light.png and docs/images/gui-dark.png. GUI settings go to a
temporary folder, so your own settings and recent catalogs are neither used nor changed.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="cl-screenshot-")
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from continuity_ledger.gui import app as gui  # noqa: E402

SCOPE = (0, 2)  # anime → Starfall Academy: a dual-audio show with episodes missing the English track


def shoot(theme: str, out: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    gui.apply_theme(app, theme)
    window = gui.MainWindow()
    window.resize(1400, 820)
    window.show()
    window.open_demo()

    def snap() -> None:
        window.grab().save(str(out))
        print(f"wrote {out}")
        window.close()
        app.quit()

    def ready() -> None:
        if window.view is not None and len(window.trees) == len(window.libraries) > 0:
            window._select_scope(SCOPE)
            window._nav_changed()
            top = window.issues.topLevelItem(0)
            if top and top.childCount():
                window.issues.setCurrentItem(top.child(0))
            QTimer.singleShot(1200, snap)
        else:
            QTimer.singleShot(100, ready)

    QTimer.singleShot(0, ready)
    app.exec()


def main() -> int:
    out = ROOT / "docs" / "images"
    out.mkdir(parents=True, exist_ok=True)
    for theme in ("light", "dark"):
        shoot(theme, out / f"gui-{theme}.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
