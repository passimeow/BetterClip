"""Unit tests for betterclip.history."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from betterclip.history import ClipboardEntry, ClipboardHistory


class TestClipboardHistory(unittest.TestCase):
    def test_five_slot_fifo_ring_buffer(self) -> None:
        hist = ClipboardHistory(max_slots=5, persist=False)
        for i in range(1, 8):
            hist.add(f"item {i}", copied_at=1000.0 + i)

        texts = [e.text for e in hist.entries()]
        self.assertEqual(texts, ["item 7", "item 6", "item 5", "item 4", "item 3"])
        self.assertEqual(hist.get_slot(1).text, "item 7")
        self.assertEqual(hist.get_slot(5).text, "item 3")
        self.assertIsNone(hist.get_slot(6))
        self.assertIsNone(hist.get_slot(0))

    def test_consecutive_duplicate_does_not_shift_slots(self) -> None:
        hist = ClipboardHistory(max_slots=5, persist=False)
        self.assertTrue(hist.add("alpha", copied_at=10.0))
        self.assertFalse(hist.add("alpha", copied_at=20.0))
        self.assertEqual([e.text for e in hist.entries()], ["alpha"])
        self.assertEqual(hist.get_slot(1).copied_at, 20.0)

    def test_deduplication_promotes_existing_slot(self) -> None:
        hist = ClipboardHistory(max_slots=5, deduplicate=True, persist=False)
        for item in ("one", "two", "three", "four"):
            hist.add(item)
        # Current: [four, three, two, one]
        self.assertTrue(hist.add("two"))
        self.assertEqual([e.text for e in hist.entries()], ["two", "four", "three", "one"])

    def test_deduplication_disabled_allows_older_duplicates(self) -> None:
        hist = ClipboardHistory(max_slots=5, deduplicate=False, persist=False)
        hist.add("one")
        hist.add("two")
        hist.add("one")
        self.assertEqual([e.text for e in hist.entries()], ["one", "two", "one"])

    def test_empty_and_oversized_items_ignored(self) -> None:
        hist = ClipboardHistory(max_slots=5, max_item_chars=1_000, persist=False)
        self.assertFalse(hist.add(""))
        self.assertFalse(hist.add("x" * 1_001))
        self.assertEqual(hist.entries(), [])
        self.assertTrue(hist.add("x" * 1_000))
        self.assertEqual(len(hist.entries()), 1)

    def test_persistence_unicode_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            hist1 = ClipboardHistory(max_slots=5, storage_path=path, persist=True)
            hist1.add("Hello 👋\nLine 2")
            hist1.add("café — naïve")
            self.assertTrue(path.exists())

            hist2 = ClipboardHistory(max_slots=5, storage_path=path, persist=True)
            self.assertEqual([e.text for e in hist2.entries()], ["café — naïve", "Hello 👋\nLine 2"])

            # Disabling persistence cleans up disk file
            hist2.configure(persist=False)
            self.assertFalse(path.exists())

    def test_remove_clear_resize_and_subscribers(self) -> None:
        events = []
        hist = ClipboardHistory(max_slots=5, persist=False)
        hist.subscribe(lambda snap: events.append([e.text for e in snap]))

        for item in ("a", "b", "c", "d"):
            hist.add(item)
        self.assertTrue(hist.remove_slot(2))  # removes 'c'
        self.assertEqual([e.text for e in hist.entries()], ["d", "b", "a"])

        hist.configure(max_slots=2)
        self.assertEqual([e.text for e in hist.entries()], ["d", "b"])

        self.assertTrue(hist.clear())
        self.assertFalse(hist.clear())
        self.assertEqual(events[-1], [])

    def test_entry_previews_and_relative_time(self) -> None:
        entry = ClipboardEntry(text="   \nFirst line\nSecond line\nThird line", copied_at=1000.0)
        self.assertEqual(entry.line_count, 4)
        self.assertIn("First line", entry.single_line_preview(40))
        self.assertEqual(entry.multiline_preview(max_lines=2), "First line\nSecond line …")
        self.assertEqual(entry.relative_time(now=1002.0), "just now")
        self.assertEqual(entry.relative_time(now=1045.0), "45s ago")
        self.assertEqual(entry.relative_time(now=1180.0), "3m ago")
        self.assertEqual(entry.relative_time(now=1000.0 + 7200), "2h ago")

        ws = ClipboardEntry(text="   \t  ", copied_at=1000.0)
        self.assertIn("whitespace", ws.single_line_preview())


if __name__ == "__main__":
    unittest.main()
