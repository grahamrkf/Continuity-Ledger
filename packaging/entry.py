"""Entry point of the packaged builds (AppImage, Windows zip).

Both executables run this file. ``continuity-ledger`` is the CLI (``continuity-ledger gui`` opens
the GUI). ``continuity-ledger-gui`` opens the GUI, unless its first argument is a CLI command, so
the AppImage alone can also scan: ``Continuity-Ledger.AppImage scan /media/anime --catalog …``.
"""
import os
import sys

CLI_COMMANDS = {"audit", "scan", "export", "rules", "tools", "cli"}


def main() -> int:
    name = os.path.splitext(os.path.basename(sys.executable))[0].lower()
    args = sys.argv[1:]
    if name == "continuity-ledger" or (args and args[0] in CLI_COMMANDS):
        if args[:1] == ["cli"]:
            args = args[1:]
        from continuity_ledger.cli.main import main as cli_main
        return cli_main(args)
    from continuity_ledger.gui.app import main as gui_main
    return gui_main(args)


if __name__ == "__main__":
    sys.exit(main())
