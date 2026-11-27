"""End-to-end orchestration tests for BetterClipApp using a fake backend and fake UI."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from unittest import mock

from betterclip.app import BetterClipApp, build_startup_command
from betterclip.config import AppConfig, HotkeySpec
from betterclip.history import ClipboardEntry
from betterclip.platform.base import HotkeyRegistrationResult, PlatformBackend, TrayAction
from betterclip.snippets import ExpansionMatch, TextSnippet


class FakeBackend(PlatformBackend):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.clipboard_text: Optional[str] = None
        self.pasted: List[Tuple[str, Optional[int], Optional[str]]] = []
        self.registered_bindings: Dict[str, HotkeySpec] = {}
        self.fail_actions: Dict[str, str] = {}
        self.tray_updates: List[dict] = []
        self.snippets: List[TextSnippet] = []
        self.snippets_enabled: bool = True
        self.startup_enabled: bool = False
        self.stopped: bool = False

    def acquire_single_instance(self) -> bool:
        return True

    def start(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        return self.update_hotkeys(bindings)

    def stop(self) -> None:
        self.stopped = True

    def update_hotkeys(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        self.registered_bindings = dict(bindings)
        reg = {}
        fail = {}
        for action, spec in bindings.items():
            if action in self.fail_actions:
                fail[action] = (spec, self.fail_actions[action])
            else:
                reg[action] = spec
        return HotkeyRegistrationResult(registered=reg, failed=fail)

    def update_tray_state(
        self,
        entries: List[ClipboardEntry],
        slot_labels: Dict[int, str],
        toggle_label: str,
        paused: bool,
        start_with_os: bool,
        snippets_count: int = 0,
        snippets_paused: bool = False,
    ) -> None:
        self.tray_updates.append(
            {
                "texts": [e.text for e in entries],
                "slot_labels": dict(slot_labels),
                "toggle_label": toggle_label,
                "paused": paused,
                "start_with_os": start_with_os,
                "snippets_count": snippets_count,
                "snippets_paused": snippets_paused,
            }
        )

    def set_snippets(self, snippets: List[TextSnippet]) -> None:
        self.snippets = list(snippets)

    def set_snippets_enabled(self, enabled: bool) -> None:
        self.snippets_enabled = enabled

    def get_clipboard_text(self) -> Optional[str]:
        return self.clipboard_text

    def set_clipboard_text(self, text: str, suppress_listener: bool = True) -> bool:
        self.clipboard_text = text
        return True

    def paste_text(
        self,
        text: str,
        target_window: Optional[int] = None,
        restore_text: Optional[str] = None,
    ) -> None:
        self.clipboard_text = text
        self.pasted.append((text, target_window, restore_text))

    def capture_previous_window(self, ignore_hwnds: Tuple[int, ...] = ()) -> Optional[int]:
        return 777

    def get_work_area(self) -> Tuple[int, int, int, int]:
        return (0, 0, 1920, 1040)

    def is_startup_enabled(self) -> bool:
        return self.startup_enabled

    def set_startup_enabled(self, enabled: bool, launch_command: str) -> bool:
        self.startup_enabled = enabled
        return True

    def enable_dpi_awareness(self) -> None:
        return None

    def configure_noactivate_overlay(self, window_id: int) -> None:
        return None


class FakeUI:
    def __init__(self, **_kwargs) -> None:
        self.states: List[dict] = []
        self.toasts: List[str] = []
        self.toggles = 0
        self.shows = 0
        self.shortcuts_opened = 0
        self.settings_opened = 0
        self.quit_called = False

    def sync_state(
        self,
        entries,
        config,
        paused,
        hotkey_warnings=None,
        snippets=None,
        snippets_paused=None,
    ) -> None:
        self.states.append(
            {
                "texts": [e.text for e in entries],
                "slot_count": config.slot_count,
                "paused": paused,
                "warnings": list(hotkey_warnings or []),
                "snippets": list(snippets or []),
                "snippets_paused": bool(snippets_paused),
            }
        )

    def toggle_popup(self) -> None:
        self.toggles += 1

    def show_popup(self, tab: Optional[str] = None) -> None:
        self.shows += 1

    def show_shortcuts(self) -> None:
        self.shortcuts_opened += 1

    def open_settings(self) -> None:
        self.settings_opened += 1

    def show_toast(self, message: str, duration_ms: int = 1200) -> None:
        self.toasts.append(message)

    def quit(self) -> None:
        self.quit_called = True


class TestBetterClipAppOrchestration(unittest.TestCase):
    def _make_app(self, tmpdir: Path) -> Tuple[BetterClipApp, FakeBackend, FakeUI]:
        holder: List[FakeBackend] = []

        def factory(**kwargs):
            fb = FakeBackend(**kwargs)
            holder.append(fb)
            return fb

        with mock.patch("betterclip.app.create_platform_backend", side_effect=factory):
            app = BetterClipApp(
                config_path=tmpdir / "config.json",
                history_path=tmpdir / "history.json",
                snippets_path=tmpdir / "snippets.json",
            )
        ui = FakeUI()
        app._ui = ui
        return app, holder[0], ui

    def test_copy_shift_paste_preserves_slot_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, backend, ui = self._make_app(Path(tmp))

            for idx in range(1, 7):
                app._on_clipboard_text(f"clip-{idx}")

            # Slots 1..5 hold clip-6 down to clip-2
            self.assertEqual([e.text for e in app._history.entries()], ["clip-6", "clip-5", "clip-4", "clip-3", "clip-2"])

            # Press hotkey for Slot 3 -> pastes clip-4 and does NOT reorder slots!
            app._on_hotkey("slot_3")
            self.assertEqual(backend.pasted[-1], ("clip-4", None, None))
            self.assertEqual([e.text for e in app._history.entries()], ["clip-6", "clip-5", "clip-4", "clip-3", "clip-2"])
            self.assertTrue(any("Pasted Slot 3" in msg for msg in ui.toasts))

            # Tray click on Slot 2 restores previous window handle (777)
            app._on_tray_action(TrayAction("paste_slot", slot_number=2))
            self.assertEqual(backend.pasted[-1], ("clip-5", 777, None))

    def test_pause_resume_and_restore_clipboard_option(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, backend, ui = self._make_app(Path(tmp))
            app._on_clipboard_text("first")
            app._on_clipboard_text("second")

            # Pause ignores new copies
            app._on_tray_action(TrayAction("toggle_pause"))
            app._on_clipboard_text("ignored-while-paused")
            self.assertEqual([e.text for e in app._history.entries()], ["second", "first"])

            # Resume captures again
            app._on_tray_action(TrayAction("toggle_pause"))
            app._on_clipboard_text("third")
            self.assertEqual([e.text for e in app._history.entries()], ["third", "second", "first"])

            # Enable restore_clipboard_after_paste via settings save
            new_cfg = AppConfig(restore_clipboard_after_paste=True, paste_modifiers="Ctrl+Alt")
            ok, msg = app._save_config(new_cfg)
            self.assertTrue(ok, msg)

            # Pasting Slot 2 passes Slot 1 ('third') as restore_text
            app._on_hotkey("slot_2")
            self.assertEqual(backend.pasted[-1], ("second", None, "third"))

    def test_save_config_surfaces_hotkey_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, backend, ui = self._make_app(Path(tmp))
            backend.fail_actions["slot_1"] = "Already in use by another application"

            ok, msg = app._save_config(AppConfig(paste_modifiers="Ctrl+Alt"))
            self.assertFalse(ok)
            self.assertIn("Already in use", msg)
            self.assertTrue(ui.states[-1]["warnings"])

    def test_snippets_crud_pause_and_expansion_toast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, backend, ui = self._make_app(Path(tmp))

            ok, err = app._add_snippet(trigger="-ex", replacement="example")
            self.assertTrue(ok, err)
            self.assertEqual(len(backend.snippets), 1)
            self.assertEqual(backend.snippets[0].trigger, "-ex")
            self.assertEqual(backend.tray_updates[-1]["snippets_count"], 1)

            # Duplicate rejected cleanly
            ok_dup, err_dup = app._add_snippet(trigger="-EX", replacement="other")
            self.assertFalse(ok_dup)
            self.assertIn("already exists", err_dup)

            # Pause text shortcuts independently of clipboard capture
            app._on_tray_action(TrayAction("toggle_snippets_pause"))
            self.assertFalse(backend.snippets_enabled)
            app._on_tray_action(TrayAction("toggle_snippets_pause"))
            self.assertTrue(backend.snippets_enabled)

            # Open shortcuts from tray
            app._on_tray_action(TrayAction("open_shortcuts"))
            self.assertEqual(ui.shortcuts_opened, 1)

            # Expansion callback emits toast
            match = ExpansionMatch(
                snippet=backend.snippets[0],
                backspace_count=2,
                replacement="example",
            )
            app._on_snippet_expanded(match)
            self.assertTrue(any("Expanded -ex" in t for t in ui.toasts))

            # Update & delete
            sid = backend.snippets[0].id
            ok_upd, err_upd = app._update_snippet(sid, trigger="-ex", replacement="example2")
            self.assertTrue(ok_upd, err_upd)
            self.assertEqual(backend.snippets[0].replacement, "example2")
            app._delete_snippet(sid)
            self.assertEqual(backend.snippets, [])

    def test_build_startup_command_frozen_and_source(self) -> None:
        with mock.patch("sys.frozen", True, create=True), mock.patch(
            "sys.executable", r"C:\Apps\BetterClip\BetterClip.exe"
        ):
            cmd = build_startup_command()
            self.assertEqual(cmd, r'"C:\Apps\BetterClip\BetterClip.exe" --background')

        with mock.patch("sys.frozen", False, create=True):
            cmd = build_startup_command()
            self.assertIn("--background", cmd)


if __name__ == "__main__":
    unittest.main()
