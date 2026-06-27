#!/usr/bin/env -S uv run --quiet python
#MISE description="Query active vault tasks (filter/sort by project, priority, dates, week, id)"
#MISE alias=["tq", "tasks", "at"]
# >>> generated usage spec — run `mise run gen-usage` after editing argparse >>>
#USAGE flag "--status" {
#USAGE   help "checkbox-emptiness load scope: todo (blank box, default), done (non-blank), all. --state widens this to all."
#USAGE   arg "<status>" {
#USAGE     choices "todo" "done" "all"
#USAGE   }
#USAGE }
#USAGE flag "--today" {
#USAGE   help "override today's date (testing)"
#USAGE   arg "<YYYY-MM-DD>"
#USAGE }
#USAGE flag "--project" {
#USAGE   help "only #p/<project> (prefix optional)"
#USAGE   arg "<project>"
#USAGE }
#USAGE flag "--tag --tags" {
#USAGE   help "require this tag (repeatable; # optional)"
#USAGE   var #true
#USAGE   arg "<TAG>"
#USAGE }
#USAGE flag "--priority" {
#USAGE   help "priority is one of these (repeatable: highest..lowest)"
#USAGE   var #true
#USAGE   arg "<priority>" {
#USAGE     choices "highest" "high" "medium" "low" "lowest"
#USAGE   }
#USAGE }
#USAGE flag "--min-priority" {
#USAGE   help "priority at least this urgent"
#USAGE   arg "<priority>" {
#USAGE     choices "highest" "high" "medium" "low" "lowest"
#USAGE   }
#USAGE }
#USAGE flag "--effort" {
#USAGE   help "effort tag, e.g. t2 (# optional)"
#USAGE   arg "<effort>" {
#USAGE     choices "t0" "t1" "t2" "t3"
#USAGE   }
#USAGE }
#USAGE flag "--recurring" help="only recurring (--no-recurring for non-recurring)" negate="--no-recurring"
#USAGE flag "--blocked" help="only #blocked / dependency-blocked (--no-blocked to exclude)" negate="--no-blocked"
#USAGE flag "--has-id" help="only tasks with (--no-has-id: without) a 🆔" negate="--no-has-id"
#USAGE flag "--state" {
#USAGE   help "filter by task state (repeatable; OR): a status-type word (open|todo|in-progress|done|cancelled|non-task), a named status (important|migrated|journal|event), or a raw status char. Loads all states unless --status is given."
#USAGE   var #true
#USAGE   arg "<STATE>"
#USAGE }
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
#USAGE flag "--include-future-start" help="also show tasks whose 🛫 start date is in the future (hidden by default; implied by --start/--week)" default=#false
#USAGE flag "--grep" {
#USAGE   help "case-insensitive substring of the raw line"
#USAGE   arg "<TEXT>"
#USAGE }
#USAGE flag "--exclude-id" {
#USAGE   help "drop tasks with this id (repeatable)"
#USAGE   var #true
#USAGE   arg "<ID>"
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
#USAGE complete "project" run="mise -q run tq -- --status all --fields project --no-header 2>/dev/null | awk 'NF' | sort -u"
#USAGE complete "TAG" run="mise -q run tq -- --status all --fields tags --no-header 2>/dev/null | awk -F, '{for (i=1; i<=NF; i++) if (length($i)) print $i}' | sort -u"
#USAGE complete "A,B,C" run="printf '%s\\n' ref raw status description tags project effort priority priority_rank start scheduled due created cancelled done_date recurrence id on_completion depends block_ref file line done recurring state"
#USAGE complete "KEYS" run="printf '%s\\n' priority -priority due -due scheduled -scheduled start -start created -created cancelled -cancelled project -project effort -effort file -file line -line description -description id -id"
#USAGE complete "STATE" run="printf '%s\\n' open todo in-progress done cancelled non-task cancelled done event important in-progress journal migrated todo"
# <<< end generated usage spec <<<
"""Rich querying over the vault's active tasks — the everyday task-query interface.

Thin CLI over ``lib/vaulttasks.py`` (loading) and ``lib/taskquery.py`` (pure
filter/sort logic). With no filters it prints the full active list, so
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
    mise run tq -- --state in-progress         # tasks marked [/]
    mise run tq -- --state open                # actionable: [ ], [/], [!]
    mise run tq -- --grep draft --fields ref,due,priority,description
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shlex
import sys

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))  # <root>/_mise/lib

from _bootstrap import PROJECT_ROOT  # noqa: E402
import taskquery  # noqa: E402
import vaulttasks  # noqa: E402


# Valid --fields / --json columns: every serialised Task field plus the computed
# ``ref`` (file:line). Derived from vaulttasks.TASK_FIELDS so the single source of
# truth is the Task dataclass — no parallel hand-maintained list to drift.
FIELDS = ["ref", *vaulttasks.TASK_FIELDS]
# --state vocabulary surfaced in help/completion: the status-type words plus the
# named symbols (a raw status char is also accepted but isn't worth completing).
STATE_WORDS = (
    "open", "todo", "in-progress", "done", "cancelled", "non-task",
    *sorted(taskquery.DEFAULT_STATUS_NAMES),
)
SORT_KEYS = (
    "priority", "-priority", "due", "-due", "scheduled", "-scheduled",
    "start", "-start", "created", "-created", "cancelled", "-cancelled",
    "project", "-project", "effort", "-effort", "file", "-file", "line",
    "-line", "description", "-description", "id", "-id",
)


def usage_printf(values) -> str:
    return "run=\"printf '%s\\\\n' " + " ".join(shlex.quote(v) for v in values) + "\""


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
    p.add_argument("--status", choices=("todo", "done", "all"), default=None,
                   help="checkbox-emptiness load scope: todo (blank box, default), "
                        "done (non-blank), all. --state widens this to all.")
    p.add_argument("--today", metavar="YYYY-MM-DD", type=datetime.date.fromisoformat,
                   help="override today's date (testing)")

    f = p.add_argument_group("filters")
    f.add_argument("--project", metavar="project", help="only #p/<project> (prefix optional)")
    f.add_argument("--tag", "--tags", action="append", default=[], metavar="TAG",
                   help="require this tag (repeatable; # optional)")
    f.add_argument("--priority", action="append", default=[], metavar="priority",
                   choices=tuple(vaulttasks.taskline.PRIORITY),
                   help="priority is one of these (repeatable: highest..lowest)")
    f.add_argument("--min-priority", metavar="priority", choices=tuple(vaulttasks.taskline.PRIORITY),
                   help="priority at least this urgent")
    f.add_argument("--effort", metavar="effort", choices=("t0", "t1", "t2", "t3"),
                   help="effort tag, e.g. t2 (# optional)")
    f.add_argument("--recurring", action=argparse.BooleanOptionalAction, default=None,
                   help="only recurring (--no-recurring for non-recurring)")
    f.add_argument("--blocked", action=argparse.BooleanOptionalAction, default=None,
                   help="only #blocked / dependency-blocked (--no-blocked to exclude)")
    f.add_argument("--has-id", action=argparse.BooleanOptionalAction, default=None,
                   help="only tasks with (--no-has-id: without) a 🆔")
    f.add_argument("--state", action="append", default=[], metavar="STATE",
                   help="filter by task state (repeatable; OR): a status-type word "
                        "(open|todo|in-progress|done|cancelled|non-task), a named "
                        "status (important|migrated|journal|event), or a raw status "
                        "char. Loads all states unless --status is given.")
    f.add_argument("--scheduled", metavar="SPEC", help="⏳ date: none|any|overdue|today|WEEK|DATE|lo:hi")
    f.add_argument("--due", metavar="SPEC", help="📅 date spec (see --scheduled)")
    f.add_argument("--start", metavar="SPEC", help="🛫 date spec (see --scheduled)")
    f.add_argument("--week", metavar="SPEC", help="scheduled/due/start falls in WEEK "
                   "(current|next|YYYY-Www)")
    f.add_argument("--unscheduled", action="store_true",
                   help="no scheduled AND no due date (not on any plan)")
    f.add_argument("--include-future-start", action="store_true",
                   help="also show tasks whose 🛫 start date is in the future "
                        "(hidden by default; implied by --start/--week)")
    f.add_argument("--grep", metavar="TEXT", help="case-insensitive substring of the raw line")
    f.add_argument("--exclude-id", action="append", default=[], metavar="ID",
                   help="drop tasks with this id (repeatable)")

    o = p.add_argument_group("output")
    o.add_argument("--sort", metavar="KEYS", help="comma-separated sort keys, '-' prefix = desc "
                   "(priority,due,scheduled,start,project,effort,line,...)")
    out = o.add_mutually_exclusive_group()
    out.add_argument("--fields", metavar="A,B,C", help="TSV of these fields (with header row)")
    out.add_argument("--json", action="store_true", help="compact ndjson, one record per line")
    out.add_argument("--count", action="store_true", help="print the count only")
    o.add_argument("--no-header", action="store_true",
                   help="omit the --fields header row (for piping into task-edit --stdin)")
    p.usage_completions = [
        ('project', 'run="mise -q run tq -- --status all --fields project --no-header 2>/dev/null | awk \'NF\' | sort -u"'),
        ('TAG', "run=\"mise -q run tq -- --status all --fields tags --no-header 2>/dev/null | awk -F, '{for (i=1; i<=NF; i++) if (length($i)) print $i}' | sort -u\""),
        ('A,B,C', usage_printf(FIELDS)),
        ('KEYS', usage_printf(SORT_KEYS)),
        ('STATE', usage_printf(STATE_WORDS)),
    ]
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


def main() -> None:
    args = build_parser().parse_args()
    today = (args.today or datetime.date.today()).isoformat()
    try:
        run(args, today)
    except (vaulttasks.VaultError, ValueError) as exc:
        # ValueError surfaces a bad date/week spec (taskquery.query/sort_tasks) or
        # an unknown --fields name as a clean message, not a traceback. Note the
        # crash was data-dependent: query() only raises on a non-empty match set.
        sys.exit(str(exc))


def run(args, today: str) -> None:
    for spec in (args.scheduled, args.due, args.start):
        taskquery.validate_date_spec(spec, today)
    taskquery.validate_week_spec(args.week, today)

    # --status is the load scope; --state widens it to all (so in-progress,
    # cancelled, etc. are reachable) unless --status was given explicitly. Resolve
    # --state to a predicate up front so an unknown token errors before the walk.
    state_match = None
    if args.state:
        symbol_names = {**taskquery.DEFAULT_STATUS_NAMES, **vaulttasks.load_status_names()}
        state_match = taskquery.state_predicate(args.state, symbol_names)
    load_status = args.status or ("all" if args.state else "todo")

    tasks = vaulttasks.load_active(load_status)
    dependency_index = None
    if args.blocked is not None:
        all_tasks = tasks if load_status == "all" else vaulttasks.load_active("all")
        dependency_index = taskquery.index_by_id(all_tasks)
    tasks = taskquery.query(
        tasks,
        today=today,
        state_match=state_match,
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
        # Hide not-yet-startable (future 🛫) tasks by default. An explicit start
        # query (--start) or week view (--week, which considers the start field)
        # is asking about future dates, so it turns the gate off — as does the
        # explicit override.
        hide_future_start=not (
            args.include_future_start or args.start is not None or args.week is not None
        ),
        grep=args.grep,
        exclude_ids=args.exclude_id,
        dependency_index=dependency_index,
    )

    if args.sort:
        keys = [k.strip() for k in args.sort.split(",") if k.strip()]
        tasks = taskquery.sort_tasks(tasks, keys)

    emit(tasks, args)


if __name__ == "__main__":
    main()
