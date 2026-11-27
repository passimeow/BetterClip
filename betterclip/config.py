"""Configuration management and cross-platform hotkey parsing for BetterClip."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from . import APP_NAME

CANONICAL_MODIFIER_ORDER: Tuple[str, ...] = ("ctrl", "alt", "shift", "meta")

MODIFIER_ALIASES: Dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "ctl": "ctrl",
    "alt": "alt",
    "option": "alt",
    "opt": "alt",
    "menu": "alt",
    "shift": "shift",
    "shft": "shift",
    "meta": "meta",
    "win": "meta",
    "windows": "meta",
    "super": "meta",
    "cmd": "meta",
    "command": "meta",
}

KEY_ALIASES: Dict[str, str] = {
    "`": "grave",
    "~": "grave",
    "backquote": "grave",
    "backtick": "grave",
    "tilde": "grave",
    "grave": "grave",
    "spacebar": "space",
    "space": "space",
    "esc": "escape",
    "escape": "escape",
    "return": "enter",
    "enter": "enter",
    "tab": "tab",
    "ins": "insert",
    "insert": "insert",
    "del": "delete",
    "delete": "delete",
    "home": "home",
    "end": "end",
    "pgup": "pageup",
    "pageup": "pageup",
    "pgdn": "pagedown",
    "pagedown": "pagedown",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
}

for _digit in range(10):
    KEY_ALIASES[f"num{_digit}"] = f"numpad{_digit}"
    KEY_ALIASES[f"numpad{_digit}"] = f"numpad{_digit}"
    KEY_ALIASES[f"kp{_digit}"] = f"numpad{_digit}"
    KEY_ALIASES[f"kp_{_digit}"] = f"numpad{_digit}"

VALID_SINGLE_KEYS = set("abcdefghijklmnopqrstuvwxyz0123456789")
VALID_NAMED_KEYS = (
    set(KEY_ALIASES.values())
    | {f"f{i}" for i in range(1, 25)}
    | {f"numpad{i}" for i in range(10)}
)

PRESET_MODIFIER_COMBOS: Tuple[str, ...] = (
    "Ctrl+Alt+Shift",
    "Ctrl+Alt",
    "Alt+Shift",
    "Ctrl+Shift",
)


@dataclass(frozen=True)
class HotkeySpec:
    """Normalized representation of a global keyboard shortcut."""

    modifiers: Tuple[str, ...]
    key: str

    def canonical(self) -> str:
        parts = list(self.modifiers) + [self.key]
        return "+".join(parts)

    def display(self, platform_name: Optional[str] = None) -> str:
        plat = platform_name or sys.platform
        mod_labels_win = {
            "ctrl": "Ctrl",
            "alt": "Alt",
            "shift": "Shift",
            "meta": "Win",
        }
        mod_labels_mac = {
            "ctrl": "Ctrl",
            "alt": "Option",
            "shift": "Shift",
            "meta": "Cmd",
        }
        mod_map = mod_labels_mac if plat == "darwin" else mod_labels_win
        parts = [mod_map[m] for m in self.modifiers]
        parts.append(_format_key_display(self.key))
        return "+".join(parts)


def _format_key_display(key: str) -> str:
    if len(key) == 1:
        return key.upper()
    if key.startswith("numpad"):
        return f"Numpad {key[6:]}"
    if key.startswith("f") and key[1:].isdigit():
        return key.upper()
    special = {
        "grave": "`",
        "pageup": "PageUp",
        "pagedown": "PageDown",
    }
    return special.get(key, key.capitalize())


def parse_modifiers(text: str) -> Tuple[str, ...]:
    """Parse a modifier-only string such as 'Ctrl+Alt+Shift'."""
    if not text or not text.strip():
        raise ValueError("Modifier combination cannot be empty.")
    tokens = [t.strip().lower() for t in text.replace("-", "+").split("+") if t.strip()]
    mods = set()
    for token in tokens:
        canonical = MODIFIER_ALIASES.get(token)
        if canonical is None:
            raise ValueError(f"Unknown modifier: {token!r}")
        mods.add(canonical)
    ordered = tuple(m for m in CANONICAL_MODIFIER_ORDER if m in mods)
    if not ordered:
        raise ValueError("At least one modifier key is required.")
    return ordered


def parse_hotkey(text: str, require_modifier: bool = True) -> HotkeySpec:
    """Parse a human-readable hotkey string into a normalized HotkeySpec."""
    if not text or not text.strip():
        raise ValueError("Hotkey cannot be empty.")

    raw_tokens = [t.strip().lower() for t in text.replace("-", "+").split("+") if t.strip()]
    if not raw_tokens:
        raise ValueError("Hotkey cannot be empty.")

    mods = set()
    keys: List[str] = []
    for token in raw_tokens:
        if token in MODIFIER_ALIASES:
            mods.add(MODIFIER_ALIASES[token])
        else:
            normalized = KEY_ALIASES.get(token, token)
            if normalized in VALID_SINGLE_KEYS or normalized in VALID_NAMED_KEYS:
                keys.append(normalized)
            else:
                raise ValueError(f"Unsupported key in hotkey {text!r}: {token!r}")

    if len(keys) != 1:
        raise ValueError(f"Hotkey {text!r} must contain exactly one main key.")
    ordered_mods = tuple(m for m in CANONICAL_MODIFIER_ORDER if m in mods)
    if require_modifier and not ordered_mods:
        raise ValueError(f"Global hotkey {text!r} must include at least one modifier.")

    return HotkeySpec(modifiers=ordered_mods, key=keys[0])


def format_hotkey(hotkey: HotkeySpec | str, platform_name: Optional[str] = None) -> str:
    """Format a HotkeySpec or raw string cleanly for display."""
    spec = hotkey if isinstance(hotkey, HotkeySpec) else parse_hotkey(hotkey, require_modifier=False)
    return spec.display(platform_name=platform_name)


def default_paste_modifiers(platform_name: Optional[str] = None) -> str:
    plat = platform_name or sys.platform
    return "Cmd+Option+Shift" if plat == "darwin" else "Ctrl+Alt+Shift"


def default_toggle_hotkey(platform_name: Optional[str] = None) -> str:
    plat = platform_name or sys.platform
    return "Cmd+Option+Shift+V" if plat == "darwin" else "Ctrl+Alt+Shift+V"


def get_data_dir() -> Path:
    """Return the platform-appropriate application data directory."""
    override = os.environ.get("BETTERCLIP_DATA_DIR")
    if override:
        path = Path(override).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        return path

    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        path = base / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg) if xdg else Path.home() / ".config"
        path = base / APP_NAME.lower()

    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class AppConfig:
    """User-configurable settings for BetterClip."""

    slot_count: int = 5
    paste_modifiers: str = field(default_factory=default_paste_modifiers)
    use_numpad: bool = False
    slot_hotkeys: Dict[str, str] = field(default_factory=dict)
    toggle_popup_hotkey: str = field(default_factory=default_toggle_hotkey)
    deduplicate: bool = True
    persist_history: bool = True
    show_paste_toast: bool = True
    snippets_enabled: bool = True
    show_expansion_toast: bool = True
    restore_clipboard_after_paste: bool = False
    max_item_chars: int = 1_000_000
    start_with_os: bool = False

    def __post_init__(self) -> None:
        self.slot_count = max(1, min(9, int(self.slot_count)))
        self.max_item_chars = max(1_000, int(self.max_item_chars))
        # Validate modifiers & toggle hotkey with safe fallback
        try:
            mods = parse_modifiers(self.paste_modifiers)
            self.paste_modifiers = "+".join(
                HotkeySpec(mods, "1").display().split("+")[:-1]
            )
        except ValueError:
            self.paste_modifiers = default_paste_modifiers()

        if self.toggle_popup_hotkey:
            try:
                self.toggle_popup_hotkey = parse_hotkey(self.toggle_popup_hotkey).display()
            except ValueError:
                self.toggle_popup_hotkey = default_toggle_hotkey()

    def get_slot_hotkey_spec(self, slot_number: int) -> HotkeySpec:
        """Return the HotkeySpec for 1-based slot_number."""
        override = self.slot_hotkeys.get(str(slot_number))
        if override:
            return parse_hotkey(override)
        mods = parse_modifiers(self.paste_modifiers)
        key = f"numpad{slot_number}" if self.use_numpad else str(slot_number)
        return HotkeySpec(modifiers=mods, key=key)

    def get_slot_hotkey_label(self, slot_number: int, platform_name: Optional[str] = None) -> str:
        return self.get_slot_hotkey_spec(slot_number).display(platform_name=platform_name)

    def get_toggle_hotkey_spec(self) -> Optional[HotkeySpec]:
        if not self.toggle_popup_hotkey or not self.toggle_popup_hotkey.strip():
            return None
        return parse_hotkey(self.toggle_popup_hotkey)

    def all_hotkey_bindings(self) -> Dict[str, HotkeySpec]:
        """Return mapping of action name -> HotkeySpec ('slot_1'..'slot_N', 'toggle_popup')."""
        bindings: Dict[str, HotkeySpec] = {}
        for slot in range(1, self.slot_count + 1):
            bindings[f"slot_{slot}"] = self.get_slot_hotkey_spec(slot)
        toggle = self.get_toggle_hotkey_spec()
        if toggle is not None:
            bindings["toggle_popup"] = toggle
        return bindings

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "AppConfig":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        if "slot_hotkeys" in filtered and not isinstance(filtered["slot_hotkeys"], dict):
            filtered["slot_hotkeys"] = {}
        return cls(**filtered)


def _atomic_write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def get_config_path(data_dir: Optional[Path] = None) -> Path:
    return (data_dir or get_data_dir()) / "config.json"


def get_history_path(data_dir: Optional[Path] = None) -> Path:
    return (data_dir or get_data_dir()) / "history.json"


def get_snippets_path(data_dir: Optional[Path] = None) -> Path:
    return (data_dir or get_data_dir()) / "snippets.json"


def load_config(path: Optional[Path] = None) -> AppConfig:
    """Load AppConfig from JSON, returning defaults if missing or invalid."""
    cfg_path = path or get_config_path()
    if not cfg_path.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return AppConfig.from_dict(raw)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    return AppConfig()


def save_config(config: AppConfig, path: Optional[Path] = None) -> Path:
    """Atomically persist AppConfig to JSON."""
    cfg_path = path or get_config_path()
    _atomic_write_json(cfg_path, config.to_dict())
    return cfg_path
