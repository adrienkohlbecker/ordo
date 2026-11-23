"""Unit tests for the te CLI wiring: transform selection and placement runners.

These exercise the thin glue in ordo.cli.edit (argparse → taskline transform)
that carries the per-subcommand mapping and the "nothing to do" contract, plus
the add/move placement runners end-to-end against a temp vault. Target
resolution and its drift expectations live in ``ordo.taskedit`` (test_taskedit).
"""

import os
import unittest

import pytest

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


NOTE = """\
# Todo

- [ ] loose 🆔 aaa111

## Doing

- [ ] started 🆔 bbb222
    - a note under it

## Later

- [ ] queued 🆔 ccc333
"""


class Placement(unittest.TestCase):
    @pytest.fixture(autouse=True)
    def _bind_tmp_factory(self, tmp_path_factory):
        self._tmp_factory = tmp_path_factory

    def _vault(self, text=NOTE):
        root = str(self._tmp_factory.mktemp("vault"))
        with open(os.path.join(root, "TODO.md"), "w", encoding="utf-8") as fh:
            fh.write(text)
        return root

    def _read(self, root):
        with open(os.path.join(root, "TODO.md"), encoding="utf-8") as fh:
            return fh.read()

    def test_add_under_heading(self):
        root = self._vault()
        rc = edit.run_add(_args(["add", "TODO.md", "new one 🆔 ddd444", "--under", "Later"]), root)
        self.assertEqual(rc, 0)
        self.assertIn("- [ ] queued 🆔 ccc333\n- [ ] new one 🆔 ddd444\n", self._read(root))

    def test_add_without_heading_lands_above_every_section(self):
        root = self._vault()
        edit.run_add(_args(["add", "TODO.md", "new one"]), root)
        self.assertIn("- [ ] loose 🆔 aaa111\n- [ ] new one\n\n## Doing\n", self._read(root))

    def test_add_accepts_a_full_task_line_despite_leading_dash(self):
        # argparse reads a dash-led value containing a space as a positional.
        root = self._vault()
        edit.run_add(_args(["add", "TODO.md", "- [ ] full 🆔 eee555", "--under", "Doing"]), root)
        self.assertIn("    - a note under it\n- [ ] full 🆔 eee555\n", self._read(root))

    def test_add_dry_run_does_not_write(self):
        root = self._vault()
        edit.run_add(_args(["add", "TODO.md", "new one", "--dry-run"]), root)
        self.assertEqual(self._read(root), NOTE)

    def test_add_missing_heading_exits_naming_sections(self):
        root = self._vault()
        with self.assertRaises(SystemExit) as ctx:
            edit.run_add(_args(["add", "TODO.md", "new one", "--under", "Nope"]), root)
        self.assertIn("'Doing'", str(ctx.exception))
        self.assertEqual(self._read(root), NOTE)

    def test_add_create_heading(self):
        root = self._vault()
        edit.run_add(_args(["add", "TODO.md", "new one", "--under", "Done pile", "--create-heading"]), root)
        self.assertTrue(self._read(root).endswith("## Done pile\n\n- [ ] new one\n"))

    def test_move_by_ref_carries_notes(self):
        root = self._vault()
        rc = edit.run_move(_args(["move", "TODO.md:7", "--under", "Later"]), root)
        self.assertEqual(rc, 0)
        self.assertIn(
            "- [ ] queued 🆔 ccc333\n- [ ] started 🆔 bbb222\n    - a note under it\n",
            self._read(root),
        )
        self.assertIn("## Doing\n\n## Later\n", self._read(root))

    def test_move_several_ids_in_one_file_does_not_drift(self):
        # Two moves in the same note change line numbers; grouping them into one
        # rewrite must land both correctly (ref-by-ref editing would drift).
        root = self._vault()
        rc = edit.run_move(
            _args(["move", "--id", "aaa111", "--id", "bbb222", "--under", "Later", "--vault", root]), root
        )
        self.assertEqual(rc, 0)
        self.assertIn(
            "- [ ] queued 🆔 ccc333\n- [ ] loose 🆔 aaa111\n- [ ] started 🆔 bbb222\n    - a note under it\n",
            self._read(root),
        )

    def test_move_to_no_heading(self):
        root = self._vault()
        edit.run_move(_args(["move", "TODO.md:12", "--no-heading"]), root)
        self.assertIn("- [ ] loose 🆔 aaa111\n- [ ] queued 🆔 ccc333\n\n## Doing\n", self._read(root))

    def test_move_already_in_place_is_unchanged(self):
        root = self._vault()
        rc = edit.run_move(_args(["move", "TODO.md:7", "--under", "Doing"]), root)
        self.assertEqual(rc, 0)
        self.assertEqual(self._read(root), NOTE)

    def test_move_missing_heading_fails_without_writing(self):
        root = self._vault()
        rc = edit.run_move(_args(["move", "TODO.md:7", "--under", "Nope"]), root)
        self.assertEqual(rc, 1)
        self.assertEqual(self._read(root), NOTE)


if __name__ == "__main__":
    unittest.main()
