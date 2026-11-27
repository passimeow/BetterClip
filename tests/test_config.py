"""Unit tests for betterclip.config."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from betterclip.config import (
    AppConfig,
    HotkeySpec,
    default_paste_modifiers,
    format_hotkey,
    load_config,
    parse_hotkey,
    parse_modifiers,
    save_config,
)


class TestConfig(unittest.TestCase):
    def test_parse_hotkey_normalizes_order_and_aliases(self) -> None:
        spec = parse_hotkey("shift-control-option-1")
        self.assertEqual(spec, HotkeySpec(modifiers=("ctrl", "alt", "shift"), key="1"))
        self.assertEqual(spec.display("win32"), "Ctrl+Alt+Shift+1")
        self.assertEqual(spec.display("darwin"), "Ctrl+Option+Shift+1")

    def test_parse_hotkey_numpad_and_meta(self) -> None:
        spec = parse_hotkey("cmd+alt+num3")
        self.assertEqual(spec, HotkeySpec(modifiers=("alt", "meta"), key="numpad3"))
        self.assertEqual(spec.display("win32"), "Alt+Win+Numpad 3")
        self.assertEqual(spec.display("darwin"), "Option+Cmd+Numpad 3")

    def test_parse_hotkey_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            parse_hotkey("")
        with self.assertRaises(ValueError):
            parse_hotkey("1", require_modifier=True)
        with self.assertRaises(ValueError):
            parse_hotkey("Ctrl+Alt")
        with self.assertRaises(ValueError):
            parse_hotkey("Ctrl+A+B")
        with self.assertRaises(ValueError):
            parse_hotkey("Ctrl+UnknownKey")

    def test_parse_modifiers(self) -> None:
        self.assertEqual(parse_modifiers("Alt+Ctrl+Shift"), ("ctrl", "alt", "shift"))
        with self.assertRaises(ValueError):
            parse_modifiers("Ctrl+1")

    def test_format_hotkey_helper(self) -> None:
        self.assertEqual(format_hotkey("shift+ctrl+v", platform_name="win32"), "Ctrl+Shift+V")

    def test_app_config_bindings_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = AppConfig(
                slot_count=5,
                paste_modifiers="Ctrl+Alt+Shift",
                use_numpad=False,
                toggle_popup_hotkey="Ctrl+Alt+Shift+V",
                deduplicate=True,
                persist_history=True,
                show_paste_toast=True,
                restore_clipboard_after_paste=False,
            )
            bindings = cfg.all_hotkey_bindings()
            self.assertEqual(len(bindings), 6)
            self.assertEqual(bindings["slot_1"], HotkeySpec(("ctrl", "alt", "shift"), "1"))
            self.assertEqual(bindings["slot_5"], HotkeySpec(("ctrl", "alt", "shift"), "5"))
            self.assertEqual(bindings["toggle_popup"], HotkeySpec(("ctrl", "alt", "shift"), "v"))

            save_config(cfg, cfg_path)
            loaded = load_config(cfg_path)
            self.assertEqual(loaded, cfg)

    def test_app_config_clamping_and_corrupt_json_fallback(self) -> None:
        cfg = AppConfig(slot_count=99, paste_modifiers="INVALID", toggle_popup_hotkey="BAD")
        self.assertEqual(cfg.slot_count, 9)
        self.assertEqual(cfg.paste_modifiers, default_paste_modifiers())

        with tempfile.TemporaryDirectory() as tmp:
            corrupt = Path(tmp) / "config.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            fallback = load_config(corrupt)
            self.assertEqual(fallback.slot_count, 5)


if __name__ == "__main__":
    unittest.main()
