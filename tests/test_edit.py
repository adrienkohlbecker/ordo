"""Unit tests for the te CLI wiring: transform selection.

These exercise the thin glue in ordo.cli.edit (argparse → taskline transform)
that carries the per-subcommand mapping and the "nothing to do" contract. Target
resolution and its drift expectations live in ``ordo.taskedit`` (test_taskedit).
"""

import unittest

from ordo.cli import edit

TODAY = "2026-06-14"


def _args(argv):
    return edit.build_parser().parse_args(argv)


class MakeTransform(unittest.TestCase):
    def test_set_without_ops_raises(self):
        with self.assertRaises(edit.UsageError):
            edit.make_transform(_args(["set"]), TODAY, root=".")

    def test_set_add_tag(self):
        transform = edit.make_transform(_args(["set", "--add-tag", "x"]), TODAY, root=".")
        self.assertEqual(transform("- [ ] a"), "- [ ] a #x")

    def test_set_due_date(self):
        transform = edit.make_transform(_args(["set", "--due", "2026-09-09"]), TODAY, root=".")
        self.assertEqual(transform("- [ ] a"), "- [ ] a 📅 2026-09-09")

    def test_complete_marks_done(self):
        transform = edit.make_transform(_args(["complete"]), TODAY, root=".")
        self.assertEqual(transform("- [ ] a"), "- [x] a ✅ 2026-06-14")

    def test_complete_undo_reopens(self):
        transform = edit.make_transform(_args(["complete", "--undo"]), TODAY, root=".")
        self.assertEqual(transform("- [x] a ✅ 2026-06-14"), "- [ ] a")

    def test_cancel_marks_cancelled(self):
        transform = edit.make_transform(_args(["cancel"]), TODAY, root=".")
        self.assertEqual(transform("- [ ] a"), "- [-] a ❌ 2026-06-14")

    def test_supersede_marks_migrated(self):
        transform = edit.make_transform(_args(["supersede"]), TODAY, root=".")
        self.assertEqual(transform("- [ ] a"), "- [>] a ❌ 2026-06-14")

    def test_status_by_raw_char(self):
        transform = edit.make_transform(_args(["status", "--to", "/"]), TODAY, root=".")
        self.assertEqual(transform("- [ ] a"), "- [/] a")


if __name__ == "__main__":
    unittest.main()
