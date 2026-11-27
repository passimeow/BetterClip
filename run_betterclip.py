"""Console launcher for BetterClip (helpful for logs and --show / --debug flags)."""

from __future__ import annotations

import sys

from betterclip.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
