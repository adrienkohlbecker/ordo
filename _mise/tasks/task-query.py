#!/usr/bin/env python3
#MISE description="Query active vault tasks (filter/sort by project, priority, dates, week, id; check dashboards)"
#MISE alias=["tq", "tasks", "at"]
# >>> generated usage spec — run `mise run gen-usage` after editing argparse >>>
#USAGE flag "--status" {
#USAGE   help "task state to load (default: todo). Modes below force 'all'."
#USAGE   default "todo"
#USAGE   arg "<status>" {
#USAGE     choices "todo" "done" "all"
#USAGE   }
#USAGE }
#USAGE flag "--today" {
#USAGE   help "override today's date (testing)"
#USAGE   arg "<YYYY-MM-DD>"
#USAGE }
#USAGE flag "--project" {
#USAGE   help "only #p/<NAME> (prefix optional)"
#USAGE   arg "<NAME>"
#USAGE }
#USAGE flag "--tag" {
#USAGE   help "require this tag (repeatable; # optional)"
#USAGE   var #true
#USAGE   arg "<TAG>"
#USAGE }
#USAGE flag "--priority" {
#USAGE   help "priority is one of these (repeatable: highest..lowest)"
#USAGE   var #true
#USAGE   arg "<NAME>"
#USAGE }
#USAGE flag "--min-priority" {
#USAGE   help "priority at least this urgent"
#USAGE   arg "<NAME>"
#USAGE }
#USAGE flag "--effort" {
#USAGE   help "effort tag, e.g. t2 (# optional)"
#USAGE   arg "<NAME>"
#USAGE }
#USAGE flag "--recurring" help="only recurring (--no-recurring for non-recurring)" negate="--no-recurring"
#USAGE flag "--blocked" help="only #blocked / dependency-blocked (--no-blocked to exclude)" negate="--no-blocked"
#USAGE flag "--has-id" help="only tasks with (--no-has-id: without) a 🆔" negate="--no-has-id"
#USAGE flag "--scheduled" {
#USAGE   help "⏳ date: none|any|overdue|today|WEEK|DATE|lo:hi"
#USAGE   arg "<SPEC>"
#USAGE }
#USAGE flag "--due" {
#USAGE   help "📅 date spec (see --scheduled)"
#USAGE   arg "<SPEC>"
#USAGE }
#USAGE flag "--start" {
#USAGE   help "🛫 date spec (see --scheduled)"
#USAGE   arg "<SPEC>"
#USAGE }
#USAGE flag "--week" {
#USAGE   help "scheduled/due/start falls in WEEK (current|next|YYYY-Www)"
#USAGE   arg "<SPEC>"
#USAGE }
#USAGE flag "--unscheduled" help="no scheduled AND no due date (not on any plan)" default=#false
#USAGE flag "--grep" {
#USAGE   help "case-insensitive substring of the raw line"
#USAGE   arg "<TEXT>"
#USAGE }
#USAGE flag "--exclude-id" {
#USAGE   help "drop tasks with this id (repeatable)"
#USAGE   var #true
#USAGE   arg "<ID>"
#USAGE }
#USAGE flag "--resolve" {
#USAGE   help "look up comma-separated ids -> file:line"
#USAGE   arg "<IDS>"
#USAGE }
#USAGE flag "--duplicate-ids" help="ids carried by more than one task" default=#false
#USAGE flag "--check-dashboard" {
#USAGE   help "verify a dashboard's 🆔 references (OK/MISSING/DONE/CANCELLED/DUPLICATE)"
#USAGE   arg "<FILE>"
#USAGE }
#USAGE flag "--sort" {
#USAGE   help "comma-separated sort keys, '-' prefix = desc (priority,due,scheduled,start,project,effort,line,...)"
#USAGE   arg "<KEYS>"
#USAGE }
#USAGE flag "--fields" {
#USAGE   help "TSV of these fields (with header row)"
#USAGE   arg "<A,B,C>"
#USAGE }
#USAGE flag "--json" help="compact ndjson, one record per line" default=#false
#USAGE flag "--count" help="print the count only" default=#false
#USAGE flag "--no-header" help="omit the --fields header row (for piping into task-edit --stdin)" default=#false
# <<< end generated usage spec <<<
"""Rich querying over the vault's active tasks — the one task-query interface.

Thin CLI over ``lib/vaulttasks.py`` (loading) and ``lib/taskquery.py`` (pure
filter/sort/dashboard logic). With no filters it prints the full active list, so
it subsumes the old ``active-tasks`` task (kept as the ``tasks``/``at`` aliases).

Output formats, leanest first (designed for low-token agent consumption):
    default          file:line<TAB>raw           — all metadata inline, actionable
    --fields a,b,c   TSV projection (1 header row) — when you want set columns
    --json           compact ndjson, one task/line — for programmatic post-processing
    --count          just the number

Examples (via mise):
    mise run tq -- --project alpha --min-priority high
    mise run tq -- --due overdue --sort due
    mise run tq -- --week next                 # scheduled/due/start fall in next week
    mise run tq -- --unscheduled --project beta
    mise run tq -- --grep draft --fields ref,due,priority,description
    mise run tq -- --resolve aaaaaa,bbbbbb
    mise run tq -- --duplicate-ids
    mise run tq -- --check-dashboard Braindump.md
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))  # <root>/_mise/tasks
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "lib"))  # <root>/_mise/lib

import taskquery  # noqa: E402
import vault  # noqa: E402
import vaulttasks  # noqa: E402

PROJECT_ROOT = os.environ.get("MISE_PROJECT_ROOT") or os.path.dirname(os.path.dirname(_HERE))


# Valid --fields / --json columns: every serialised Task field plus the computed
# ``ref`` (file:line). Derived from vaulttasks.TASK_FIELDS so the single source of
# truth is the Task dataclass — no parallel hand-maintained list to drift.
FIELDS = ["ref", *vaulttasks.TASK_FIELDS]


def _render(value) -> str:
    """Render one task_to_dict value as a TSV cell."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list):
        return ",".join(value)
    return str(value)


def _record(task) -> dict:
    """task_to_dict plus the computed ``ref`` column (file:line)."""
    d = vaulttasks.task_to_dict(task)
    d["ref"] = f"{task.file}:{task.line}"
    return d


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="tq",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--status", choices=("todo", "done", "all"), default="todo",
                   help="task state to load (default: todo). Modes below force 'all'.")
    p.add_argument("--today", metavar="YYYY-MM-DD", type=datetime.date.fromisoformat,
                   help="override today's date (testing)")

    f = p.add_argument_group("filters")
    f.add_argument("--project", metavar="NAME", help="only #p/<NAME> (prefix optional)")
    f.add_argument("--tag", action="append", default=[], metavar="TAG",
                   help="require this tag (repeatable; # optional)")
    f.add_argument("--priority", action="append", default=[], metavar="NAME",
                   help="priority is one of these (repeatable: highest..lowest)")
    f.add_argument("--min-priority", metavar="NAME", help="priority at least this urgent")
    f.add_argument("--effort", metavar="NAME", help="effort tag, e.g. t2 (# optional)")
    f.add_argument("--recurring", action=argparse.BooleanOptionalAction, default=None,
                   help="only recurring (--no-recurring for non-recurring)")
    f.add_argument("--blocked", action=argparse.BooleanOptionalAction, default=None,
                   help="only #blocked / dependency-blocked (--no-blocked to exclude)")
    f.add_argument("--has-id", action=argparse.BooleanOptionalAction, default=None,
                   help="only tasks with (--no-has-id: without) a 🆔")
    f.add_argument("--scheduled", metavar="SPEC", help="⏳ date: none|any|overdue|today|WEEK|DATE|lo:hi")
    f.add_argument("--due", metavar="SPEC", help="📅 date spec (see --scheduled)")
    f.add_argument("--start", metavar="SPEC", help="🛫 date spec (see --scheduled)")
    f.add_argument("--week", metavar="SPEC", help="scheduled/due/start falls in WEEK "
                   "(current|next|YYYY-Www)")
    f.add_argument("--unscheduled", action="store_true",
                   help="no scheduled AND no due date (not on any plan)")
    f.add_argument("--grep", metavar="TEXT", help="case-insensitive substring of the raw line")
    f.add_argument("--exclude-id", action="append", default=[], metavar="ID",
                   help="drop tasks with this id (repeatable)")

    m = p.add_argument_group("special modes (ignore filters, load all states)")
    m.add_argument("--resolve", metavar="IDS", help="look up comma-separated ids -> file:line")
    m.add_argument("--duplicate-ids", action="store_true", help="ids carried by more than one task")
    m.add_argument("--check-dashboard", metavar="FILE",
                   help="verify a dashboard's 🆔 references (OK/MISSING/DONE/CANCELLED/DUPLICATE)")

    o = p.add_argument_group("output")
    o.add_argument("--sort", metavar="KEYS", help="comma-separated sort keys, '-' prefix = desc "
                   "(priority,due,scheduled,start,project,effort,line,...)")
    out = o.add_mutually_exclusive_group()
    out.add_argument("--fields", metavar="A,B,C", help="TSV of these fields (with header row)")
    out.add_argument("--json", action="store_true", help="compact ndjson, one record per line")
    out.add_argument("--count", action="store_true", help="print the count only")
    o.add_argument("--no-header", action="store_true",
                   help="omit the --fields header row (for piping into task-edit --stdin)")
    return p


def emit(tasks, args) -> None:
    if args.count:
        print(len(tasks))
        return
    if args.json:
        for t in tasks:
            json.dump(_record(t), sys.stdout, ensure_ascii=False)
            sys.stdout.write("\n")
        return
    if args.fields:
        names = [n.strip() for n in args.fields.split(",") if n.strip()]
        unknown = [n for n in names if n not in FIELDS]
        if unknown:
            raise ValueError(
                f"unknown field(s): {', '.join(unknown)}\nknown: {', '.join(FIELDS)}"
            )
        if not args.no_header:
            print("\t".join(names))
        for t in tasks:
            rec = _record(t)
            print("\t".join(_render(rec[n]) for n in names))
        return
    for t in tasks:
        print(f"{t.file}:{t.line}\t{t.raw}")


def run_check_dashboard(path: str, today: str) -> int:
    try:
        full = vault.resolve_within(PROJECT_ROOT, path)
    except vault.RefError as exc:
        sys.exit(str(exc))
    if not os.path.exists(full):
        sys.exit(f"dashboard not found: {path}")
    text = Path(full).read_text(encoding="utf-8")
    tasks = vaulttasks.load_active("all")
    results = taskquery.check_dashboard(text, tasks)
    # MISSING/DUPLICATE are broken references (real problems). DONE is by design
    # (dashboards keep completed tasks visible); CANCELLED/MIGRATED are advisory.
    problems = {"MISSING", "DUPLICATE"}
    counts = {}
    for r in results:
        t = r["task"]
        where = f"\t{t.file}:{t.line}\t{t.description}" if t else ""
        print(f"{r['status']:<9} {r['id']}{where}")
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    summary = "  ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    n_problems = sum(counts.get(k, 0) for k in problems)
    print(f"\n{len(results)} references — {summary}", file=sys.stderr)
    if n_problems:
        print(f"{n_problems} broken reference(s): MISSING/DUPLICATE", file=sys.stderr)
    return 1 if n_problems else 0


def main() -> None:
    args = build_parser().parse_args()
    today = (args.today or datetime.date.today()).isoformat()
    try:
        run(args, today)
    except (vaulttasks.ObsidianError, ValueError) as exc:
        # ValueError surfaces a bad date/week spec (taskquery.query/sort_tasks) or
        # an unknown --fields name as a clean message, not a traceback. Note the
        # crash was data-dependent: query() only raises on a non-empty match set.
        sys.exit(str(exc))


def run(args, today: str) -> None:
    if args.check_dashboard:
        sys.exit(run_check_dashboard(args.check_dashboard, today))

    if args.duplicate_ids:
        dups = taskquery.duplicate_ids(vaulttasks.load_active("all"))
        if not dups:
            print("no duplicate ids", file=sys.stderr)
            return
        for i, ts in sorted(dups.items()):
            for t in ts:
                print(f"{i}\t{t.file}:{t.line}\t{t.description}")
        return

    if args.resolve:
        ids = [i.strip() for i in args.resolve.split(",") if i.strip()]
        found = taskquery.resolve(vaulttasks.load_active("all"), ids)
        for i, t in found.items():
            if t is None:
                print(f"{i}\tMISSING")
            else:
                print(f"{i}\t{t.file}:{t.line}\t{t.raw}")
        return

    tasks = vaulttasks.load_active(args.status)
    tasks = taskquery.query(
        tasks,
        today=today,
        project=args.project,
        tags=args.tag,
        priority=args.priority or None,
        min_priority=args.min_priority,
        effort=args.effort,
        recurring=args.recurring,
        blocked=args.blocked,
        has_id=args.has_id,
        scheduled=args.scheduled,
        due=args.due,
        start=args.start,
        week=args.week,
        unscheduled=args.unscheduled,
        grep=args.grep,
        exclude_ids=args.exclude_id,
    )

    if args.sort:
        keys = [k.strip() for k in args.sort.split(",") if k.strip()]
        tasks = taskquery.sort_tasks(tasks, keys)

    emit(tasks, args)


if __name__ == "__main__":
    main()
