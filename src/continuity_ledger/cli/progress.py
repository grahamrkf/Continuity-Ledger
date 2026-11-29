"""Progress output on stderr: a live line in a terminal, a plain line every 30 s in a log."""

from __future__ import annotations

import shutil
import sys
import time

LOG_INTERVAL = 30.0


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


class Progress:
    def __init__(self, quiet: bool = False, stream=None, interval: float = LOG_INTERVAL):
        self.stream = stream or sys.stderr
        self.enabled = not quiet
        self.tty = self.enabled and self.stream.isatty()
        self.interval = interval
        self._started: float | None = None
        self._last_log: float | None = None
        self._live = False

    def _live_line(self, text: str) -> None:
        width = shutil.get_terminal_size((100, 20)).columns
        self.stream.write("\r" + text[: width - 1].ljust(width - 1))
        self.stream.flush()
        self._live = True

    def _end_live(self) -> None:
        if self._live:
            self.stream.write("\n")
            self.stream.flush()
            self._live = False

    def _due(self) -> bool:
        now = time.monotonic()
        if self._last_log is None or now - self._last_log >= self.interval:
            self._last_log = now
            return True
        return False

    def listing(self, folders: int, videos: int) -> None:
        if not self.enabled:
            return
        text = f"Listing folders: {folders} folders, {videos} video files so far"
        if self.tty:
            self._live_line(text)
        elif self._due():
            print(text, file=self.stream, flush=True)

    def probe(self, done: int, total: int, name: str) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        if self._started is None:
            self._end_live()
            self._started = now - 1e-6
        elapsed = now - self._started
        rate = done / elapsed if elapsed > 0 else 0.0
        eta = (total - done) / rate if rate > 0 else 0.0
        stats = f"{done}/{total} ({done * 100 // max(total, 1)}%), {rate:.0f} files/s"
        if done < total:
            stats += f", about {_duration(eta)} left"
        if self.tty:
            self._live_line(f"[{stats}] {name}")
            if done == total:
                self._end_live()
        elif self._due() or done == total:
            print(f"Scanning: {stats}", file=self.stream, flush=True)

    def step(self, text: str) -> None:
        """A stage of the run, such as "Writing XLSX report"."""
        if not self.enabled:
            return
        self._end_live()
        print(f"{text} ...", file=self.stream, flush=True)
