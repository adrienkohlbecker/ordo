"""Unit tests for the pure query/sort/dashboard logic in taskquery.py."""

import os
import random
import unittest

import pytest

from ordo import taskline, vaulttasks
from ordo import taskquery as tq
from ordo.cli import query as query_cli

TODAY = "2026-06-14"  # a Sunday (ISO week 2026-W24)


def task(line, *, file="Daily/x.md", line_no=1):
    return taskline.parse(line, file=file, line_no=line_no)


def created_from_text(text):
    """Created date inferred from a note's frontmatter (the loader's composition)."""
    return tq.frontmatter_created(tq.parse_frontmatter(text))


# A small fixture corpus covering the interesting axes.
CORPUS = [
    task("- [ ] Review the draft #p/alpha #t0 🔼 📅 2026-06-16 🆔 aaaaaa", line_no=1),
    task("- [ ] Submit abstract #p/beta #t1 🔺 📅 2026-06-10 🆔 bbbbbb", line_no=2),  # overdue
    task("- [ ] Idea: add examples #p/gamma #t3 ⏬ 🆔 cccccc", line_no=3),  # no dates
    task("- [ ] Review the queue #p/alpha #t0 🔼 🔁 every week 🛫 2026-06-15 🆔 dddddd", line_no=4),
    task("- [ ] Wait on approval #p/omega #t1 #blocked ⏳ 2026-06-18 🆔 eeeeee", line_no=5),
    task("- [x] Done thing #p/alpha #t1 ✅ 2026-06-12 🆔 ffffff", line_no=6),
    task("- [-] Cancelled thing #p/beta 🆔 gggggg", line_no=7),
]


class Weeks(unittest.TestCase):
    def test_week_bounds(self):
        # ISO week 2026-W25 is Mon 2026-06-15 .. Sun 2026-06-21.
        self.assertEqual(tq.week_bounds(2026, 25), ("2026-06-15", "2026-06-21"))

    def test_resolve_current(self):
        # 2026-06-14 is the Sunday of W24 (Mon 06-08 .. Sun 06-14).
        self.assertEqual(tq.resolve_week("current", TODAY), ("2026-06-08", "2026-06-14"))
        self.assertEqual(tq.resolve_week("this-week", TODAY), ("2026-06-08", "2026-06-14"))

    def test_resolve_next(self):
        self.assertEqual(tq.resolve_week("next", TODAY), ("2026-06-15", "2026-06-21"))

    def test_resolve_label(self):
        self.assertEqual(tq.resolve_week("2026-W25", TODAY), ("2026-06-15", "2026-06-21"))
        self.assertEqual(tq.resolve_week("2026-w25", TODAY), ("2026-06-15", "2026-06-21"))

    def test_bad_week_raises(self):
        with self.assertRaises(ValueError):
            tq.resolve_week("someday", TODAY)


class Ranges(unittest.TestCase):
    def test_single_date(self):
        self.assertEqual(tq.resolve_range("2026-06-16", TODAY), ("2026-06-16", "2026-06-16"))

    def test_closed_range(self):
        self.assertEqual(
            tq.resolve_range("2026-06-01:2026-06-30", TODAY),
            ("2026-06-01", "2026-06-30"),
        )

    def test_open_ranges(self):
        self.assertEqual(tq.resolve_range(":2026-06-30", TODAY), (None, "2026-06-30"))
        self.assertEqual(tq.resolve_range("2026-06-01:", TODAY), ("2026-06-01", None))

    def test_week_in_range(self):
        self.assertEqual(tq.resolve_range("next", TODAY), ("2026-06-15", "2026-06-21"))

    def test_bad_bound_raises(self):
        with self.assertRaises(ValueError):
            tq.resolve_range("2026-6-1:2026-06-30", TODAY)

    def test_impossible_date_raises(self):
        # Format-valid but not a real date — must error, not silently match nothing.
        for spec in ("2026-13-40", "2026-02-30", "2026-01-01:2026-13-01"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                tq.resolve_range(spec, TODAY)

    def test_reversed_range_raises(self):
        # lo > hi matches nothing; raise rather than exit 0 with empty output.
        with self.assertRaises(ValueError):
            tq.resolve_range("2026-12-31:2026-01-01", TODAY)


class MatchDate(unittest.TestCase):
    def test_none_and_set(self):
        self.assertTrue(tq.match_date(None, "none", TODAY))
        self.assertFalse(tq.match_date("2026-06-16", "none", TODAY))
        self.assertTrue(tq.match_date("2026-06-16", "any", TODAY))
        self.assertFalse(tq.match_date(None, "any", TODAY))

    def test_overdue(self):
        self.assertTrue(tq.match_date("2026-06-10", "overdue", TODAY))
        self.assertFalse(tq.match_date("2026-06-14", "overdue", TODAY))  # today is not overdue
        self.assertFalse(tq.match_date("2026-06-20", "overdue", TODAY))

    def test_today(self):
        self.assertTrue(tq.match_date(TODAY, "today", TODAY))
        self.assertFalse(tq.match_date("2026-06-15", "today", TODAY))

    def test_week_membership(self):
        self.assertTrue(tq.match_date("2026-06-16", "next", TODAY))
        self.assertFalse(tq.match_date("2026-06-16", "current", TODAY))

    def test_range_membership(self):
        self.assertTrue(tq.match_date("2026-06-16", "2026-06-15:2026-06-21", TODAY))
        self.assertFalse(tq.match_date("2026-06-22", "2026-06-15:2026-06-21", TODAY))


class Query(unittest.TestCase):
    def test_project(self):
        got = tq.query(CORPUS, today=TODAY, project="alpha")
        self.assertEqual({t.id for t in got}, {"aaaaaa", "dddddd", "ffffff"})

    def test_project_prefix_stripped(self):
        got = tq.query(CORPUS, today=TODAY, project="#p/beta")
        self.assertEqual({t.id for t in got}, {"bbbbbb", "gggggg"})

    def test_done_filter(self):
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, done=True)}, {"ffffff"})
        ids = {t.id for t in tq.query(CORPUS, today=TODAY, done=False)}
        self.assertNotIn("ffffff", ids)

    def test_effort(self):
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, effort="t0")}, {"aaaaaa", "dddddd"})
        # leading # tolerated
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, effort="#t3")}, {"cccccc"})

    def test_priority_set(self):
        got = tq.query(CORPUS, today=TODAY, priority=["highest", "high"])
        self.assertEqual({t.id for t in got}, {"bbbbbb"})

    def test_min_priority(self):
        got = tq.query(CORPUS, today=TODAY, min_priority="medium")
        # medium(3)+ : the two 🔼 and the 🔺; not ⏬(1)
        self.assertEqual({t.id for t in got}, {"aaaaaa", "bbbbbb", "dddddd"})

    def test_bad_min_priority(self):
        with self.assertRaises(ValueError):
            tq.query(CORPUS, today=TODAY, min_priority="urgent")

    def test_tags_all_required(self):
        got = tq.query(CORPUS, today=TODAY, tags=["#blocked"])
        self.assertEqual({t.id for t in got}, {"eeeeee"})

    def test_recurring(self):
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, recurring=True)}, {"dddddd"})

    def test_blocked(self):
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, blocked=True)}, {"eeeeee"})

    def test_dependency_blocked_requires_existing_open_task(self):
        dependent = task("- [ ] waiting ⛔ aaaaaa 🆔 depdep")
        stale = task("- [ ] stale dep ⛔ nope 🆔 stale1")
        done_dep = task("- [ ] done dep ⛔ ffffff 🆔 done01")
        got = tq.query(
            [dependent, stale, done_dep],
            today=TODAY,
            blocked=True,
            dependency_index=tq.index_by_id(CORPUS),
        )
        self.assertEqual([t.id for t in got], ["depdep"])

    def test_has_id(self):
        # every fixture has an id
        self.assertEqual(len(tq.query(CORPUS, today=TODAY, has_id=True)), len(CORPUS))
        self.assertEqual(tq.query(CORPUS, today=TODAY, has_id=False), [])

    def test_due_overdue(self):
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, due="overdue")}, {"bbbbbb"})

    def test_due_next_week(self):
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, due="next")}, {"aaaaaa"})

    def test_scheduled_none(self):
        # tasks with no scheduled date
        got = tq.query(CORPUS, today=TODAY, scheduled="none")
        self.assertNotIn("eeeeee", {t.id for t in got})  # eeeeee has ⏳

    def test_grep(self):
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, grep="draft")}, {"aaaaaa"})
        self.assertEqual({t.id for t in tq.query(CORPUS, today=TODAY, grep="DRAFT")}, {"aaaaaa"})

    def test_path(self):
        todo = task("- [ ] repo task 🆔 hhhhhh", file="Repositories/example/TODO.md")
        elsewhere = task("- [ ] area task 🆔 iiiiii", file="Projects/Sample.md")
        got = tq.query([todo, elsewhere], today=TODAY, path="Repositories/example/")
        self.assertEqual([t.id for t in got], ["hhhhhh"])

    def test_exclude_ids(self):
        got = tq.query(CORPUS, today=TODAY, project="alpha", exclude_ids=["ffffff"])
        self.assertEqual({t.id for t in got}, {"aaaaaa", "dddddd"})

    def test_week_matches_any_date_field(self):
        # next week (06-15..06-21): aaaaaa due 06-16, dddddd start 06-15, eeeeee scheduled 06-18.
        got = tq.query(CORPUS, today=TODAY, week="next")
        self.assertEqual({t.id for t in got}, {"aaaaaa", "dddddd", "eeeeee"})

    def test_unscheduled(self):
        # neither scheduled nor due (a start-only task still counts as unscheduled):
        # cccccc (no dates), dddddd (only 🛫 start), gggggg (cancelled, no dates).
        got = tq.query(CORPUS, today=TODAY, unscheduled=True, done=False)
        self.assertEqual({t.id for t in got}, {"cccccc", "dddddd", "gggggg"})

    def test_hide_future_start(self):
        # dddddd has 🛫 2026-06-15 (future of TODAY 2026-06-14) → hidden; tasks
        # with no start date are always kept. Off by default, so the unfiltered
        # query still includes it (see test_recurring etc.).
        kept = {t.id for t in tq.query(CORPUS, today=TODAY, hide_future_start=True)}
        self.assertNotIn("dddddd", kept)
        self.assertIn("aaaaaa", kept)  # no 🛫, kept
        self.assertIn("dddddd", {t.id for t in tq.query(CORPUS, today=TODAY)})

    def test_hide_future_start_keeps_today_and_past(self):
        started = task("- [ ] started today 🛫 2026-06-14 🆔 hhhhhh")
        past = task("- [ ] started earlier 🛫 2026-06-01 🆔 iiiiii")
        got = tq.query([started, past], today=TODAY, hide_future_start=True)
        self.assertEqual({t.id for t in got}, {"hhhhhh", "iiiiii"})

    def test_combined(self):
        got = tq.query(CORPUS, today=TODAY, project="alpha", done=False, effort="t0")
        self.assertEqual({t.id for t in got}, {"aaaaaa", "dddddd"})


# The vault's own statuses, as its Tasks-plugin data.json defines them on top of
# the standard built-ins — what configure_taskline_statuses/resolve_status_names
# load at runtime. The library defaults intentionally don't bake these in.
VAULT_STATUS_TYPES = {"!": "TODO", ">": "CANCELLED", "*": "NON_TASK", "<": "NON_TASK"}
VAULT_STATUS_NAMES = {**tq.DEFAULT_STATUS_NAMES, "important": "!", "migrated": ">", "journal": "*", "event": "<"}


class StateFilter(unittest.TestCase):
    def setUp(self):
        taskline.configure_status_types(VAULT_STATUS_TYPES)
        self.addCleanup(taskline.configure_status_types)

    def test_type_word(self):
        pred = tq.state_predicate(["in-progress"])
        self.assertTrue(pred("/"))
        self.assertFalse(pred(" "))

    def test_open_is_actionable_set(self):
        pred = tq.state_predicate(["open"])
        self.assertEqual([c for c in " /!x->*<" if pred(c)], [" ", "/", "!"])

    def test_named_symbol(self):
        self.assertTrue(tq.state_predicate(["important"], VAULT_STATUS_NAMES)("!"))
        self.assertFalse(tq.state_predicate(["important"], VAULT_STATUS_NAMES)(" "))

    def test_cancelled_type_covers_migrated(self):
        pred = tq.state_predicate(["cancelled"])
        self.assertTrue(pred("-"))
        self.assertTrue(pred(">"))  # migrated is CANCELLED type (from the vault config)

    def test_raw_char_preserves_case(self):
        pred = tq.state_predicate(["X"])
        self.assertTrue(pred("X"))
        self.assertFalse(pred("x"))

    def test_multiple_states_or(self):
        pred = tq.state_predicate(["in-progress", "important"], VAULT_STATUS_NAMES)
        self.assertEqual([c for c in " /!x" if pred(c)], ["/", "!"])

    def test_unknown_token_raises(self):
        with self.assertRaises(ValueError):
            tq.state_predicate(["bogus"])

    def test_custom_symbol_names_override(self):
        pred = tq.state_predicate(["waiting"], symbol_names={"waiting": "?"})
        self.assertTrue(pred("?"))

    def test_query_integration(self):
        corpus = [
            task("- [/] prog 🆔 aaaaaa"),
            task("- [ ] todo 🆔 bbbbbb"),
            task("- [!] imp 🆔 cccccc"),
            task("- [x] done 🆔 dddddd"),
        ]
        got = tq.query(corpus, today=TODAY, state_match=tq.state_predicate(["open"]))
        self.assertEqual({t.id for t in got}, {"aaaaaa", "bbbbbb", "cccccc"})
        got = tq.query(corpus, today=TODAY, state_match=tq.state_predicate(["important"], VAULT_STATUS_NAMES))
        self.assertEqual({t.id for t in got}, {"cccccc"})

    def test_resolve_status_char_name_and_char(self):
        self.assertEqual(tq.resolve_status_char("in-progress"), "/")
        self.assertEqual(tq.resolve_status_char("important", VAULT_STATUS_NAMES), "!")
        self.assertEqual(tq.resolve_status_char("done"), "x")
        self.assertEqual(tq.resolve_status_char("/"), "/")  # a literal char passes through

    def test_resolve_status_char_unknown_name_raises(self):
        with self.assertRaises(ValueError):
            tq.resolve_status_char("bogus")

    def test_resolve_status_char_custom_names(self):
        self.assertEqual(tq.resolve_status_char("waiting", {"waiting": "?"}), "?")


class Sort(unittest.TestCase):
    def test_priority_desc(self):
        got = tq.sort_tasks(CORPUS, ["-priority"])
        # 🔺(bbbbbb) first; unset (gggggg) last
        self.assertEqual(got[0].id, "bbbbbb")
        self.assertEqual(got[-1].id, "gggggg")

    def test_due_asc_none_last(self):
        got = tq.sort_tasks(CORPUS, ["due"])
        due_order = [t.id for t in got if t.due]
        self.assertEqual(due_order, ["bbbbbb", "aaaaaa"])  # 06-10 before 06-16
        self.assertIsNone(got[-1].due)  # a date-less task sorts last

    def test_multikey(self):
        # project asc, then due asc within project
        got = tq.sort_tasks(CORPUS, ["project", "due"])
        ids = [t.id for t in got]
        # alpha group (alphabetically first project) before beta/gamma/omega
        self.assertLess(ids.index("aaaaaa"), ids.index("bbbbbb"))

    def test_string_keys_case_insensitive(self):
        # `Zoo` (uppercase Z) must not sort before `apple` under a string key.
        tasks = [
            task("- [ ] upper #p/Zoo 🆔 up0001"),
            task("- [ ] lower #p/apple 🆔 lo0001"),
        ]
        got = tq.sort_tasks(tasks, ["project"])
        self.assertEqual([t.id for t in got], ["lo0001", "up0001"])

    def test_unknown_key_raises(self):
        with self.assertRaises(ValueError):
            tq.sort_tasks(CORPUS, ["frobnicate"])


DASHBOARD = """\
# Braindump

## This week

```tasks
filter by function ['aaaaaa','bbbbbb','dddddd'].includes(task.id)
sort by function ['aaaaaa','bbbbbb','dddddd'].indexOf(task.id)
short mode
```

## Stale

```tasks
filter by function ['ffffff','gggggg','zzzzzz'].includes(task.id)
short mode
```

## Dup ref

```tasks
filter by function ['aaaaaa'].includes(task.id)
```
"""


class Dashboards(unittest.TestCase):
    def test_ids_prefers_includes_no_double_count(self):
        ids = tq.dashboard_ids(DASHBOARD)
        # first section has both includes+indexOf of the same 3 ids -> counted once each
        self.assertEqual(ids.count("aaaaaa"), 2)  # once in section 1, once in "Dup ref"
        self.assertEqual(ids.count("bbbbbb"), 1)

    def test_indexof_fallback(self):
        only_sort = "```tasks\nsort by function ['xxxxxx','yyyyyy'].indexOf(task.id)\n```"
        self.assertEqual(tq.dashboard_ids(only_sort), ["xxxxxx", "yyyyyy"])

    def test_indexof_fallback_is_per_block(self):
        # A normal section (includes+indexOf) next to a sort-only section: the
        # sort-only section's ids must still be picked up (per-block decision).
        mixed = (
            "```tasks\n"
            "filter by function ['aaaaaa'].includes(task.id)\n"
            "sort by function ['aaaaaa'].indexOf(task.id)\n"
            "```\n\n"
            "```tasks\n"
            "sort by function ['bbbbbb','cccccc'].indexOf(task.id)\n"
            "```\n"
        )
        self.assertEqual(tq.dashboard_ids(mixed), ["aaaaaa", "bbbbbb", "cccccc"])

    def test_non_tasks_fence_is_ignored(self):
        # A ```python (or any non-tasks) block that mentions .includes(task.id)
        # must not be harvested as a real dashboard reference.
        decoy = (
            "```python\n"
            "filter by function ['decoy1'].includes(task.id)\n"
            "```\n\n"
            "```tasks\n"
            "filter by function ['aaaaaa'].includes(task.id)\n"
            "```\n"
        )
        self.assertEqual(tq.dashboard_ids(decoy), ["aaaaaa"])

    def test_check_dashboard_labels(self):
        results = tq.check_dashboard(DASHBOARD, CORPUS)
        by_id = {}
        for r in results:
            by_id.setdefault(r["id"], []).append(r["status"])
        self.assertEqual(by_id["aaaaaa"], ["OK", "REPEAT"])  # 2nd ref is a repeat, not a break
        self.assertEqual(by_id["bbbbbb"], ["OK"])
        self.assertEqual(by_id["ffffff"], ["DONE"])
        self.assertEqual(by_id["gggggg"], ["CANCELLED"])
        self.assertEqual(by_id["zzzzzz"], ["MISSING"])

    def test_check_dashboard_uses_status_type_config(self):
        taskline.configure_status_types({"!": "DONE", "*": "NON_TASK"})
        self.addCleanup(taskline.configure_status_types)
        results = tq.check_dashboard(
            "['impid','journal'].includes(task.id)",
            [
                task("- [!] important 🆔 impid"),
                task("- [*] journal 🆔 journal"),
            ],
        )
        self.assertEqual([r["status"] for r in results], ["DONE", "NON_TASK"])

    def test_check_dashboard_multiple_tasks_same_id(self):
        dup = [*CORPUS, task("- [ ] Another bbbbbb #p/x 🆔 bbbbbb", line_no=9)]
        results = tq.check_dashboard("['bbbbbb'].includes(task.id)", dup)
        self.assertEqual(results[0]["status"], "DUPLICATE")

    def test_new_id_skips_ids_in_use(self):
        seeded = tq.new_id([], random.Random(1))
        self.assertRegex(seeded, r"^[a-z0-9]{6}$")
        taken = [task(f"- [ ] taken 🆔 {seeded}")]
        self.assertNotEqual(tq.new_id(taken, random.Random(1)), seeded)

    def test_duplicate_ids(self):
        dup = [*CORPUS, task("- [ ] clone #p/x 🆔 aaaaaa", line_no=9)]
        self.assertEqual(set(tq.duplicate_ids(dup)), {"aaaaaa"})


class TaskToDict(unittest.TestCase):
    def test_keys_cover_all_fields(self):
        d = vaulttasks.task_to_dict(task("- [ ] x 🆔 aaaaaa"))
        # every canonical field is present, including the computed values
        for name in vaulttasks.TASK_FIELDS:
            self.assertIn(name, d)
        self.assertIn("done", d)
        self.assertIn("recurring", d)
        self.assertIn("state", d)

    def test_values_match_dataclass(self):
        t = task("- [x] Pay #p/beta #t1 🔺 📅 2026-06-10 🆔 bbbbbb ✅ 2026-06-11")
        d = vaulttasks.task_to_dict(t)
        self.assertEqual(d["id"], "bbbbbb")
        self.assertEqual(d["priority"], "highest")
        self.assertEqual(d["due"], "2026-06-10")
        self.assertEqual(d["done_date"], "2026-06-11")
        self.assertTrue(d["done"])
        self.assertFalse(d["recurring"])
        self.assertEqual(d["state"], "done")
        self.assertEqual(d["tags"], ["#p/beta", "#t1"])

    def test_state_field_is_status_type_word(self):
        taskline.configure_status_types(VAULT_STATUS_TYPES)
        self.addCleanup(taskline.configure_status_types)
        self.assertEqual(task("- [/] x").state, "in-progress")
        self.assertEqual(task("- [!] x").state, "todo")
        self.assertEqual(task("- [>] x").state, "cancelled")
        self.assertEqual(task("- [*] x").state, "non-task")


class Validation(unittest.TestCase):
    def test_validate_date_spec_rejects_bad_text_without_data(self):
        with self.assertRaises(ValueError):
            tq.validate_date_spec("tomorow", TODAY)

    def test_validate_week_spec_rejects_date_language(self):
        with self.assertRaises(ValueError):
            tq.validate_week_spec("none", TODAY)

    def test_tq_run_validates_week_before_loading(self):
        args = query_cli.build_parser().parse_args(["--week", "none", "--count"])
        with self.assertRaises(ValueError):
            query_cli.run(args, TODAY)


class CreatedInference(unittest.TestCase):
    def test_filename_iso_date(self):
        self.assertEqual(tq.created_from_filename("Daily/2026-06-14 Sun.md"), "2026-06-14")

    def test_filename_compact_prefix(self):
        self.assertEqual(
            tq.created_from_filename("Misc/20251106-summary.md"),
            "2025-11-06",
        )

    def test_filename_no_date(self):
        self.assertIsNone(tq.created_from_filename("Projects/Location.md"))
        self.assertIsNone(tq.created_from_filename(""))
        self.assertIsNone(tq.created_from_filename(None))

    def test_filename_invalid_date_rejected(self):
        # A real calendar date is required: 2026-13-40 and a longer digit run don't count.
        self.assertIsNone(tq.created_from_filename("Daily/2026-13-40 x.md"))
        self.assertIsNone(tq.created_from_filename("Misc/123456789 thing.md"))

    def test_filename_compact_only_as_prefix(self):
        # A compact YYYYMMDD is a date stamp only at the start of the name; a bare
        # 8-digit run mid-name is more likely coincidental and must not be read.
        self.assertEqual(tq.created_from_filename("Misc/20260701.md"), "2026-07-01")
        self.assertIsNone(tq.created_from_filename("Misc/Quote 20260701 Vendor.md"))

    def test_filename_iso_only_as_prefix(self):
        # Likewise an ISO date is a stamp only when it leads the basename; a date
        # written inside a title is not the note's created date.
        self.assertEqual(tq.created_from_filename("Daily/2026-06-14.md"), "2026-06-14")
        self.assertIsNone(tq.created_from_filename("Misc/Report on the 2026-06-14 outage.md"))

    def test_frontmatter_bare_date(self):
        self.assertEqual(
            created_from_text("---\ncreated: 2026-06-14\ntags:\n  - x\n---\nbody"),
            "2026-06-14",
        )

    def test_frontmatter_datetime_and_quotes(self):
        self.assertEqual(
            created_from_text('---\ncreated: "2026-06-14 14:30"\n---\n'),
            "2026-06-14",
        )
        self.assertEqual(
            created_from_text("---\ncreated: 2026-06-14T14:30:00\n---\n"),
            "2026-06-14",
        )

    def test_frontmatter_empty_or_absent(self):
        self.assertIsNone(created_from_text("---\ncreated:\ntags: [x]\n---\n"))
        self.assertIsNone(created_from_text("---\ntags: [x]\n---\n"))
        self.assertIsNone(created_from_text("no frontmatter here"))


class NoteParsing(unittest.TestCase):
    def test_parse_frontmatter_basic(self):
        meta = tq.parse_frontmatter("---\ntags: [a, b]\nstatus: active\n---\nbody")
        self.assertEqual(meta["status"], "active")
        self.assertEqual(meta["tags"], ["a", "b"])

    def test_parse_frontmatter_absent_or_bad(self):
        self.assertEqual(tq.parse_frontmatter("no frontmatter"), {})
        self.assertEqual(tq.parse_frontmatter("---\n- just a list\n---\n"), {})
        self.assertEqual(tq.parse_frontmatter("---\nkey: [unclosed\n---\n"), {})

    def test_frontmatter_tags_list_and_scalar(self):
        self.assertEqual(tq.frontmatter_tags({"tags": ["#notasks", "#p/x"]}), ["notasks", "p/x"])
        self.assertEqual(tq.frontmatter_tags({"tags": "#notasks"}), ["notasks"])
        self.assertEqual(tq.frontmatter_tags({"tag": "a b"}), ["a", "b"])
        self.assertEqual(tq.frontmatter_tags({}), [])
        self.assertEqual(tq.frontmatter_tags({"tags": None}), [])

    def test_frontmatter_created_types(self):
        import datetime

        self.assertEqual(tq.frontmatter_created({"created": datetime.date(2026, 6, 14)}), "2026-06-14")
        self.assertEqual(
            tq.frontmatter_created({"created": datetime.datetime(2026, 6, 14, 9, 30)}),
            "2026-06-14",
        )
        self.assertEqual(tq.frontmatter_created({"created": "2026-06-14 09:30"}), "2026-06-14")
        self.assertIsNone(tq.frontmatter_created({"created": None}))
        self.assertIsNone(tq.frontmatter_created({}))

    def test_iter_task_lines_numbers_and_strip(self):
        text = "---\ntags: [x]\n---\n\n## H\n- [ ] root\n\t- [x] nested 🆔 aaaaaa  \n"
        self.assertEqual(
            tq.iter_task_lines(text),
            [(6, "- [ ] root"), (7, "- [x] nested 🆔 aaaaaa")],
        )

    def test_notes_below_collects_deeper_lines_until_task_level(self):
        lines = [
            "- [ ] first",
            "    - already fitted",
            "      details",
            "- [ ] second",
            "",
            "    - after a blank line",
            "  - [ ] nested",
            "    - under nested",
            "  - sibling",
        ]
        self.assertEqual(tq.notes_below(lines, 1), ["- already fitted", "details"])
        self.assertEqual(tq.notes_below(lines, 4), [])
        self.assertEqual(tq.notes_below(lines, 7), ["- under nested"])

    def test_iter_task_lines_skips_frontmatter_and_fences(self):
        text = (
            "---\n- [ ] not a task (frontmatter)\n---\n"
            "- [ ] real\n"
            "```tasks\n- [ ] inside fence\n```\n"
            "~~~\n- [ ] inside tilde fence\n~~~\n"
            "- [x] real two\n"
        )
        self.assertEqual(
            [t[1] for t in tq.iter_task_lines(text)],
            ["- [ ] real", "- [x] real two"],
        )

    def test_iter_task_lines_longer_fence_not_closed_by_shorter(self):
        # A 4-backtick block stays open across an inner 3-backtick line (CommonMark:
        # a closing run must be at least as long), so its tasks never leak out.
        text = "````tasks\n- [ ] inside outer\n```\n- [ ] still inside\n````\n- [ ] real\n"
        self.assertEqual([t[1] for t in tq.iter_task_lines(text)], ["- [ ] real"])

    def test_iter_task_lines_closer_with_info_string_does_not_close(self):
        # Only a bare run closes a block; a run carrying an info string is content.
        text = "```\n- [ ] inside\n```python\n- [ ] still inside\n```\n- [ ] real\n"
        self.assertEqual([t[1] for t in tq.iter_task_lines(text)], ["- [ ] real"])

    def test_iter_task_lines_skips_blockquoted_fence(self):
        # taskline treats blockquoted "- [ ]" as a task, so a fenced example inside
        # a blockquote must be recognised as code and excluded.
        text = "> ```tasks\n> - [ ] quoted fenced\n> ```\n- [ ] real\n"
        self.assertEqual([t[1] for t in tq.iter_task_lines(text)], ["- [ ] real"])

    def test_iter_headings_levels_and_text(self):
        text = "# Todo\n\nprose\n\n## Section one\n- [ ] a\n### Deeper (2026-01-01)\n"
        self.assertEqual(
            tq.iter_headings(text),
            [(1, 1, "Todo"), (5, 2, "Section one"), (7, 3, "Deeper (2026-01-01)")],
        )

    def test_iter_headings_skips_frontmatter_fences_and_prose_hashes(self):
        text = "---\n# in frontmatter\n---\n```sh\n# a comment\n```\n#tag not a heading\n ## indented\n## Real\n"
        self.assertEqual(tq.iter_headings(text), [(9, 2, "Real")])

    def test_heading_for_line_nearest_section(self):
        headings = tq.iter_headings("# Todo\n\n- [ ] above\n\n## A\n- [ ] in a\n## B\n- [ ] in b\n")
        self.assertIsNone(tq.heading_for_line(headings, 3))
        self.assertEqual(tq.heading_for_line(headings, 6), "A")
        self.assertEqual(tq.heading_for_line(headings, 8), "B")

    def test_heading_for_line_h1_resets_section(self):
        headings = tq.iter_headings("## A\n- [ ] in a\n# Another title\n- [ ] under title\n")
        self.assertEqual(tq.heading_for_line(headings, 2), "A")
        self.assertIsNone(tq.heading_for_line(headings, 4))


class VaultTasks(unittest.TestCase):
    @pytest.fixture(autouse=True)
    def _bind_tmp_factory(self, tmp_path_factory):
        # Build vault dirs under pytest's managed root so they're cleaned on
        # success and kept on failure per tmp_path_retention_policy.
        self._tmp_factory = tmp_path_factory

    def test_status_types_load_from_plugin_config(self):
        root = str(self._tmp_factory.mktemp("vault"))
        cfg = os.path.join(root, ".obsidian", "plugins", "obsidian-tasks-plugin")
        os.makedirs(cfg)
        with open(os.path.join(cfg, "data.json"), "w", encoding="utf-8") as fh:
            fh.write(
                '{"statusSettings":{"coreStatuses":[{"symbol":"x","type":"DONE"}],'
                '"customStatuses":[{"symbol":"!","type":"TODO"}]}}'
            )
        self.assertEqual(vaulttasks.load_status_types(root)["!"], "TODO")


if __name__ == "__main__":
    unittest.main()
