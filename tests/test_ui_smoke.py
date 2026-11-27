"""Smoke test for BetterClip Tkinter UI (popup, settings, inspector, toast)."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from betterclip.config import AppConfig
from betterclip.history import ClipboardEntry
from betterclip.icon import ensure_icon_files
from betterclip.snippets import TextSnippet
from betterclip.ui import BetterClipUI


@unittest.skipUnless(sys.platform == "win32" or os.environ.get("DISPLAY"), "Requires desktop display")
class TestBetterClipUISmoke(unittest.TestCase):
    def test_popup_settings_inspector_and_toast_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, _, png_path = ensure_icon_files(Path(tmp))
            saved_configs = []

            ui = BetterClipUI(
                on_paste_slot=lambda _s, _h: None,
                on_copy_slot=lambda _s: None,
                on_remove_slot=lambda _s: None,
                on_clear_history=lambda: None,
                on_toggle_pause=lambda: None,
                on_save_config=lambda cfg: (saved_configs.append(cfg) or True, ""),
                get_work_area=lambda: (0, 0, 1920, 1040),
                capture_previous_window=lambda _ig: None,
                configure_noactivate_overlay=lambda _wid: None,
                icon_png_path=png_path,
            )

            try:
                entries = [
                    ClipboardEntry(text="Short text item", copied_at=time.time()),
                    ClipboardEntry(text="Line 1\nLine 2\nLine 3\n" + ("x" * 150), copied_at=time.time() - 90),
                ]
                snippets = [
                    TextSnippet(id=f"s{i}", trigger=f"-ex{i}", replacement=f"example {i}")
                    for i in range(1, 8)
                ]
                ui.sync_state(entries, AppConfig(), paused=False, hotkey_warnings=["Slot 1: busy"], snippets=[])
                ui.show_shortcuts()
                ui.sync_state(entries, AppConfig(), paused=True, hotkey_warnings=[], snippets=snippets)
                ui.open_settings()
                ui.show_toast("Expanded -ex1 → example 1", duration_ms=100)

                # Pump Tk event cycles exercising inspector & snippet editor, then quit
                ui._root.after(100, lambda: ui._open_inspector(2, entries[1]))
                ui._root.after(150, lambda: ui._open_snippet_editor(snippets[0]))
                ui._root.after(240, ui.quit)
                ui.run_mainloop()
            finally:
                try:
                    ui._quit_on_main()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main()
