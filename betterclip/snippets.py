"""Programmable plain-text shortcuts (text expansion) storage and matching engine."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

logger = logging.getLogger(__name__)

DELIMITERS = frozenset({" ", "\t", "\n", "\r"})


@dataclass(frozen=True)
class TextSnippet:
    """A single programmable text expansion shortcut."""

    id: str
    trigger: str
    replacement: str
    require_delimiter: bool = False  # False = expand immediately on last char
    case_sensitive: bool = False
    word_boundary: bool = True
    enabled: bool = True

    def normalized_trigger(self) -> str:
        return self.trigger if self.case_sensitive else self.trigger.lower()

    def preview_replacement(self, max_chars: int = 56) -> str:
        normalized = " ↵ ".join(
            part.strip()
            for part in self.replacement.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            if part.strip()
        )
        normalized = " ".join(normalized.split())
        if not normalized:
            return f"(whitespace, {len(self.replacement)} chars)"
        if len(normalized) <= max_chars:
            return normalized
        return normalized[: max_chars - 1].rstrip() + "…"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Optional["TextSnippet"]:
        trigger = data.get("trigger")
        replacement = data.get("replacement")
        if not isinstance(trigger, str) or not trigger or any(ch.isspace() for ch in trigger):
            return None
        if not isinstance(replacement, str) or replacement == "":
            return None
        sid = data.get("id")
        if not isinstance(sid, str) or not sid.strip():
            sid = uuid.uuid4().hex[:12]
        return cls(
            id=sid,
            trigger=trigger,
            replacement=replacement,
            require_delimiter=bool(data.get("require_delimiter", False)),
            case_sensitive=bool(data.get("case_sensitive", False)),
            word_boundary=bool(data.get("word_boundary", True)),
            enabled=bool(data.get("enabled", True)),
        )


def validate_snippet_fields(trigger: str, replacement: str) -> Tuple[str, str]:
    """Validate and clean snippet trigger & replacement strings."""
    cleaned_trigger = trigger.strip()
    if not cleaned_trigger:
        raise ValueError("Trigger cannot be empty.")
    if any(ch.isspace() for ch in cleaned_trigger):
        raise ValueError("Trigger cannot contain spaces, tabs, or newlines.")
    if len(cleaned_trigger) > 40:
        raise ValueError("Trigger must be 40 characters or fewer.")
    if not replacement:
        raise ValueError("Replacement text cannot be empty.")
    return cleaned_trigger, replacement


@dataclass(frozen=True)
class ExpansionMatch:
    """Result returned by SnippetExpander when typed input triggers a shortcut."""

    snippet: TextSnippet
    backspace_count: int
    replacement: str
    append_space: bool = False


SnippetListener = Callable[[List[TextSnippet]], None]


class SnippetStore:
    """Thread-safe persistent store of programmable text shortcuts."""

    def __init__(self, storage_path: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self._storage_path = storage_path
        self._snippets: List[TextSnippet] = []
        self._listeners: List[SnippetListener] = []
        if self._storage_path is not None:
            self.load()

    def subscribe(self, callback: SnippetListener) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unsubscribe(self, callback: SnippetListener) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def list_snippets(self) -> List[TextSnippet]:
        with self._lock:
            return list(self._snippets)

    def get(self, snippet_id: str) -> Optional[TextSnippet]:
        with self._lock:
            for item in self._snippets:
                if item.id == snippet_id:
                    return item
        return None

    def find_duplicate(self, trigger: str, exclude_id: Optional[str] = None) -> Optional[TextSnippet]:
        key = trigger.strip().lower()
        with self._lock:
            for item in self._snippets:
                if exclude_id and item.id == exclude_id:
                    continue
                if item.trigger.lower() == key:
                    return item
        return None

    def find_prefix_warning(
        self,
        trigger: str,
        require_delimiter: bool,
        exclude_id: Optional[str] = None,
    ) -> Optional[str]:
        """Warn if an immediate trigger shadows or is shadowed by another trigger."""
        key = trigger.strip().lower()
        if not key:
            return None
        with self._lock:
            for item in self._snippets:
                if not item.enabled or (exclude_id and item.id == exclude_id):
                    continue
                other = item.trigger.lower()
                if other == key:
                    continue
                if not item.require_delimiter and key.startswith(other):
                    return (
                        f"Existing immediate shortcut '{item.trigger}' is a prefix of '{trigger}'. "
                        f"Typing '{trigger}' will expand '{item.trigger}' first unless '{item.trigger}' waits for Space/Tab/Enter."
                    )
                if not require_delimiter and other.startswith(key):
                    return (
                        f"Immediate shortcut '{trigger}' is a prefix of existing shortcut '{item.trigger}' "
                        f"and will expand before you finish typing '{item.trigger}'."
                    )
        return None

    def add(
        self,
        trigger: str,
        replacement: str,
        *,
        require_delimiter: bool = False,
        case_sensitive: bool = False,
        word_boundary: bool = True,
        enabled: bool = True,
    ) -> TextSnippet:
        cleaned_trigger, cleaned_replacement = validate_snippet_fields(trigger, replacement)
        with self._lock:
            if self.find_duplicate(cleaned_trigger) is not None:
                raise ValueError(f"A shortcut with trigger {cleaned_trigger!r} already exists.")
            snippet = TextSnippet(
                id=uuid.uuid4().hex[:12],
                trigger=cleaned_trigger,
                replacement=cleaned_replacement,
                require_delimiter=bool(require_delimiter),
                case_sensitive=bool(case_sensitive),
                word_boundary=bool(word_boundary),
                enabled=bool(enabled),
            )
            self._snippets.append(snippet)
            self._save_locked()
            snapshot = list(self._snippets)
        self._notify(snapshot)
        return snippet

    def update(
        self,
        snippet_id: str,
        *,
        trigger: str,
        replacement: str,
        require_delimiter: bool = False,
        case_sensitive: bool = False,
        word_boundary: bool = True,
        enabled: bool = True,
    ) -> TextSnippet:
        cleaned_trigger, cleaned_replacement = validate_snippet_fields(trigger, replacement)
        with self._lock:
            if self.find_duplicate(cleaned_trigger, exclude_id=snippet_id) is not None:
                raise ValueError(f"Another shortcut already uses trigger {cleaned_trigger!r}.")
            for idx, existing in enumerate(self._snippets):
                if existing.id == snippet_id:
                    updated = TextSnippet(
                        id=snippet_id,
                        trigger=cleaned_trigger,
                        replacement=cleaned_replacement,
                        require_delimiter=bool(require_delimiter),
                        case_sensitive=bool(case_sensitive),
                        word_boundary=bool(word_boundary),
                        enabled=bool(enabled),
                    )
                    self._snippets[idx] = updated
                    self._save_locked()
                    snapshot = list(self._snippets)
                    break
            else:
                raise KeyError(f"Shortcut {snippet_id!r} not found.")
        self._notify(snapshot)
        return updated

    def set_enabled(self, snippet_id: str, enabled: bool) -> bool:
        snapshot: Optional[List[TextSnippet]] = None
        with self._lock:
            for idx, existing in enumerate(self._snippets):
                if existing.id == snippet_id:
                    if existing.enabled == bool(enabled):
                        return False
                    self._snippets[idx] = TextSnippet(
                        id=existing.id,
                        trigger=existing.trigger,
                        replacement=existing.replacement,
                        require_delimiter=existing.require_delimiter,
                        case_sensitive=existing.case_sensitive,
                        word_boundary=existing.word_boundary,
                        enabled=bool(enabled),
                    )
                    self._save_locked()
                    snapshot = list(self._snippets)
                    break
        if snapshot is not None:
            self._notify(snapshot)
            return True
        return False

    def delete(self, snippet_id: str) -> bool:
        snapshot: Optional[List[TextSnippet]] = None
        with self._lock:
            before = len(self._snippets)
            self._snippets = [s for s in self._snippets if s.id != snippet_id]
            if len(self._snippets) == before:
                return False
            self._save_locked()
            snapshot = list(self._snippets)
        self._notify(snapshot)
        return True

    def load(self) -> None:
        if self._storage_path is None or not self._storage_path.exists():
            return
        try:
            raw = json.loads(self._storage_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("Could not read snippets file %s; starting empty.", self._storage_path)
            return
        if not isinstance(raw, list):
            return

        loaded: List[TextSnippet] = []
        seen_triggers = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            snippet = TextSnippet.from_dict(item)
            if snippet is None:
                continue
            key = snippet.trigger.lower()
            if key in seen_triggers:
                continue
            seen_triggers.add(key)
            loaded.append(snippet)

        with self._lock:
            self._snippets = loaded

    def _save_locked(self) -> None:
        if self._storage_path is None:
            return
        payload = [s.to_dict() for s in self._snippets]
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
            logger.warning("Failed to persist snippets: %s", exc)

    def _notify(self, snapshot: List[TextSnippet]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for callback in listeners:
            try:
                callback(snapshot)
            except Exception:
                logger.exception("Error in snippet store subscriber")


class SnippetExpander:
    """Fast, thread-safe rolling-buffer matcher for immediate and delimiter shortcuts."""

    def __init__(self, max_buffer: int = 64) -> None:
        self._lock = threading.Lock()
        self._max_buffer = max(16, int(max_buffer))
        self._buffer: List[str] = []
        self._starts_at_boundary: bool = True
        self._immediate_snippets: List[TextSnippet] = []
        self._delimiter_snippets: List[TextSnippet] = []
        self._enabled: bool = True

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)
            if not self._enabled:
                self._buffer.clear()
                self._starts_at_boundary = True

    def is_enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def has_active_snippets(self) -> bool:
        with self._lock:
            return self._enabled and bool(self._immediate_snippets or self._delimiter_snippets)

    def set_snippets(self, snippets: List[TextSnippet]) -> None:
        immediate: List[TextSnippet] = []
        delimited: List[TextSnippet] = []
        for s in snippets:
            if not s.enabled:
                continue
            if s.require_delimiter:
                delimited.append(s)
            else:
                immediate.append(s)
        # Longest trigger first so more specific triggers win when both could match
        immediate.sort(key=lambda s: len(s.trigger), reverse=True)
        delimited.sort(key=lambda s: len(s.trigger), reverse=True)
        with self._lock:
            self._immediate_snippets = immediate
            self._delimiter_snippets = delimited

    def reset(self) -> None:
        """Reset typing buffer (call on focus change, click, navigation key, or Ctrl chord)."""
        with self._lock:
            self._buffer.clear()
            self._starts_at_boundary = True

    def on_backspace(self) -> None:
        """Reflect user pressing Backspace in the rolling typing buffer."""
        with self._lock:
            if self._buffer:
                self._buffer.pop()

    def _append_locked(self, ch: str) -> None:
        self._buffer.append(ch)
        while len(self._buffer) > self._max_buffer:
            dropped = self._buffer.pop(0)
            self._starts_at_boundary = dropped in DELIMITERS

    def _matches_suffix(self, text: str, snippet: TextSnippet) -> bool:
        trig = snippet.trigger
        if len(text) < len(trig):
            return False
        tail = text[-len(trig) :]
        if snippet.case_sensitive:
            if tail != trig:
                return False
        else:
            if tail.lower() != trig.lower():
                return False

        if snippet.word_boundary:
            start = len(text) - len(trig)
            if start == 0:
                return self._starts_at_boundary
            return text[start - 1] in DELIMITERS
        return True

    def on_char(self, ch: str) -> Optional[ExpansionMatch]:
        """Process one newly typed character (BEFORE it reaches the target app).

        If a match is returned, the caller should swallow this keystroke, erase
        `match.backspace_count` previously typed characters, and insert `match.replacement`
        (plus a trailing space if `match.append_space` is True).
        """
        if not ch or len(ch) != 1:
            return None

        with self._lock:
            if not self._enabled or not (self._immediate_snippets or self._delimiter_snippets):
                return None

            if ch in DELIMITERS:
                current = "".join(self._buffer)
                for snippet in self._delimiter_snippets:
                    if self._matches_suffix(current, snippet):
                        self._buffer.clear()
                        self._starts_at_boundary = True
                        return ExpansionMatch(
                            snippet=snippet,
                            backspace_count=len(snippet.trigger),
                            replacement=snippet.replacement,
                            append_space=(ch == " "),
                        )
                self._append_locked(ch)
                return None

            candidate = "".join(self._buffer) + ch
            for snippet in self._immediate_snippets:
                if self._matches_suffix(candidate, snippet):
                    self._buffer.clear()
                    # After inserting replacement, only treat as a fresh word boundary if
                    # the replacement itself ended with whitespace.
                    self._starts_at_boundary = bool(
                        snippet.replacement and snippet.replacement[-1] in DELIMITERS
                    )
                    return ExpansionMatch(
                        snippet=snippet,
                        backspace_count=max(0, len(snippet.trigger) - 1),
                        replacement=snippet.replacement,
                        append_space=False,
                    )

            self._append_locked(ch)
            return None
