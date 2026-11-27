"""CLI entrypoint for `python -m betterclip`."""

from __future__ import annotations

import argparse
import ctypes
import logging
from logging.handlers import RotatingFileHandler
import sys
import traceback

from . import APP_NAME, __version__
from .app import BetterClipApp
from .config import get_data_dir


def _configure_logging(debug: bool) -> None:
    level = logging.DEBUG if debug else logging.INFO
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    try:
        log_path = get_data_dir() / "betterclip.log"
        handlers.append(
            RotatingFileHandler(
                log_path,
                maxBytes=512 * 1024,
                backupCount=2,
                encoding="utf-8",
            )
        )
    except OSError:
        pass

    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers or None,
    )


def _show_fatal_error(exc: BaseException) -> None:
    logging.getLogger(__name__).exception("Fatal error starting %s", APP_NAME)
    if sys.platform == "win32" and sys.stderr is None:
        try:
            msg = (
                f"{APP_NAME} encountered an error on startup:\n\n"
                f"{type(exc).__name__}: {exc}\n\n"
                f"See {get_data_dir() / 'betterclip.log'} for details."
            )
            ctypes.windll.user32.MessageBoxW(None, msg, f"{APP_NAME} Error", 0x10)
        except Exception:
            pass
    else:
        traceback.print_exc()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="betterclip",
        description=f"{APP_NAME} — Multi-slot clipboard manager with instant paste hotkeys.",
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="Show the clipboard popup window immediately on startup.",
    )
    parser.add_argument(
        "--background",
        action="store_true",
        help="Start quietly in the system tray / menu bar without opening the popup.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable verbose debug logging.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{APP_NAME} {__version__}",
    )
    args = parser.parse_args(argv)

    _configure_logging(args.debug)

    # Installed frozen app opens the popup on manual launch unless --background is passed
    show_on_start = bool(args.show or (getattr(sys, "frozen", False) and not args.background))

    try:
        app = BetterClipApp(show_on_start=show_on_start)
        return app.run()
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        _show_fatal_error(exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
