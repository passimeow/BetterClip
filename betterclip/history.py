"""Thread-safe multi-slot plain-text clipboard history with JSON persistence."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClipboardEntry:
    """A single plain-text item held in a BetterClip slot."""

    text: str
    copied_at: float

    @property
    def char_count(self) -> int:
        return len(self.text)

    @property
    def line_count(self) -> int:
        return self.text.count("\n") + 1

    def single_line_preview(self, max_chars: int = 64) -> str:
        """Compact one-line preview suitable for tray menus and toast popups."""
        if not self.text.strip():
            return f"(whitespace, {len(self.text)} chars)"
        normalized = " ↵ ".join(
            part.strip() for part in self.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            if part.strip()
        )
        normalized = " ".join(normalized.split())
        if len(normalized) <= max_chars:
            return normalized
        return normalized[: max_chars - 1].rstrip() + "…"

    def multiline_preview(self, max_lines: int = 2, max_chars_per_line: int = 68) -> str:
        """Clean two-line preview suitable for the popup viewer cards."""
        if not self.text.strip():
            return f"(whitespace only — {len(self.text)} chars)"
        raw_lines = self.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        # Trim leading blank lines so previews show meaningful content first
        while raw_lines and not raw_lines[0].strip():
            raw_lines.pop(0)
        if not raw_lines:
            return f"(whitespace only — {len(self.text)} chars)"

        rendered: List[str] = []
        for idx, line in enumerate(raw_lines[:max_lines]):
            cleaned = line.replace("\t", "    ").strip()
            if len(cleaned) > max_chars_per_line:
                cleaned = cleaned[: max_chars_per_line - 1].rstrip() + "…"
            rendered.append(cleaned)

        if len(raw_lines) > max_lines and rendered:
            if not rendered[-1].endswith("…"):
                if len(rendered[-1]) >= max_chars_per_line:
                    rendered[-1] = rendered[-1][: max_chars_per_line - 1].rstrip() + "…"
                else:
                    rendered[-1] = rendered[-1] + " …"
        return "\n".join(rendered)

    def relative_time(self, now: Optional[float] = None) -> str:
        """Human-friendly elapsed time since this item was copied."""
        current = time.time() if now is None else now
        delta = max(0, int(current - self.copied_at))
        if delta < 5:
            return "just now"
        if delta < 60:
            return f"{delta}s ago"
        minutes = delta // 60
        if minutes < 60:
            return f"{minutes}m ago"
        hours = minutes // 60
        if hours < 24:
            return f"{hours}h ago"
        days = hours // 24
        return f"{days}d ago"

    def to_dict(self) -> dict:
        return {"text": self.text, "copied_at": self.copied_at}

    @classmethod
    def from_dict(cls, data: dict) -> Optional["ClipboardEntry"]:
        text = data.get("text")
        if not isinstance(text, str) or text == "":
            return None
        copied_at = data.get("copied_at", time.time())
        try:
            ts = float(copied_at)
        except (TypeError, ValueError):
            ts = time.time()
        return cls(text=text, copied_at=ts)


HistoryListener = Callable[[List[ClipboardEntry]], None]


class ClipboardHistory:
    """Thread-safe N-slot most-recent-first clipboard history."""

    def __init__(
        self,
        max_slots: int = 5,
        deduplicate: bool = True,
        max_item_chars: int = 1_000_000,
        storage_path: Optional[Path] = None,
        persist: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self._max_slots = max(1, min(9, int(max_slots)))
        self._deduplicate = bool(deduplicate)
        self._max_item_chars = max(1_000, int(max_item_chars))
        self._storage_path = storage_path
        self._persist = bool(persist)
        self._entries: List[ClipboardEntry] = []
        self._listeners: List[HistoryListener] = []

        if self._persist and self._storage_path is not None:
            self.load()

    @property
    def max_slots(self) -> int:
        with self._lock:
            return self._max_slots

    def subscribe(self, callback: HistoryListener) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unsubscribe(self, callback: HistoryListener) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def configure(
        self,
        *,
        max_slots: Optional[int] = None,
        deduplicate: Optional[bool] = None,
        max_item_chars: Optional[int] = None,
        persist: Optional[bool] = None,
    ) -> None:
        """Update history behavior live when settings change."""
        changed = False
        snapshot: Optional[List[ClipboardEntry]] = None
        with self._lock:
            if max_slots is not None:
                clamped = max(1, min(9, int(max_slots)))
                if clamped != self._max_slots:
                    self._max_slots = clamped
                    if len(self._entries) > self._max_slots:
                        self._entries = self._entries[: self._max_slots]
                    changed = True
            if deduplicate is not None:
                self._deduplicate = bool(deduplicate)
            if max_item_chars is not None:
                self._max_item_chars = max(1_000, int(max_item_chars))
            if persist is not None:
                self._persist = bool(persist)
                if not self._persist and self._storage_path and self._storage_path.exists():
                    try:
                        self._storage_path.unlink()
                    except OSError:
                        pass
                elif self._persist:
                    self._save_locked()
            if changed:
                self._save_locked()
                snapshot = list(self._entries)

        if snapshot is not None:
            self._notify(snapshot)

    def add(self, text: str, copied_at: Optional[float] = None) -> bool:
        """Push copied text into Slot 1, shifting older items down.

        Returns True if the visible slot list changed, False if ignored/unchanged.
        """
        if not isinstance(text, str) or text == "":
            return False
        if len(text) > self._max_item_chars:
            logger.info(
                "Skipping clipboard item (%d chars exceeds limit %d).",
                len(text),
                self._max_item_chars,
            )
            return False

        ts = time.time() if copied_at is None else float(copied_at)
        snapshot: Optional[List[ClipboardEntry]] = None

        with self._lock:
            if self._entries and self._entries[0].text == text:
                # Same text copied again consecutively — update timestamp only,
                # never push duplicates into Slot 2.
                self._entries[0] = ClipboardEntry(text=text, copied_at=ts)
                self._save_locked()
                return False

            if self._deduplicate:
                self._entries = [e for e in self._entries if e.text != text]

            self._entries.insert(0, ClipboardEntry(text=text, copied_at=ts))
            self._entries = self._entries[: self._max_slots]
            self._save_locked()
            snapshot = list(self._entries)

        if snapshot is not None:
            self._notify(snapshot)
        return True

    def get_slot(self, slot_number: int) -> Optional[ClipboardEntry]:
        """Return the entry at 1-based slot_number, or None if empty."""
        if slot_number < 1:
            return None
        with self._lock:
            idx = slot_number - 1
            if idx < len(self._entries):
                return self._entries[idx]
            return None

    def entries(self) -> List[ClipboardEntry]:
        """Return a snapshot copy of all current entries (Slot 1 first)."""
        with self._lock:
            return list(self._entries)

    def remove_slot(self, slot_number: int) -> bool:
        """Remove the entry at 1-based slot_number."""
        if slot_number < 1:
            return False
        snapshot: Optional[List[ClipboardEntry]] = None
        with self._lock:
            idx = slot_number - 1
            if idx >= len(self._entries):
                return False
            del self._entries[idx]
            self._save_locked()
            snapshot = list(self._entries)
        if snapshot is not None:
            self._notify(snapshot)
        return True

    def clear(self) -> bool:
        """Clear all stored clipboard slots."""
        snapshot: Optional[List[ClipboardEntry]] = None
        with self._lock:
            if not self._entries:
                return False
            self._entries.clear()
            self._save_locked()
            snapshot = []
        self._notify(snapshot)
        return True

    def load(self) -> None:
        """Load saved entries from JSON if storage_path exists."""
        if self._storage_path is None or not self._storage_path.exists():
            return
        try:
            raw = json.loads(self._storage_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("Could not read history file %s; starting empty.", self._storage_path)
            return

        if not isinstance(raw, list):
            return

        loaded: List[ClipboardEntry] = []
        seen = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            entry = ClipboardEntry.from_dict(item)
            if entry is None or len(entry.text) > self._max_item_chars:
                continue
            if self._deduplicate and entry.text in seen:
                continue
            seen.add(entry.text)
            loaded.append(entry)
            if len(loaded) >= self._max_slots:
                break

        with self._lock:
            self._entries = loaded

    def _save_locked(self) -> None:
        if not self._persist or self._storage_path is None:
            return
        payload = [entry.to_dict() for entry in self._entries]
        try:
            self._storage_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{self._storage_path.name}.",
                suffix=".tmp",
                dir=str(self._storage_path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, indent=2, ensure_ascii=False)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_name, self._storage_path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            logger.warning("Failed to persist clipboard history: %s", exc)

    def _notify(self, snapshot: List[ClipboardEntry]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for callback in listeners:
            try:
                callback(snapshot)
            except Exception:
                logger.exception("Error in clipboard history subscriber")
