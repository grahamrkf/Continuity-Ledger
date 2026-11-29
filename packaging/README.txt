Continuity Ledger
=================

Spot the episodes that don't match the rest of their season. Media is only read, never changed.

This package includes everything it needs: Python, Qt and ffprobe (from FFmpeg). Nothing else has
to be installed. Full documentation: https://github.com/grahamrkf/Continuity-Ledger#readme

Windows (portable zip)
----------------------
Unzip the folder anywhere (it does not install anything or need administrator rights).

  continuity-ledger-gui.exe          the desktop GUI; open a catalog with File > Open catalog
  continuity-ledger.exe              the command line, for example in PowerShell:
      .\continuity-ledger.exe scan D:\Media\Anime --catalog D:\Ledger\library.sqlite
      .\continuity-ledger.exe audit --catalog D:\Ledger\library.sqlite --offline --xlsx D:\Reports\anime.xlsx

Linux (AppImage)
----------------
  chmod +x continuity-ledger-gui-*.AppImage
  ./continuity-ledger-gui-*.AppImage                       the GUI
  ./continuity-ledger-gui-*.AppImage scan /media/anime --catalog ~/ledger/library.sqlite
                                                           the CLI (any CLI command works)

Without FUSE (for example in a Docker container) add --appimage-extract-and-run, or set
APPIMAGE_EXTRACT_AND_RUN=1.

ffprobe
-------
The included ffprobe (tools/) is used first. To use another one, set CONTINUITY_LEDGER_FFPROBE
to its path. "continuity-ledger tools" shows which one is used.

Licenses are in the licenses folder.
