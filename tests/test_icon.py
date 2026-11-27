"""Unit tests for pure-stdlib icon generation (PNG & ICO)."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from betterclip.icon import build_ico_bytes, encode_png, ensure_icon_files, render_icon_rgba


class TestIconGenerator(unittest.TestCase):
    def test_png_encoding_headers_and_chunks(self) -> None:
        rgba = render_icon_rgba(32, paused=False)
        self.assertEqual(len(rgba), 32 * 32 * 4)
        png = encode_png(32, 32, rgba)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(b"IHDR", png)
        self.assertIn(b"IDAT", png)
        self.assertTrue(png.endswith(b"IEND\xaeB`\x82"))

    def test_ico_directory_and_embedded_png_frames(self) -> None:
        active_ico = build_ico_bytes((16, 32), paused=False)
        paused_ico = build_ico_bytes((16, 32), paused=True)
        self.assertNotEqual(active_ico, paused_ico)

        reserved, ico_type, count = struct.unpack_from("<HHH", active_ico, 0)
        self.assertEqual((reserved, ico_type, count), (0, 1, 2))

        for idx, expected_size in enumerate((16, 32)):
            w, h, _, _, planes, bpp, size_bytes, offset = struct.unpack_from(
                "<BBBBHHII", active_ico, 6 + idx * 16
            )
            self.assertEqual((w, h, planes, bpp), (expected_size, expected_size, 1, 32))
            frame = active_ico[offset : offset + size_bytes]
            self.assertTrue(frame.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_ensure_icon_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            active_ico, paused_ico, png_path = ensure_icon_files(Path(tmp))
            self.assertTrue(active_ico.exists() and active_ico.stat().st_size > 100)
            self.assertTrue(paused_ico.exists() and paused_ico.stat().st_size > 100)
            self.assertTrue(png_path.exists() and png_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
