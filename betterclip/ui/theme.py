"""Visual theme tokens (colors and typography) for BetterClip's Tkinter UI."""

from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    bg_window: str = "#0F172A"
    bg_header: str = "#111827"
    bg_footer: str = "#0B1120"
    bg_card: str = "#1E293B"
    bg_card_hover: str = "#263449"
    bg_card_empty: str = "#131C30"
    bg_input: str = "#1E293B"
    bg_button: str = "#273449"
    bg_button_hover: str = "#334155"
    bg_badge: str = "#1E1B4B"
    bg_slot_num: str = "#312E81"
    bg_slot_num_empty: str = "#1E293B"
    bg_accent: str = "#6366F1"
    bg_accent_hover: str = "#4F46E5"
    bg_active_pill: str = "#064E3B"
    bg_paused_pill: str = "#451A03"
    bg_warning: str = "#451A03"
    bg_danger_hover: str = "#7F1D1D"
    bg_toast: str = "#111827"

    border_outer: str = "#334155"
    border_subtle: str = "#1E293B"
    border_card: str = "#334155"
    border_card_hover: str = "#6366F1"
    border_warning: str = "#D97706"

    fg_primary: str = "#F8FAFC"
    fg_secondary: str = "#CBD5E1"
    fg_muted: str = "#64748B"
    fg_badge: str = "#C7D2FE"
    fg_slot_num: str = "#EEF2FF"
    fg_active_pill: str = "#34D399"
    fg_paused_pill: str = "#FBBF24"
    fg_warning: str = "#FDE68A"
    fg_danger: str = "#FCA5A5"

    font_ui: str = "SF Pro Text" if sys.platform == "darwin" else "Segoe UI"
    font_mono: str = "Menlo" if sys.platform == "darwin" else "Consolas"


DARK_THEME = Theme()
