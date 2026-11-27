"""Abstract cross-platform interface for OS-specific BetterClip integrations."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from ..config import HotkeySpec
from ..history import ClipboardEntry
from ..snippets import ExpansionMatch, TextSnippet


@dataclass(frozen=True)
class TrayAction:
    """High-level actions triggered from the OS system tray / menu bar."""

    kind: str  # 'toggle_popup', 'open_shortcuts', 'paste_slot', 'toggle_pause', 'toggle_snippets_pause', 'clear_history', 'open_settings', 'toggle_startup', 'quit'
    slot_number: Optional[int] = None


@dataclass(frozen=True)
class HotkeyRegistrationResult:
    """Outcome of registering all configured global hotkeys."""

    registered: Dict[str, HotkeySpec]
    failed: Dict[str, Tuple[HotkeySpec, str]]  # action -> (spec, error message)


class PlatformBackend(ABC):
    """OS abstraction layer implemented by Windows now and macOS later."""

    def __init__(
        self,
        on_clipboard_text: Callable[[str], None],
        on_hotkey: Callable[[str], None],
        on_tray_action: Callable[[TrayAction], None],
        on_activate_existing: Optional[Callable[[], None]] = None,
        on_snippet_expanded: Optional[Callable[[ExpansionMatch], None]] = None,
    ) -> None:
        self._on_clipboard_text = on_clipboard_text
        self._on_hotkey = on_hotkey
        self._on_tray_action = on_tray_action
        self._on_activate_existing = on_activate_existing
        self._on_snippet_expanded = on_snippet_expanded

    @abstractmethod
    def acquire_single_instance(self) -> bool:
        """Ensure only one BetterClip instance runs; signal existing instance if present.

        Returns True if this process owns the lock, False if another instance is already running.
        """

    @abstractmethod
    def start(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        """Start background OS hooks (clipboard listener, hotkeys, system tray)."""

    @abstractmethod
    def stop(self) -> None:
        """Cleanly tear down hotkeys, clipboard listener, tray icon, and threads."""

    @abstractmethod
    def update_hotkeys(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        """Replace all currently registered global hotkeys live."""

    @abstractmethod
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
        """Sync tray icon appearance, tooltip, and right-click menu entries."""

    @abstractmethod
    def set_snippets(self, snippets: List[TextSnippet]) -> None:
        """Update active programmable text shortcuts watched by the OS keyboard hook."""

    @abstractmethod
    def set_snippets_enabled(self, enabled: bool) -> None:
        """Enable or pause live text shortcut expansion."""

    @abstractmethod
    def get_clipboard_text(self) -> Optional[str]:
        """Read current plain text from the OS clipboard, or None if unavailable/non-text."""

    @abstractmethod
    def set_clipboard_text(self, text: str, suppress_listener: bool = True) -> bool:
        """Write plain text to the OS clipboard."""

    @abstractmethod
    def paste_text(
        self,
        text: str,
        target_window: Optional[int] = None,
        restore_text: Optional[str] = None,
    ) -> None:
        """Load text into clipboard without reordering history and trigger OS paste."""

    @abstractmethod
    def capture_previous_window(self, ignore_hwnds: Tuple[int, ...] = ()) -> Optional[int]:
        """Return an opaque OS handle to the active user window before showing the popup."""

    @abstractmethod
    def get_work_area(self) -> Tuple[int, int, int, int]:
        """Return usable primary screen work area (left, top, right, bottom) excluding taskbar/dock."""

    @abstractmethod
    def is_startup_enabled(self) -> bool:
        """Return True if BetterClip is configured to launch automatically on OS login."""

    @abstractmethod
    def set_startup_enabled(self, enabled: bool, launch_command: str) -> bool:
        """Enable or disable automatic launch on OS login."""

    @abstractmethod
    def enable_dpi_awareness(self) -> None:
        """Enable high-DPI crisp rendering if required by the OS."""

    @abstractmethod
    def configure_noactivate_overlay(self, window_id: int) -> None:
        """Mark a toast/overlay window so showing it never steals keyboard focus."""
