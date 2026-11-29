"""Packaged builds: the bundled ffprobe and the CLI's 'gui' command."""

import sys

from continuity_ledger.cli import main as cli
from continuity_ledger.infrastructure import ffprobe


def test_ffprobe_override_and_bundled(tmp_path, monkeypatch):
    tool = tmp_path / "tools" / ("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
    tool.parent.mkdir()
    tool.write_text("")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "continuity-ledger-gui"))
    monkeypatch.delenv("CONTINUITY_LEDGER_FFPROBE", raising=False)
    assert ffprobe.ffprobe_path() == str(tool)
    other = tmp_path / "my-ffprobe"
    other.write_text("")
    monkeypatch.setenv("CONTINUITY_LEDGER_FFPROBE", str(other))
    assert ffprobe.ffprobe_path() == str(other)


def test_not_frozen_uses_path(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delenv("CONTINUITY_LEDGER_FFPROBE", raising=False)
    assert ffprobe.bundled_tool_dirs() == []


def test_gui_command_passes_its_options_on(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "cmd_gui", lambda args: seen.setdefault("args", args) and 0)
    assert cli.main(["gui", "--demo", "--version"]) == 0
    assert seen["args"] == ["--demo", "--version"]
