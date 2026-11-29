"""Group files for auditing, using only the folder layout.

Rules (``mode="auto"``):

1. A folder named like ``Season 01``, ``Season 1``, ``S01`` or ``Specials``
   forms a group, labelled with its parent folder (the show) and the season.
2. Otherwise, a folder that directly holds two or more video files forms a group.
3. Remaining single files (for example one movie per folder) are collected
   in one "single files" group. Unrelated files are not compared with each
   other, so this group is an inventory only.

``mode="folder"`` groups strictly by parent folder; ``mode="root"`` puts
everything in one group. Titles are never parsed from filenames.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import PurePosixPath

from continuity_ledger.domain.models import MediaFile, MediaGroup
from continuity_ledger.domain.sorting import natural_key

SEASON_PATTERN = re.compile(r"^(season[ ._-]*\d+|s\d{1,3}|specials?)$", re.IGNORECASE)


def _parts(media: MediaFile) -> tuple[str, ...]:
    return PurePosixPath(media.relative_path.replace("\\", "/")).parent.parts


def group_files(
    files: list[MediaFile], root_name: str, mode: str = "auto", root_parent: str | None = None
) -> list[MediaGroup]:
    """Group files. ``root_parent`` is the name of the scan root's parent folder,
    used when the scan root is itself a season folder."""
    groups: dict[str, MediaGroup] = {}
    leftovers: list[MediaFile] = []

    def add(key: str, show: str, season: str, how: str, media: MediaFile) -> None:
        group = groups.get(key)
        if group is None:
            group = groups[key] = MediaGroup(key=key, show=show, season=season, how=how)
        group.files.append(media)

    if mode == "root":
        for media in sorted(files, key=lambda m: natural_key(m.relative_path)):
            add(root_name, root_name, "", "root", media)
        return list(groups.values())

    by_folder: dict[tuple[str, ...], list[MediaFile]] = defaultdict(list)
    for media in files:
        by_folder[_parts(media)].append(media)

    for folder, members in sorted(by_folder.items(), key=lambda item: [natural_key(p) for p in item[0]]):
        members = sorted(members, key=lambda m: natural_key(m.name))
        season_index = None
        if mode == "auto":
            for i in range(len(folder) - 1, -1, -1):
                if SEASON_PATTERN.match(folder[i]):
                    season_index = i
                    break
        if season_index is None and mode == "auto" and SEASON_PATTERN.match(root_name):
            # The scan root itself is a season folder, e.g. ".../Show (2015)/Season 01".
            show = root_parent or root_name
            key = "/".join([show, root_name, *folder])
            for media in members:
                add(key, show, root_name, "season", media)
            continue
        if season_index is not None:
            show = folder[season_index - 1] if season_index > 0 else root_name
            key = "/".join(folder[: season_index + 1])
            if season_index == 0:  # scanning a show folder: keep the show in the key
                key = f"{root_name}/{key}"
            for media in members:
                add(key, show, folder[season_index], "season", media)
        elif mode == "folder" or len(members) >= 2:
            key = "/".join(folder) or root_name
            show = folder[-1] if folder else root_name
            for media in members:
                add(key, show, "", "folder", media)
        else:
            leftovers.extend(members)

    for media in sorted(leftovers, key=lambda m: natural_key(m.relative_path)):
        add(f"{root_name} (single files)", root_name, "", "singles", media)

    return sorted(groups.values(), key=lambda g: natural_key(g.key))
