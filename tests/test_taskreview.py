"""Unit tests for the review baseline: what counts as a change since a review."""

import unittest

from ordo import taskline, taskreview


def task(raw, file="Projects/a.md", line=1, notes=()):
    t = taskline.parse(raw, file=file, line_no=line)
    t.notes = list(notes)
    return t


def kinds(baseline, tasks, path=None):
    return [(c.kind, c.raw) for c in taskreview.changes(baseline, tasks, path)]


class Changes(unittest.TestCase):
    def test_unchanged_tasks_are_not_reported(self):
        tasks = [task("- [ ] one 🆔 aaaaaa", notes=["- note"]), task("- [ ] no id", line=2)]
        self.assertEqual(kinds(taskreview.record(tasks, "2026-01-01"), tasks), [])

    def test_reports_each_kind_of_edit_to_a_task_with_an_id(self):
        baseline = taskreview.record(
            [
                task("- [ ] reworded 🆔 aaaaaa"),
                task("- [ ] closed 🆔 bbbbbb", line=2),
                task("- [ ] noted 🆔 cccccc", line=3),
                task("- [ ] deleted 🆔 dddddd", line=4),
                task("- [ ] moved 🆔 eeeeee", line=5),
            ],
            "2026-01-01",
        )
        now = [
            task("- [ ] reworded, already booked 🔼 🆔 aaaaaa"),
            task("- [x] closed 🆔 bbbbbb ✅ 2026-01-05", line=2),
            task("- [ ] noted 🆔 cccccc", line=3, notes=["- fitted"]),
            task("- [ ] moved 🆔 eeeeee", file="Projects/b.md"),
            task("- [ ] new 🆔 ffffff", line=6),
        ]
        self.assertEqual(
            kinds(baseline, now),
            [
                ("edited", "- [ ] reworded, already booked 🔼 🆔 aaaaaa"),
                ("done", "- [x] closed 🆔 bbbbbb ✅ 2026-01-05"),
                ("notes", "- [ ] noted 🆔 cccccc"),
                ("added", "- [ ] new 🆔 ffffff"),
                ("moved", "- [ ] moved 🆔 eeeeee"),
                ("removed", "- [ ] deleted 🆔 dddddd"),
            ],
        )

    def test_rewording_a_task_without_an_id_reads_as_removed_and_added(self):
        baseline = taskreview.record([task("- [ ] before")], "2026-01-01")
        self.assertEqual(
            kinds(baseline, [task("- [ ] after")]), [("added", "- [ ] after"), ("removed", "- [ ] before")]
        )

    def test_path_limits_the_comparison_and_the_review(self):
        inside = task("- [ ] repo 🆔 aaaaaa", file="Repositories/example/TODO.md")
        outside = task("- [ ] area 🆔 bbbbbb")
        baseline = taskreview.record([inside, outside], "2026-01-01")
        now = [
            task("- [ ] repo, edited 🆔 aaaaaa", file="Repositories/example/TODO.md"),
            task("- [ ] area, edited 🆔 bbbbbb"),
        ]
        self.assertEqual(kinds(baseline, now, "Repositories/example/"), [("edited", "- [ ] repo, edited 🆔 aaaaaa")])
        # Reviewing one list leaves the edit made elsewhere still to be reviewed.
        after = taskreview.record(now, "2026-01-09", baseline, "Repositories/example/")
        self.assertEqual(kinds(after, now), [("edited", "- [ ] area, edited 🆔 bbbbbb")])
        self.assertEqual(after["id:aaaaaa"]["at"], "2026-01-09")

    def test_a_task_moved_out_of_the_path_is_moved_not_removed(self):
        baseline = taskreview.record([task("- [ ] repo 🆔 aaaaaa", file="Repositories/example/TODO.md")], "2026-01-01")
        now = [task("- [ ] repo 🆔 aaaaaa", file="Daily/2026-01-02 Fri.md")]
        self.assertEqual(kinds(baseline, now, "Repositories/example/"), [("moved", "- [ ] repo 🆔 aaaaaa")])
