"""Unit and smoke tests for the native Windows backend."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from betterclip.config import AppConfig, parse_hotkey
from betterclip.platform.windows import (
    INPUT,
    KBDLLHOOKSTRUCT,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    NOTIFYICONDATAW,
    hotkey_spec_to_win32,
)
from betterclip.snippets import ExpansionMatch, TextSnippet


class TestWindowsMapping(unittest.TestCase):
    def test_hotkey_spec_to_win32(self) -> None:
        mods, vk = hotkey_spec_to_win32(parse_hotkey("Ctrl+Alt+Shift+1"))
        self.assertEqual(mods, MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT)
        self.assertEqual(vk, ord("1"))

        mods2, vk2 = hotkey_spec_to_win32(parse_hotkey("Ctrl+Alt+Shift+V"))
        self.assertEqual(mods2, MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT)
        self.assertEqual(vk2, ord("V"))

        mods3, vk3 = hotkey_spec_to_win32(parse_hotkey("Win+Numpad5"))
        self.assertEqual(mods3, MOD_WIN | MOD_NOREPEAT)
        self.assertEqual(vk3, 0x65)

        mods4, vk4 = hotkey_spec_to_win32(parse_hotkey("Alt+F12"))
        self.assertEqual(mods4, MOD_ALT | MOD_NOREPEAT)
        self.assertEqual(vk4, 0x7B)

    @unittest.skipUnless(sys.platform == "win32", "Win32 LLP64 ABI struct sizes only apply on Windows")
    def test_win32_struct_sizes_match_abi(self) -> None:
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(INPUT), 40)
            self.assertEqual(ctypes.sizeof(NOTIFYICONDATAW), 952)
            self.assertEqual(ctypes.sizeof(KBDLLHOOKSTRUCT), 24)
        else:
            self.assertEqual(ctypes.sizeof(INPUT), 28)
            self.assertEqual(ctypes.sizeof(NOTIFYICONDATAW), 936)
            self.assertEqual(ctypes.sizeof(KBDLLHOOKSTRUCT), 20)


@unittest.skipUnless(sys.platform == "win32", "Windows-only tests")
class TestWindowsBackendLogicAndSmoke(unittest.TestCase):
    def test_self_change_suppression_ignores_own_clipboard_write(self) -> None:
        from betterclip.platform.windows import WindowsBackend

        captured = []
        backend = WindowsBackend(
            on_clipboard_text=captured.append,
            on_hotkey=lambda _a: None,
            on_tray_action=lambda _a: None,
        )

        # Simulate suppressed sequence number matching incoming WM_CLIPBOARDUPDATE
        backend._suppressed_seq = 42
        with mock.patch.object(backend._api.user32, "GetClipboardSequenceNumber", return_value=42), mock.patch.object(
            backend, "get_clipboard_text", return_value="Slot 3 text"
        ):
            backend._handle_clipboard_update()
        self.assertEqual(captured, [])

        # Simulate suppressed text within window even if seq shifted
        backend._suppressed_seq = None
        backend._suppressed_text = "Slot 3 text"
        backend._suppress_until = time.monotonic() + 1.0
        with mock.patch.object(backend._api.user32, "GetClipboardSequenceNumber", return_value=43), mock.patch.object(
            backend, "get_clipboard_text", return_value="Slot 3 text"
        ):
            backend._handle_clipboard_update()
        self.assertEqual(captured, [])

        # A genuinely new user copy IS delivered
        with mock.patch.object(backend._api.user32, "GetClipboardSequenceNumber", return_value=44), mock.patch.object(
            backend, "get_clipboard_text", return_value="Brand new copy"
        ):
            backend._handle_clipboard_update()
        self.assertEqual(captured, ["Brand new copy"])

    def test_hotkey_registration_handles_conflicts(self) -> None:
        from betterclip.platform.windows import WindowsBackend

        backend = WindowsBackend(
            on_clipboard_text=lambda _t: None,
            on_hotkey=lambda _a: None,
            on_tray_action=lambda _a: None,
        )
        backend._hwnd = 12345

        calls = []

        def fake_register(_hwnd, _id, _mods, vk):
            calls.append(vk)
            if vk == ord("2"):
                ctypes.set_last_error(1409)  # ERROR_HOTKEY_ALREADY_REGISTERED
                return 0
            return 1

        with mock.patch.object(backend._api.user32, "RegisterHotKey", side_effect=fake_register), mock.patch.object(
            backend._api.user32, "UnregisterHotKey", return_value=1
        ):
            res = backend._apply_hotkeys_on_loop(AppConfig().all_hotkey_bindings())

        self.assertEqual(len(res.registered), 5)
        self.assertIn("slot_2", res.failed)
        self.assertIn("Already in use", res.failed["slot_2"][1])

    def test_execute_expansion_uses_unicode_for_short_and_clipboard_for_multiline(self) -> None:
        from betterclip.platform.windows import WindowsBackend

        expanded_cb = []
        backend = WindowsBackend(
            on_clipboard_text=lambda _t: None,
            on_hotkey=lambda _a: None,
            on_tray_action=lambda _a: None,
            on_snippet_expanded=expanded_cb.append,
        )

        # Short single-line expansion uses direct KEYEVENTF_UNICODE without touching clipboard
        short_match = ExpansionMatch(
            snippet=TextSnippet(id="1", trigger="-ex", replacement="example"),
            backspace_count=2,
            replacement="example",
            append_space=False,
        )
        with mock.patch.object(backend, "_send_backspaces") as mock_bs, mock.patch.object(
            backend, "_send_unicode_text"
        ) as mock_uni, mock.patch.object(backend, "set_clipboard_text") as mock_clip:
            backend._execute_expansion(short_match)
            mock_bs.assert_called_once_with(2)
            mock_uni.assert_called_once_with("example")
            mock_clip.assert_not_called()

        # Multi-line expansion uses suppressed clipboard paste + restores previous clipboard
        multi_match = ExpansionMatch(
            snippet=TextSnippet(id="2", trigger="-sig", replacement="Best,\nJoe"),
            backspace_count=3,
            replacement="Best,\nJoe",
            append_space=False,
        )
        with mock.patch.object(backend, "_send_backspaces") as mock_bs, mock.patch.object(
            backend, "get_clipboard_text", return_value="original clip"
        ), mock.patch.object(backend, "set_clipboard_text", return_value=True) as mock_clip, mock.patch.object(
            backend, "_send_ctrl_v"
        ) as mock_paste:
            backend._execute_expansion(multi_match)
            mock_bs.assert_called_once_with(3)
            mock_clip.assert_called_once_with("Best,\nJoe", suppress_listener=True)
            mock_paste.assert_called_once()
            if backend._restore_timer is not None:
                backend._restore_timer.cancel()

        self.assertEqual(len(expanded_cb), 2)

    def test_start_message_loop_work_area_and_stop(self) -> None:
        from betterclip.platform.windows import WindowsBackend

        backend = WindowsBackend(
            on_clipboard_text=lambda _t: None,
            on_hotkey=lambda _a: None,
            on_tray_action=lambda _a: None,
        )
        cfg = AppConfig()
        try:
            res = backend.start(cfg.all_hotkey_bindings())
            self.assertEqual(len(res.registered) + len(res.failed), 6)

            # In an interactive desktop session all 6 hotkeys succeed; in a restricted
            # sandbox Windows returns ERROR_ACCESS_DENIED (5) for RegisterHotKey.
            non_sandbox_failures = {
                k: v for k, v in res.failed.items() if "Access denied" not in v[1]
            }
            self.assertEqual(
                non_sandbox_failures,
                {},
                f"Unexpected hotkey registration failures: {non_sandbox_failures}",
            )

            left, top, right, bottom = backend.get_work_area()
            self.assertGreater(right, left)
            self.assertGreater(bottom, top)

            # Live rebind completes cleanly without raising
            res2 = backend.update_hotkeys(AppConfig(use_numpad=True).all_hotkey_bindings())
            self.assertEqual(len(res2.registered) + len(res2.failed), 6)
        finally:
            backend.stop()

    def test_start_betterclip_bat_crlf_and_resolution(self) -> None:
        bat_path = Path(__file__).resolve().parent.parent / "start_betterclip.bat"
        raw = bat_path.read_bytes()
        # Verify Windows CRLF line endings (cmd.exe breaks goto/labels on LF-only files)
        self.assertGreater(raw.count(b"\r\n"), 5)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))

        # Dry-run the actual batch script logic by substituting `start` with `echo`
        test_bat = bat_path.with_name(".test_launcher_check.bat")
        try:
            test_bat.write_bytes(raw.replace(b'start "" ', b"echo LAUNCH: "))
            res = subprocess.run(["cmd", "/c", str(test_bat)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("pythonw.exe", res.stdout.lower())
            self.assertIn("run_betterclip.pyw", res.stdout)
            self.assertIn("--show", res.stdout)
        finally:
            if test_bat.exists():
                test_bat.unlink()

        # Also verify packaging scripts have OS-appropriate line endings
        root = Path(__file__).resolve().parent.parent
        for win_file in ("packaging/windows/build_windows.bat", "packaging/windows/BetterClip.iss"):
            data = (root / win_file).read_bytes()
            self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), f"{win_file} must use CRLF")
        mac_sh = (root / "packaging/macos/build_macos.sh").read_bytes()
        self.assertEqual(mac_sh.count(b"\r\n"), 0, "build_macos.sh must use Unix LF")


if __name__ == "__main__":
    unittest.main()
