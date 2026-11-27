"""Native macOS platform backend for BetterClip (Cocoa + Quartz via PyObjC).

Provides feature parity with the Windows backend:
- Single-instance lock via advisory file lock (fcntl.flock)
- Clipboard monitoring via NSPasteboard.changeCount() with self-write suppression
- Global hotkeys + live text shortcut expansion via Quartz CGEventTapCreate
- Hybrid expansion insertion (CGEventKeyboardSetUnicodeString for short single-line
  text; suppressed Cmd+V + clipboard restore for long/multi-line text and slot pastes)
- Native macOS menu bar status item via NSStatusBar (dispatched safely to main thread)
- Login startup integration via ~/Library/LaunchAgents/com.betterclip.app.plist
"""

from __future__ import annotations

import logging
import os
import plistlib
import shlex
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .. import APP_NAME
from ..config import HotkeySpec, get_data_dir
from ..history import ClipboardEntry
from ..icon import encode_png, render_icon_rgba
from ..snippets import ExpansionMatch, SnippetExpander, TextSnippet
from .base import HotkeyRegistrationResult, PlatformBackend, TrayAction

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# macOS virtual keycodes & CGEvent flag masks (pure data, testable on any OS)
# ---------------------------------------------------------------------------
MAC_FLAG_SHIFT = 1 << 17      # kCGEventFlagMaskShift
MAC_FLAG_CONTROL = 1 << 18    # kCGEventFlagMaskControl
MAC_FLAG_ALTERNATE = 1 << 19  # kCGEventFlagMaskAlternate (Option)
MAC_FLAG_COMMAND = 1 << 20    # kCGEventFlagMaskCommand

MAC_RELEVANT_MOD_MASK = MAC_FLAG_SHIFT | MAC_FLAG_CONTROL | MAC_FLAG_ALTERNATE | MAC_FLAG_COMMAND

MODIFIER_TO_MAC: Dict[str, int] = {
    "shift": MAC_FLAG_SHIFT,
    "ctrl": MAC_FLAG_CONTROL,
    "alt": MAC_FLAG_ALTERNATE,
    "meta": MAC_FLAG_COMMAND,
}

KEY_TO_MAC_KEYCODE: Dict[str, int] = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05,
    "z": 0x06, "x": 0x07, "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C,
    "w": 0x0D, "e": 0x0E, "r": 0x0F, "y": 0x10, "t": 0x11,
    "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17,
    "9": 0x19, "7": 0x1A, "8": 0x1C, "0": 0x1D,
    "o": 0x1F, "u": 0x20, "i": 0x22, "p": 0x23, "l": 0x25, "j": 0x26,
    "k": 0x28, "n": 0x2D, "m": 0x2E, "grave": 0x32,
    "enter": 0x24, "tab": 0x30, "space": 0x31, "escape": 0x35,
    "delete": 0x75, "home": 0x73, "end": 0x77, "pageup": 0x74, "pagedown": 0x79,
    "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
    "numpad0": 0x52, "numpad1": 0x53, "numpad2": 0x54, "numpad3": 0x55,
    "numpad4": 0x56, "numpad5": 0x57, "numpad6": 0x58, "numpad7": 0x59,
    "numpad8": 0x5B, "numpad9": 0x5C,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61,
    "f7": 0x62, "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F,
}

MAC_KEYCODE_BACKSPACE = 0x33
MAC_KEYCODE_V = 0x09
MAC_RESET_KEYCODES = frozenset({0x35, 0x73, 0x74, 0x75, 0x77, 0x79, 0x7B, 0x7C, 0x7D, 0x7E})
MAC_DELIMITER_KEYCODES = {0x31: " ", 0x30: "\t", 0x24: "\n"}

# Distinct magic marker stamped onto BetterClip's synthetic CGEvents so our tap ignores them
BETTERCLIP_EVENT_TAG = 0x42434C50  # 'BCLP'
LAUNCH_AGENT_LABEL = "com.betterclip.app"


def hotkey_spec_to_macos(spec: HotkeySpec) -> Tuple[int, int]:
    """Convert a normalized HotkeySpec into macOS (cg_flags, keycode)."""
    flags = 0
    for mod in spec.modifiers:
        if mod not in MODIFIER_TO_MAC:
            raise ValueError(f"Unsupported macOS modifier: {mod!r}")
        flags |= MODIFIER_TO_MAC[mod]

    key = spec.key.lower()
    if key not in KEY_TO_MAC_KEYCODE:
        raise ValueError(f"Unsupported macOS key: {key!r}")
    return flags, KEY_TO_MAC_KEYCODE[key]


def build_launch_agent_plist(launch_command: str, label: str = LAUNCH_AGENT_LABEL) -> bytes:
    """Build an XML LaunchAgent plist for macOS login startup."""
    args = shlex.split(launch_command)
    payload = {
        "Label": label,
        "ProgramArguments": args,
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Interactive",
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML)


def get_launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


class MacOSBackend(PlatformBackend):
    """Native macOS implementation using PyObjC (AppKit + Quartz)."""

    def __init__(
        self,
        on_clipboard_text: Callable[[str], None],
        on_hotkey: Callable[[str], None],
        on_tray_action: Callable[[TrayAction], None],
        on_activate_existing: Optional[Callable[[], None]] = None,
        on_snippet_expanded: Optional[Callable[[ExpansionMatch], None]] = None,
    ) -> None:
        super().__init__(
            on_clipboard_text=on_clipboard_text,
            on_hotkey=on_hotkey,
            on_tray_action=on_tray_action,
            on_activate_existing=on_activate_existing,
            on_snippet_expanded=on_snippet_expanded,
        )
        self._lock_file = None
        self._stop_event = threading.Event()
        self._clip_thread: Optional[threading.Thread] = None
        self._tap_thread: Optional[threading.Thread] = None
        self._tap_runloop = None
        self._event_tap = None
        self._tap_ready = threading.Event()
        self._tap_accessible = True

        self._bindings_lock = threading.Lock()
        self._hotkey_map: Dict[Tuple[int, int], str] = {}

        self._suppress_lock = threading.Lock()
        self._suppressed_change_count: Optional[int] = None
        self._suppressed_text: Optional[str] = None
        self._suppress_until: float = 0.0

        self._paste_lock = threading.Lock()
        self._restore_timer: Optional[threading.Timer] = None
        self._restore_gen = 0

        self._expander = SnippetExpander()
        self._last_front_pid: Optional[int] = None

        # Menu bar status item state (touched only on main Cocoa thread)
        self._tray_lock = threading.Lock()
        self._tray_state: dict = {
            "entries": [],
            "slot_labels": {},
            "toggle_label": "Cmd+Option+Shift+V",
            "paused": False,
            "start_with_os": False,
            "snippets_count": 0,
            "snippets_paused": False,
        }
        self._status_item = None
        self._status_delegate = None

    # ------------------------------------------------------------------
    # Single instance & DPI
    # ------------------------------------------------------------------
    def acquire_single_instance(self) -> bool:
        try:
            import fcntl

            lock_path = get_data_dir() / ".instance.lock"
            fh = open(lock_path, "w", encoding="utf-8")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                fh.close()
                return False
            fh.write(str(os.getpid()))
            fh.flush()
            self._lock_file = fh
            return True
        except Exception as exc:
            logger.warning("Could not acquire macOS instance lock: %s", exc)
            return True

    def enable_dpi_awareness(self) -> None:
        # Cocoa / Tk on macOS uses native Retina scaling automatically via Info.plist
        return None

    def configure_noactivate_overlay(self, window_id: int) -> None:
        return None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        self._stop_event.clear()
        self._prompt_accessibility_if_needed()

        self._init_status_bar_on_main()

        self._clip_thread = threading.Thread(
            target=self._clipboard_poll_loop,
            name="BetterClipMacClipboard",
            daemon=True,
        )
        self._clip_thread.start()

        self._tap_ready.clear()
        self._tap_thread = threading.Thread(
            target=self._run_event_tap,
            name="BetterClipMacEventTap",
            daemon=True,
        )
        self._tap_thread.start()
        self._tap_ready.wait(timeout=5.0)

        return self.update_hotkeys(bindings)

    def stop(self) -> None:
        self._stop_event.set()
        with self._paste_lock:
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None

        if self._tap_runloop is not None:
            try:
                import Quartz

                Quartz.CFRunLoopStop(self._tap_runloop)
            except Exception:
                pass
        if self._tap_thread and self._tap_thread.is_alive():
            self._tap_thread.join(timeout=2.0)
        if self._clip_thread and self._clip_thread.is_alive():
            self._clip_thread.join(timeout=2.0)

        self._remove_status_bar_on_main()

        if self._lock_file is not None:
            try:
                self._lock_file.close()
            except Exception:
                pass
            self._lock_file = None

    def _prompt_accessibility_if_needed(self) -> None:
        try:
            from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

            trusted = bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True}))
            self._tap_accessible = trusted
            if not trusted:
                logger.warning(
                    "Accessibility permission is required for global hotkeys and text shortcuts on macOS."
                )
        except Exception as exc:
            logger.debug("Could not query macOS Accessibility trust: %s", exc)

    # ------------------------------------------------------------------
    # Global hotkeys & CGEventTap
    # ------------------------------------------------------------------
    def update_hotkeys(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        registered: Dict[str, HotkeySpec] = {}
        failed: Dict[str, Tuple[HotkeySpec, str]] = {}
        new_map: Dict[Tuple[int, int], str] = {}

        if not self._tap_accessible or self._event_tap is None:
            reason = "Grant Accessibility permission in System Settings → Privacy & Security → Accessibility"
            for action, spec in bindings.items():
                failed[action] = (spec, reason)
            return HotkeyRegistrationResult(registered={}, failed=failed)

        for action, spec in bindings.items():
            try:
                flags, keycode = hotkey_spec_to_macos(spec)
            except ValueError as exc:
                failed[action] = (spec, str(exc))
                continue
            new_map[(flags, keycode)] = action
            registered[action] = spec

        with self._bindings_lock:
            self._hotkey_map = new_map
        return HotkeyRegistrationResult(registered=registered, failed=failed)

    def _run_event_tap(self) -> None:
        try:
            import Quartz

            mask = (
                (1 << Quartz.kCGEventKeyDown)
                | (1 << Quartz.kCGEventLeftMouseDown)
                | (1 << Quartz.kCGEventRightMouseDown)
            )
            tap = Quartz.CGEventTapCreate(
                Quartz.kCGHIDEventTap,
                Quartz.kCGHeadInsertEventTap,
                Quartz.kCGEventTapOptionDefault,
                mask,
                self._event_tap_callback,
                None,
            )
            if not tap:
                self._tap_accessible = False
                self._tap_ready.set()
                return

            self._event_tap = tap
            self._tap_accessible = True
            source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            self._tap_runloop = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(self._tap_runloop, source, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(tap, True)
            self._tap_ready.set()
            Quartz.CFRunLoopRun()
        except Exception as exc:
            logger.warning("macOS CGEventTap failed to start: %s", exc)
            self._tap_accessible = False
            self._tap_ready.set()

    def _frontmost_pid(self) -> Optional[int]:
        try:
            from AppKit import NSWorkspace

            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            return int(app.processIdentifier()) if app is not None else None
        except Exception:
            return None

    def _event_tap_callback(self, _proxy, event_type, event, _refcon):
        try:
            import Quartz

            if event_type in (
                Quartz.kCGEventTapDisabledByTimeout,
                Quartz.kCGEventTapDisabledByUserInput,
            ):
                if self._event_tap is not None:
                    Quartz.CGEventTapEnable(self._event_tap, True)
                return event

            if event_type in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventRightMouseDown):
                self._expander.reset()
                return event

            if event_type != Quartz.kCGEventKeyDown:
                return event

            # Ignore BetterClip's own synthetic keyboard events
            if Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData) == BETTERCLIP_EVENT_TAG:
                return event

            keycode = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
            flags = int(Quartz.CGEventGetFlags(event)) & MAC_RELEVANT_MOD_MASK

            # 1. Check global paste / toggle hotkeys first
            with self._bindings_lock:
                action = self._hotkey_map.get((flags, keycode))
            if action is not None:
                self._expander.reset()
                threading.Thread(target=self._on_hotkey, args=(action,), daemon=True).start()
                return None  # Consume hotkey

            # 2. Live text shortcut expansion
            if not self._expander.has_active_snippets():
                return event

            front_pid = self._frontmost_pid()
            if front_pid != self._last_front_pid:
                self._last_front_pid = front_pid
                self._expander.reset()
            if front_pid == os.getpid():
                return event

            if flags & (MAC_FLAG_COMMAND | MAC_FLAG_CONTROL):
                self._expander.reset()
                return event

            if keycode == MAC_KEYCODE_BACKSPACE:
                self._expander.on_backspace()
                return event

            if keycode in MAC_RESET_KEYCODES:
                self._expander.reset()
                return event

            if keycode in MAC_DELIMITER_KEYCODES:
                ch = MAC_DELIMITER_KEYCODES[keycode]
            else:
                length, chars = Quartz.CGEventKeyboardGetUnicodeString(event, 4, None, None)
                ch = chars[0] if (length == 1 and chars) else None

            if ch:
                match = self._expander.on_char(ch)
                if match is not None:
                    threading.Thread(
                        target=self._execute_expansion,
                        args=(match,),
                        name="BetterClipMacExpandWorker",
                        daemon=True,
                    ).start()
                    return None  # Swallow final trigger key or delimiter
        except Exception:
            logger.exception("Error inside macOS CGEventTap callback")
        return event

    # ------------------------------------------------------------------
    # Clipboard access & polling
    # ------------------------------------------------------------------
    def _clipboard_poll_loop(self) -> None:
        try:
            from AppKit import NSPasteboard

            pb = NSPasteboard.generalPasteboard()
            last_count = int(pb.changeCount())
        except Exception as exc:
            logger.warning("macOS NSPasteboard unavailable: %s", exc)
            return

        while not self._stop_event.wait(0.2):
            try:
                count = int(pb.changeCount())
                if count == last_count:
                    continue
                last_count = count

                with self._suppress_lock:
                    if self._suppressed_change_count == count:
                        self._suppressed_change_count = None
                        continue

                text = self.get_clipboard_text()
                if not text:
                    continue

                now = time.monotonic()
                with self._suppress_lock:
                    if now <= self._suppress_until and self._suppressed_text == text:
                        continue

                self._on_clipboard_text(text)
            except Exception:
                logger.exception("Error polling macOS pasteboard")

    def get_clipboard_text(self) -> Optional[str]:
        try:
            from AppKit import NSPasteboard, NSPasteboardTypeString

            pb = NSPasteboard.generalPasteboard()
            val = pb.stringForType_(NSPasteboardTypeString)
            return str(val) if val else None
        except Exception:
            return None

    def set_clipboard_text(self, text: str, suppress_listener: bool = True) -> bool:
        try:
            from AppKit import NSPasteboard, NSPasteboardTypeString

            pb = NSPasteboard.generalPasteboard()
            if suppress_listener:
                with self._suppress_lock:
                    self._suppressed_text = text
                    self._suppress_until = time.monotonic() + 0.75
            pb.clearContents()
            ok = bool(pb.setString_forType_(text, NSPasteboardTypeString))
            if ok and suppress_listener:
                with self._suppress_lock:
                    self._suppressed_change_count = int(pb.changeCount())
            return ok
        except Exception as exc:
            logger.warning("Failed writing macOS pasteboard: %s", exc)
            return False

    # ------------------------------------------------------------------
    # Paste & text expansion via Quartz CGEventPost
    # ------------------------------------------------------------------
    def paste_text(
        self,
        text: str,
        target_window: Optional[int] = None,
        restore_text: Optional[str] = None,
    ) -> None:
        threading.Thread(
            target=self._execute_paste,
            args=(text, target_window, restore_text),
            name="BetterClipMacPasteWorker",
            daemon=True,
        ).start()

    def _activate_pid(self, pid: int) -> None:
        try:
            from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
            if app is not None:
                app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
                time.sleep(0.08)
        except Exception:
            pass

    def _post_cmd_v(self) -> None:
        import Quartz

        src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        down = Quartz.CGEventCreateKeyboardEvent(src, MAC_KEYCODE_V, True)
        up = Quartz.CGEventCreateKeyboardEvent(src, MAC_KEYCODE_V, False)
        Quartz.CGEventSetFlags(down, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventSetFlags(up, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventSetIntegerValueField(down, Quartz.kCGEventSourceUserData, BETTERCLIP_EVENT_TAG)
        Quartz.CGEventSetIntegerValueField(up, Quartz.kCGEventSourceUserData, BETTERCLIP_EVENT_TAG)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)

    def _post_backspaces(self, count: int) -> None:
        if count <= 0:
            return
        import Quartz

        src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        for _ in range(count):
            down = Quartz.CGEventCreateKeyboardEvent(src, MAC_KEYCODE_BACKSPACE, True)
            up = Quartz.CGEventCreateKeyboardEvent(src, MAC_KEYCODE_BACKSPACE, False)
            Quartz.CGEventSetFlags(down, 0)
            Quartz.CGEventSetFlags(up, 0)
            Quartz.CGEventSetIntegerValueField(down, Quartz.kCGEventSourceUserData, BETTERCLIP_EVENT_TAG)
            Quartz.CGEventSetIntegerValueField(up, Quartz.kCGEventSourceUserData, BETTERCLIP_EVENT_TAG)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)

    def _post_unicode_text(self, text: str) -> None:
        if not text:
            return
        import Quartz

        src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        # Send in chunks of up to 20 UTF-16 code units (Apple CGEvent limit)
        for idx in range(0, len(text), 20):
            chunk = text[idx : idx + 20]
            down = Quartz.CGEventCreateKeyboardEvent(src, 0, True)
            up = Quartz.CGEventCreateKeyboardEvent(src, 0, False)
            Quartz.CGEventKeyboardSetUnicodeString(down, len(chunk), chunk)
            Quartz.CGEventKeyboardSetUnicodeString(up, len(chunk), chunk)
            Quartz.CGEventSetFlags(down, 0)
            Quartz.CGEventSetFlags(up, 0)
            Quartz.CGEventSetIntegerValueField(down, Quartz.kCGEventSourceUserData, BETTERCLIP_EVENT_TAG)
            Quartz.CGEventSetIntegerValueField(up, Quartz.kCGEventSourceUserData, BETTERCLIP_EVENT_TAG)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)

    def _execute_paste(
        self,
        text: str,
        target_window: Optional[int],
        restore_text: Optional[str],
    ) -> None:
        with self._paste_lock:
            self._restore_gen += 1
            current_gen = self._restore_gen
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None

            if target_window:
                self._activate_pid(target_window)

            if not self.set_clipboard_text(text, suppress_listener=True):
                return
            time.sleep(0.02)
            self._post_cmd_v()

            if restore_text is not None and restore_text != text:
                timer = threading.Timer(
                    0.35,
                    self._restore_clipboard_if_current,
                    args=(current_gen, restore_text),
                )
                timer.daemon = True
                self._restore_timer = timer
                timer.start()

    def _restore_clipboard_if_current(self, gen: int, text: str) -> None:
        with self._paste_lock:
            if gen != self._restore_gen:
                return
            self.set_clipboard_text(text, suppress_listener=True)

    def _execute_expansion(self, match: ExpansionMatch) -> None:
        with self._paste_lock:
            self._restore_gen += 1
            current_gen = self._restore_gen
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None

            if match.backspace_count > 0:
                self._post_backspaces(match.backspace_count)
                time.sleep(0.015)

            final_text = match.replacement + (" " if match.append_space else "")
            use_unicode = (
                len(final_text) <= 80
                and "\n" not in final_text
                and "\r" not in final_text
                and "\t" not in final_text
            )
            if use_unicode:
                self._post_unicode_text(final_text)
            else:
                prev_text = self.get_clipboard_text()
                if self.set_clipboard_text(final_text, suppress_listener=True):
                    time.sleep(0.02)
                    self._post_cmd_v()
                    if prev_text is not None and prev_text != final_text:
                        timer = threading.Timer(
                            0.35,
                            self._restore_clipboard_if_current,
                            args=(current_gen, prev_text),
                        )
                        timer.daemon = True
                        self._restore_timer = timer
                        timer.start()

        if self._on_snippet_expanded is not None:
            try:
                self._on_snippet_expanded(match)
            except Exception:
                logger.exception("Error in on_snippet_expanded callback")

    # ------------------------------------------------------------------
    # Menu bar icon (NSStatusBar)
    # ------------------------------------------------------------------
    def _init_status_bar_on_main(self) -> None:
        try:
            from AppKit import (
                NSData,
                NSImage,
                NSMenu,
                NSMenuItem,
                NSObject,
                NSStatusBar,
                NSVariableStatusItemLength,
            )
            import objc

            backend = self

            class _BetterClipMenuDelegate(NSObject):
                @objc.IBAction
                def onAction_(self, sender):
                    tag = int(sender.tag())
                    if tag == 1001:
                        backend._on_tray_action(TrayAction("toggle_popup"))
                    elif tag == 1007:
                        backend._on_tray_action(TrayAction("open_shortcuts"))
                    elif tag == 1002:
                        backend._on_tray_action(TrayAction("toggle_pause"))
                    elif tag == 1008:
                        backend._on_tray_action(TrayAction("toggle_snippets_pause"))
                    elif tag == 1003:
                        backend._on_tray_action(TrayAction("clear_history"))
                    elif tag == 1004:
                        backend._on_tray_action(TrayAction("open_settings"))
                    elif tag == 1005:
                        backend._on_tray_action(TrayAction("toggle_startup"))
                    elif tag == 1006:
                        backend._on_tray_action(TrayAction("quit"))
                    elif 2001 <= tag <= 2009:
                        backend._on_tray_action(TrayAction("paste_slot", slot_number=tag - 2000))

                def refreshMenu_(self, _obj):
                    backend._rebuild_status_menu_on_main()

            self._status_delegate = _BetterClipMenuDelegate.alloc().init()
            self._status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(
                NSVariableStatusItemLength
            )
            png_bytes = encode_png(18, 18, render_icon_rgba(18, paused=False))
            ns_data = NSData.dataWithBytes_length_(png_bytes, len(png_bytes))
            img = NSImage.alloc().initWithData_(ns_data)
            if img is not None:
                img.setSize_((18, 18))
                self._status_item.button().setImage_(img)
            else:
                self._status_item.button().setTitle_("BC")
            self._rebuild_status_menu_on_main()
        except Exception as exc:
            logger.warning("Could not initialize macOS NSStatusBar item: %s", exc)

    def _rebuild_status_menu_on_main(self) -> None:
        if self._status_item is None or self._status_delegate is None:
            return
        try:
            from AppKit import NSControlStateValueOff, NSControlStateValueOn, NSMenu, NSMenuItem

            with self._tray_lock:
                st = dict(self._tray_state)

            menu = NSMenu.alloc().init()
            menu.setAutoenablesItems_(False)

            def _add(title: str, tag: int, enabled: bool = True, checked: bool = False) -> None:
                item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "onAction:", "")
                item.setTarget_(self._status_delegate)
                item.setTag_(tag)
                item.setEnabled_(enabled)
                if checked:
                    item.setState_(NSControlStateValueOn)
                else:
                    item.setState_(NSControlStateValueOff)
                menu.addItem_(item)

            _add(f"Open {APP_NAME} ({st['toggle_label']})", 1001)
            sc = st["snippets_count"]
            _add(f"Text Shortcuts… ({sc})" if sc else "Text Shortcuts…", 1007)
            menu.addItem_(NSMenuItem.separatorItem())

            entries: List[ClipboardEntry] = st["entries"]
            slot_labels: Dict[int, str] = st["slot_labels"]
            max_slots = max(len(slot_labels), len(entries), 1)
            for slot_num in range(1, max_slots + 1):
                if slot_num <= len(entries):
                    preview = entries[slot_num - 1].single_line_preview(max_chars=36)
                    _add(f"{slot_num}. {preview}", 2000 + slot_num, enabled=True)
                else:
                    _add(f"{slot_num}. (empty)", 2000 + slot_num, enabled=False)

            menu.addItem_(NSMenuItem.separatorItem())
            _add("Pause Clipboard Capture", 1002, checked=bool(st["paused"]))
            _add("Pause Text Shortcuts", 1008, checked=bool(st["snippets_paused"]))
            _add("Clear History", 1003, enabled=bool(entries))
            _add("Settings…", 1004)
            _add("Start at Login", 1005, checked=bool(st["start_with_os"]))
            menu.addItem_(NSMenuItem.separatorItem())
            _add(f"Quit {APP_NAME}", 1006)

            self._status_item.setMenu_(menu)
        except Exception as exc:
            logger.debug("Could not refresh macOS status menu: %s", exc)

    def _remove_status_bar_on_main(self) -> None:
        if self._status_item is None:
            return
        try:
            from AppKit import NSStatusBar

            NSStatusBar.systemStatusBar().removeStatusItem_(self._status_item)
        except Exception:
            pass
        self._status_item = None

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
        with self._tray_lock:
            self._tray_state = {
                "entries": list(entries),
                "slot_labels": dict(slot_labels),
                "toggle_label": toggle_label,
                "paused": paused,
                "start_with_os": start_with_os,
                "snippets_count": snippets_count,
                "snippets_paused": snippets_paused,
            }
        if self._status_delegate is not None:
            try:
                self._status_delegate.performSelectorOnMainThread_withObject_waitUntilDone_(
                    "refreshMenu:", None, False
                )
            except Exception:
                pass

    def set_snippets(self, snippets: List[TextSnippet]) -> None:
        self._expander.set_snippets(snippets)

    def set_snippets_enabled(self, enabled: bool) -> None:
        self._expander.set_enabled(enabled)

    # ------------------------------------------------------------------
    # Focus, work area & LaunchAgent startup
    # ------------------------------------------------------------------
    def capture_previous_window(self, ignore_hwnds: Tuple[int, ...] = ()) -> Optional[int]:
        pid = self._frontmost_pid()
        if pid is not None and pid != os.getpid():
            return pid
        return None

    def get_work_area(self) -> Tuple[int, int, int, int]:
        try:
            from AppKit import NSScreen

            screen = NSScreen.mainScreen()
            if screen is not None:
                frame = screen.frame()
                vis = screen.visibleFrame()
                # Convert Cocoa bottom-left coordinates to Tk top-left coordinates
                left = int(vis.origin.x)
                top = int(frame.size.height - (vis.origin.y + vis.size.height))
                right = int(vis.origin.x + vis.size.width)
                bottom = int(frame.size.height - vis.origin.y)
                return (left, top, right, bottom)
        except Exception:
            pass
        return (0, 25, 1440, 875)

    def is_startup_enabled(self) -> bool:
        return get_launch_agent_path().exists()

    def set_startup_enabled(self, enabled: bool, launch_command: str) -> bool:
        plist_path = get_launch_agent_path()
        try:
            if enabled:
                plist_path.parent.mkdir(parents=True, exist_ok=True)
                plist_path.write_bytes(build_launch_agent_plist(launch_command))
            elif plist_path.exists():
                plist_path.unlink()
            return True
        except OSError as exc:
            logger.warning("Could not update macOS LaunchAgent: %s", exc)
            return False
