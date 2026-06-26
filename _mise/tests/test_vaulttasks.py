"""Unit tests for the I/O layer in vaulttasks.py — specifically the read path
that must not mistake a transient empty CLI response for an empty vault.

Run with `mise run test`, or `python3 -m unittest` from the project root.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

# This file lives at <root>/_mise/tests/; the shared lib is at <root>/_mise/lib.
_DOT_MISE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_DOT_MISE, "lib"))

import vaulttasks  # noqa: E402


class ObsidianReadTest(unittest.TestCase):
    """obsidian_read distinguishes a failed (empty) load from a valid result."""

    def test_returns_nonempty_output_without_retry(self):
        with mock.patch.object(vaulttasks, "obsidian", return_value="[]") as ob, \
                mock.patch.object(vaulttasks.time, "sleep") as slept:
            self.assertEqual(vaulttasks.obsidian_read("tasks", "format=json"), "[]")
            ob.assert_called_once()
            slept.assert_not_called()

    def test_retries_then_succeeds(self):
        # First call is the banner-only empty response, second is real output.
        with mock.patch.object(vaulttasks, "obsidian", side_effect=["", "[1,2]"]) as ob, \
                mock.patch.object(vaulttasks.time, "sleep") as slept:
            self.assertEqual(vaulttasks.obsidian_read("tasks"), "[1,2]")
            self.assertEqual(ob.call_count, 2)
            slept.assert_called_once()

    def test_raises_after_exhausting_retries(self):
        with mock.patch.object(vaulttasks, "obsidian", return_value="   ") as ob, \
                mock.patch.object(vaulttasks.time, "sleep"):
            with self.assertRaises(vaulttasks.ObsidianError):
                vaulttasks.obsidian_read("tasks", "format=json")
            self.assertEqual(ob.call_count, vaulttasks.READ_RETRIES)


class LoadActiveEmptyLoadTest(unittest.TestCase):
    """Regression: an empty CLI load must raise, not yield zero tasks (which
    silently resolved every dashboard 🆔 as MISSING)."""

    def test_empty_load_raises_instead_of_returning_empty_list(self):
        with mock.patch.object(vaulttasks, "obsidian", return_value="") as ob, \
                mock.patch.object(vaulttasks.time, "sleep"), \
                mock.patch.object(vaulttasks, "configure_taskline_statuses"):
            with self.assertRaises(vaulttasks.ObsidianError):
                vaulttasks.load_active("all")
            # Exhausts retries on the tasks read before ever reaching notasks.
            self.assertEqual(ob.call_count, vaulttasks.READ_RETRIES)

    def test_genuinely_empty_vault_returns_empty_list(self):
        # A working CLI emits "[]" for an empty result — that is valid, not a
        # failed load, so it must parse to zero tasks without raising.
        with mock.patch.object(vaulttasks, "obsidian_read", return_value="[]"), \
                mock.patch.object(vaulttasks, "configure_taskline_statuses"), \
                mock.patch.object(vaulttasks, "notasks_files", return_value=set()):
            self.assertEqual(vaulttasks.load_active("all"), [])


class CreatedInferenceLoadTest(unittest.TestCase):
    """load_active fills a missing ➕ created date from the note (name/frontmatter)."""

    def test_infers_created_from_name_and_frontmatter(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "Projects"))
        with open(os.path.join(root, "Projects", "Sample.md"), "w", encoding="utf-8") as fh:
            fh.write("---\ncreated: 2025-01-02 09:00\n---\nbody\n")
        rows = json.dumps([
            {"file": "Daily/2026-06-14 Sun.md", "line": 1, "text": "- [ ] from daily 🆔 aaaaaa"},
            {"file": "Projects/Sample.md", "line": 2, "text": "- [ ] from project 🆔 bbbbbb"},
            {"file": "Daily/2026-06-14 Sun.md", "line": 3,
             "text": "- [ ] explicit ➕ 2024-01-01 🆔 cccccc"},
            {"file": "Projects/NoFm.md", "line": 4, "text": "- [ ] nothing to infer 🆔 dddddd"},
        ])
        with mock.patch.object(vaulttasks, "obsidian_read", return_value=rows), \
                mock.patch.object(vaulttasks, "configure_taskline_statuses"), \
                mock.patch.object(vaulttasks, "notasks_files", return_value=set()), \
                mock.patch.object(vaulttasks, "_project_root", return_value=root):
            by_id = {t.id: t for t in vaulttasks.load_active("all")}
        self.assertEqual(by_id["aaaaaa"].created, "2026-06-14")  # from the dated file name
        self.assertEqual(by_id["bbbbbb"].created, "2025-01-02")  # from the note frontmatter
        self.assertEqual(by_id["cccccc"].created, "2024-01-01")  # explicit ➕ is left untouched
        self.assertIsNone(by_id["dddddd"].created)               # no name date, unreadable note


if __name__ == "__main__":
    unittest.main()
