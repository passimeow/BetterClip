"""Windowless launcher for BetterClip on Windows (run via pythonw.exe)."""

from __future__ import annotations

import sys

from betterclip.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
