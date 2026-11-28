"""Rich querying over the vault's active tasks — the everyday task-query interface.

Thin CLI over ``ordo.vaulttasks`` (loading) and ``ordo.taskquery`` (pure
filter/sort logic). By default it prints open tasks without a future start date.

Output formats, leanest first (designed for low-token agent consumption):
    default          file:line<TAB>raw           — all metadata inline, actionable
    --fields a,b,c   TSV projection (1 header row) — when you want set columns
    --json           compact ndjson, one task/line — for programmatic post-processing
    --count          just the number
    --notes          default format plus the lines indented under each task

Examples:
    tq --project alpha --min-priority high
    tq --due overdue --sort due
    tq --week next                 # scheduled/due/start fall in next week
    tq --unscheduled --project beta
    tq --state in-progress         # tasks marked [/]
    tq --state open                # actionable: [ ], [/], [!]
    tq --grep draft --fields ref,due,priority,description
    tq --path Repositories/example/TODO.md    # one note's tasks (here a repository's list)
    tq --path Repositories/example/TODO.md --notes   # with the remarks written under them
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys

from ordo import __version__, taskquery, vaulttasks
from ordo.cli import VAULT_ROOT_EPILOG, add_vault_arg

# Valid --fields / --json columns: every serialised Task field plus the computed
# ``ref`` (file:line). Derived from vaulttasks.TASK_FIELDS so the single source of
# truth is the Task dataclass — no parallel hand-maintained list to drift.
FIELDS = ["ref", *vaulttasks.TASK_FIELDS]

EPILOG = f"""\
date SPEC grammar (--scheduled / --due / --start):
  none            field is empty            today           exactly today
  any             field is set              YYYY-MM-DD      a single date
  overdue         strictly before today     lo:hi           inclusive range
  WEEK            current | next | this-week | YYYY-Www      (omit either side of
                                                             a range, e.g. :2026-06-30)

--state values: open | todo | in-progress | done | cancelled | non-task,
  a named status (important | migrated | journal | event), or a raw status char.
  Repeatable (OR). Widens the load scope to all states unless --status is given.

--sort keys (comma-separated, '-' prefix = descending; use --sort=-key for a
  leading dash): priority due scheduled start created cancelled project effort
  file line description id. Missing values sort last.

active set: excludes Snippets/, Archive/, Repositories/ (except Repositories/<repo>/TODO.md),
  and notes tagged #notasks in frontmatter. If the Tasks plugin has a global
  filter, the task line must contain it. Future 🛫 start dates are hidden unless
  --start, --week, or --include-future-start is given.

{VAULT_ROOT_EPILOG}"""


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
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        # These CLIs are built for scripted/agent piping; freeze the option
        # contract so a future flag can't silently re-resolve an abbreviation a
        # script relied on.
        allow_abbrev=False,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s (ordo {__version__})")
    p.add_argument(
        "--status",
        choices=("todo", "done", "all"),
        default=None,
        help="load scope by Tasks status type: todo (TODO and IN_PROGRESS), "
        "done (DONE, CANCELLED and NON_TASK), all (every type). "
        "Defaults to todo, or all when --state is given without --status.",
    )
    p.add_argument(
        "--today", metavar="YYYY-MM-DD", type=datetime.date.fromisoformat, help="override today's date (testing)"
    )
    add_vault_arg(p)

    f = p.add_argument_group("filters")
    f.add_argument("--project", metavar="project", help="only #p/<project> (prefix optional)")
    f.add_argument(
        "--tag", "--tags", action="append", default=[], metavar="TAG", help="require this tag (repeatable; # optional)"
    )
    f.add_argument(
        "--priority",
        action="append",
        default=[],
        metavar="priority",
        choices=tuple(vaulttasks.taskline.PRIORITY),
        help="priority is one of these (repeatable: highest..lowest)",
    )
    f.add_argument(
        "--min-priority",
        metavar="priority",
        choices=tuple(vaulttasks.taskline.PRIORITY),
        help="priority at least this urgent",
    )
    f.add_argument(
        "--effort",
        metavar="effort",
        choices=vaulttasks.taskline.EFFORT_LEVELS,
        help="effort tag, e.g. t2 (# optional)",
    )
    f.add_argument(
        "--recurring",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="only recurring (--no-recurring for non-recurring)",
    )
    f.add_argument(
        "--blocked",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="only #blocked / dependency-blocked (--no-blocked to exclude)",
    )
    f.add_argument(
        "--has-id",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="only tasks with (--no-has-id: without) a 🆔",
    )
    f.add_argument(
        "--state",
        action="append",
        default=[],
        metavar="STATE",
        help="filter by task state (repeatable; OR): a status-type word "
        "(open|todo|in-progress|done|cancelled|non-task), a named "
        "status (important|migrated|journal|event), or a raw status "
        "char. Loads all states unless --status is given.",
    )
    f.add_argument("--scheduled", metavar="SPEC", help="⏳ date: none|any|overdue|today|WEEK|DATE|lo:hi")
    f.add_argument("--due", metavar="SPEC", help="📅 date spec (see --scheduled)")
    f.add_argument("--start", metavar="SPEC", help="🛫 date spec (see --scheduled)")
    f.add_argument("--week", metavar="SPEC", help="scheduled/due/start falls in WEEK (current|next|YYYY-Www)")
    f.add_argument("--unscheduled", action="store_true", help="no scheduled AND no due date (not on any plan)")
    f.add_argument(
        "--include-future-start",
        action="store_true",
        help="also show tasks whose 🛫 start date is in the future (hidden by default; implied by --start/--week)",
    )
    f.add_argument("--grep", metavar="TEXT", help="case-insensitive substring of the raw line")
    f.add_argument("--path", metavar="TEXT", help="substring of the note's vault path, e.g. Repositories/example/TODO.md")
    f.add_argument(
        "--exclude-id", action="append", default=[], metavar="ID", help="drop tasks with this id (repeatable)"
    )

    o = p.add_argument_group("output")
    o.add_argument(
        "--sort",
        metavar="KEYS",
        help="comma-separated sort keys, '-' prefix = desc (priority,due,scheduled,start,project,effort,line,...)",
    )
    out = o.add_mutually_exclusive_group()
    out.add_argument("--fields", metavar="A,B,C", help="TSV of these fields (with header row)")
    out.add_argument("--json", action="store_true", help="compact ndjson, one record per line")
    out.add_argument("--count", action="store_true", help="print the count only")
    out.add_argument(
        "--notes",
        action="store_true",
        help="default format, each task followed by the lines indented under it (for reading, not for --stdin)",
    )
    o.add_argument(
        "--no-header", action="store_true", help="omit the --fields header row (for piping into te with --stdin)"
    )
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
            raise ValueError(f"unknown field(s): {', '.join(unknown)}\nknown: {', '.join(FIELDS)}")
        if not args.no_header:
            print("\t".join(names))
        for t in tasks:
            rec = _record(t)
            print("\t".join(_render(rec[n]) for n in names))
        return
    for t in tasks:
        print(f"{t.file}:{t.line}\t{t.raw}")
        if args.notes:
            for note in t.notes:
                print(f"    {note}")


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
    root = vaulttasks.resolve_vault_root(args.vault)
    state_match = None
    if args.state:
        state_match = taskquery.state_predicate(args.state, vaulttasks.resolve_status_names(root))
    load_status = args.status or ("all" if args.state else "todo")

    tasks = vaulttasks.load_active(load_status, root=root)
    dependency_index = None
    if args.blocked is not None:
        all_tasks = tasks if load_status == "all" else vaulttasks.load_active("all", root=root)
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
        hide_future_start=not (args.include_future_start or args.start is not None or args.week is not None),
        grep=args.grep,
        path=args.path,
        exclude_ids=args.exclude_id,
        dependency_index=dependency_index,
    )

    if args.sort:
        keys = [k.strip() for k in args.sort.split(",") if k.strip()]
        tasks = taskquery.sort_tasks(tasks, keys)

    emit(tasks, args)


if __name__ == "__main__":
    main()
