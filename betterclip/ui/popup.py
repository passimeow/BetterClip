"""Modern dark-themed Tkinter popup viewer, settings dialog, inspector, and paste toast."""

from __future__ import annotations

import logging
import queue
import sys
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .. import APP_NAME, __version__
from ..config import (
    AppConfig,
    PRESET_MODIFIER_COMBOS,
    HotkeySpec,
    parse_hotkey,
    parse_modifiers,
)
from ..history import ClipboardEntry
from ..snippets import TextSnippet, validate_snippet_fields
from .theme import DARK_THEME, Theme

logger = logging.getLogger(__name__)


class BetterClipUI:
    """Thread-safe Tkinter UI controller owned by the main thread."""

    def __init__(
        self,
        *,
        on_paste_slot: Callable[[int, Optional[int]], None],
        on_copy_slot: Callable[[int], None],
        on_remove_slot: Callable[[int], None],
        on_clear_history: Callable[[], None],
        on_toggle_pause: Callable[[], None],
        on_save_config: Callable[[AppConfig], Tuple[bool, str]],
        get_work_area: Callable[[], Tuple[int, int, int, int]],
        capture_previous_window: Callable[[Tuple[int, ...]], Optional[int]],
        configure_noactivate_overlay: Callable[[int], None],
        on_add_snippet: Optional[Callable[..., Tuple[bool, str]]] = None,
        on_update_snippet: Optional[Callable[..., Tuple[bool, str]]] = None,
        on_delete_snippet: Optional[Callable[[str], None]] = None,
        on_toggle_snippet: Optional[Callable[[str, bool], None]] = None,
        on_toggle_snippets_pause: Optional[Callable[[], None]] = None,
        check_snippet_prefix_warning: Optional[Callable[[str, bool, Optional[str]], Optional[str]]] = None,
        icon_png_path: Optional[Path] = None,
        theme: Theme = DARK_THEME,
    ) -> None:
        self._on_paste_slot = on_paste_slot
        self._on_copy_slot = on_copy_slot
        self._on_remove_slot = on_remove_slot
        self._on_clear_history = on_clear_history
        self._on_toggle_pause = on_toggle_pause
        self._on_save_config = on_save_config
        self._get_work_area = get_work_area
        self._capture_previous_window = capture_previous_window
        self._configure_noactivate_overlay = configure_noactivate_overlay
        self._on_add_snippet = on_add_snippet
        self._on_update_snippet = on_update_snippet
        self._on_delete_snippet = on_delete_snippet
        self._on_toggle_snippet = on_toggle_snippet
        self._on_toggle_snippets_pause = on_toggle_snippets_pause
        self._check_snippet_prefix_warning = check_snippet_prefix_warning
        self._icon_png_path = icon_png_path
        self._theme = theme

        self._ui_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._entries: List[ClipboardEntry] = []
        self._snippets: List[TextSnippet] = []
        self._config: AppConfig = AppConfig()
        self._paused: bool = False
        self._snippets_paused: bool = False
        self._hotkey_warnings: List[str] = []
        self._active_tab: str = "clipboard"

        self._prev_window_hwnd: Optional[int] = None
        self._focus_out_after_id: Optional[str] = None
        self._toast_after_id: Optional[str] = None
        self._drag_origin: Optional[Tuple[int, int]] = None
        self._popup_visible: bool = False
        self._closing: bool = False

        # Initialize hidden Tk root on the main thread
        self._root = tk.Tk()
        self._root.title(APP_NAME)
        self._root.withdraw()
        self._photo_icon: Optional[tk.PhotoImage] = None
        if self._icon_png_path and self._icon_png_path.exists():
            try:
                self._photo_icon = tk.PhotoImage(file=str(self._icon_png_path))
                self._root.iconphoto(True, self._photo_icon)
            except tk.TclError:
                pass

        self._configure_ttk_style()

        self._popup: Optional[tk.Toplevel] = None
        self._settings_win: Optional[tk.Toplevel] = None
        self._inspector_win: Optional[tk.Toplevel] = None
        self._snippet_editor_win: Optional[tk.Toplevel] = None
        self._toast_win: Optional[tk.Toplevel] = None
        self._toast_label: Optional[tk.Label] = None

        # Popup dynamic widget references
        self._status_pill: Optional[tk.Label] = None
        self._clear_btn: Optional[tk.Label] = None
        self._tab_clipboard_btn: Optional[tk.Label] = None
        self._tab_shortcuts_btn: Optional[tk.Label] = None
        self._warning_frame: Optional[tk.Frame] = None
        self._warning_label: Optional[tk.Label] = None
        self._cards_container: Optional[tk.Frame] = None
        self._footer_label: Optional[tk.Label] = None

        self._build_popup()
        self._build_toast()
        self._schedule_queue_drain()

    # ------------------------------------------------------------------
    # Thread-safe public API (callable from any thread)
    # ------------------------------------------------------------------
    def run_mainloop(self) -> None:
        self._root.mainloop()

    def invoke(self, fn: Callable[[], None]) -> None:
        self._ui_queue.put(fn)

    def sync_state(
        self,
        entries: List[ClipboardEntry],
        config: AppConfig,
        paused: bool,
        hotkey_warnings: Optional[List[str]] = None,
        snippets: Optional[List[TextSnippet]] = None,
        snippets_paused: Optional[bool] = None,
    ) -> None:
        snapshot = list(entries)
        warnings = list(hotkey_warnings) if hotkey_warnings is not None else None
        snip_snap = list(snippets) if snippets is not None else None

        def _apply() -> None:
            self._entries = snapshot
            self._config = config
            self._paused = paused
            if warnings is not None:
                self._hotkey_warnings = warnings
            if snip_snap is not None:
                self._snippets = snip_snap
            if snippets_paused is not None:
                self._snippets_paused = snippets_paused
            self._refresh_popup()

        self.invoke(_apply)

    def toggle_popup(self) -> None:
        self.invoke(self._toggle_popup_on_main)

    def show_popup(self, tab: Optional[str] = None) -> None:
        def _show() -> None:
            if tab in ("clipboard", "shortcuts"):
                self._active_tab = tab
            self._show_popup_on_main()

        self.invoke(_show)

    def show_shortcuts(self) -> None:
        self.show_popup(tab="shortcuts")

    def hide_popup(self) -> None:
        self.invoke(self._hide_popup_on_main)

    def open_settings(self) -> None:
        self.invoke(self._open_settings_on_main)

    def show_toast(self, message: str, duration_ms: int = 1200) -> None:
        self.invoke(lambda: self._show_toast_on_main(message, duration_ms))

    def quit(self) -> None:
        self.invoke(self._quit_on_main)

    # ------------------------------------------------------------------
    # Internal queue drain
    # ------------------------------------------------------------------
    def _schedule_queue_drain(self) -> None:
        if self._closing:
            return
        try:
            while True:
                fn = self._ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    logger.exception("Error handling UI event")
        except queue.Empty:
            pass
        if not self._closing:
            self._root.after(40, self._schedule_queue_drain)

    def _quit_on_main(self) -> None:
        self._closing = True
        for win in (
            self._snippet_editor_win,
            self._inspector_win,
            self._settings_win,
            self._toast_win,
            self._popup,
        ):
            if win is not None:
                try:
                    win.destroy()
                except tk.TclError:
                    pass
        try:
            self._root.quit()
            self._root.destroy()
        except tk.TclError:
            pass

    def _configure_ttk_style(self) -> None:
        t = self._theme
        style = ttk.Style(self._root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "BC.TCombobox",
            fieldbackground=t.bg_input,
            background=t.bg_button,
            foreground=t.fg_primary,
            arrowcolor=t.fg_secondary,
            bordercolor=t.border_card,
            lightcolor=t.bg_input,
            darkcolor=t.bg_input,
        )
        style.map(
            "BC.TCombobox",
            fieldbackground=[("readonly", t.bg_input)],
            foreground=[("readonly", t.fg_primary)],
            selectbackground=[("readonly", t.bg_accent)],
            selectforeground=[("readonly", t.fg_primary)],
        )

    # ------------------------------------------------------------------
    # Popup Viewer
    # ------------------------------------------------------------------
    def _build_popup(self) -> None:
        t = self._theme
        win = tk.Toplevel(self._root)
        win.title(APP_NAME)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=t.border_outer)
        win.withdraw()

        outer = tk.Frame(win, bg=t.bg_window)
        outer.pack(fill="both", expand=True, padx=1, pady=1)

        # Header (draggable)
        header = tk.Frame(outer, bg=t.bg_header, padx=14, pady=10)
        header.pack(fill="x")
        header.bind("<ButtonPress-1>", self._on_drag_start)
        header.bind("<B1-Motion>", self._on_drag_move)

        left_hdr = tk.Frame(header, bg=t.bg_header)
        left_hdr.pack(side="left", fill="y")
        left_hdr.bind("<ButtonPress-1>", self._on_drag_start)
        left_hdr.bind("<B1-Motion>", self._on_drag_move)

        title_lbl = tk.Label(
            left_hdr,
            text=APP_NAME,
            bg=t.bg_header,
            fg=t.fg_primary,
            font=(t.font_ui, 11, "bold"),
        )
        title_lbl.pack(side="left")
        title_lbl.bind("<ButtonPress-1>", self._on_drag_start)
        title_lbl.bind("<B1-Motion>", self._on_drag_move)

        status_pill = tk.Label(
            left_hdr,
            text="● Active",
            bg=t.bg_active_pill,
            fg=t.fg_active_pill,
            font=(t.font_ui, 8, "bold"),
            padx=8,
            pady=2,
            cursor="hand2",
        )
        status_pill.pack(side="left", padx=(10, 0))
        status_pill.bind("<Button-1>", lambda _e: self._on_toggle_pause())
        self._status_pill = status_pill

        right_hdr = tk.Frame(header, bg=t.bg_header)
        right_hdr.pack(side="right")

        clear_btn = self._make_header_btn(
            right_hdr, "Clear", self._on_clear_history, hover_bg=t.bg_danger_hover, hover_fg=t.fg_danger
        )
        clear_btn.pack(side="left", padx=(0, 6))
        self._clear_btn = clear_btn

        settings_btn = self._make_header_btn(right_hdr, "Settings", self._open_settings_on_main)
        settings_btn.pack(side="left", padx=(0, 6))

        close_btn = self._make_header_btn(right_hdr, "✕", self._hide_popup_on_main)
        close_btn.pack(side="left")

        # Divider
        tk.Frame(outer, bg=t.border_subtle, height=1).pack(fill="x")

        # Segmented Tab Bar (Clipboard | Shortcuts)
        tab_bar = tk.Frame(outer, bg=t.bg_header, padx=12, pady=6)
        tab_bar.pack(fill="x")

        tab_clip = tk.Label(
            tab_bar,
            text="Clipboard",
            bg=t.bg_accent,
            fg=t.fg_primary,
            font=(t.font_ui, 8, "bold"),
            padx=12,
            pady=4,
            cursor="hand2",
        )
        tab_clip.pack(side="left", padx=(0, 6))
        tab_clip.bind("<Button-1>", lambda _e: self._switch_tab("clipboard"))
        self._tab_clipboard_btn = tab_clip

        tab_short = tk.Label(
            tab_bar,
            text="Text Shortcuts",
            bg=t.bg_button,
            fg=t.fg_secondary,
            font=(t.font_ui, 8, "bold"),
            padx=12,
            pady=4,
            cursor="hand2",
        )
        tab_short.pack(side="left")
        tab_short.bind("<Button-1>", lambda _e: self._switch_tab("shortcuts"))
        self._tab_shortcuts_btn = tab_short

        tk.Frame(outer, bg=t.border_subtle, height=1).pack(fill="x")

        # Optional hotkey conflict warning banner
        warning_frame = tk.Frame(outer, bg=t.bg_warning, padx=12, pady=7)
        warning_lbl = tk.Label(
            warning_frame,
            text="",
            bg=t.bg_warning,
            fg=t.fg_warning,
            font=(t.font_ui, 8),
            justify="left",
            wraplength=395,
            anchor="w",
        )
        warning_lbl.pack(fill="x")
        self._warning_frame = warning_frame
        self._warning_label = warning_lbl

        # Slot cards container
        cards = tk.Frame(outer, bg=t.bg_window, padx=12, pady=10)
        cards.pack(fill="both", expand=True)
        self._cards_container = cards

        # Footer tip
        tk.Frame(outer, bg=t.border_subtle, height=1).pack(fill="x")
        footer = tk.Frame(outer, bg=t.bg_footer, padx=14, pady=7)
        footer.pack(fill="x")
        footer_lbl = tk.Label(
            footer,
            text="",
            bg=t.bg_footer,
            fg=t.fg_muted,
            font=(t.font_ui, 8),
            anchor="w",
        )
        footer_lbl.pack(fill="x")
        self._footer_label = footer_lbl

        # Keyboard & auto-dismiss bindings
        win.bind("<Escape>", lambda _e: self._hide_popup_on_main())
        for digit in range(1, 10):
            win.bind(str(digit), lambda _e, s=digit: self._paste_from_popup(s))
            win.bind(f"<KP_{digit}>", lambda _e, s=digit: self._paste_from_popup(s))
        win.bind("<FocusOut>", self._on_popup_focus_out)

        self._popup = win

    def _make_header_btn(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        hover_bg: Optional[str] = None,
        hover_fg: Optional[str] = None,
    ) -> tk.Label:
        t = self._theme
        h_bg = hover_bg or t.bg_button_hover
        h_fg = hover_fg or t.fg_primary
        lbl = tk.Label(
            parent,
            text=text,
            bg=t.bg_button,
            fg=t.fg_secondary,
            font=(t.font_ui, 8, "bold"),
            padx=8,
            pady=3,
            cursor="hand2",
        )
        lbl.bind("<Button-1>", lambda _e: command())
        lbl.bind("<Enter>", lambda _e: lbl.configure(bg=h_bg, fg=h_fg))
        lbl.bind("<Leave>", lambda _e: lbl.configure(bg=t.bg_button, fg=t.fg_secondary))
        return lbl

    def _on_drag_start(self, event: tk.Event) -> None:
        if self._popup is None:
            return
        self._drag_origin = (event.x_root - self._popup.winfo_x(), event.y_root - self._popup.winfo_y())

    def _on_drag_move(self, event: tk.Event) -> None:
        if self._popup is None or self._drag_origin is None:
            return
        x = event.x_root - self._drag_origin[0]
        y = event.y_root - self._drag_origin[1]
        self._popup.geometry(f"+{x}+{y}")

    def _on_popup_focus_out(self, _event: tk.Event) -> None:
        if self._focus_out_after_id is not None:
            try:
                self._root.after_cancel(self._focus_out_after_id)
            except tk.TclError:
                pass
        self._focus_out_after_id = self._root.after(80, self._check_auto_hide)

    def _check_auto_hide(self) -> None:
        self._focus_out_after_id = None
        if not self._popup_visible or self._popup is None:
            return
        if (
            self._settings_win is not None
            or self._inspector_win is not None
            or self._snippet_editor_win is not None
        ):
            return
        try:
            focused = self._popup.focus_displayof()
        except tk.TclError:
            focused = None
        if focused is None:
            self._hide_popup_on_main()

    def _switch_tab(self, tab: str) -> None:
        if tab not in ("clipboard", "shortcuts"):
            return
        if self._active_tab != tab:
            self._active_tab = tab
            self._refresh_popup()

    def _toggle_popup_on_main(self) -> None:
        if self._popup_visible:
            self._hide_popup_on_main()
        else:
            self._show_popup_on_main()

    def _show_popup_on_main(self) -> None:
        if self._popup is None:
            return
        if not self._popup_visible:
            self._prev_window_hwnd = self._capture_previous_window(())

        self._refresh_popup()
        self._popup.update_idletasks()

        popup_w = 452
        req_h = max(240, self._popup.winfo_reqheight())
        wa_left, wa_top, wa_right, wa_bottom = self._get_work_area()
        max_h = max(240, (wa_bottom - wa_top) - 36)
        popup_h = min(req_h, max_h)

        x = max(wa_left + 12, wa_right - popup_w - 14)
        y = max(wa_top + 12, wa_bottom - popup_h - 14)

        self._popup.geometry(f"{popup_w}x{popup_h}+{x}+{y}")
        self._popup.deiconify()
        self._popup.lift()
        self._popup.attributes("-topmost", True)
        self._popup.focus_force()
        self._popup_visible = True

    def _hide_popup_on_main(self) -> None:
        if self._popup is None:
            return
        self._popup_visible = False
        try:
            self._popup.withdraw()
        except tk.TclError:
            pass

    def _paste_from_popup(self, slot_number: int) -> None:
        if self._active_tab != "clipboard":
            return
        if slot_number < 1 or slot_number > len(self._entries):
            return
        target_hwnd = self._prev_window_hwnd
        self._hide_popup_on_main()
        self._on_paste_slot(slot_number, target_hwnd)

    def _refresh_popup(self) -> None:
        if self._popup is None or self._cards_container is None:
            return
        t = self._theme

        # Update tab buttons
        if self._tab_clipboard_btn is not None:
            clip_active = self._active_tab == "clipboard"
            self._tab_clipboard_btn.configure(
                text=f"Clipboard ({len(self._entries)}/{self._config.slot_count})",
                bg=t.bg_accent if clip_active else t.bg_button,
                fg=t.fg_primary if clip_active else t.fg_secondary,
            )
        if self._tab_shortcuts_btn is not None:
            short_active = self._active_tab == "shortcuts"
            self._tab_shortcuts_btn.configure(
                text=f"Text Shortcuts ({len(self._snippets)})",
                bg=t.bg_accent if short_active else t.bg_button,
                fg=t.fg_primary if short_active else t.fg_secondary,
            )

        # Update status pill (shows clipboard status on Clipboard tab, shortcuts status on Shortcuts tab)
        if self._status_pill is not None:
            if self._active_tab == "shortcuts":
                is_paused = self._snippets_paused or not self._config.snippets_enabled
                self._status_pill.configure(
                    text="⏸ Shortcuts Off" if is_paused else "● Shortcuts On",
                    bg=t.bg_paused_pill if is_paused else t.bg_active_pill,
                    fg=t.fg_paused_pill if is_paused else t.fg_active_pill,
                )
                self._status_pill.bind(
                    "<Button-1>",
                    lambda _e: self._on_toggle_snippets_pause() if self._on_toggle_snippets_pause else None,
                )
            else:
                if self._paused:
                    self._status_pill.configure(
                        text="⏸ Paused",
                        bg=t.bg_paused_pill,
                        fg=t.fg_paused_pill,
                    )
                else:
                    self._status_pill.configure(
                        text="● Active",
                        bg=t.bg_active_pill,
                        fg=t.fg_active_pill,
                    )
                self._status_pill.bind("<Button-1>", lambda _e: self._on_toggle_pause())

        # Show Clear button on Clipboard tab, "+ New" on Shortcuts tab
        if self._clear_btn is not None:
            if self._active_tab == "shortcuts":
                self._clear_btn.configure(text="+ New", bg=t.bg_accent, fg=t.fg_primary)
                self._clear_btn.bind("<Button-1>", lambda _e: self._open_snippet_editor(None))
                self._clear_btn.bind("<Enter>", lambda _e: self._clear_btn.configure(bg=t.bg_accent_hover, fg=t.fg_primary))
                self._clear_btn.bind("<Leave>", lambda _e: self._clear_btn.configure(bg=t.bg_accent, fg=t.fg_primary))
            else:
                self._clear_btn.configure(text="Clear", bg=t.bg_button, fg=t.fg_secondary)
                self._clear_btn.bind("<Button-1>", lambda _e: self._on_clear_history())
                self._clear_btn.bind("<Enter>", lambda _e: self._clear_btn.configure(bg=t.bg_danger_hover, fg=t.fg_danger))
                self._clear_btn.bind("<Leave>", lambda _e: self._clear_btn.configure(bg=t.bg_button, fg=t.fg_secondary))

        # Update hotkey conflict banner
        if self._warning_frame is not None and self._warning_label is not None:
            if self._hotkey_warnings and self._active_tab == "clipboard":
                msg = "Hotkey conflict: " + "; ".join(self._hotkey_warnings[:2])
                if len(self._hotkey_warnings) > 2:
                    msg += f" (+{len(self._hotkey_warnings) - 2} more)"
                msg += " — open Settings to pick another combo."
                self._warning_label.configure(text=msg)
                self._warning_frame.pack(fill="x", before=self._cards_container)
            else:
                self._warning_frame.pack_forget()

        # Rebuild tab content
        for child in self._cards_container.winfo_children():
            child.destroy()

        if self._active_tab == "shortcuts":
            self._render_shortcuts_tab(self._cards_container)
            if self._footer_label is not None:
                self._footer_label.configure(
                    text="Type any trigger anywhere to expand immediately • Word-boundary & case-insensitive by default"
                )
        else:
            for slot_num in range(1, self._config.slot_count + 1):
                entry = self._entries[slot_num - 1] if slot_num <= len(self._entries) else None
                hotkey_label = self._config.get_slot_hotkey_label(slot_num)
                self._create_slot_card(self._cards_container, slot_num, entry, hotkey_label)

            if self._footer_label is not None:
                first_hk = self._config.get_slot_hotkey_label(1)
                last_hk = self._config.get_slot_hotkey_label(self._config.slot_count)
                toggle_hk = self._config.toggle_popup_hotkey or "Tray icon"
                slot_hint = f"{first_hk} … {last_hk}" if self._config.slot_count > 1 else first_hk
                self._footer_label.configure(
                    text=f"Paste anywhere: {slot_hint}  •  Press 1–{self._config.slot_count} here  •  Toggle: {toggle_hk}"
                )

        # Keep height tidy when popup is already open
        if self._popup_visible:
            self._popup.update_idletasks()
            popup_w = 452
            req_h = max(240, self._popup.winfo_reqheight())
            wa_left, wa_top, wa_right, wa_bottom = self._get_work_area()
            max_h = max(240, (wa_bottom - wa_top) - 36)
            popup_h = min(req_h, max_h)
            x = self._popup.winfo_x()
            y = min(self._popup.winfo_y(), wa_bottom - popup_h - 14)
            y = max(wa_top + 12, y)
            self._popup.geometry(f"{popup_w}x{popup_h}+{x}+{y}")

    def _create_slot_card(
        self,
        parent: tk.Frame,
        slot_num: int,
        entry: Optional[ClipboardEntry],
        hotkey_label: str,
    ) -> None:
        t = self._theme
        is_empty = entry is None
        card_bg = t.bg_card_empty if is_empty else t.bg_card

        border = tk.Frame(parent, bg=t.border_subtle if is_empty else t.border_card)
        border.pack(fill="x", pady=(0, 7 if slot_num < self._config.slot_count else 0))

        card = tk.Frame(border, bg=card_bg, padx=10, pady=8, cursor="arrow" if is_empty else "hand2")
        card.pack(fill="x", padx=1, pady=1)

        # Top row: Slot number badge + hotkey pill + metadata + action buttons
        top_row = tk.Frame(card, bg=card_bg)
        top_row.pack(fill="x")

        num_badge = tk.Label(
            top_row,
            text=str(slot_num),
            bg=t.bg_slot_num_empty if is_empty else t.bg_slot_num,
            fg=t.fg_muted if is_empty else t.fg_slot_num,
            font=(t.font_ui, 8, "bold"),
            width=2,
            pady=1,
        )
        num_badge.pack(side="left")

        hk_badge = tk.Label(
            top_row,
            text=hotkey_label,
            bg=t.bg_card_empty if is_empty else t.bg_badge,
            fg=t.fg_muted if is_empty else t.fg_badge,
            font=(t.font_mono, 8),
            padx=6,
            pady=1,
        )
        hk_badge.pack(side="left", padx=(6, 0))

        if entry is not None:
            meta_parts = [entry.relative_time()]
            if entry.line_count > 1:
                meta_parts.append(f"{entry.line_count} lines")
            else:
                meta_parts.append(f"{entry.char_count} ch")
            meta_lbl = tk.Label(
                top_row,
                text=" · ".join(meta_parts),
                bg=card_bg,
                fg=t.fg_muted,
                font=(t.font_ui, 8),
            )
            meta_lbl.pack(side="left", padx=(8, 0))

            actions = tk.Frame(top_row, bg=card_bg)
            actions.pack(side="right")

            paste_btn = self._make_card_action(
                actions,
                "Paste",
                lambda s=slot_num: self._paste_from_popup(s),
                bg=t.bg_accent,
                fg=t.fg_primary,
                hover_bg=t.bg_accent_hover,
            )
            paste_btn.pack(side="left", padx=(0, 4))

            copy_btn = self._make_card_action(
                actions,
                "Copy",
                lambda s=slot_num: self._on_copy_slot(s),
            )
            copy_btn.pack(side="left", padx=(0, 4))

            if entry.char_count > 110 or entry.line_count > 2:
                view_btn = self._make_card_action(
                    actions,
                    "View",
                    lambda s=slot_num, e=entry: self._open_inspector(s, e),
                )
                view_btn.pack(side="left", padx=(0, 4))

            del_btn = self._make_card_action(
                actions,
                "×",
                lambda s=slot_num: self._on_remove_slot(s),
                hover_bg=t.bg_danger_hover,
                hover_fg=t.fg_danger,
            )
            del_btn.pack(side="left")

            preview_lbl = tk.Label(
                card,
                text=entry.multiline_preview(max_lines=2, max_chars_per_line=60),
                bg=card_bg,
                fg=t.fg_primary,
                font=(t.font_ui, 9),
                justify="left",
                anchor="w",
                cursor="hand2",
            )
            preview_lbl.pack(fill="x", pady=(6, 0))

            # Hover and click-to-paste on card body
            hover_targets = [card, top_row, meta_lbl, preview_lbl, actions]

            def _on_enter(_e: tk.Event) -> None:
                border.configure(bg=t.border_card_hover)
                for w in hover_targets:
                    w.configure(bg=t.bg_card_hover)

            def _on_leave(_e: tk.Event) -> None:
                # Only unhover if pointer truly left the card
                px, py = card.winfo_pointerxy()
                widget_under = card.winfo_containing(px, py)
                if widget_under is not None and str(widget_under).startswith(str(border)):
                    return
                border.configure(bg=t.border_card)
                for w in hover_targets:
                    w.configure(bg=card_bg)

            for w in (border, card, top_row, num_badge, hk_badge, meta_lbl, preview_lbl):
                w.bind("<Enter>", _on_enter)
                w.bind("<Leave>", _on_leave)
                w.bind("<Button-1>", lambda _e, s=slot_num: self._paste_from_popup(s))
        else:
            empty_lbl = tk.Label(
                card,
                text="Empty — copy text with Ctrl+C to fill this slot",
                bg=card_bg,
                fg=t.fg_muted,
                font=(t.font_ui, 9, "italic"),
                anchor="w",
            )
            empty_lbl.pack(fill="x", pady=(5, 0))

    def _make_card_action(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        bg: Optional[str] = None,
        fg: Optional[str] = None,
        hover_bg: Optional[str] = None,
        hover_fg: Optional[str] = None,
    ) -> tk.Label:
        t = self._theme
        base_bg = bg or t.bg_button
        base_fg = fg or t.fg_secondary
        h_bg = hover_bg or t.bg_button_hover
        h_fg = hover_fg or t.fg_primary
        btn = tk.Label(
            parent,
            text=text,
            bg=base_bg,
            fg=base_fg,
            font=(t.font_ui, 8, "bold"),
            padx=6,
            pady=1,
            cursor="hand2",
        )
        btn.bind("<Button-1>", lambda _e: command())
        btn.bind("<Enter>", lambda _e: btn.configure(bg=h_bg, fg=h_fg))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=base_bg, fg=base_fg))
        return btn

    # ------------------------------------------------------------------
    # Shortcuts Tab & Shortcut Editor Dialog
    # ------------------------------------------------------------------
    def _render_shortcuts_tab(self, parent: tk.Frame) -> None:
        t = self._theme

        if not self._snippets:
            empty_border = tk.Frame(parent, bg=t.border_card)
            empty_border.pack(fill="x", pady=(4, 4))
            empty_box = tk.Frame(empty_border, bg=t.bg_card_empty, padx=16, pady=22)
            empty_box.pack(fill="x", padx=1, pady=1)

            tk.Label(
                empty_box,
                text="No text shortcuts yet",
                bg=t.bg_card_empty,
                fg=t.fg_primary,
                font=(t.font_ui, 10, "bold"),
            ).pack()
            tk.Label(
                empty_box,
                text="Create shortcuts like  -ex  →  example\nthat expand automatically as you type in any app.",
                bg=t.bg_card_empty,
                fg=t.fg_muted,
                font=(t.font_ui, 8),
                justify="center",
            ).pack(pady=(6, 12))

            cta = self._make_dialog_btn(
                empty_box,
                "+ Create First Shortcut",
                lambda: self._open_snippet_editor(None),
                bg=t.bg_accent,
                hover_bg=t.bg_accent_hover,
            )
            cta.pack()
            return

        # Use a compact scrollable list when there are more than 5 shortcuts
        if len(self._snippets) > 5:
            canvas_wrap = tk.Frame(parent, bg=t.bg_window)
            canvas_wrap.pack(fill="both", expand=True)
            canvas = tk.Canvas(
                canvas_wrap,
                bg=t.bg_window,
                highlightthickness=0,
                height=340,
            )
            scrollbar = tk.Scrollbar(canvas_wrap, orient="vertical", command=canvas.yview)
            inner = tk.Frame(canvas, bg=t.bg_window)
            inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")

            def _sync_scroll(_e: tk.Event) -> None:
                canvas.configure(scrollregion=canvas.bbox("all"))

            def _sync_width(e: tk.Event) -> None:
                canvas.itemconfigure(inner_id, width=e.width)

            inner.bind("<Configure>", _sync_scroll)
            canvas.bind("<Configure>", _sync_width)
            canvas.configure(yscrollcommand=scrollbar.set)
            canvas.bind(
                "<MouseWheel>",
                lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"),
            )
            scrollbar.pack(side="right", fill="y", padx=(4, 0))
            canvas.pack(side="left", fill="both", expand=True)
            list_parent = inner
        else:
            list_parent = parent

        for idx, snippet in enumerate(self._snippets):
            is_last = idx == len(self._snippets) - 1
            self._create_snippet_card(list_parent, snippet, is_last=is_last)

    def _create_snippet_card(self, parent: tk.Frame, snippet: TextSnippet, is_last: bool) -> None:
        t = self._theme
        card_bg = t.bg_card if snippet.enabled else t.bg_card_empty

        border = tk.Frame(parent, bg=t.border_card if snippet.enabled else t.border_subtle)
        border.pack(fill="x", pady=(0, 0 if is_last else 7))

        card = tk.Frame(border, bg=card_bg, padx=10, pady=8)
        card.pack(fill="x", padx=1, pady=1)

        top_row = tk.Frame(card, bg=card_bg)
        top_row.pack(fill="x")

        trig_badge = tk.Label(
            top_row,
            text=snippet.trigger,
            bg=t.bg_slot_num if snippet.enabled else t.bg_slot_num_empty,
            fg=t.fg_slot_num if snippet.enabled else t.fg_muted,
            font=(t.font_mono, 9, "bold"),
            padx=7,
            pady=1,
        )
        trig_badge.pack(side="left")

        mode_text = "Space/Tab/Enter" if snippet.require_delimiter else "Immediate"
        if snippet.case_sensitive:
            mode_text += " · Aa"
        if not snippet.word_boundary:
            mode_text += " · Anywhere"
        mode_lbl = tk.Label(
            top_row,
            text=mode_text,
            bg=card_bg,
            fg=t.fg_muted,
            font=(t.font_ui, 8),
        )
        mode_lbl.pack(side="left", padx=(8, 0))

        actions = tk.Frame(top_row, bg=card_bg)
        actions.pack(side="right")

        toggle_btn = self._make_card_action(
            actions,
            "On" if snippet.enabled else "Off",
            lambda s=snippet: self._on_toggle_snippet(s.id, not s.enabled) if self._on_toggle_snippet else None,
            bg=t.bg_active_pill if snippet.enabled else t.bg_button,
            fg=t.fg_active_pill if snippet.enabled else t.fg_muted,
            hover_bg=t.bg_button_hover,
            hover_fg=t.fg_primary,
        )
        toggle_btn.pack(side="left", padx=(0, 4))

        edit_btn = self._make_card_action(
            actions,
            "Edit",
            lambda s=snippet: self._open_snippet_editor(s),
        )
        edit_btn.pack(side="left", padx=(0, 4))

        del_btn = self._make_card_action(
            actions,
            "×",
            lambda s=snippet: self._on_delete_snippet(s.id) if self._on_delete_snippet else None,
            hover_bg=t.bg_danger_hover,
            hover_fg=t.fg_danger,
        )
        del_btn.pack(side="left")

        preview_lbl = tk.Label(
            card,
            text=f"→  {snippet.preview_replacement(max_chars=58)}",
            bg=card_bg,
            fg=t.fg_primary if snippet.enabled else t.fg_muted,
            font=(t.font_ui, 9),
            justify="left",
            anchor="w",
        )
        preview_lbl.pack(fill="x", pady=(6, 0))

    def _open_snippet_editor(self, snippet: Optional[TextSnippet]) -> None:
        if self._snippet_editor_win is not None:
            try:
                self._snippet_editor_win.destroy()
            except tk.TclError:
                pass
            self._snippet_editor_win = None

        t = self._theme
        is_edit = snippet is not None

        dlg = tk.Toplevel(self._root)
        dlg.title(f"{APP_NAME} — {'Edit' if is_edit else 'New'} Text Shortcut")
        dlg.configure(bg=t.bg_window)
        dlg.attributes("-topmost", True)
        dlg.resizable(False, False)

        def _close() -> None:
            self._snippet_editor_win = None
            try:
                dlg.destroy()
            except tk.TclError:
                pass

        dlg.protocol("WM_DELETE_WINDOW", _close)
        dlg.bind("<Escape>", lambda _e: _close())

        container = tk.Frame(dlg, bg=t.bg_window, padx=18, pady=16)
        container.pack(fill="both", expand=True)

        tk.Label(
            container,
            text="Edit Text Shortcut" if is_edit else "New Text Shortcut",
            bg=t.bg_window,
            fg=t.fg_primary,
            font=(t.font_ui, 12, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            container,
            text="Example: trigger  -ex  expands automatically into  example",
            bg=t.bg_window,
            fg=t.fg_muted,
            font=(t.font_ui, 8),
            anchor="w",
        ).pack(fill="x", pady=(2, 12))

        trig_var = tk.StringVar(value=snippet.trigger if snippet else "")
        delim_var = tk.BooleanVar(value=snippet.require_delimiter if snippet else False)
        boundary_var = tk.BooleanVar(value=snippet.word_boundary if snippet else True)
        case_var = tk.BooleanVar(value=snippet.case_sensitive if snippet else False)
        enabled_var = tk.BooleanVar(value=snippet.enabled if snippet else True)

        # Trigger field
        sec_trig = self._make_section(container, "Shortcut Trigger")
        trig_entry = tk.Entry(
            sec_trig,
            textvariable=trig_var,
            bg=t.bg_window,
            fg=t.fg_primary,
            insertbackground=t.fg_primary,
            relief="flat",
            font=(t.font_mono, 10),
        )
        trig_entry.pack(fill="x", ipady=5)
        tk.Label(
            sec_trig,
            text="No spaces. Tip: start with a prefix like -, ;, or / so it won't fire on normal words.",
            bg=t.bg_card,
            fg=t.fg_muted,
            font=(t.font_ui, 8),
            anchor="w",
        ).pack(fill="x", pady=(5, 0))

        # Replacement field
        sec_rep = self._make_section(container, "Expands To (Plain Text)")
        rep_wrap = tk.Frame(sec_rep, bg=t.border_subtle, padx=1, pady=1)
        rep_wrap.pack(fill="x")
        rep_text = tk.Text(
            rep_wrap,
            bg=t.bg_window,
            fg=t.fg_primary,
            insertbackground=t.fg_primary,
            selectbackground=t.bg_accent,
            relief="flat",
            font=(t.font_ui, 9),
            height=4,
            width=48,
            wrap="word",
            padx=8,
            pady=6,
        )
        rep_text.pack(fill="x")
        if snippet is not None:
            rep_text.insert("1.0", snippet.replacement)

        # Options
        sec_opt = self._make_section(container, "Trigger Options")
        self._make_checkbox(
            sec_opt,
            "Wait for Space, Tab, or Enter before expanding (off = expand immediately)",
            delim_var,
        ).pack(anchor="w", pady=(0, 4))
        self._make_checkbox(
            sec_opt,
            "Require word boundary (only expand at start of word or after whitespace)",
            boundary_var,
        ).pack(anchor="w", pady=(0, 4))
        self._make_checkbox(
            sec_opt,
            "Match exact case (case-sensitive)",
            case_var,
        ).pack(anchor="w", pady=(0, 4))
        self._make_checkbox(sec_opt, "Enabled", enabled_var).pack(anchor="w")

        # Live prefix-collision hint & validation error label
        hint_lbl = tk.Label(
            container,
            text="",
            bg=t.bg_window,
            fg=t.fg_warning,
            font=(t.font_ui, 8),
            wraplength=430,
            justify="left",
            anchor="w",
        )
        hint_lbl.pack(fill="x", pady=(0, 6))

        def _check_hint(*_args: object) -> None:
            if self._check_snippet_prefix_warning is None:
                return
            warn = self._check_snippet_prefix_warning(
                trig_var.get(),
                bool(delim_var.get()),
                snippet.id if snippet else None,
            )
            hint_lbl.configure(text=warn or "", fg=t.fg_warning)

        trig_var.trace_add("write", _check_hint)
        delim_var.trace_add("write", _check_hint)
        _check_hint()

        def _save() -> None:
            raw_trigger = trig_var.get()
            raw_replacement = rep_text.get("1.0", "end-1c")
            try:
                validate_snippet_fields(raw_trigger, raw_replacement)
            except ValueError as exc:
                hint_lbl.configure(text=str(exc), fg=t.fg_danger)
                return

            if is_edit and snippet is not None and self._on_update_snippet is not None:
                ok, err = self._on_update_snippet(
                    snippet.id,
                    trigger=raw_trigger,
                    replacement=raw_replacement,
                    require_delimiter=bool(delim_var.get()),
                    case_sensitive=bool(case_var.get()),
                    word_boundary=bool(boundary_var.get()),
                    enabled=bool(enabled_var.get()),
                )
            elif self._on_add_snippet is not None:
                ok, err = self._on_add_snippet(
                    trigger=raw_trigger,
                    replacement=raw_replacement,
                    require_delimiter=bool(delim_var.get()),
                    case_sensitive=bool(case_var.get()),
                    word_boundary=bool(boundary_var.get()),
                    enabled=bool(enabled_var.get()),
                )
            else:
                ok, err = True, ""

            if ok:
                _close()
            else:
                hint_lbl.configure(text=err, fg=t.fg_danger)

        btn_bar = tk.Frame(container, bg=t.bg_window)
        btn_bar.pack(fill="x", pady=(4, 0))
        self._make_dialog_btn(btn_bar, "Cancel", _close).pack(side="left")
        self._make_dialog_btn(
            btn_bar,
            "Save Shortcut",
            _save,
            bg=t.bg_accent,
            hover_bg=t.bg_accent_hover,
        ).pack(side="right")

        dlg.update_idletasks()
        wa_left, wa_top, wa_right, wa_bottom = self._get_work_area()
        w = max(470, dlg.winfo_reqwidth())
        h = dlg.winfo_reqheight()
        x = wa_left + (wa_right - wa_left - w) // 2
        y = wa_top + (wa_bottom - wa_top - h) // 2
        dlg.geometry(f"{w}x{h}+{x}+{y}")

        self._snippet_editor_win = dlg
        dlg.focus_force()
        trig_entry.focus_set()

    # ------------------------------------------------------------------
    # Full-Text Inspector Dialog
    # ------------------------------------------------------------------
    def _open_inspector(self, slot_num: int, entry: ClipboardEntry) -> None:
        if self._inspector_win is not None:
            try:
                self._inspector_win.destroy()
            except tk.TclError:
                pass
            self._inspector_win = None

        t = self._theme
        dlg = tk.Toplevel(self._root)
        dlg.title(f"{APP_NAME} — Slot {slot_num} ({entry.char_count} chars, {entry.line_count} lines)")
        dlg.configure(bg=t.bg_window)
        dlg.attributes("-topmost", True)
        dlg.geometry("560x380")
        dlg.minsize(400, 260)

        def _close() -> None:
            self._inspector_win = None
            try:
                dlg.destroy()
            except tk.TclError:
                pass

        dlg.protocol("WM_DELETE_WINDOW", _close)
        dlg.bind("<Escape>", lambda _e: _close())

        body = tk.Frame(dlg, bg=t.bg_window, padx=14, pady=12)
        body.pack(fill="both", expand=True)

        text_frame = tk.Frame(body, bg=t.border_card, padx=1, pady=1)
        text_frame.pack(fill="both", expand=True)

        txt = tk.Text(
            text_frame,
            bg=t.bg_card,
            fg=t.fg_primary,
            insertbackground=t.fg_primary,
            selectbackground=t.bg_accent,
            font=(t.font_mono, 9),
            wrap="word",
            relief="flat",
            padx=10,
            pady=8,
        )
        scroll = tk.Scrollbar(text_frame, command=txt.yview)
        txt.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        txt.insert("1.0", entry.text)
        txt.configure(state="disabled")

        btn_bar = tk.Frame(body, bg=t.bg_window, pady=10)
        btn_bar.pack(fill="x")

        def _paste_now() -> None:
            _close()
            self._paste_from_popup(slot_num)

        paste_btn = self._make_dialog_btn(
            btn_bar, "Paste Slot", _paste_now, bg=t.bg_accent, hover_bg=t.bg_accent_hover
        )
        paste_btn.pack(side="right")

        copy_btn = self._make_dialog_btn(btn_bar, "Copy", lambda: self._on_copy_slot(slot_num))
        copy_btn.pack(side="right", padx=(0, 8))

        close_btn = self._make_dialog_btn(btn_bar, "Close", _close)
        close_btn.pack(side="left")

        self._inspector_win = dlg
        dlg.focus_force()

    # ------------------------------------------------------------------
    # Settings Dialog
    # ------------------------------------------------------------------
    def _open_settings_on_main(self) -> None:
        if self._settings_win is not None:
            try:
                self._settings_win.lift()
                self._settings_win.focus_force()
                return
            except tk.TclError:
                self._settings_win = None

        t = self._theme
        cfg = self._config

        dlg = tk.Toplevel(self._root)
        dlg.title(f"{APP_NAME} Settings")
        dlg.configure(bg=t.bg_window)
        dlg.attributes("-topmost", True)
        dlg.resizable(False, False)

        def _close() -> None:
            self._settings_win = None
            try:
                dlg.destroy()
            except tk.TclError:
                pass

        dlg.protocol("WM_DELETE_WINDOW", _close)
        dlg.bind("<Escape>", lambda _e: _close())

        container = tk.Frame(dlg, bg=t.bg_window, padx=18, pady=16)
        container.pack(fill="both", expand=True)

        tk.Label(
            container,
            text=f"{APP_NAME} Settings",
            bg=t.bg_window,
            fg=t.fg_primary,
            font=(t.font_ui, 13, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            container,
            text=f"v{__version__} • Plain-text multi-slot clipboard manager",
            bg=t.bg_window,
            fg=t.fg_muted,
            font=(t.font_ui, 8),
            anchor="w",
        ).pack(fill="x", pady=(2, 12))

        # Variables
        mod_var = tk.StringVar(value=cfg.paste_modifiers)
        numpad_var = tk.BooleanVar(value=cfg.use_numpad)
        toggle_var = tk.StringVar(value=cfg.toggle_popup_hotkey)
        slots_var = tk.IntVar(value=cfg.slot_count)
        dedup_var = tk.BooleanVar(value=cfg.deduplicate)
        persist_var = tk.BooleanVar(value=cfg.persist_history)
        toast_var = tk.BooleanVar(value=cfg.show_paste_toast)
        snippets_enabled_var = tk.BooleanVar(value=cfg.snippets_enabled)
        exp_toast_var = tk.BooleanVar(value=cfg.show_expansion_toast)
        restore_var = tk.BooleanVar(value=cfg.restore_clipboard_after_paste)
        startup_var = tk.BooleanVar(value=cfg.start_with_os)

        # Hotkey section
        sec_hk = self._make_section(container, "Global Hotkeys")

        row1 = tk.Frame(sec_hk, bg=t.bg_card)
        row1.pack(fill="x", pady=(0, 6))
        tk.Label(
            row1,
            text="Paste slot modifiers:",
            bg=t.bg_card,
            fg=t.fg_secondary,
            font=(t.font_ui, 9),
        ).pack(side="left")

        presets = list(PRESET_MODIFIER_COMBOS)
        if cfg.paste_modifiers not in presets:
            presets.insert(0, cfg.paste_modifiers)

        mod_combo = ttk.Combobox(
            row1,
            textvariable=mod_var,
            values=presets,
            width=20,
            style="BC.TCombobox",
            font=(t.font_mono, 9),
        )
        mod_combo.pack(side="right")

        numpad_cb = self._make_checkbox(sec_hk, "Use Numpad keys (Numpad 1–N instead of top-row 1–N)", numpad_var)
        numpad_cb.pack(anchor="w", pady=(0, 6))

        preview_lbl = tk.Label(
            sec_hk,
            text="",
            bg=t.bg_badge,
            fg=t.fg_badge,
            font=(t.font_mono, 8),
            padx=8,
            pady=4,
            anchor="w",
        )
        preview_lbl.pack(fill="x", pady=(0, 8))

        row2 = tk.Frame(sec_hk, bg=t.bg_card)
        row2.pack(fill="x", pady=(0, 4))
        tk.Label(
            row2,
            text="Toggle popup hotkey:",
            bg=t.bg_card,
            fg=t.fg_secondary,
            font=(t.font_ui, 9),
        ).pack(side="left")
        toggle_entry = tk.Entry(
            row2,
            textvariable=toggle_var,
            bg=t.bg_window,
            fg=t.fg_primary,
            insertbackground=t.fg_primary,
            relief="flat",
            font=(t.font_mono, 9),
            width=22,
        )
        toggle_entry.pack(side="right", ipady=3)

        row3 = tk.Frame(sec_hk, bg=t.bg_card)
        row3.pack(fill="x", pady=(6, 0))
        tk.Label(
            row3,
            text="Number of clipboard slots (1–9):",
            bg=t.bg_card,
            fg=t.fg_secondary,
            font=(t.font_ui, 9),
        ).pack(side="left")
        slots_spin = tk.Spinbox(
            row3,
            from_=1,
            to=9,
            textvariable=slots_var,
            width=5,
            bg=t.bg_window,
            fg=t.fg_primary,
            buttonbackground=t.bg_button,
            insertbackground=t.fg_primary,
            relief="flat",
            font=(t.font_mono, 9),
        )
        slots_spin.pack(side="right", ipady=2)

        def _update_preview(*_args: object) -> None:
            try:
                mods = parse_modifiers(mod_var.get())
            except Exception:
                preview_lbl.configure(text="Invalid modifier combo (e.g. Ctrl+Alt+Shift)", fg=t.fg_danger)
                return
            try:
                n = max(1, min(9, int(slots_var.get())))
            except Exception:
                preview_lbl.configure(text="Enter a slot count between 1 and 9", fg=t.fg_danger)
                return
            first_key = "numpad1" if numpad_var.get() else "1"
            last_key = f"numpad{n}" if numpad_var.get() else str(n)
            first_str = HotkeySpec(mods, first_key).display()
            last_str = HotkeySpec(mods, last_key).display()
            if n == 1:
                preview_lbl.configure(text=f"Slot 1: {first_str}", fg=t.fg_badge)
            else:
                preview_lbl.configure(text=f"Slots 1–{n}:  {first_str}  through  {last_str}", fg=t.fg_badge)

        mod_var.trace_add("write", _update_preview)
        numpad_var.trace_add("write", _update_preview)
        slots_var.trace_add("write", _update_preview)
        _update_preview()

        # Behavior section
        sec_beh = self._make_section(container, "Behavior")

        self._make_checkbox(
            sec_beh, "Deduplicate copies (re-copying an item moves it to Slot 1)", dedup_var
        ).pack(anchor="w", pady=(0, 4))
        self._make_checkbox(
            sec_beh, "Persist clipboard slots across restarts", persist_var
        ).pack(anchor="w", pady=(0, 4))
        self._make_checkbox(
            sec_beh, "Show brief toast confirmation when pasting via hotkey", toast_var
        ).pack(anchor="w", pady=(0, 4))
        self._make_checkbox(
            sec_beh, "Enable programmable text shortcuts (e.g. -ex → example)", snippets_enabled_var
        ).pack(anchor="w", pady=(0, 4))
        self._make_checkbox(
            sec_beh, "Show brief toast confirmation when a text shortcut expands", exp_toast_var
        ).pack(anchor="w", pady=(0, 4))
        self._make_checkbox(
            sec_beh, "Restore Slot 1 to system clipboard after pasting another slot", restore_var
        ).pack(anchor="w", pady=(0, 4))
        if sys.platform in ("win32", "darwin"):
            startup_label = (
                "Start BetterClip automatically with Windows"
                if sys.platform == "win32"
                else "Start BetterClip automatically at macOS login"
            )
            self._make_checkbox(sec_beh, startup_label, startup_var).pack(anchor="w")

        # Status / validation message
        err_lbl = tk.Label(
            container,
            text="",
            bg=t.bg_window,
            fg=t.fg_danger,
            font=(t.font_ui, 8),
            wraplength=420,
            justify="left",
            anchor="w",
        )
        err_lbl.pack(fill="x", pady=(2, 8))

        def _save() -> None:
            try:
                mods = parse_modifiers(mod_var.get())
                mod_display = "+".join(HotkeySpec(mods, "1").display().split("+")[:-1])
            except ValueError as exc:
                err_lbl.configure(text=str(exc), fg=t.fg_danger)
                return

            toggle_raw = toggle_var.get().strip()
            toggle_display = ""
            if toggle_raw:
                try:
                    toggle_display = parse_hotkey(toggle_raw).display()
                except ValueError as exc:
                    err_lbl.configure(text=f"Toggle hotkey: {exc}", fg=t.fg_danger)
                    return

            try:
                slot_count = max(1, min(9, int(slots_var.get())))
            except (TypeError, ValueError):
                err_lbl.configure(text="Slot count must be between 1 and 9.", fg=t.fg_danger)
                return

            new_cfg = AppConfig(
                slot_count=slot_count,
                paste_modifiers=mod_display,
                use_numpad=bool(numpad_var.get()),
                slot_hotkeys={},
                toggle_popup_hotkey=toggle_display,
                deduplicate=bool(dedup_var.get()),
                persist_history=bool(persist_var.get()),
                show_paste_toast=bool(toast_var.get()),
                snippets_enabled=bool(snippets_enabled_var.get()),
                show_expansion_toast=bool(exp_toast_var.get()),
                restore_clipboard_after_paste=bool(restore_var.get()),
                max_item_chars=cfg.max_item_chars,
                start_with_os=bool(startup_var.get()),
            )

            # Check duplicate hotkey between toggle and slots
            bindings = new_cfg.all_hotkey_bindings()
            seen_specs: Dict[HotkeySpec, str] = {}
            for action, spec in bindings.items():
                if spec in seen_specs:
                    err_lbl.configure(
                        text=f"Duplicate hotkey {spec.display()} assigned to both {seen_specs[spec]} and {action}.",
                        fg=t.fg_danger,
                    )
                    return
                seen_specs[spec] = action

            ok, message = self._on_save_config(new_cfg)
            if ok:
                _close()
            else:
                err_lbl.configure(text=message, fg=t.fg_warning)

        btn_bar = tk.Frame(container, bg=t.bg_window)
        btn_bar.pack(fill="x", pady=(4, 0))

        self._make_dialog_btn(btn_bar, "Cancel", _close).pack(side="left")
        self._make_dialog_btn(
            btn_bar, "Save & Apply", _save, bg=t.bg_accent, hover_bg=t.bg_accent_hover
        ).pack(side="right")

        # Center on work area
        dlg.update_idletasks()
        wa_left, wa_top, wa_right, wa_bottom = self._get_work_area()
        w = max(460, dlg.winfo_reqwidth())
        h = dlg.winfo_reqheight()
        x = wa_left + (wa_right - wa_left - w) // 2
        y = wa_top + (wa_bottom - wa_top - h) // 2
        dlg.geometry(f"{w}x{h}+{x}+{y}")

        self._settings_win = dlg
        dlg.focus_force()

    def _make_section(self, parent: tk.Widget, title: str) -> tk.Frame:
        t = self._theme
        wrapper = tk.Frame(parent, bg=t.bg_window)
        wrapper.pack(fill="x", pady=(0, 10))
        tk.Label(
            wrapper,
            text=title.upper(),
            bg=t.bg_window,
            fg=t.fg_muted,
            font=(t.font_ui, 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))
        border = tk.Frame(wrapper, bg=t.border_card)
        border.pack(fill="x")
        inner = tk.Frame(border, bg=t.bg_card, padx=12, pady=10)
        inner.pack(fill="x", padx=1, pady=1)
        return inner

    def _make_checkbox(self, parent: tk.Widget, text: str, variable: tk.BooleanVar) -> tk.Checkbutton:
        t = self._theme
        return tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            bg=t.bg_card,
            fg=t.fg_secondary,
            activebackground=t.bg_card,
            activeforeground=t.fg_primary,
            selectcolor=t.bg_window,
            highlightthickness=0,
            bd=0,
            font=(t.font_ui, 9),
            cursor="hand2",
        )

    def _make_dialog_btn(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        bg: Optional[str] = None,
        hover_bg: Optional[str] = None,
    ) -> tk.Label:
        t = self._theme
        base_bg = bg or t.bg_button
        h_bg = hover_bg or t.bg_button_hover
        btn = tk.Label(
            parent,
            text=text,
            bg=base_bg,
            fg=t.fg_primary,
            font=(t.font_ui, 9, "bold"),
            padx=14,
            pady=6,
            cursor="hand2",
        )
        btn.bind("<Button-1>", lambda _e: command())
        btn.bind("<Enter>", lambda _e: btn.configure(bg=h_bg))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=base_bg))
        return btn

    # ------------------------------------------------------------------
    # Non-focus-stealing Paste Toast Overlay
    # ------------------------------------------------------------------
    def _build_toast(self) -> None:
        t = self._theme
        toast = tk.Toplevel(self._root)
        toast.overrideredirect(True)
        toast.attributes("-topmost", True)
        try:
            toast.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        toast.configure(bg=t.bg_accent)
        toast.withdraw()

        inner = tk.Frame(toast, bg=t.bg_toast, padx=12, pady=7)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        lbl = tk.Label(
            inner,
            text="",
            bg=t.bg_toast,
            fg=t.fg_primary,
            font=(t.font_ui, 9),
            anchor="w",
        )
        lbl.pack(fill="x")

        self._toast_win = toast
        self._toast_label = lbl

    def _show_toast_on_main(self, message: str, duration_ms: int = 1200) -> None:
        if self._toast_win is None or self._toast_label is None or self._closing:
            return
        if self._toast_after_id is not None:
            try:
                self._root.after_cancel(self._toast_after_id)
            except tk.TclError:
                pass
            self._toast_after_id = None

        self._toast_label.configure(text=message)
        self._toast_win.update_idletasks()
        w = min(420, max(180, self._toast_win.winfo_reqwidth() + 8))
        h = self._toast_win.winfo_reqheight()

        wa_left, wa_top, wa_right, wa_bottom = self._get_work_area()
        x = max(wa_left + 12, wa_right - w - 16)
        y = max(wa_top + 12, wa_bottom - h - 16)
        self._toast_win.geometry(f"{w}x{h}+{x}+{y}")
        self._configure_noactivate_overlay(self._toast_win.winfo_id())
        self._toast_win.deiconify()
        self._configure_noactivate_overlay(self._toast_win.winfo_id())
        self._toast_after_id = self._root.after(duration_ms, self._hide_toast_on_main)

    def _hide_toast_on_main(self) -> None:
        self._toast_after_id = None
        if self._toast_win is not None:
            try:
                self._toast_win.withdraw()
            except tk.TclError:
                pass

