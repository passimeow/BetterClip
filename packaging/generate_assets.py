"""Generate Windows (.ico), macOS (.icns), and PNG icons for packaging."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from betterclip.icon import build_icns_bytes, build_ico_bytes, encode_png, render_icon_rgba


def generate_all(output_dir: Path | None = None) -> Path:
    out = output_dir or (ROOT / "packaging" / "assets")
    out.mkdir(parents=True, exist_ok=True)

    (out / "betterclip.ico").write_bytes(build_ico_bytes((16, 24, 32, 48, 64, 128, 256), paused=False))
    (out / "betterclip.icns").write_bytes(build_icns_bytes(paused=False))
    (out / "betterclip_256.png").write_bytes(encode_png(256, 256, render_icon_rgba(256, paused=False)))
    return out


if __name__ == "__main__":
    dest = generate_all()
    print(f"Generated packaging icons in {dest}")
