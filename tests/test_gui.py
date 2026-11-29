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
    dialog.saved.connect(window._rules_saved)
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


def _issue_texts(window):
    out = []
    for i in range(window.issues.topLevelItemCount()):
        top = window.issues.topLevelItem(i)
        out += [top.text(0)] + [top.child(j).text(0) for j in range(top.childCount())]
    return out


def test_hide_for_now_changes_nothing_on_disk(window, tmp_path, qtbot):
    rules_file = tmp_path / "config" / "continuity-ledger" / "rules.toml"
    window.nav.setCurrentItem(window.nav.topLevelItem(1))  # cartoons
    assert any("much shorter" in t for t in _issue_texts(window))
    window.hide_for_now("show:Pebble & Pip (2015)", "duration_short")
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    window._refresh_files()
    texts = _issue_texts(window)
    assert not any("much shorter" in t for t in texts)
    assert "Hidden for now (1 finding)" in texts and "Much shorter than the rest: 1 finding here" in texts
    assert window.hidden_label.isVisible() or window.hidden_label.text().startswith("Hidden for now: 1 check")
    assert not rules_file.exists()  # nothing written
    assert window.rules.hidden == {} and "duration_short" not in window.rules.effective(None, None).hidden
    window.set_hidden({})
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    window._refresh_files()
    assert any("much shorter" in t for t in _issue_texts(window))


def test_hidden_checks_survive_trying_and_saving_rules(window, tmp_path, qtbot):
    window.set_hidden({"global": {"audio_default"}})
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    window._rules_tried(window.rules.with_override("global", "file_size", "off"))
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    assert window.rules_unsaved and window.unsaved_bar.isVisibleTo(window)
    assert "unsaved changes" in window.mode_label.text()
    assert window.hidden == {"global": {"audio_default"}}
    window.revert_rules()
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    assert not window.rules_unsaved and not window.unsaved_bar.isVisibleTo(window)
    assert window.rules.effective(None, None).priority("file_size")[0] != "off"


def test_right_click_save_does_not_save_tried_rules(window, tmp_path, qtbot):
    from continuity_ledger.application.rules import load_rules
    window._rules_tried(window.rules.with_override("global", "file_size", "off"))
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    window._override("global", "duration_short", "low")
    qtbot.waitUntil(lambda: len(window.trees) == 4, timeout=10000)
    saved = load_rules(tmp_path / "config" / "continuity-ledger" / "rules.toml")
    assert saved.global_.checks == {"duration_short": "low"}  # the tried file_size change is not saved
    assert window.rules.global_.checks == {"file_size": "off", "duration_short": "low"}
    assert window.rules_unsaved


def test_rules_dialog_try_then_discard_on_close(window, tmp_path, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from continuity_ledger.gui.rules_dialog import RulesDialog

    roots, shows = window._scope_names()
    dialog = RulesDialog(window.rules, roots, shows, window, path=tmp_path / "rules.toml")
    dialog.tried.connect(window._rules_tried)
    discarded = []
    dialog.discarded.connect(lambda: discarded.append(True))
    row = next(r for r in range(dialog.checks.rowCount()) if dialog.checks.item(r, 0).data(0x0100) == "audio_codec")
    dialog.checks.cellWidget(row, 3).setCurrentText("off")
    assert dialog._pending()
    assert dialog.try_rules() and window.rules_unsaved and not dialog._pending()
    assert not (tmp_path / "rules.toml").exists()

    monkeypatch.setattr(QMessageBox, "exec",
                        lambda box: next(b for b in box.buttons() if b.text() == "Discard").click())
    dialog.reject()
    assert discarded


def test_hide_dialog_lists_counts_and_returns_choice(qtbot):
    from PySide6.QtCore import Qt
    from continuity_ledger.gui.hide_dialog import HideChecksDialog

    dialog = HideChecksDialog({"show:X": {"file_size"}}, {"audio_default": 7}, None)
    qtbot.addWidget(dialog)
    assert dialog.table.item(0, 1).text() == "Different default audio" and dialog.table.item(0, 2).text() == "7"
    dialog.table.item(0, 0).setCheckState(Qt.Checked)
    assert dialog.result_hidden() == {"show:X": {"file_size"}, "global": {"audio_default"}}
    dialog._unhide("show:X", "file_size")
    assert dialog.result_hidden() == {"global": {"audio_default"}}


def test_collapse_seasons_and_shows(window):
    window.nav.setCurrentItem(window.nav.topLevelItem(0))  # anime: three shows
    files, model = window.files, window.model
    files.expandAll()
    show = model.index(0, 0)
    window._set_children_expanded(files, show, False)
    assert files.isExpanded(show) and not files.isExpanded(model.index(0, 0, show))
    window.collapse_files(0)
    assert not any(files.isExpanded(model.index(r, 0)) for r in range(model.rowCount()))
    window.collapse_files(1)
    assert all(files.isExpanded(model.index(r, 0)) for r in range(model.rowCount()))
    assert not files.isExpanded(model.index(0, 0, show))


def test_nav_collapse_menu_and_scrollbar_contrast(window):
    from PySide6.QtWidgets import QMenu
    from continuity_ledger.gui import app

    library = window.nav.topLevelItem(0)
    menu = QMenu()
    window._nav_collapse_actions(menu, library.child(0).child(0) if library.child(0).childCount() else library.child(0))
    texts = [a.text() for a in menu.actions()]
    assert "Collapse all shows in anime" in texts and "Collapse everything to libraries" in texts
    next(a for a in menu.actions() if a.text() == "Collapse all shows in anime").trigger()
    assert library.isExpanded() and not any(library.child(i).isExpanded() for i in range(library.childCount()))
    style = app.scrollbar_style(True)
    assert app.SCROLLBAR_COLORS["dark"][1] in style and "QScrollBar::handle" in style


def test_ampersand_in_show_names_shows_in_menus(window):
    from PySide6.QtWidgets import QMenu
    from continuity_ledger.gui import app

    menu = QMenu()
    sub = menu.addMenu("Hide for now: Pebble & Pip")
    sub.addAction("Collapse Pebble & Pip")
    app._plain_text(menu)
    assert menu.actions()[0].text() == "Hide for now: Pebble && Pip"  # "&&" displays as "&"
    assert sub.actions()[0].text() == "Collapse Pebble && Pip"
