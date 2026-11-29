import io

from continuity_ledger.cli.progress import Progress


class Log(io.StringIO):
    def isatty(self):
        return False


class Tty(io.StringIO):
    def isatty(self):
        return True


def test_log_output_is_throttled_plain_lines():
    out = Log()
    p = Progress(stream=out, interval=3600)
    for i in range(1, 101):
        p.probe(i, 100, f"file{i}.mkv")
    lines = out.getvalue().splitlines()
    assert len(lines) == 2  # the first line, then the final one
    assert lines[-1].startswith("Scanning: 100/100 (100%)")


def test_terminal_line_has_rate_and_eta():
    out = Tty()
    p = Progress(stream=out)
    p.listing(3, 10)
    p.probe(5, 10, "file.mkv")
    text = out.getvalue()
    assert "Listing folders: 3 folders" in text
    assert "5/10 (50%)" in text and "files/s" in text and "left" in text


def test_quiet_prints_nothing():
    out = Tty()
    p = Progress(quiet=True, stream=out)
    p.listing(1, 1)
    p.probe(1, 1, "x")
    p.step("Writing")
    assert out.getvalue() == ""
