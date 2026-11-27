"""Unit tests for programmable plain-text shortcuts (SnippetStore & SnippetExpander)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from betterclip.snippets import SnippetExpander, SnippetStore, TextSnippet


class TestSnippetStore(unittest.TestCase):
    def test_crud_validation_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snippets.json"
            events = []
            store = SnippetStore(storage_path=path)
            store.subscribe(lambda snaps: events.append(len(snaps)))

            s1 = store.add("-ex", "example")
            s2 = store.add("-sig", "Best regards,\nJoe", require_delimiter=True)
            self.assertEqual(len(store.list_snippets()), 2)
            self.assertEqual(events, [1, 2])
            self.assertTrue(path.exists())

            # Duplicate rejected (case-insensitive)
            with self.assertRaises(ValueError):
                store.add("-EX", "another")

            # Whitespace in trigger rejected
            with self.assertRaises(ValueError):
                store.add("-e x", "bad")

            # Empty replacement rejected
            with self.assertRaises(ValueError):
                store.add("-ok", "")

            # Update & toggle
            updated = store.update(s1.id, trigger="-ex", replacement="example updated", case_sensitive=True)
            self.assertEqual(updated.replacement, "example updated")
            self.assertTrue(updated.case_sensitive)
            self.assertTrue(store.set_enabled(s2.id, False))

            # Reload from disk
            reloaded = SnippetStore(storage_path=path)
            items = reloaded.list_snippets()
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0].replacement, "example updated")
            self.assertTrue(items[0].case_sensitive)
            self.assertFalse(items[1].enabled)

            # Delete
            self.assertTrue(reloaded.delete(s1.id))
            self.assertEqual(len(reloaded.list_snippets()), 1)

    def test_prefix_collision_warnings(self) -> None:
        store = SnippetStore()
        store.add("-ex", "example", require_delimiter=False)

        warn = store.find_prefix_warning("-ext", require_delimiter=False)
        self.assertIsNotNone(warn)
        self.assertIn("-ex", warn)

        # No warning if the prefix waits for delimiter
        store2 = SnippetStore()
        store2.add("-ex", "example", require_delimiter=True)
        self.assertIsNone(store2.find_prefix_warning("-ext", require_delimiter=True))


class TestSnippetExpander(unittest.TestCase):
    def _type_string(self, expander: SnippetExpander, text: str):
        matches = []
        for ch in text:
            m = expander.on_char(ch)
            if m is not None:
                matches.append(m)
        return matches

    def test_immediate_expansion_at_start_and_after_space(self) -> None:
        exp = SnippetExpander()
        exp.set_snippets([TextSnippet(id="1", trigger="-ex", replacement="example")])

        matches = self._type_string(exp, "-ex")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].backspace_count, 2)
        self.assertEqual(matches[0].replacement, "example")
        self.assertFalse(matches[0].append_space)

        # Immediately typing -ex with NO space after 'example' should NOT expand (word boundary!)
        self.assertEqual(self._type_string(exp, "-ex"), [])

        # Typing space then -ex SHOULD expand
        matches2 = self._type_string(exp, " -ex")
        self.assertEqual(len(matches2), 1)
        self.assertEqual(matches2[0].replacement, "example")

    def test_word_boundary_blocks_mid_word_triggers(self) -> None:
        exp = SnippetExpander()
        exp.set_snippets([TextSnippet(id="1", trigger="-ex", replacement="example", word_boundary=True)])
        self.assertEqual(self._type_string(exp, "co-ex"), [])

        # Disabling word_boundary allows mid-word expansion
        exp.reset()
        exp.set_snippets([TextSnippet(id="1", trigger="-ex", replacement="example", word_boundary=False)])
        matches = self._type_string(exp, "co-ex")
        self.assertEqual(len(matches), 1)

    def test_case_insensitive_default_and_case_sensitive_option(self) -> None:
        exp = SnippetExpander()
        exp.set_snippets([TextSnippet(id="1", trigger="-ex", replacement="example", case_sensitive=False)])
        matches = self._type_string(exp, "-EX")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].replacement, "example")

        exp.reset()
        exp.set_snippets([TextSnippet(id="2", trigger="-ex", replacement="example", case_sensitive=True)])
        self.assertEqual(self._type_string(exp, "-EX"), [])
        exp.reset()
        self.assertEqual(len(self._type_string(exp, "-ex")), 1)

    def test_backspace_editing_and_reset(self) -> None:
        exp = SnippetExpander()
        exp.set_snippets([TextSnippet(id="1", trigger="-ex", replacement="example")])

        self.assertEqual(self._type_string(exp, "-ed"), [])
        exp.on_backspace()
        m = exp.on_char("x")
        self.assertIsNotNone(m)
        self.assertEqual(m.backspace_count, 2)

        # Mid-word followed by reset (e.g. clicking a new field) restores fresh word boundary
        self.assertEqual(self._type_string(exp, "hello"), [])
        exp.reset()
        self.assertEqual(len(self._type_string(exp, "-ex")), 1)

    def test_delimiter_mode_with_space_tab_enter(self) -> None:
        exp = SnippetExpander()
        exp.set_snippets([TextSnippet(id="1", trigger="-ext", replacement="extension", require_delimiter=True)])

        # Does not expand on last char alone
        self.assertEqual(self._type_string(exp, "-ext"), [])
        # Expands on Space and preserves trailing space
        m_space = exp.on_char(" ")
        self.assertIsNotNone(m_space)
        self.assertEqual(m_space.backspace_count, 4)
        self.assertTrue(m_space.append_space)

        # Expands on Tab without trailing space
        self.assertEqual(self._type_string(exp, "-ext"), [])
        m_tab = exp.on_char("\t")
        self.assertIsNotNone(m_tab)
        self.assertEqual(m_tab.backspace_count, 4)
        self.assertFalse(m_tab.append_space)

    def test_disabled_or_paused_never_expands(self) -> None:
        exp = SnippetExpander()
        exp.set_snippets([TextSnippet(id="1", trigger="-ex", replacement="example", enabled=False)])
        self.assertEqual(self._type_string(exp, "-ex"), [])

        exp.set_snippets([TextSnippet(id="1", trigger="-ex", replacement="example", enabled=True)])
        exp.set_enabled(False)
        self.assertEqual(self._type_string(exp, "-ex"), [])
        exp.set_enabled(True)
        self.assertEqual(len(self._type_string(exp, "-ex")), 1)

    def test_long_buffer_tracks_word_boundary_accurately(self) -> None:
        exp = SnippetExpander(max_buffer=16)
        exp.set_snippets([TextSnippet(id="1", trigger="-ex", replacement="example")])

        # Long unbroken word + -ex should NOT expand
        self.assertEqual(self._type_string(exp, "a" * 30 + "-ex"), [])
        # Space after long word + -ex SHOULD expand
        self.assertEqual(len(self._type_string(exp, " -ex")), 1)


if __name__ == "__main__":
    unittest.main()
