"""Extensive unit tests for the direct task-line editing logic."""

import os
import unittest

import pytest

from ordo import taskline, vault
from ordo.taskline import (
    RecurringCompletionError,
    TaskLineError,
    apply_completion,
    apply_edits,
    apply_status,
    parse,
)

DONE = "- [ ] Buy milk"  # minimal task, no signifiers
RICH = "- [ ] Review the draft #p/alpha #t2 🔼 🔁 every 2 months when done 🛫 2026-05-26"
RECUR = "- [ ] review the queue 🔁 every week 🛫 2026-06-01"
TODAY = "2026-06-14"


def edit(line, **kw):
    return apply_edits(line, **kw)


class IsTaskLine(unittest.TestCase):
    def test_accepts_states(self):
        for box in (" ", "x", "/", "-", ">", "!", "*", "<"):
            self.assertTrue(taskline.is_task_line(f"- [{box}] thing"), box)

    def test_accepts_indent_and_bullets(self):
        self.assertTrue(taskline.is_task_line("    - [ ] indented"))
        self.assertTrue(taskline.is_task_line("\t* [x] star"))
        self.assertTrue(taskline.is_task_line("+ [ ] plus"))
        self.assertTrue(taskline.is_task_line("> - [ ] callout"))
        self.assertTrue(taskline.is_task_line("1. [ ] numbered"))
        self.assertTrue(taskline.is_task_line("1) [ ] numbered"))

    def test_rejects_non_tasks(self):
        for line in ("Not a task", "- bullet no box", "## heading", "- [ ]no space", ""):
            self.assertFalse(taskline.is_task_line(line), line)


class NormalizeTag(unittest.TestCase):
    def test_adds_hash(self):
        self.assertEqual(taskline.normalize_tag("blocked"), "#blocked")

    def test_keeps_hash_and_slash(self):
        self.assertEqual(taskline.normalize_tag("#p/alpha"), "#p/alpha")

    def test_strips_whitespace(self):
        self.assertEqual(taskline.normalize_tag("  urgent  "), "#urgent")

    def test_rejects_empty(self):
        for bad in ("", "#", "  "):
            with self.assertRaises(TaskLineError):
                taskline.normalize_tag(bad)

    def test_rejects_internal_space(self):
        with self.assertRaises(TaskLineError):
            taskline.normalize_tag("two words")


class SplitBlockRef(unittest.TestCase):
    def test_no_ref(self):
        self.assertEqual(taskline.split_block_ref("- [ ] x"), ("- [ ] x", ""))

    def test_with_ref(self):
        body, ref = taskline.split_block_ref("- [ ] x 🔼 ^abc123")
        self.assertEqual(body, "- [ ] x 🔼")
        self.assertEqual(ref, " ^abc123")

    def test_hash_in_text_is_not_ref(self):
        # only a caret marks a block ref
        self.assertEqual(taskline.split_block_ref("- [ ] a #tag"), ("- [ ] a #tag", ""))

    def test_underscore_in_ref(self):
        # Obsidian permits '_' in block ids (same alphabet as 🆔/depends).
        body, ref = taskline.split_block_ref("- [ ] x ^foo_bar")
        self.assertEqual(body, "- [ ] x")
        self.assertEqual(ref, " ^foo_bar")


class AddTags(unittest.TestCase):
    def test_append_when_no_signifiers(self):
        self.assertEqual(edit(DONE, add_tags=["urgent"]), "- [ ] Buy milk #urgent")

    def test_group_before_signifiers(self):
        out = edit(RICH, add_tags=["#blocked"])
        self.assertIn("#t2 #blocked 🔼", out)
        self.assertTrue(out.startswith("- [ ] Review the draft #p/alpha"))

    def test_leading_hash_optional(self):
        self.assertEqual(edit(DONE, add_tags=["a"]), edit(DONE, add_tags=["#a"]))

    def test_idempotent(self):
        once = edit(RICH, add_tags=["#t2"])
        self.assertEqual(once, RICH)

    def test_multiple_preserve_order(self):
        out = edit(DONE, add_tags=["a", "b", "c"])
        self.assertEqual(out, "- [ ] Buy milk #a #b #c")

    def test_slash_tag(self):
        out = edit(DONE, add_tags=["#p/beta"])
        self.assertEqual(out, "- [ ] Buy milk #p/beta")

    def test_unicode_tag(self):
        out = edit(DONE, add_tags=["#santé"])
        self.assertEqual(out, "- [ ] Buy milk #santé")

    def test_substring_tag_not_considered_present(self):
        line = "- [ ] x #t1"
        out = edit(line, add_tags=["#t10"])
        self.assertEqual(out, "- [ ] x #t1 #t10")


class RemoveTags(unittest.TestCase):
    def test_remove_existing(self):
        out = edit(RICH, remove_tags=["#t2"])
        self.assertNotIn("#t2", out)
        self.assertIn("#p/alpha 🔼", out)

    def test_remove_missing_no_change(self):
        self.assertEqual(edit(RICH, remove_tags=["#zzz"]), RICH)

    def test_remove_does_not_touch_substring(self):
        line = "- [ ] x #t1 #t10"
        out = edit(line, remove_tags=["#t1"])
        self.assertEqual(out, "- [ ] x #t10")

    def test_remove_slash_tag(self):
        out = edit(RICH, remove_tags=["#p/alpha"])
        self.assertNotIn("#p/alpha", out)
        self.assertIn("#t2", out)

    def test_remove_then_add_same(self):
        out = edit(RICH, remove_tags=["#t2"], add_tags=["#t3"])
        self.assertNotIn("#t2", out)
        self.assertIn("#t3", out)


class Priority(unittest.TestCase):
    def test_set_on_plain(self):
        self.assertEqual(edit(DONE, priority="high"), "- [ ] Buy milk ⏫")

    def test_replace_existing(self):
        out = edit(RICH, priority="high")
        self.assertIn("⏫", out)
        self.assertNotIn("🔼", out)

    def test_clear(self):
        out = edit(RICH, priority="none")
        self.assertNotIn("🔼", out)
        self.assertNotIn("🔺", out)

    def test_clear_when_absent_no_error(self):
        self.assertEqual(edit(DONE, priority="none"), DONE)

    def test_all_levels(self):
        expected = {
            "highest": "🔺",
            "high": "⏫",
            "medium": "🔼",
            "low": "🔽",
            "lowest": "⏬",
        }
        for level, emoji in expected.items():
            self.assertEqual(edit(DONE, priority=level), f"- [ ] Buy milk {emoji}")

    def test_unknown_priority_raises(self):
        with self.assertRaises(TaskLineError):
            edit(DONE, priority="urgent")


class Dates(unittest.TestCase):
    def test_set_due_on_plain(self):
        self.assertEqual(edit(DONE, due="2026-07-01"), "- [ ] Buy milk 📅 2026-07-01")

    def test_set_all_three(self):
        out = edit(DONE, start="2026-01-01", scheduled="2026-02-02", due="2026-03-03")
        self.assertIn("🛫 2026-01-01", out)
        self.assertIn("⏳ 2026-02-02", out)
        self.assertIn("📅 2026-03-03", out)

    def test_replace_existing_start(self):
        out = edit(RICH, start="2026-06-20")
        self.assertIn("🛫 2026-06-20", out)
        self.assertNotIn("2026-05-26", out)
        self.assertEqual(out.count("🛫"), 1)

    def test_remove_start(self):
        out = edit(RICH, start="none")
        self.assertNotIn("🛫", out)
        self.assertNotIn("2026-05-26", out)

    def test_remove_missing_date_no_change(self):
        self.assertEqual(edit(RICH, due="none"), RICH)

    def test_scheduled_alt_removed_and_replaced(self):
        line = "- [ ] x ⌛ 2026-02-02"
        self.assertEqual(edit(line, scheduled="none"), "- [ ] x")
        self.assertEqual(edit(line, scheduled="2026-03-03"), "- [ ] x ⏳ 2026-03-03")

    def test_does_not_disturb_recurrence(self):
        out = edit(RICH, due="2026-09-09")
        self.assertIn("🔁 every 2 months when done", out)
        self.assertIn("📅 2026-09-09", out)

    def test_invalid_date_raises(self):
        for bad in ("2026-7-1", "tomorrow", "07-01-2026", "2026/07/01"):
            with self.assertRaises(TaskLineError):
                edit(DONE, due=bad)

    def test_impossible_calendar_date_raises(self):
        # Format-valid but not a real date — must not reach the vault.
        for bad in ("2026-02-30", "2026-13-01", "2026-00-10"):
            with self.subTest(bad=bad), self.assertRaises(TaskLineError):
                edit(DONE, due=bad)


class MoreDates(unittest.TestCase):
    def test_created_set_and_remove(self):
        out = edit(DONE, created="2026-01-01")
        self.assertEqual(out, "- [ ] Buy milk ➕ 2026-01-01")
        self.assertEqual(edit(out, created="none"), DONE)

    def test_cancelled_set_and_remove(self):
        out = edit(DONE, cancelled="2026-02-02")
        self.assertEqual(out, "- [ ] Buy milk ❌ 2026-02-02")
        self.assertEqual(edit(out, cancelled="none"), DONE)

    def test_created_and_cancelled_together(self):
        out = edit(DONE, created="2026-01-01", cancelled="2026-02-02")
        self.assertIn("➕ 2026-01-01", out)
        self.assertIn("❌ 2026-02-02", out)

    def test_cancelled_clears_done_date(self):
        # ✅ and ❌ are mutually exclusive: setting a cancelled date on a done
        # line drops the stale done date rather than leaving both.
        out = edit("- [x] Buy milk ✅ 2026-01-01", cancelled="2026-02-02")
        self.assertIn("❌ 2026-02-02", out)
        self.assertNotIn("✅", out)

    def test_invalid_created_raises(self):
        with self.assertRaises(TaskLineError):
            edit(DONE, created="nope")


class IdField(unittest.TestCase):
    def test_set_and_replace(self):
        out = edit(DONE, task_id="abc123")
        self.assertEqual(out, "- [ ] Buy milk 🆔 abc123")
        self.assertEqual(edit(out, task_id="def456"), "- [ ] Buy milk 🆔 def456")

    def test_remove(self):
        out = edit("- [ ] Buy milk 🆔 abc123", task_id="none")
        self.assertEqual(out, DONE)

    def test_invalid_id_raises(self):
        for bad in ("has space", "no!", ""):
            with self.assertRaises(TaskLineError):
                edit(DONE, task_id=bad)


class Dependencies(unittest.TestCase):
    def test_add_single(self):
        self.assertEqual(edit(DONE, add_depends=["abc"]), "- [ ] Buy milk ⛔ abc")

    def test_add_multiple_comma_list(self):
        out = edit(DONE, add_depends=["abc", "def"])
        self.assertEqual(out, "- [ ] Buy milk ⛔ abc,def")

    def test_add_idempotent(self):
        line = "- [ ] x ⛔ abc"
        self.assertEqual(edit(line, add_depends=["abc"]), line)

    def test_remove_one_keeps_others(self):
        out = edit("- [ ] x ⛔ abc,def", remove_depends=["abc"])
        self.assertEqual(out, "- [ ] x ⛔ def")

    def test_remove_last_drops_token(self):
        out = edit("- [ ] x ⛔ abc", remove_depends=["abc"])
        self.assertEqual(out, "- [ ] x")

    def test_remove_missing_no_change(self):
        line = "- [ ] x ⛔ abc"
        self.assertEqual(edit(line, remove_depends=["zzz"]), line)

    def test_get_depends(self):
        self.assertEqual(taskline.get_depends("- [ ] x ⛔ a,b,c"), ["a", "b", "c"])
        self.assertEqual(taskline.get_depends(DONE), [])

    def test_invalid_dep_raises(self):
        with self.assertRaises(TaskLineError):
            edit(DONE, add_depends=["bad id"])


class Recurrence(unittest.TestCase):
    def test_set_on_plain(self):
        self.assertEqual(edit(DONE, recurrence="every week"), "- [ ] Buy milk 🔁 every week")

    def test_replace_existing(self):
        out = edit(RICH, recurrence="every day")
        self.assertIn("🔁 every day", out)
        self.assertNotIn("every 2 months", out)
        self.assertEqual(out.count("🔁"), 1)

    def test_replace_preserves_following_date(self):
        out = edit(RICH, recurrence="every day")
        self.assertIn("🛫 2026-05-26", out)

    def test_remove(self):
        out = edit(RICH, recurrence="none")
        self.assertNotIn("🔁", out)
        self.assertIn("🛫 2026-05-26", out)
        self.assertIn("🔼", out)
        # the two surrounding signifiers must not glue together
        self.assertIn("🔼 🛫", out)

    def test_remove_between_signifiers_keeps_spacing(self):
        line = "- [ ] x 🆔 t42 🔁 every month 📅 2026-09-01"
        out = edit(line, recurrence="none")
        self.assertEqual(out, "- [ ] x 🆔 t42 📅 2026-09-01")

    def test_empty_rule_raises(self):
        with self.assertRaises(TaskLineError):
            edit(DONE, recurrence="   ")

    def test_reserved_char_rule_raises(self):
        for bad in ("every week 📅 2026-01-01", "weird ^abc", "two\nlines"):
            with self.subTest(bad=bad), self.assertRaises(TaskLineError):
                edit(DONE, recurrence=bad)


class OnCompletion(unittest.TestCase):
    def test_set_delete(self):
        self.assertEqual(edit(DONE, on_completion="delete"), "- [ ] Buy milk 🏁 delete")

    def test_set_keep_then_replace(self):
        out = edit(DONE, on_completion="keep")
        self.assertEqual(out, "- [ ] Buy milk 🏁 keep")
        self.assertEqual(edit(out, on_completion="delete"), "- [ ] Buy milk 🏁 delete")

    def test_remove(self):
        out = edit("- [ ] Buy milk 🏁 delete", on_completion="none")
        self.assertEqual(out, DONE)

    def test_invalid_raises(self):
        with self.assertRaises(TaskLineError):
            edit(DONE, on_completion="explode")


class BlockRef(unittest.TestCase):
    LINE = "- [ ] With ref #p/x 🔼 ^abc123"

    def test_ref_stays_last_after_add_tag(self):
        out = edit(self.LINE, add_tags=["#blocked"])
        self.assertTrue(out.endswith(" ^abc123"))
        self.assertIn("#p/x #blocked 🔼", out)

    def test_ref_stays_last_after_date(self):
        out = edit(self.LINE, due="2026-09-09")
        self.assertTrue(out.endswith(" ^abc123"))
        self.assertIn("📅 2026-09-09 ^abc123", out)

    def test_ref_stays_last_after_priority(self):
        out = edit(self.LINE, priority="low")
        self.assertTrue(out.endswith(" ^abc123"))
        self.assertIn("🔽", out)


class Combined(unittest.TestCase):
    def test_kitchen_sink(self):
        out = edit(
            RICH,
            remove_tags=["#t2"],
            add_tags=["#t3", "#blocked"],
            priority="high",
            scheduled="2026-06-20",
            due="2026-07-01",
            start="none",
        )
        self.assertNotIn("#t2", out)
        self.assertIn("#t3", out)
        self.assertIn("#blocked", out)
        self.assertIn("⏫", out)
        self.assertNotIn("🔼", out)
        self.assertIn("⏳ 2026-06-20", out)
        self.assertIn("📅 2026-07-01", out)
        self.assertNotIn("🛫", out)
        self.assertIn("🔁 every 2 months when done", out)

    def test_no_ops_unchanged(self):
        self.assertEqual(edit(RICH), RICH)


class Whitespace(unittest.TestCase):
    def test_no_trailing_space(self):
        out = edit(RICH, start="none")
        self.assertEqual(out, out.rstrip())

    def test_no_double_spaces(self):
        out = edit("- [ ] a #t2 🔼", remove_tags=["#t2"])
        self.assertNotIn("  ", out)
        self.assertEqual(out, "- [ ] a 🔼")

    def test_preserves_single_internal_spacing(self):
        out = edit("- [ ] hello world", add_tags=["x"])
        self.assertEqual(out, "- [ ] hello world #x")

    def test_no_newlines_introduced(self):
        out = edit(RICH, add_tags=["#x"], due="2026-01-01")
        self.assertNotIn("\n", out)

    def test_preserves_intentional_description_double_space(self):
        # A deliberate double space in the description survives a metadata edit;
        # only the metadata region is space-normalised.
        out = edit("- [ ] hello   world 🔼", priority="high")
        self.assertEqual(out, "- [ ] hello   world ⏫")

    def test_collapses_metadata_gap_only(self):
        out = edit("- [ ] hi   there #t2 🔼", remove_tags=["#t2"])
        self.assertEqual(out, "- [ ] hi   there 🔼")


class Status(unittest.TestCase):
    def test_get_status(self):
        self.assertEqual(taskline.get_status("- [ ] a"), " ")
        self.assertEqual(taskline.get_status("  - [x] a"), "x")
        self.assertEqual(taskline.get_status("- [/] a"), "/")

    def test_set_status(self):
        self.assertEqual(taskline.set_status("- [ ] a", "x"), "- [x] a")
        self.assertEqual(taskline.set_status("- [x] a #t1", " "), "- [ ] a #t1")
        self.assertEqual(taskline.set_status("> - [ ] a", "x"), "> - [x] a")
        self.assertEqual(taskline.set_status("1. [ ] a", "x"), "1. [x] a")

    def test_set_status_rejects_multichar(self):
        with self.assertRaises(TaskLineError):
            taskline.set_status("- [ ] a", "xx")

    def test_set_status_rejects_corrupting_chars(self):
        for bad in ("]", "[", "\n", "\r", "\t"):
            with self.subTest(bad=bad), self.assertRaises(TaskLineError):
                taskline.set_status("- [ ] a", bad)

    def test_set_status_allows_space(self):
        self.assertEqual(taskline.set_status("- [x] a", " "), "- [ ] a")

    def test_is_recurring(self):
        self.assertTrue(taskline.is_recurring(RECUR))
        self.assertFalse(taskline.is_recurring(DONE))
        self.assertTrue(taskline.is_recurring("- [ ] explain the 🔁 icon"))
        self.assertTrue(taskline.is_recurring("- [ ] review the queue 🔁️ weekly"))

    def test_is_recurring_ignores_glued_prose(self):
        # A 🔁 not at a metadata boundary (glued to prose) is description text,
        # not a recurrence — is_recurring must agree with parse() so the
        # completion guard and `tq --recurring` never disagree.
        line = "- [ ] reset🔁now"
        self.assertFalse(taskline.is_recurring(line))
        self.assertIsNone(taskline.parse(line).recurrence)


class Completion(unittest.TestCase):
    def comp(self, line, action):
        return apply_completion(line, action=action, today=TODAY)

    def test_done_stamps_date(self):
        self.assertEqual(self.comp(DONE, "done"), "- [x] Buy milk ✅ 2026-06-14")

    def test_todo_removes_date(self):
        done = "- [x] Buy milk ✅ 2026-06-14"
        self.assertEqual(self.comp(done, "todo"), "- [ ] Buy milk")

    def test_toggle_from_todo(self):
        self.assertEqual(self.comp(DONE, "toggle"), "- [x] Buy milk ✅ 2026-06-14")

    def test_toggle_from_done(self):
        done = "- [x] Buy milk ✅ 2026-06-14"
        self.assertEqual(self.comp(done, "toggle"), "- [ ] Buy milk")

    def test_done_preserves_block_ref(self):
        out = self.comp("- [ ] a #t1 📅 2026-01-01 ^r1", "done")
        self.assertEqual(out, "- [x] a #t1 📅 2026-01-01 ✅ 2026-06-14 ^r1")

    def test_done_date_after_due(self):
        out = self.comp("- [ ] a 📅 2026-01-01", "done")
        self.assertTrue(out.endswith("📅 2026-01-01 ✅ 2026-06-14"))

    def test_redone_is_noop(self):
        done = "- [x] a ✅ 2020-01-01"
        # already done -> completion does not change -> date left untouched
        self.assertEqual(self.comp(done, "done"), done)

    def test_unknown_action_raises(self):
        with self.assertRaises(TaskLineError):
            self.comp(DONE, "status:/")

    def test_uses_given_today(self):
        out = apply_completion(DONE, action="done", today="2030-12-31")
        self.assertIn("✅ 2030-12-31", out)


class RecurringGuard(unittest.TestCase):
    def comp(self, action):
        return apply_completion(RECUR, action=action, today=TODAY)

    def test_done_refused(self):
        with self.assertRaises(RecurringCompletionError):
            self.comp("done")

    def test_toggle_refused(self):
        with self.assertRaises(RecurringCompletionError):
            self.comp("toggle")

    def test_inprogress_allowed(self):
        # in-progress is not a completion change -> permitted, no exception.
        # (Arbitrary status chars go through apply_status, the public route.)
        out = apply_status(RECUR, target="/", today=TODAY)
        self.assertEqual(out, "- [/] review the queue 🔁 every week 🛫 2026-06-01")

    def test_todo_on_open_recurring_allowed(self):
        # already not-done -> todo is not a completion change
        self.assertEqual(self.comp("todo"), RECUR)

    def test_uncomplete_done_recurring_refused(self):
        done_recur = "- [x] review the queue 🔁 every week ✅ 2026-06-14"
        with self.assertRaises(RecurringCompletionError):
            apply_completion(done_recur, action="todo", today=TODAY)


class ApplyStatus(unittest.TestCase):
    def st(self, line, target, **kw):
        return apply_status(line, target=target, today=TODAY, **kw)

    def test_cancel_stamps_x(self):
        self.assertEqual(self.st(DONE, "-"), "- [-] Buy milk ❌ 2026-06-14")

    def test_supersede_stamps_x(self):
        self.assertEqual(self.st(DONE, ">"), "- [>] Buy milk ❌ 2026-06-14")

    def test_complete_stamps_check(self):
        self.assertEqual(self.st(DONE, "x"), "- [x] Buy milk ✅ 2026-06-14")

    def test_cancel_undo_removes_cancelled_date(self):
        cancelled = "- [-] Buy milk ❌ 2026-06-14"
        self.assertEqual(self.st(cancelled, " "), "- [ ] Buy milk")

    def test_done_to_cancel_swaps_stamp(self):
        done = "- [x] Buy milk ✅ 2026-06-12"
        self.assertEqual(self.st(done, "-"), "- [-] Buy milk ❌ 2026-06-14")

    def test_inprogress_no_terminal_date(self):
        self.assertEqual(self.st(DONE, "/"), "- [/] Buy milk")

    def test_inprogress_clears_existing_done_date(self):
        done = "- [x] Buy milk ✅ 2026-06-12"
        self.assertEqual(self.st(done, "/"), "- [/] Buy milk")

    def test_re_cancel_is_noop(self):
        cancelled = "- [-] Buy milk ❌ 2020-01-01"
        self.assertEqual(self.st(cancelled, "-"), cancelled)

    def test_same_type_glyph_change_keeps_done_date(self):
        # x -> X is the same status type (DONE); the original ✅ date must not
        # be overwritten with today's.
        done = "- [x] Buy milk ✅ 2020-01-01"
        self.assertEqual(self.st(done, "X"), "- [X] Buy milk ✅ 2020-01-01")

    def test_swap_between_cancelled_glyphs_keeps_cancelled_date(self):
        # both [-] and [>] stamp ❌; the existing ❌ date is preserved, not
        # overwritten with today's, when switching between them.
        cancelled = "- [-] Buy milk ❌ 2020-01-01"
        self.assertEqual(self.st(cancelled, ">"), "- [>] Buy milk ❌ 2020-01-01")

    def test_preserves_block_ref(self):
        out = self.st("- [ ] a #t1 ^r1", "-")
        self.assertEqual(out, "- [-] a #t1 ❌ 2026-06-14 ^r1")

    def test_cancel_open_recurring_allowed(self):
        # ' ' -> '-' is not a completion change, so cancelling is permitted
        out = self.st(RECUR, "-")
        self.assertTrue(out.startswith("- [-] review the queue"))
        self.assertIn("❌ 2026-06-14", out)

    def test_complete_recurring_refused(self):
        with self.assertRaises(RecurringCompletionError):
            self.st(RECUR, "x")

    def test_guard_can_be_disabled(self):
        out = apply_status(RECUR, target="x", today=TODAY, guard_recurring=False)
        self.assertTrue(out.startswith("- [x] review the queue"))

    def test_rejects_multichar(self):
        with self.assertRaises(TaskLineError):
            self.st(DONE, "xx")

    def test_completing_clears_stale_cancelled_date(self):
        # ❌ written by `set --cancelled` must not survive completion.
        stale = "- [ ] Buy milk ❌ 2026-01-01"
        self.assertEqual(self.st(stale, "x"), "- [x] Buy milk ✅ 2026-06-14")

    def test_cancelling_clears_stale_done_date(self):
        stale = "- [ ] Buy milk ✅ 2026-01-01"
        self.assertEqual(self.st(stale, "-"), "- [-] Buy milk ❌ 2026-06-14")


class VaultEditTaskLine(unittest.TestCase):
    @pytest.fixture(autouse=True)
    def _bind_tmp_factory(self, tmp_path_factory):
        # Build vault dirs under pytest's managed root so they're cleaned on
        # success and kept on failure per tmp_path_retention_policy.
        self._tmp_factory = tmp_path_factory

    def _write(self, text):
        tmp = str(self._tmp_factory.mktemp("vault"))
        path = "note.md"
        with open(os.path.join(tmp, path), "w", encoding="utf-8") as fh:
            fh.write(text)
        return tmp, path

    def test_writes_edit(self):
        root, path = self._write("- [ ] a #t1\n- [ ] keep\n")
        _, _, written = vault.edit_task_line(root, f"{path}:1", lambda ln: taskline.apply_edits(ln, add_tags=["x"]))
        self.assertTrue(written)
        with open(os.path.join(root, path), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "- [ ] a #t1 #x\n- [ ] keep\n")

    def test_preserves_trailing_newline_absence(self):
        root, path = self._write("- [ ] a")  # no trailing newline
        vault.edit_task_line(root, f"{path}:1", lambda ln: taskline.set_status(ln, "x"))
        with open(os.path.join(root, path), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "- [x] a")

    def test_dry_run_does_not_write(self):
        root, path = self._write("- [ ] a\n")
        _, edited, written = vault.edit_task_line(
            root, f"{path}:1", lambda ln: taskline.set_status(ln, "x"), dry_run=True
        )
        self.assertFalse(written)
        self.assertEqual(edited, "- [x] a")
        with open(os.path.join(root, path), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "- [ ] a\n")

    def test_bad_ref_raises(self):
        root, path = self._write("- [ ] a\n")
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, path, lambda ln: ln)  # no :line

    def test_out_of_range_raises(self):
        root, path = self._write("- [ ] a\n")
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, f"{path}:9", lambda ln: ln)

    def test_non_task_line_raises(self):
        root, path = self._write("plain text\n")
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, f"{path}:1", lambda ln: ln)

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            vault.edit_task_line("/nonexistent", "x.md:1", lambda ln: ln)

    def test_path_traversal_rejected(self):
        root, _ = self._write("- [ ] a\n")
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, "../../../etc/hosts:1", lambda ln: ln)

    def test_absolute_path_rejected(self):
        root, _ = self._write("- [ ] a\n")
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, "/etc/hosts:1", lambda ln: ln)

    def test_expect_id_match_allows_edit(self):
        root, path = self._write("- [ ] keep\n- [ ] target 🆔 abc123\n")
        _, edited, written = vault.edit_task_line(
            root,
            f"{path}:2",
            lambda ln: taskline.apply_edits(ln, priority="high"),
            expect_id="abc123",
        )
        self.assertTrue(written)
        self.assertIn("⏫", edited)

    def test_expect_id_mismatch_rejected(self):
        # the line at this number no longer holds the id we resolved from
        root, path = self._write("- [ ] moved 🆔 abc123\n- [ ] other 🆔 def456\n")
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, f"{path}:1", lambda ln: ln, expect_id="def456")

    def test_empty_path_ref_rejected(self):
        # A stray ":1" token (e.g. piped from --stdin) must fail cleanly, not
        # resolve to the vault root and raise IsADirectoryError.
        root, _ = self._write("- [ ] a\n")
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, ":1", lambda ln: ln)

    def test_non_ascii_digit_ref_rejected(self):
        # str.isdigit() accepts ² but int() rejects it; the ref grammar must
        # reject it as a RefError, not crash with a bare ValueError.
        root, path = self._write("- [ ] a\n")
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, f"{path}:²", lambda ln: ln)

    def test_atomic_write_leaves_no_temp_file(self):
        root, path = self._write("- [ ] a\n")
        vault.edit_task_line(root, f"{path}:1", lambda ln: taskline.set_status(ln, "x"))
        self.assertEqual(sorted(os.listdir(root)), [path])

    def test_write_preserves_file_mode(self):
        root, path = self._write("- [ ] a\n")
        os.chmod(os.path.join(root, path), 0o640)
        vault.edit_task_line(root, f"{path}:1", lambda ln: taskline.set_status(ln, "x"))
        mode = os.stat(os.path.join(root, path)).st_mode & 0o777
        self.assertEqual(mode, 0o640)

    def test_symlinked_target_refused(self):
        # The target is a symlink pointing outside the vault: resolve_within
        # realpath-resolves it, sees it escapes the root, and refuses.
        root, _ = self._write("- [ ] a\n")
        outside = str(self._tmp_factory.mktemp("outside"))
        secret = os.path.join(outside, "secret.md")
        with open(secret, "w", encoding="utf-8") as fh:
            fh.write("- [ ] leak\n")
        os.symlink(secret, os.path.join(root, "link.md"))
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, "link.md:1", lambda ln: taskline.set_status(ln, "x"))
        # the escape target is untouched
        with open(secret, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "- [ ] leak\n")

    def test_symlinked_parent_dir_refused(self):
        # A parent component is a symlink pointing outside the vault: realpath
        # resolution lands the target outside the root, so resolve_within refuses
        # it and the write can't be redirected out of the vault.
        root, _ = self._write("- [ ] a\n")
        outside = str(self._tmp_factory.mktemp("outside"))
        with open(os.path.join(outside, "note.md"), "w", encoding="utf-8") as fh:
            fh.write("- [ ] leak\n")
        os.symlink(outside, os.path.join(root, "Linked"))
        with self.assertRaises(vault.RefError):
            vault.edit_task_line(root, "Linked/note.md:1", lambda ln: taskline.set_status(ln, "x"))


class Parse(unittest.TestCase):
    def test_minimal(self):
        p = parse("- [ ] Buy milk")
        self.assertEqual(p.status, " ")
        self.assertEqual(p.description, "Buy milk")
        self.assertEqual(p.tags, [])
        self.assertIsNone(p.project)
        self.assertIsNone(p.effort)
        self.assertIsNone(p.priority)
        self.assertEqual(p.priority_rank, 0)
        self.assertFalse(p.done)
        self.assertFalse(p.recurring)

    def test_rich_line(self):
        p = parse(RICH)
        self.assertEqual(p.description, "Review the draft")
        self.assertEqual(p.project, "alpha")
        self.assertEqual(p.effort, "t2")
        self.assertEqual(p.priority, "medium")
        self.assertEqual(p.priority_rank, 3)
        self.assertEqual(p.start, "2026-05-26")
        self.assertEqual(p.recurrence, "every 2 months when done")
        self.assertTrue(p.recurring)
        self.assertEqual(set(p.tags), {"#p/alpha", "#t2"})

    def test_description_strips_tags_and_signifiers(self):
        p = parse("- [ ] Review examples & options #p/gamma #t2 ⏬")
        self.assertEqual(p.description, "Review examples & options")

    def test_all_priorities(self):
        for emoji, name, rank in [
            ("🔺", "highest", 5),
            ("⏫", "high", 4),
            ("🔼", "medium", 3),
            ("🔽", "low", 2),
            ("⏬", "lowest", 1),
        ]:
            p = parse(f"- [ ] x {emoji}")
            self.assertEqual((p.priority, p.priority_rank), (name, rank), emoji)

    def test_two_priorities_takes_highest(self):
        # The Tasks plugin resolves a doubled priority to the highest, not the
        # first encountered.
        self.assertEqual(parse("- [ ] x 🔽 ⏫").priority, "high")
        self.assertEqual(parse("- [ ] x ⏫ 🔽").priority, "high")

    def test_unicode_tag_parsed(self):
        p = parse("- [ ] Prendre rdv #santé #priorité 🔼")
        self.assertEqual(set(p.tags), {"#santé", "#priorité"})
        self.assertEqual(p.description, "Prendre rdv")
        self.assertEqual(p.priority, "medium")

    def test_all_dates(self):
        line = "- [x] thing 🛫 2026-01-01 ⏳ 2026-02-02 📅 2026-03-03 ➕ 2026-04-04 ✅ 2026-05-05"
        p = parse(line)
        self.assertEqual(p.start, "2026-01-01")
        self.assertEqual(p.scheduled, "2026-02-02")
        self.assertEqual(p.due, "2026-03-03")
        self.assertEqual(p.created, "2026-04-04")
        self.assertEqual(p.done_date, "2026-05-05")
        self.assertIsNone(p.cancelled)

    def test_cancelled_and_status(self):
        p = parse("- [>] Old task #p/x ❌ 2026-06-14")
        self.assertEqual(p.status, ">")
        self.assertEqual(p.cancelled, "2026-06-14")
        self.assertFalse(p.done)

    def test_done_status(self):
        self.assertTrue(parse("- [x] done thing").done)
        self.assertTrue(parse("- [X] done thing").done)
        self.assertFalse(parse("- [/] in progress").done)

    def test_id_recurrence_oncompletion(self):
        p = parse("- [ ] x 🆔 ab12_-Z 🔁 every week 🏁 delete")
        self.assertEqual(p.id, "ab12_-Z")
        self.assertEqual(p.recurrence, "every week")
        self.assertEqual(p.on_completion, "delete")

    def test_depends_and_block_ref(self):
        p = parse("- [ ] x #p/alpha ⛔ abc123,Def456 ^anchor")
        self.assertEqual(p.depends, ["abc123", "Def456"])
        self.assertEqual(p.block_ref, "^anchor")

    def test_effort_does_not_match_other_t_tags(self):
        p = parse("- [ ] x #p/tools #t1")
        self.assertEqual(p.effort, "t1")
        self.assertEqual(p.project, "tools")

    def test_recurrence_stops_before_next_signifier(self):
        p = parse("- [ ] x 🔁 every month on the 1st Monday 🛫 2026-05-04")
        self.assertEqual(p.recurrence, "every month on the 1st Monday")
        self.assertEqual(p.start, "2026-05-04")

    def test_file_and_line_passthrough(self):
        p = parse("- [ ] x", file="Daily/a.md", line_no=7)
        self.assertEqual((p.file, p.line), ("Daily/a.md", 7))

    def test_non_task_line_raises(self):
        with self.assertRaises(TaskLineError):
            parse("just prose")

    def test_priority_emoji_in_prose_is_not_metadata(self):
        # A bare priority emoji written in the description must not become the
        # task's priority nor truncate the description.
        p = parse("- [ ] remember the 🔼 button does nothing")
        self.assertEqual(p.description, "remember the 🔼 button does nothing")
        self.assertIsNone(p.priority)
        self.assertEqual(p.priority_rank, 0)

    def test_prose_emoji_before_real_metadata(self):
        # The metadata region starts at the real trailing run, so prose emoji
        # before it stay in the description and real metadata still parses.
        p = parse("- [ ] press 🔼 then 📅 file it 📅 2026-01-01 🔼")
        self.assertEqual(p.description, "press 🔼 then 📅 file it")
        self.assertEqual(p.due, "2026-01-01")
        self.assertEqual(p.priority, "medium")

    def test_valued_signifier_in_prose_without_value(self):
        # A 📅 in prose not followed by a date is not a due date.
        p = parse("- [ ] check the 📅 calendar app")
        self.assertEqual(p.description, "check the 📅 calendar app")
        self.assertIsNone(p.due)

    def test_scheduled_hourglass_variant(self):
        # The Tasks plugin also emits ⌛ for scheduled; read it as scheduled.
        p = parse("- [ ] x ⌛ 2026-02-02")
        self.assertEqual(p.scheduled, "2026-02-02")
        self.assertEqual(p.description, "x")


class MetadataBoundary(unittest.TestCase):
    """A ``#tag`` between signifiers keeps the metadata run intact (#13), and
    the setters honour the same trailing-run boundary as the parser (#14)."""

    def test_tag_between_signifiers_keeps_dates(self):
        # Real vault shape: a tag sits between the start date and the priority.
        # Before the fix, the date was silently folded into the description.
        p = parse("- [ ] Follow up with reviewer 🛫 2026-02-19 #p/alpha #t0 ⏫")
        self.assertEqual(p.description, "Follow up with reviewer")
        self.assertEqual(p.start, "2026-02-19")
        self.assertEqual(p.priority, "high")
        self.assertEqual(p.project, "alpha")
        self.assertEqual(set(p.tags), {"#p/alpha", "#t0"})

    def test_tag_after_priority_keeps_priority(self):
        p = parse("- [ ] x ⏫ #blocked")
        self.assertEqual(p.priority, "high")
        self.assertEqual(p.description, "x")
        self.assertEqual(p.tags, ["#blocked"])

    def test_add_tag_with_prose_emoji_in_description(self):
        # A 📅 in prose must not pull the inserted tag into the sentence.
        out = edit("- [ ] check the 📅 calendar 🔼", add_tags=["#blocked"])
        self.assertEqual(out, "- [ ] check the 📅 calendar #blocked 🔼")

    def test_add_tag_groups_before_interleaved_metadata(self):
        out = edit("- [ ] Follow up with reviewer 🛫 2026-02-19 #p/alpha ⏫", add_tags=["#blocked"])
        self.assertEqual(out, "- [ ] Follow up with reviewer #blocked 🛫 2026-02-19 #p/alpha ⏫")
        self.assertEqual(parse(out).start, "2026-02-19")

    def test_priority_setter_ignores_prose_emoji(self):
        out = edit("- [ ] press 🔼 then file it 📅 2026-01-01 🔽", priority="high")
        self.assertEqual(out, "- [ ] press 🔼 then file it 📅 2026-01-01 ⏫")

    def test_date_setter_ignores_prose_emoji(self):
        out = edit("- [ ] check the 📅 calendar 📅 2026-01-01", due="2026-02-02")
        self.assertEqual(out, "- [ ] check the 📅 calendar 📅 2026-02-02")

    def test_terminal_stamp_cleanup_ignores_prose_emoji(self):
        line = "- [x] say ✅ in docs ✅ 2026-01-01"
        self.assertEqual(apply_status(line, target=" ", today=TODAY), "- [ ] say ✅ in docs")

    def test_variation_selector_metadata_parses(self):
        p = parse("- [ ] x 📅️ 2026-01-01 🔼️ 🆔️ abc123")
        self.assertEqual(p.due, "2026-01-01")
        self.assertEqual(p.priority, "medium")
        self.assertEqual(p.id, "abc123")


class RoundTrip(unittest.TestCase):
    """Re-emitting a parsed line, and a no-op edit, are identity on real shapes."""

    CORPUS = (
        DONE,
        RICH,
        RECUR,
        "- [ ] Follow up with reviewer 🛫 2026-02-19 #p/alpha #t0 ⏫",
        "- [x] a #t1 📅 2026-01-01 ✅ 2026-06-14 ^r1",
        "- [ ] check the 📅 calendar app",
        "- [ ] press 🔼 then 📅 file it 📅 2026-01-01 🔼",
        "- [ ] x 🆔 ab12_-Z 🔁 every week 🏁 delete",
    )

    def test_no_op_edit_is_identity(self):
        for line in self.CORPUS:
            with self.subTest(line=line):
                self.assertEqual(edit(line), line)

    def test_no_op_edit_is_idempotent(self):
        for line in self.CORPUS:
            with self.subTest(line=line):
                self.assertEqual(edit(edit(line)), edit(line))


if __name__ == "__main__":
    unittest.main()
