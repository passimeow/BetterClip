"""Unit tests for macOS keycode mappings, LaunchAgent plist generation, and .icns icons."""

from __future__ import annotations

import plistlib
import struct
import unittest

from betterclip.config import parse_hotkey
from betterclip.icon import build_icns_bytes
from betterclip.platform.macos import (
    MAC_FLAG_ALTERNATE,
    MAC_FLAG_COMMAND,
    MAC_FLAG_SHIFT,
    build_launch_agent_plist,
    hotkey_spec_to_macos,
)


class TestMacOSHelpers(unittest.TestCase):
    def test_hotkey_spec_to_macos(self) -> None:
        flags, kc = hotkey_spec_to_macos(parse_hotkey("Cmd+Option+Shift+1"))
        self.assertEqual(flags, MAC_FLAG_COMMAND | MAC_FLAG_ALTERNATE | MAC_FLAG_SHIFT)
        self.assertEqual(kc, 0x12)

        flags_v, kc_v = hotkey_spec_to_macos(parse_hotkey("Cmd+Option+Shift+V"))
        self.assertEqual(flags_v, MAC_FLAG_COMMAND | MAC_FLAG_ALTERNATE | MAC_FLAG_SHIFT)
        self.assertEqual(kc_v, 0x09)

        _, kc_num5 = hotkey_spec_to_macos(parse_hotkey("Cmd+Numpad5"))
        self.assertEqual(kc_num5, 0x57)

    def test_launch_agent_plist_structure(self) -> None:
        raw = build_launch_agent_plist('"/Applications/BetterClip.app/Contents/MacOS/BetterClip" --background')
        parsed = plistlib.loads(raw)
        self.assertEqual(parsed["Label"], "com.betterclip.app")
        self.assertTrue(parsed["RunAtLoad"])
        self.assertEqual(
            parsed["ProgramArguments"],
            ["/Applications/BetterClip.app/Contents/MacOS/BetterClip", "--background"],
        )

    def test_icns_container_valid_chunks(self) -> None:
        icns = build_icns_bytes(paused=False)
        self.assertEqual(icns[:4], b"icns")
        total_len = struct.unpack_from(">I", icns, 4)[0]
        self.assertEqual(total_len, len(icns))

        offset = 8
        found_tags = []
        while offset < len(icns):
            tag = icns[offset : offset + 4]
            chunk_len = struct.unpack_from(">I", icns, offset + 4)[0]
            payload = icns[offset + 8 : offset + chunk_len]
            self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))
            found_tags.append(tag)
            offset += chunk_len
        self.assertEqual(found_tags, [b"icp4", b"icp5", b"icp6", b"ic07", b"ic08"])


if __name__ == "__main__":
    unittest.main()
