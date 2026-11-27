"""Platform backend factory."""

from __future__ import annotations

import sys
from typing import Callable, Optional

from ..snippets import ExpansionMatch
from .base import HotkeyRegistrationResult, PlatformBackend, TrayAction


def create_platform_backend(
    on_clipboard_text: Callable[[str], None],
    on_hotkey: Callable[[str], None],
    on_tray_action: Callable[[TrayAction], None],
    on_activate_existing: Optional[Callable[[], None]] = None,
    on_snippet_expanded: Optional[Callable[[ExpansionMatch], None]] = None,
) -> PlatformBackend:
    """Instantiate the native PlatformBackend for the current operating system."""
    if sys.platform == "win32":
        from .windows import WindowsBackend

        return WindowsBackend(
            on_clipboard_text=on_clipboard_text,
            on_hotkey=on_hotkey,
            on_tray_action=on_tray_action,
            on_activate_existing=on_activate_existing,
            on_snippet_expanded=on_snippet_expanded,
        )
    if sys.platform == "darwin":
        from .macos import MacOSBackend

        return MacOSBackend(
            on_clipboard_text=on_clipboard_text,
            on_hotkey=on_hotkey,
            on_tray_action=on_tray_action,
            on_activate_existing=on_activate_existing,
            on_snippet_expanded=on_snippet_expanded,
        )
    raise NotImplementedError(
        f"BetterClip does not yet support platform {sys.platform!r}. "
        "Windows is currently supported, with macOS planned next."
    )


__all__ = [
    "HotkeyRegistrationResult",
    "PlatformBackend",
    "TrayAction",
    "create_platform_backend",
]
