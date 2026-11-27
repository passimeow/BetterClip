"""Main BetterClip application orchestrator connecting history, snippets, backend, and UI."""

from __future__ import annotations

import logging
import signal
import sys
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import APP_NAME, __version__
from .config import (
    AppConfig,
    get_config_path,
    get_data_dir,
    get_history_path,
    get_snippets_path,
    load_config,
    save_config,
)
from .history import ClipboardEntry, ClipboardHistory
from .icon import ensure_icon_files
from .platform import HotkeyRegistrationResult, PlatformBackend, TrayAction, create_platform_backend
from .snippets import ExpansionMatch, SnippetStore, TextSnippet
from .ui import BetterClipUI

logger = logging.getLogger(__name__)


def build_startup_command() -> str:
    """Build the OS login launch command for both source and frozen (.exe/.app) installs."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --background'

    repo_root = Path(__file__).resolve().parent.parent
    launcher = repo_root / "run_betterclip.pyw"
    exe = Path(sys.executable)
    if sys.platform == "win32":
        pythonw = exe.with_name("pythonw.exe")
        if pythonw.exists():
            exe = pythonw
    if launcher.exists():
        return f'"{exe}" "{launcher}" --background'
    return f'"{exe}" -m betterclip --background'


class BetterClipApp:
    """Top-level controller coordinating clipboard slots, text shortcuts, hotkeys, tray, and UI."""

    def __init__(
        self,
        *,
        show_on_start: bool = False,
        config_path: Optional[Path] = None,
        history_path: Optional[Path] = None,
        snippets_path: Optional[Path] = None,
    ) -> None:
        self._show_on_start = show_on_start
        self._config_path = config_path or get_config_path()
        self._history_path = history_path or get_history_path()
        self._snippets_path = snippets_path or get_snippets_path()

        self._lock = threading.RLock()
        self._config: AppConfig = load_config(self._config_path)
        self._paused: bool = False
        self._snippets_paused: bool = False
        self._hotkey_warnings: List[str] = []
        self._running: bool = False

        self._history = ClipboardHistory(
            max_slots=self._config.slot_count,
            deduplicate=self._config.deduplicate,
            max_item_chars=self._config.max_item_chars,
            storage_path=self._history_path,
            persist=self._config.persist_history,
        )
        self._history.subscribe(self._on_history_changed)

        self._snippets = SnippetStore(storage_path=self._snippets_path)
        self._snippets.subscribe(self._on_snippets_changed)

        self._backend: PlatformBackend = create_platform_backend(
            on_clipboard_text=self._on_clipboard_text,
            on_hotkey=self._on_hotkey,
            on_tray_action=self._on_tray_action,
            on_activate_existing=self._on_activate_existing,
            on_snippet_expanded=self._on_snippet_expanded,
        )
        self._ui: Optional[BetterClipUI] = None

    def run(self) -> int:
        """Start BetterClip and block in the UI main loop until quit."""
        if not self._backend.acquire_single_instance():
            logger.info("%s is already running — activated existing window.", APP_NAME)
            return 0

        self._backend.enable_dpi_awareness()
        _, _, window_png = ensure_icon_files(get_data_dir() / "icons")

        # Sync startup checkbox with actual OS login startup state
        if sys.platform in ("win32", "darwin"):
            self._config.start_with_os = self._backend.is_startup_enabled()

        # Seed Slot 1 on first launch if history is empty and clipboard holds plain text
        if not self._history.entries():
            initial_text = self._backend.get_clipboard_text()
            if initial_text:
                self._history.add(initial_text)

        self._ui = BetterClipUI(
            on_paste_slot=self._paste_slot,
            on_copy_slot=self._copy_slot,
            on_remove_slot=self._remove_slot,
            on_clear_history=self._clear_history,
            on_toggle_pause=self._toggle_pause,
            on_save_config=self._save_config,
            get_work_area=self._backend.get_work_area,
            capture_previous_window=self._backend.capture_previous_window,
            configure_noactivate_overlay=self._backend.configure_noactivate_overlay,
            on_add_snippet=self._add_snippet,
            on_update_snippet=self._update_snippet,
            on_delete_snippet=self._delete_snippet,
            on_toggle_snippet=self._toggle_snippet,
            on_toggle_snippets_pause=self._toggle_snippets_pause,
            check_snippet_prefix_warning=self._snippets.find_prefix_warning,
            icon_png_path=window_png,
        )

        # Load snippets into expander before starting OS hooks
        self._sync_snippets_to_backend()

        result = self._backend.start(self._config.all_hotkey_bindings())
        self._hotkey_warnings = self._format_hotkey_warnings(result)
        self._running = True
        self._sync_all_views()

        # Persist initial default config if none existed yet
        if not self._config_path.exists():
            try:
                save_config(self._config, self._config_path)
            except OSError:
                pass

        # Allow clean Ctrl+C shutdown when launched from a terminal
        try:
            signal.signal(signal.SIGINT, lambda _s, _f: self.stop())
        except (ValueError, OSError):
            pass

        if self._show_on_start:
            self._ui.show_popup()
        elif self._hotkey_warnings:
            self._ui.show_popup()
        elif self._config.show_paste_toast:
            toggle_hk = self._config.toggle_popup_hotkey or "the tray icon"
            self._ui.show_toast(
                f"{APP_NAME} running in tray • Paste: {self._config.paste_modifiers}+1–{self._config.slot_count} • Open: {toggle_hk}",
                duration_ms=2600,
            )

        logger.info("%s v%s started.", APP_NAME, __version__)
        try:
            self._ui.run_mainloop()
        finally:
            self._backend.stop()
            self._running = False
            logger.info("%s stopped.", APP_NAME)
        return 0

    def stop(self) -> None:
        self._running = False
        if self._ui is not None:
            self._ui.quit()

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------
    def _on_clipboard_text(self, text: str) -> None:
        with self._lock:
            if self._paused:
                return
        self._history.add(text)

    def _on_history_changed(self, _entries: List[ClipboardEntry]) -> None:
        self._sync_all_views()

    def _on_snippets_changed(self, _snippets: List[TextSnippet]) -> None:
        self._sync_snippets_to_backend()
        self._sync_all_views()

    def _on_snippet_expanded(self, match: ExpansionMatch) -> None:
        with self._lock:
            show_toast = self._config.show_expansion_toast
        if show_toast and self._ui is not None:
            preview = match.snippet.preview_replacement(max_chars=38)
            self._ui.show_toast(f"Expanded {match.snippet.trigger} → {preview}", duration_ms=1100)

    def _on_hotkey(self, action: str) -> None:
        if action == "toggle_popup":
            if self._ui is not None:
                self._ui.toggle_popup()
            return
        if action.startswith("slot_"):
            try:
                slot_num = int(action.split("_", 1)[1])
            except ValueError:
                return
            self._paste_slot(slot_num, target_window=None)

    def _on_tray_action(self, action: TrayAction) -> None:
        if action.kind == "toggle_popup":
            if self._ui is not None:
                self._ui.toggle_popup()
        elif action.kind == "open_shortcuts":
            if self._ui is not None:
                self._ui.show_shortcuts()
        elif action.kind == "paste_slot" and action.slot_number is not None:
            prev_hwnd = self._backend.capture_previous_window(())
            self._paste_slot(action.slot_number, target_window=prev_hwnd)
        elif action.kind == "toggle_pause":
            self._toggle_pause()
        elif action.kind == "toggle_snippets_pause":
            self._toggle_snippets_pause()
        elif action.kind == "clear_history":
            self._clear_history()
        elif action.kind == "open_settings":
            if self._ui is not None:
                self._ui.open_settings()
        elif action.kind == "toggle_startup":
            self._toggle_startup()
        elif action.kind == "quit":
            self.stop()

    def _on_activate_existing(self) -> None:
        if self._ui is not None:
            self._ui.show_popup()

    # ------------------------------------------------------------------
    # Slot, snippet & config actions
    # ------------------------------------------------------------------
    def _paste_slot(self, slot_number: int, target_window: Optional[int] = None) -> None:
        entry = self._history.get_slot(slot_number)
        with self._lock:
            cfg = self._config

        if entry is None:
            if cfg.show_paste_toast and self._ui is not None:
                self._ui.show_toast(f"Slot {slot_number} is empty", duration_ms=1000)
            return

        restore_text: Optional[str] = None
        if cfg.restore_clipboard_after_paste and slot_number != 1:
            slot1 = self._history.get_slot(1)
            if slot1 is not None:
                restore_text = slot1.text

        self._backend.paste_text(
            entry.text,
            target_window=target_window,
            restore_text=restore_text,
        )

        if cfg.show_paste_toast and self._ui is not None:
            preview = entry.single_line_preview(max_chars=44)
            self._ui.show_toast(f"Pasted Slot {slot_number} • {preview}", duration_ms=1200)

    def _copy_slot(self, slot_number: int) -> None:
        entry = self._history.get_slot(slot_number)
        if entry is None:
            return
        if self._backend.set_clipboard_text(entry.text, suppress_listener=True):
            if self._config.show_paste_toast and self._ui is not None:
                self._ui.show_toast(f"Copied Slot {slot_number} to clipboard", duration_ms=1000)

    def _remove_slot(self, slot_number: int) -> None:
        self._history.remove_slot(slot_number)

    def _clear_history(self) -> None:
        cleared = self._history.clear()
        if cleared and self._config.show_paste_toast and self._ui is not None:
            self._ui.show_toast("Cleared all clipboard slots", duration_ms=1000)

    def _toggle_pause(self) -> None:
        with self._lock:
            self._paused = not self._paused
            paused = self._paused
        self._sync_all_views()
        if self._config.show_paste_toast and self._ui is not None:
            msg = "Clipboard capture paused" if paused else "Clipboard capture resumed"
            self._ui.show_toast(msg, duration_ms=1100)

    def _toggle_snippets_pause(self) -> None:
        with self._lock:
            if not self._config.snippets_enabled:
                self._config.snippets_enabled = True
                self._snippets_paused = False
                save_config(self._config, self._config_path)
            else:
                self._snippets_paused = not self._snippets_paused
            paused = self._snippets_paused
        self._sync_snippets_to_backend()
        self._sync_all_views()
        if self._config.show_paste_toast and self._ui is not None:
            msg = "Text shortcuts paused" if paused else "Text shortcuts resumed"
            self._ui.show_toast(msg, duration_ms=1100)

    def _add_snippet(
        self,
        *,
        trigger: str,
        replacement: str,
        require_delimiter: bool = False,
        case_sensitive: bool = False,
        word_boundary: bool = True,
        enabled: bool = True,
    ) -> Tuple[bool, str]:
        try:
            created = self._snippets.add(
                trigger,
                replacement,
                require_delimiter=require_delimiter,
                case_sensitive=case_sensitive,
                word_boundary=word_boundary,
                enabled=enabled,
            )
            if self._config.show_paste_toast and self._ui is not None:
                self._ui.show_toast(f"Saved shortcut {created.trigger}", duration_ms=1100)
            return True, ""
        except ValueError as exc:
            return False, str(exc)

    def _update_snippet(
        self,
        snippet_id: str,
        *,
        trigger: str,
        replacement: str,
        require_delimiter: bool = False,
        case_sensitive: bool = False,
        word_boundary: bool = True,
        enabled: bool = True,
    ) -> Tuple[bool, str]:
        try:
            updated = self._snippets.update(
                snippet_id,
                trigger=trigger,
                replacement=replacement,
                require_delimiter=require_delimiter,
                case_sensitive=case_sensitive,
                word_boundary=word_boundary,
                enabled=enabled,
            )
            if self._config.show_paste_toast and self._ui is not None:
                self._ui.show_toast(f"Updated shortcut {updated.trigger}", duration_ms=1100)
            return True, ""
        except (ValueError, KeyError) as exc:
            return False, str(exc)

    def _delete_snippet(self, snippet_id: str) -> None:
        self._snippets.delete(snippet_id)

    def _toggle_snippet(self, snippet_id: str, enabled: bool) -> None:
        self._snippets.set_enabled(snippet_id, enabled)

    def _toggle_startup(self) -> None:
        with self._lock:
            desired = not self._config.start_with_os
        ok = self._backend.set_startup_enabled(desired, build_startup_command())
        if ok:
            with self._lock:
                self._config.start_with_os = desired
                save_config(self._config, self._config_path)
            self._sync_all_views()
            if self._config.show_paste_toast and self._ui is not None:
                msg = "Enabled Start with Windows" if desired else "Disabled Start with Windows"
                self._ui.show_toast(msg, duration_ms=1200)

    def _save_config(self, new_config: AppConfig) -> Tuple[bool, str]:
        with self._lock:
            prev_startup = self._config.start_with_os

        if new_config.start_with_os != prev_startup and sys.platform in ("win32", "darwin"):
            if not self._backend.set_startup_enabled(new_config.start_with_os, build_startup_command()):
                new_config.start_with_os = prev_startup

        self._history.configure(
            max_slots=new_config.slot_count,
            deduplicate=new_config.deduplicate,
            max_item_chars=new_config.max_item_chars,
            persist=new_config.persist_history,
        )

        result = self._backend.update_hotkeys(new_config.all_hotkey_bindings())
        warnings = self._format_hotkey_warnings(result)

        with self._lock:
            self._config = new_config
            self._hotkey_warnings = warnings
            save_config(self._config, self._config_path)

        self._sync_snippets_to_backend()
        self._sync_all_views()

        if warnings:
            return False, "Saved, but some hotkeys conflicted: " + "; ".join(warnings)
        if self._ui is not None and new_config.show_paste_toast:
            self._ui.show_toast("Settings saved", duration_ms=1000)
        return True, ""

    def _format_hotkey_warnings(self, result: HotkeyRegistrationResult) -> List[str]:
        warnings: List[str] = []
        for action, (spec, reason) in result.failed.items():
            label = action.replace("_", " ").title()
            warnings.append(f"{label} ({spec.display()}): {reason}")
        return warnings

    def _sync_snippets_to_backend(self) -> None:
        with self._lock:
            enabled = self._config.snippets_enabled and not self._snippets_paused
        self._backend.set_snippets(self._snippets.list_snippets())
        self._backend.set_snippets_enabled(enabled)

    def _sync_all_views(self) -> None:
        with self._lock:
            cfg = self._config
            paused = self._paused
            snippets_paused = self._snippets_paused or not cfg.snippets_enabled
            warnings = list(self._hotkey_warnings)

        entries = self._history.entries()
        snippets = self._snippets.list_snippets()
        slot_labels: Dict[int, str] = {
            slot: cfg.get_slot_hotkey_label(slot)
            for slot in range(1, cfg.slot_count + 1)
        }

        self._backend.update_tray_state(
            entries=entries,
            slot_labels=slot_labels,
            toggle_label=cfg.toggle_popup_hotkey,
            paused=paused,
            start_with_os=cfg.start_with_os,
            snippets_count=len(snippets),
            snippets_paused=snippets_paused,
        )
        if self._ui is not None:
            self._ui.sync_state(
                entries=entries,
                config=cfg,
                paused=paused,
                hotkey_warnings=warnings,
                snippets=snippets,
                snippets_paused=snippets_paused,
            )
