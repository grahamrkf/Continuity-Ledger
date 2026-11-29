"""Natural ordering of names, so that "E2" sorts before "E10" and "E15" before "E106"."""

from __future__ import annotations

import re

_PARTS = re.compile(r"(\d+)")


def natural_key(text: str) -> tuple:
    """Sort key that compares runs of digits as numbers and the rest case-insensitively."""
    return tuple(int(p) if p.isdigit() else p.casefold() for p in _PARTS.split(text))
