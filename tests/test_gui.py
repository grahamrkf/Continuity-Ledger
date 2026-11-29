"""GUI smoke tests on the offscreen Qt platform, against the demo catalog (invented titles)."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("pytestqt")

from continuity_ledger.demo import write_demo_catalog  # noqa: E402


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    import importlib
    from continuity_ledger.gui import app
    importlib.reload(app)  # pick up the settings path
    win = app.MainWindow()
    qtbot.addWidget(win)
    win.open_catalog(str(write_demo_catalog(tmp_path / "demo.sqlite")))
    win.pool.waitForDone(10000)
    qtbot.waitUntil(lambda: len(win.trees) == 4, timeout=10000)
    return win


def test_tree_lists_libraries_with_priorities(window):
    names = [window.nav.topLevelItem(i).text(0) for i in range(window.nav.topLevelItemCount())]
    assert names == ["anime", "cartoons", "movies", "shows"]
    assert window.nav.topLevelItem(3).text(1) == "1 critical"


def test_season_header_and_unique_cells(window, qtbot):
    cartoons = window.nav.topLevelItem(1)
    window.nav.setCurrentItem(cartoons.child(0))
    model = window.model
    show = model.index(0, 0)
    season1 = model.index(0, 0, show)
    assert model.data(season1).startswith("Season 01")
    assert model.data(model.index(0, 1, show)) == "high 1"
    # A file that matches its season leaves the video cell blank; the header holds the value.
    first = model.index(0, 2, season1)
    assert model.data(first) == ""
    assert model.data(model.index(2, 3, season1)).startswith("≠ eng")  # S01E03: stereo instead of 5.1
    window.show_all.setChecked(True)
    assert model.data(first).startswith("1080p")


def test_issue_selects_its_files(window):
    window.nav.setCurrentItem(window.nav.topLevelItem(1))
    high = window.issues.topLevelItem(0)
    assert high.text(0).startswith("High")
    window.issues.setCurrentItem(high.child(0))
    rows = window.files.selectionModel().selectedRows()
    assert len(rows) == 1
    assert "S01E03" in window.model.data(rows[0])
    assert "S01E03" in window.details.toPlainText()


def test_filter_and_preset(window):
    window.nav.setCurrentItem(window.nav.topLevelItem(0))
    window.level_filter.setCurrentIndex(3)  # high and above
    shows = [window.model.data(window.model.index(r, 0)) for r in range(window.model.rowCount())]
    assert len(shows) == 1 and shows[0].startswith("Starfall Academy")
    window.preset_box.setCurrentIndex(window.preset_box.findText("strict"))
    window.pool.waitForDone(10000)
    assert window.rules.preset == "strict"


def test_rules_dialog_saves_a_file_the_cli_reads(window, tmp_path, qtbot):
    from continuity_ledger.application.rules import load_rules
    from continuity_ledger.gui.rules_dialog import RulesDialog

    roots, shows = window._scope_names()
    dialog = RulesDialog(window.rules, roots, shows, window, path=tmp_path / "rules.toml",
                         scope="show:Pebble & Pip (2015)")
    dialog.applied.connect(window._rules_applied)
    row = next(r for r in range(dialog.checks.rowCount()) if dialog.checks.item(r, 0).data(0x0100) == "channels_fewer")
    dialog.checks.cellWidget(row, 3).setCurrentText("low")
    assert "low  (show:Pebble & Pip (2015))" == dialog.checks.item(row, 4).text()
    dialog.save()
    saved = load_rules(tmp_path / "rules.toml")
    assert saved.shows["Pebble & Pip (2015)"].checks == {"channels_fewer": "low"}
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    assert window.rules.source == str(tmp_path / "rules.toml")


def test_right_click_override_turns_an_issue_off(window, tmp_path, qtbot):
    window.nav.setCurrentItem(window.nav.topLevelItem(1))
    window._override("show:Pebble & Pip (2015)", "duration_short", "off")
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    window._refresh_files()
    texts = [window.issues.topLevelItem(0).child(i).text(0) for i in range(window.issues.topLevelItem(0).childCount())]
    assert not any("shorter" in t for t in texts) and any("channels" in t for t in texts)
    assert (tmp_path / "config" / "continuity-ledger" / "rules.toml").exists()


def test_scan_dialog_stores_settings_in_the_catalog(window, tmp_path):
    from continuity_ledger.gui.scan_dialog import ScanDialog
    from continuity_ledger.infrastructure.catalog import Catalog

    path = str(window.view.path)
    dialog = ScanDialog(path, window)
    assert [lib["name"] for lib in dialog.libraries] == ["anime", "cartoons", "movies", "shows"]
    assert not dialog.scan_btn.isEnabled()  # the demo media is not reachable
    dialog.list.setCurrentRow(1)
    dialog.exclude.setText("@eaDir, .Trash")
    dialog.extras.setChecked(True)
    assert dialog.save()
    catalog = Catalog(path, readonly=True)
    stored = catalog.scan_settings(dialog.libraries[1]["id"])
    catalog.close()
    assert stored["exclude_dirs"] == ["@eaDir", ".Trash"] and stored["include_extras"] is True
