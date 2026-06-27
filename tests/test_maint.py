"""Unit tests for the tm CLI: dashboard path guards and broken-reference exit codes."""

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


if __name__ == "__main__":
    unittest.main()
