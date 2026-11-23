"""Unit tests for ordo.tasknote — pure placement of task lines under headings."""

import unittest

from ordo.tasknote import PlacementError, add_task, find_section, move_tasks

# The vault's TODO.md layout: frontmatter, a # title, prose, then ## sections.
NOTE = """\
---
status: current
---

# Todo

This repository's task list.

- [ ] loose one 🆔 aaa111

## Parsing

- [ ] fix the date parser 🆔 bbb222
    - operator note
- [ ] handle empty lines 🆔 ccc333

## Docs

- [ ] update the README 🆔 ddd444
""".splitlines()


class FindSection(unittest.TestCase):
    def test_finds_by_exact_text(self):
        self.assertEqual(find_section(NOTE, "Parsing"), 11)

    def test_missing_lists_existing_sections(self):
        with self.assertRaises(PlacementError) as ctx:
            find_section(NOTE, "Plumbing")
        self.assertIn("'Parsing'", str(ctx.exception))
        self.assertIn("'Docs'", str(ctx.exception))

    def test_title_h1_is_not_a_section(self):
        with self.assertRaises(PlacementError):
            find_section(NOTE, "Todo")

    def test_duplicate_heading_is_ambiguous(self):
        with self.assertRaises(PlacementError):
            find_section([*NOTE, "", "## Docs"], "Docs")


class AddTask(unittest.TestCase):
    def test_appends_at_end_of_section(self):
        out, line_no = add_task(NOTE, "- [ ] new task", heading="Parsing")
        self.assertEqual(line_no, 16)
        self.assertEqual(out[14:17], ["- [ ] handle empty lines 🆔 ccc333", "- [ ] new task", ""])

    def test_appends_to_no_section_region_before_first_heading(self):
        out, line_no = add_task(NOTE, "- [ ] new task")
        self.assertEqual(line_no, 10)
        self.assertEqual(out[8:12], ["- [ ] loose one 🆔 aaa111", "- [ ] new task", "", "## Parsing"])

    def test_no_section_region_is_whole_file_when_flat(self):
        flat = ["# Todo", "", "- [ ] only 🆔 aaa111"]
        out, line_no = add_task(flat, "- [ ] new task")
        self.assertEqual((line_no, out[-1]), (4, "- [ ] new task"))

    def test_inserts_blank_line_after_prose_or_heading(self):
        out, line_no = add_task(["# Todo", "", "Some prose."], "- [ ] first")
        self.assertEqual(out, ["# Todo", "", "Some prose.", "", "- [ ] first"])
        self.assertEqual(line_no, 5)

    def test_empty_section_followed_by_heading_keeps_blank_lines(self):
        out, _ = add_task(["## A", "## B"], "- [ ] new", heading="A")
        self.assertEqual(out, ["## A", "", "- [ ] new", "", "## B"])

    def test_missing_heading_raises_unless_create(self):
        with self.assertRaises(PlacementError):
            add_task(NOTE, "- [ ] new", heading="Plumbing")
        out, line_no = add_task(NOTE, "- [ ] new", heading="Plumbing", create=True)
        self.assertEqual(out[-3:], ["## Plumbing", "", "- [ ] new"])
        self.assertEqual(out[line_no - 1], "- [ ] new")

    def test_create_with_existing_heading_just_uses_it(self):
        out, line_no = add_task(NOTE, "- [ ] new", heading="Docs", create=True)
        self.assertEqual(out[line_no - 1], "- [ ] new")
        self.assertEqual(sum(ln == "## Docs" for ln in out), 1)

    def test_subsection_bounds_the_direct_block(self):
        note = ["## A", "", "- [ ] in a", "", "### Sub", "", "- [ ] in sub"]
        out, line_no = add_task(note, "- [ ] new", heading="A")
        self.assertEqual(out[line_no - 1 : line_no + 1], ["- [ ] new", ""])
        self.assertEqual(line_no, 4)

    def test_rejects_non_task_and_indented_lines(self):
        for bad in ("prose", "  - [ ] indented", "- [ ] trailing "):
            with self.assertRaises(PlacementError):
                add_task(NOTE, bad)


def _moved(moves, line_no) -> int:
    new = moves[line_no]
    assert new is not None, f"line {line_no} was not moved"
    return new


class MoveTasks(unittest.TestCase):
    def test_moves_between_sections_with_notes(self):
        out, moves = move_tasks(NOTE, [13], heading="Docs")
        new = _moved(moves, 13)
        self.assertEqual(out[new - 1 : new + 1], ["- [ ] fix the date parser 🆔 bbb222", "    - operator note"])
        self.assertEqual(out[new - 2], "- [ ] update the README 🆔 ddd444")
        # the source section keeps its other task, with no doubled blank line
        i = out.index("## Parsing")
        self.assertEqual(out[i : i + 3], ["## Parsing", "", "- [ ] handle empty lines 🆔 ccc333"])

    def test_moves_to_no_section(self):
        out, moves = move_tasks(NOTE, [15], heading=None)
        new = _moved(moves, 15)
        self.assertEqual(out[new - 1], "- [ ] handle empty lines 🆔 ccc333")
        self.assertEqual(out[new - 2], "- [ ] loose one 🆔 aaa111")
        self.assertLess(new, out.index("## Parsing") + 1)

    def test_already_under_target_is_untouched(self):
        out, moves = move_tasks(NOTE, [13], heading="Parsing")
        self.assertEqual(out, NOTE)
        self.assertEqual(moves, {13: None})

    def test_moves_several_from_one_file_in_order(self):
        out, moves = move_tasks(NOTE, [15, 9], heading="Docs")
        self.assertEqual(
            out[out.index("## Docs") :],
            [
                "## Docs",
                "",
                "- [ ] update the README 🆔 ddd444",
                "- [ ] loose one 🆔 aaa111",
                "- [ ] handle empty lines 🆔 ccc333",
            ],
        )
        self.assertEqual(out[_moved(moves, 9) - 1], "- [ ] loose one 🆔 aaa111")
        self.assertEqual(out[_moved(moves, 15) - 1], "- [ ] handle empty lines 🆔 ccc333")

    def test_create_heading_on_move(self):
        out, moves = move_tasks(NOTE, [9], heading="Someday", create=True)
        self.assertEqual(out[-3:], ["## Someday", "", "- [ ] loose one 🆔 aaa111"])
        self.assertEqual(moves[9], len(out))

    def test_missing_heading_raises_before_any_change(self):
        with self.assertRaises(PlacementError):
            move_tasks(NOTE, [9], heading="Plumbing")

    def test_rejects_indented_or_quoted_task(self):
        with self.assertRaises(PlacementError):
            move_tasks(NOTE, [14], heading="Docs")  # the indented note line
        note = ["> - [ ] quoted", "", "## A"]
        with self.assertRaises(PlacementError):
            move_tasks(note, [1], heading="A")

    def test_rejects_non_task_or_out_of_range(self):
        with self.assertRaises(PlacementError):
            move_tasks(NOTE, [1], heading="Docs")  # frontmatter line
        with self.assertRaises(PlacementError):
            move_tasks(NOTE, [99], heading="Docs")


if __name__ == "__main__":
    unittest.main()
