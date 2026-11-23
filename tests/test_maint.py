"""Unit tests for the tm CLI: dashboard path guards and broken-reference exit codes."""

import contextlib
import io
import os
import unittest

import pytest

from ordo import taskline, vault
from ordo.cli import maint


class CheckDashboardGuards(unittest.TestCase):
    """Precondition failures raise a typed error (main turns it into an exit)."""

    @pytest.fixture(autouse=True)
    def _bind_root(self, tmp_path_factory):
        self._root = str(tmp_path_factory.mktemp("vault"))

    def test_missing_file_raises(self):
        with self.assertRaises(vault.RefError):
            maint.check_dashboard("nope.md", self._root)

    def test_directory_raises(self):
        os.makedirs(os.path.join(self._root, "sub"))
        with self.assertRaises(vault.RefError):
            maint.check_dashboard("sub", self._root)

    def test_escaping_path_raises(self):
        with self.assertRaises(vault.RefError):
            maint.check_dashboard("../escape.md", self._root)


class CheckDashboardExitCodes(unittest.TestCase):
    @pytest.fixture(autouse=True)
    def _vault(self, tmp_path_factory):
        self._root = str(tmp_path_factory.mktemp("vault"))
        # load_active reconfigures taskline's global status map; reset it after.
        self.addCleanup(taskline.configure_status_types)

    def _write(self, rel, text):
        full = os.path.join(self._root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)

    def _dashboard(self, *ids):
        arr = ",".join(f"'{i}'" for i in ids)
        self._write("Dash.md", f"```tasks\nfilter by function [{arr}].includes(task.id)\n```\n")

    def test_repeat_reference_is_not_broken(self):
        # The same id in two sections is a REPEAT (informational), exit 0.
        self._write("Tasks.md", "- [ ] one 🆔 aaaaaa\n")
        self._dashboard("aaaaaa", "aaaaaa")
        self.assertEqual(maint.check_dashboard("Dash.md", self._root), 0)

    def test_missing_reference_is_broken(self):
        self._write("Tasks.md", "- [ ] one 🆔 aaaaaa\n")
        self._dashboard("zzzzzz")
        self.assertEqual(maint.check_dashboard("Dash.md", self._root), 1)

    def test_ambiguous_id_is_broken(self):
        # One id carried by two tasks is a genuine DUPLICATE, exit 1.
        self._write("Tasks.md", "- [ ] one 🆔 aaaaaa\n- [ ] two 🆔 aaaaaa\n")
        self._dashboard("aaaaaa")
        self.assertEqual(maint.check_dashboard("Dash.md", self._root), 1)

    def test_done_reference_is_not_broken(self):
        # A completed task stays referenced on purpose; exit 0.
        self._write("Tasks.md", "- [x] one ✅ 2026-01-01 🆔 aaaaaa\n")
        self._dashboard("aaaaaa")
        self.assertEqual(maint.check_dashboard("Dash.md", self._root), 0)


class Resolve(unittest.TestCase):
    @pytest.fixture(autouse=True)
    def _vault(self, tmp_path_factory):
        self._root = str(tmp_path_factory.mktemp("vault"))
        self.addCleanup(taskline.configure_status_types)

    def _write(self, rel, text):
        full = os.path.join(self._root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)

    def _resolve(self, ids):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            maint.resolve(ids, self._root)
        return buf.getvalue()

    def test_unique_id_resolves(self):
        self._write("Tasks.md", "- [ ] one 🆔 aaaaaa\n")
        self.assertIn("Tasks.md:1", self._resolve("aaaaaa"))

    def test_missing_id(self):
        self._write("Tasks.md", "- [ ] one 🆔 aaaaaa\n")
        self.assertIn("zzzzzz\tMISSING", self._resolve("zzzzzz"))

    def test_duplicate_id_is_not_reported_missing(self):
        # An id on two tasks must read as DUPLICATE (with both locations), not
        # MISSING — the user should de-duplicate, not hunt for a missing task.
        self._write("Tasks.md", "- [ ] one 🆔 aaaaaa\n- [ ] two 🆔 aaaaaa\n")
        out = self._resolve("aaaaaa")
        self.assertIn("aaaaaa\tDUPLICATE", out)
        self.assertIn("Tasks.md:1", out)
        self.assertIn("Tasks.md:2", out)
        self.assertNotIn("MISSING", out)


if __name__ == "__main__":
    unittest.main()


class ReviewBaseline(unittest.TestCase):
    @pytest.fixture(autouse=True)
    def _vault(self, tmp_path_factory):
        self._root = str(tmp_path_factory.mktemp("vault"))
        self._baseline = os.path.join(str(tmp_path_factory.mktemp("state")), "ordo", "baseline.json")
        self.addCleanup(taskline.configure_status_types)

    def _write(self, text):
        with open(os.path.join(self._root, "Tasks.md"), "w", encoding="utf-8") as fh:
            fh.write(text)

    def _changes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            maint.changes(self._root, self._baseline, None)
        return out.getvalue()

    def test_changes_without_a_recorded_review_fails(self):
        self._write("- [ ] one 🆔 aaaaaa\n")
        with self.assertRaises(ValueError):
            maint.changes(self._root, self._baseline, None)

    def test_an_edit_shows_until_it_is_marked_reviewed(self):
        self._write("- [ ] one 🆔 aaaaaa\n")
        with contextlib.redirect_stderr(io.StringIO()):
            maint.mark_reviewed(self._root, self._baseline, None, "2026-01-01")
        self.assertEqual(self._changes(), "")
        self._write("- [ ] one, already booked 🆔 aaaaaa\n    - by phone\n")
        self.assertEqual(
            self._changes(),
            "edited\tTasks.md:1\treviewed 2026-01-01\n"
            "  - - [ ] one 🆔 aaaaaa\n"
            "  + - [ ] one, already booked 🆔 aaaaaa\n"
            "      + - by phone\n",
        )
        with contextlib.redirect_stderr(io.StringIO()):
            maint.mark_reviewed(self._root, self._baseline, None, "2026-01-09")
        self.assertEqual(self._changes(), "")

    def test_a_malformed_baseline_is_refused(self):
        os.makedirs(os.path.dirname(self._baseline))
        with open(self._baseline, "w", encoding="utf-8") as fh:
            fh.write('{"tasks": 3}')
        with self.assertRaises(ValueError):
            maint.load_baseline(self._baseline)
