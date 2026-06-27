"""Unit tests for the pure target-resolution logic in taskedit.py."""

import unittest

from ordo import taskedit, taskline


def task(line, *, file, line_no):
    return taskline.parse(line, file=file, line_no=line_no)


# id -> [tasks] index, like taskquery.index_by_id produces.
INDEX = {
    "aaaaaa": [task("- [ ] A 🆔 aaaaaa", file="Daily/x.md", line_no=3)],
    "dup": [
        task("- [ ] one 🆔 dup", file="Daily/x.md", line_no=4),
        task("- [ ] two 🆔 dup", file="Projects/y.md", line_no=9),
    ],
}


def load_fail():
    raise AssertionError("load_index must not be called when there are no ids")


def collect(*args):
    """The refs half of collect_targets_with_expectations (its order/dedup contract)."""
    return taskedit.collect_targets_with_expectations(*args)[0]


class IsRef(unittest.TestCase):
    def test_plain_ref(self):
        self.assertTrue(taskedit.is_ref("Projects/Example.md:37"))

    def test_ref_with_spaces_in_path(self):
        self.assertTrue(taskedit.is_ref("Daily/2026-06-14 Sun.md:27"))

    def test_id_is_not_ref(self):
        self.assertFalse(taskedit.is_ref("k3m9p2"))
        self.assertFalse(taskedit.is_ref("abc-123_x"))

    def test_path_without_line_is_not_ref(self):
        self.assertFalse(taskedit.is_ref("Projects/Example.md"))


class FirstColumn(unittest.TestCase):
    def test_default_tq_line_spaced_path(self):
        line = "Daily/2026-06-14 Sun.md:36\t- [ ] Prepare slides #p/misc"
        self.assertEqual(taskedit.first_column(line), "Daily/2026-06-14 Sun.md:36")

    def test_bare_id(self):
        self.assertEqual(taskedit.first_column("c7m2pj\n"), "c7m2pj")

    def test_header_token(self):
        # the --fields header row leaks through as a token (caller must use --no-header)
        self.assertEqual(taskedit.first_column("id\n"), "id")


class ResolveId(unittest.TestCase):
    def test_resolves_single(self):
        self.assertEqual(taskedit.resolve_id("aaaaaa", INDEX), "Daily/x.md:3")

    def test_missing_raises(self):
        with self.assertRaises(taskedit.TargetError):
            taskedit.resolve_id("nope", INDEX)

    def test_ambiguous_raises(self):
        with self.assertRaises(taskedit.TargetError) as cm:
            taskedit.resolve_id("dup", INDEX)
        self.assertIn("ambiguous", str(cm.exception))


class CollectTargets(unittest.TestCase):
    def test_positional_refs_only_no_index_load(self):
        out = collect(["Projects/Example.md:37"], [], (), load_fail)
        self.assertEqual(out, ["Projects/Example.md:37"])

    def test_explicit_id_resolved(self):
        out = collect([], ["aaaaaa"], (), lambda: INDEX)
        self.assertEqual(out, ["Daily/x.md:3"])

    def test_explicit_id_returns_expectation(self):
        refs, expect = taskedit.collect_targets_with_expectations([], ["aaaaaa"], (), lambda: INDEX)
        self.assertEqual(refs, ["Daily/x.md:3"])
        self.assertEqual(expect, {"Daily/x.md:3": "aaaaaa"})

    def test_stdin_default_tq_output(self):
        lines = [
            "Daily/2026-06-14 Sun.md:36\t- [ ] slides",
            "Projects/Example.md:37\t- [ ] proofread",
        ]
        out = collect([], [], lines, load_fail)
        self.assertEqual(out, ["Daily/2026-06-14 Sun.md:36", "Projects/Example.md:37"])

    def test_stdin_bare_ids(self):
        out = collect([], [], ["aaaaaa\n"], lambda: INDEX)
        self.assertEqual(out, ["Daily/x.md:3"])

    def test_mixed_sources_dedupe_preserves_order(self):
        out = collect(
            ["Projects/Example.md:37"],
            ["aaaaaa"],
            ["Projects/Example.md:37\t- [ ] dup ref"],  # same ref again
            lambda: INDEX,
        )
        self.assertEqual(out, ["Projects/Example.md:37", "Daily/x.md:3"])

    def test_blank_stdin_lines_skipped(self):
        out = collect(["Projects/Example.md:37"], [], ["\n", "  \n"], load_fail)
        self.assertEqual(out, ["Projects/Example.md:37"])

    def test_no_targets_raises(self):
        with self.assertRaises(taskedit.TargetError):
            collect([], [], (), load_fail)

    def test_index_not_loaded_without_ids(self):
        # load_fail asserts if called; refs-only path must not touch the index
        collect(["a.md:1"], [], ["b.md:2\tx"], load_fail)

    def test_header_token_becomes_failing_id(self):
        # a leaked '--fields' header ('id') is treated as an id and errors clearly
        with self.assertRaises(taskedit.TargetError):
            collect([], [], ["id\n", "aaaaaa\n"], lambda: INDEX)

    def test_non_id_non_ref_token_rejected(self):
        # a stray prose/header line (spaces, punctuation) is rejected up front,
        # not routed into id resolution as a phantom id
        for bad in ["## My Heading\n", "Projects/Example.md\n", "some prose line\n"]:
            with self.subTest(bad=bad), self.assertRaises(taskedit.TargetError):
                collect([], [], [bad], load_fail)


class Expectations(unittest.TestCase):
    """The ``expected_ids`` (drift-detection) half of the resolver."""

    def test_explicit_id_expectation(self):
        _, expect = taskedit.collect_targets_with_expectations([], ["aaaaaa"], (), lambda: INDEX)
        self.assertEqual(expect, {"Daily/x.md:3": "aaaaaa"})

    def test_piped_id_bearing_line_maps_ref_to_id(self):
        _, expect = taskedit.collect_targets_with_expectations(
            [], [], ["Projects/x.md:3\t- [ ] hi 🆔 abc123\n"], load_fail
        )
        self.assertEqual(expect, {"Projects/x.md:3": "abc123"})

    def test_piped_path_with_spaces_keeps_full_ref(self):
        _, expect = taskedit.collect_targets_with_expectations(
            [], [], ["Projects/My Note.md:7\t- [ ] hi 🆔 abc123\n"], load_fail
        )
        self.assertEqual(expect, {"Projects/My Note.md:7": "abc123"})

    def test_piped_task_without_id_has_no_expectation(self):
        refs, expect = taskedit.collect_targets_with_expectations(
            [], [], ["Projects/x.md:3\t- [ ] no id here\n"], load_fail
        )
        self.assertEqual(refs, ["Projects/x.md:3"])
        self.assertEqual(expect, {})

    def test_piped_non_task_remainder_has_no_expectation(self):
        refs, expect = taskedit.collect_targets_with_expectations(
            [], [], ["Projects/x.md:3\tnot a task line\n"], load_fail
        )
        self.assertEqual(refs, ["Projects/x.md:3"])
        self.assertEqual(expect, {})


if __name__ == "__main__":
    unittest.main()
