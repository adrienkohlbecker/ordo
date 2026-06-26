#!/usr/bin/env -S uv run --quiet python
#MISE description="Edit tasks: set metadata, complete, cancel, supersede, or set status — by ref or 🆔, single or batched"
#MISE alias=["te"]
# >>> generated usage spec — run `mise run gen-usage` after editing argparse >>>
#USAGE cmd set {
#USAGE   help "change task metadata"
#USAGE   arg "[REF]..." help="task ref(s) <vault-path>:<line>" required=#false var=#true var_min=0
#USAGE   flag "--id" {
#USAGE     help "target a task by 🆔 (repeatable)"
#USAGE     var #true
#USAGE     arg "<ID>"
#USAGE   }
#USAGE   flag "--stdin" help="read refs/ids from stdin (first tab-column of each line)" default=#false
#USAGE   flag "--dry-run" help="preview without writing" default=#false
#USAGE   flag "--today" {
#USAGE     help "override today's date for ✅/❌ stamps (back-dating/testing)"
#USAGE     arg "<YYYY-MM-DD>"
#USAGE   }
#USAGE   flag "--add-tag" {
#USAGE     help "add a tag (repeatable)"
#USAGE     var #true
#USAGE     arg "<TAG>"
#USAGE   }
#USAGE   flag "--remove-tag" {
#USAGE     help "remove a tag (repeatable)"
#USAGE     var #true
#USAGE     arg "<TAG>"
#USAGE   }
#USAGE   flag "--priority" {
#USAGE     help "set or clear priority"
#USAGE     arg "<priority>" {
#USAGE       choices "highest" "high" "medium" "low" "lowest" "none"
#USAGE     }
#USAGE   }
#USAGE   flag "--start" {
#USAGE     help "🛫 start date"
#USAGE     arg "<DATE|none>"
#USAGE   }
#USAGE   flag "--scheduled" {
#USAGE     help "⏳ scheduled date"
#USAGE     arg "<DATE|none>"
#USAGE   }
#USAGE   flag "--due" {
#USAGE     help "📅 due date"
#USAGE     arg "<DATE|none>"
#USAGE   }
#USAGE   flag "--created" {
#USAGE     help "➕ created date"
#USAGE     arg "<DATE|none>"
#USAGE   }
#USAGE   flag "--cancelled" {
#USAGE     help "❌ cancelled date"
#USAGE     arg "<DATE|none>"
#USAGE   }
#USAGE   flag "--set-id" {
#USAGE     help "set/clear the 🆔 task id"
#USAGE     arg "<ID|none>"
#USAGE   }
#USAGE   flag "--recurrence" {
#USAGE     help "🔁 recurrence rule"
#USAGE     arg "<RULE|none>"
#USAGE   }
#USAGE   flag "--on-completion" {
#USAGE     help "🏁 on-completion action"
#USAGE     arg "<on-completion>" {
#USAGE       choices "delete" "keep" "none"
#USAGE     }
#USAGE   }
#USAGE   flag "--add-depends" {
#USAGE     help "⛔ add dependency id (repeatable)"
#USAGE     var #true
#USAGE     arg "<ID>"
#USAGE   }
#USAGE   flag "--remove-depends" {
#USAGE     help "⛔ remove dependency id (repeatable)"
#USAGE     var #true
#USAGE     arg "<ID>"
#USAGE   }
#USAGE }
#USAGE cmd complete {
#USAGE   help "mark done, stamp ✅"
#USAGE   arg "[REF]..." help="task ref(s) <vault-path>:<line>" required=#false var=#true var_min=0
#USAGE   flag "--id" {
#USAGE     help "target a task by 🆔 (repeatable)"
#USAGE     var #true
#USAGE     arg "<ID>"
#USAGE   }
#USAGE   flag "--stdin" help="read refs/ids from stdin (first tab-column of each line)" default=#false
#USAGE   flag "--dry-run" help="preview without writing" default=#false
#USAGE   flag "--today" {
#USAGE     help "override today's date for ✅/❌ stamps (back-dating/testing)"
#USAGE     arg "<YYYY-MM-DD>"
#USAGE   }
#USAGE   flag "--toggle" help="toggle done/undone" default=#false
#USAGE   flag "--undo" help="reopen to [ ], remove ✅" default=#false
#USAGE }
#USAGE cmd cancel {
#USAGE   help "mark cancelled [-], stamp ❌"
#USAGE   arg "[REF]..." help="task ref(s) <vault-path>:<line>" required=#false var=#true var_min=0
#USAGE   flag "--id" {
#USAGE     help "target a task by 🆔 (repeatable)"
#USAGE     var #true
#USAGE     arg "<ID>"
#USAGE   }
#USAGE   flag "--stdin" help="read refs/ids from stdin (first tab-column of each line)" default=#false
#USAGE   flag "--dry-run" help="preview without writing" default=#false
#USAGE   flag "--today" {
#USAGE     help "override today's date for ✅/❌ stamps (back-dating/testing)"
#USAGE     arg "<YYYY-MM-DD>"
#USAGE   }
#USAGE   flag "--undo" help="reopen to [ ], remove ❌" default=#false
#USAGE }
#USAGE cmd supersede {
#USAGE   help "mark duplicate [>], stamp ❌"
#USAGE   arg "[REF]..." help="task ref(s) <vault-path>:<line>" required=#false var=#true var_min=0
#USAGE   flag "--id" {
#USAGE     help "target a task by 🆔 (repeatable)"
#USAGE     var #true
#USAGE     arg "<ID>"
#USAGE   }
#USAGE   flag "--stdin" help="read refs/ids from stdin (first tab-column of each line)" default=#false
#USAGE   flag "--dry-run" help="preview without writing" default=#false
#USAGE   flag "--today" {
#USAGE     help "override today's date for ✅/❌ stamps (back-dating/testing)"
#USAGE     arg "<YYYY-MM-DD>"
#USAGE   }
#USAGE   flag "--undo" help="reopen to [ ], remove ❌" default=#false
#USAGE }
#USAGE cmd status {
#USAGE   help "set a status by char or name"
#USAGE   arg "[REF]..." help="task ref(s) <vault-path>:<line>" required=#false var=#true var_min=0
#USAGE   flag "--id" {
#USAGE     help "target a task by 🆔 (repeatable)"
#USAGE     var #true
#USAGE     arg "<ID>"
#USAGE   }
#USAGE   flag "--stdin" help="read refs/ids from stdin (first tab-column of each line)" default=#false
#USAGE   flag "--dry-run" help="preview without writing" default=#false
#USAGE   flag "--today" {
#USAGE     help "override today's date for ✅/❌ stamps (back-dating/testing)"
#USAGE     arg "<YYYY-MM-DD>"
#USAGE   }
#USAGE   flag "--to" {
#USAGE     help "status char or name (e.g. / or in-progress, ! or important)"
#USAGE     required #true
#USAGE     arg "<STATUS>"
#USAGE   }
#USAGE }
# <<< end generated usage spec <<<
"""The single task-editing CLI. Targets one or many tasks by ref or 🆔 and edits
them via a subcommand. The pure logic lives in ``lib/taskline.py`` (line edits)
and ``lib/vault.py`` (safe read-modify-write); ids resolve through
``lib/vaulttasks.py`` + ``lib/taskquery.py`` (the same index ``tq`` uses).

Subcommands:
    set         change Tasks-plugin metadata (tags, priority, dates, id, …)
    complete    mark done, stamp ✅ today      (--toggle, --undo)
    cancel      mark cancelled [-], stamp ❌    (--undo)
    supersede   mark duplicate  [>], stamp ❌    (--undo)   # the "mark duplicate" idiom
    status      set a status by char or name    (--to / | in-progress | ! | important …)

Targeting (every subcommand): positional refs ``<vault-path>:<line>`` and/or
``--id ABC`` (repeatable) and/or ``--stdin`` (read the first tab-column of each
line — pipes straight from ``mise run tq`` or ``tq --fields id``). A ref is
``path:line``; anything else is treated as an id and resolved (errors if missing
or carried by more than one task). ``--dry-run`` previews without writing.

    REF=Projects/Example.md:37
    mise run te -- set $REF --priority high --due 2026-07-01 --add-tag '#blocked'
    mise run te -- complete --id k3m9p2
    mise run te -- cancel --id 3x6c54
    mise run tm -- --duplicate-ids | mise run te -- supersede --stdin
    mise run tq -- --project alpha --grep draft --fields id | mise run te -- cancel --stdin

Recurring (🔁) tasks: completing one is refused (exit non-zero, nothing written)
— the Tasks plugin must roll it to the next occurrence in the Obsidian UI.
Cancelling an *open* recurring task is allowed (it ends the series).
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))  # <root>/_mise/lib

from _bootstrap import PROJECT_ROOT  # noqa: E402
import taskedit  # noqa: E402
import taskline  # noqa: E402
import taskquery  # noqa: E402
import vault  # noqa: E402
import vaulttasks  # noqa: E402


class UsageError(ValueError):
    """A user-facing argument error (e.g. no edit operation given).

    A raised, typed error rather than a ``sys.exit`` from deep in a builder, so
    the error surface is testable and ``main`` is the single place that exits.
    """


def add_targets(p: argparse.ArgumentParser) -> None:
    p.add_argument("refs", nargs="*", metavar="REF", help="task ref(s) <vault-path>:<line>")
    p.add_argument("--id", dest="ids", action="append", default=[], metavar="ID",
                   help="target a task by 🆔 (repeatable)")
    p.add_argument("--stdin", action="store_true",
                   help="read refs/ids from stdin (first tab-column of each line)")
    p.add_argument("--dry-run", action="store_true", help="preview without writing")
    p.add_argument("--today", metavar="YYYY-MM-DD", type=datetime.date.fromisoformat,
                   help="override today's date for ✅/❌ stamps (back-dating/testing)")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="task-edit", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("set", help="change task metadata")
    add_targets(s)
    s.add_argument("--add-tag", action="append", metavar="TAG", help="add a tag (repeatable)")
    s.add_argument("--remove-tag", action="append", metavar="TAG", help="remove a tag (repeatable)")
    s.add_argument("--priority", choices=[*taskline.PRIORITY, "none"], help="set or clear priority")
    s.add_argument("--start", metavar="DATE|none", help="🛫 start date")
    s.add_argument("--scheduled", metavar="DATE|none", help="⏳ scheduled date")
    s.add_argument("--due", metavar="DATE|none", help="📅 due date")
    s.add_argument("--created", metavar="DATE|none", help="➕ created date")
    s.add_argument("--cancelled", metavar="DATE|none", help="❌ cancelled date")
    s.add_argument("--set-id", dest="task_id", metavar="ID|none", help="set/clear the 🆔 task id")
    s.add_argument("--recurrence", metavar="RULE|none", help="🔁 recurrence rule")
    s.add_argument("--on-completion", choices=[*sorted(taskline.ON_COMPLETION_VALUES), "none"],
                   help="🏁 on-completion action")
    s.add_argument("--add-depends", action="append", metavar="ID", help="⛔ add dependency id (repeatable)")
    s.add_argument("--remove-depends", action="append", metavar="ID", help="⛔ remove dependency id (repeatable)")

    c = sub.add_parser("complete", help="mark done, stamp ✅")
    add_targets(c)
    g = c.add_mutually_exclusive_group()
    g.add_argument("--toggle", action="store_true", help="toggle done/undone")
    g.add_argument("--undo", action="store_true", help="reopen to [ ], remove ✅")

    for name, helptext in (("cancel", "mark cancelled [-], stamp ❌"),
                           ("supersede", "mark duplicate [>], stamp ❌")):
        x = sub.add_parser(name, help=helptext)
        add_targets(x)
        x.add_argument("--undo", action="store_true", help="reopen to [ ], remove ❌")

    st = sub.add_parser("status", help="set a status by char or name")
    add_targets(st)
    st.add_argument("--to", required=True, metavar="STATUS",
                    help="status char or name (e.g. / or in-progress, ! or important)")

    return p


def _load_index() -> dict:
    """Build the live id -> [tasks] index (only called when ids need resolving)."""
    return taskquery.index_by_id(vaulttasks.load_active("all"))


def stdin_expectations(stdin_lines) -> dict[str, str]:
    """Map ``file:line`` ref -> expected 🆔, for piped ``tq`` lines that carry one.

    Lets :func:`vault.edit_task_line` detect a drifted line number (the ref's
    line no longer holds the task it was resolved from). Only id-bearing lines
    are checked, so the comparison is on the stable id, never raw whitespace.
    """
    expect: dict[str, str] = {}
    for raw in stdin_lines:
        ref, tab, rest = raw.partition("\t")
        if not tab:
            continue
        try:
            task_id = taskline.parse(rest.rstrip("\n")).id
        except taskline.TaskLineError:
            continue
        if task_id:
            expect[ref.strip()] = task_id
    return expect


def make_transform(args, today: str):
    if args.cmd == "set":
        ops = [args.add_tag, args.remove_tag, args.priority is not None, args.start,
               args.scheduled, args.due, args.created, args.cancelled, args.task_id,
               args.recurrence, args.on_completion, args.add_depends, args.remove_depends]
        if not any(ops):
            raise UsageError("nothing to do: pass at least one edit operation")
        return lambda line: taskline.apply_edits(
            line,
            add_tags=args.add_tag or (), remove_tags=args.remove_tag or (),
            priority=args.priority, start=args.start, scheduled=args.scheduled,
            due=args.due, created=args.created, cancelled=args.cancelled,
            task_id=args.task_id, recurrence=args.recurrence,
            on_completion=args.on_completion,
            add_depends=args.add_depends or (), remove_depends=args.remove_depends or (),
        )

    if args.cmd == "complete":
        action = "todo" if args.undo else "toggle" if args.toggle else "done"
        return lambda line: taskline.apply_completion(line, action=action, today=today)

    if args.cmd in ("cancel", "supersede"):
        target = " " if args.undo else {"cancel": "-", "supersede": ">"}[args.cmd]
        return lambda line: taskline.apply_status(line, target=target, today=today)

    if args.cmd == "status":
        symbol_names = {**taskquery.DEFAULT_STATUS_NAMES, **vaulttasks.load_status_names()}
        char = taskquery.resolve_status_char(args.to, symbol_names)
        return lambda line: taskline.apply_status(line, target=char, today=today)

    raise AssertionError(f"unhandled cmd {args.cmd!r}")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    today = (args.today or datetime.date.today()).isoformat()

    try:
        transform = make_transform(args, today)
    except (UsageError, ValueError) as exc:
        # ValueError = an unknown `status --to` name; surface it as a clean
        # message rather than a traceback.
        sys.exit(str(exc))
    stdin_lines = list(sys.stdin) if args.stdin else []
    expect_ids = stdin_expectations(stdin_lines)
    try:
        refs, id_expectations = taskedit.collect_targets_with_expectations(
            args.refs, args.ids, stdin_lines, _load_index
        )
    except (taskedit.TargetError, vaulttasks.VaultError) as exc:
        sys.exit(str(exc))
    expect_ids.update(id_expectations)
    multi = len(refs) > 1

    changed = unchanged = failed = 0
    for ref in refs:
        try:
            original, edited, _ = vault.edit_task_line(
                PROJECT_ROOT, ref, transform, dry_run=args.dry_run,
                expect_id=expect_ids.get(ref),
            )
        except FileNotFoundError:
            print(f"! {ref}\tfile not found under {PROJECT_ROOT}", file=sys.stderr)
            failed += 1
            continue
        except (vault.RefError, taskline.TaskLineError) as exc:
            print(f"! {ref}\t{exc}", file=sys.stderr)
            failed += 1
            continue

        if edited == original:
            unchanged += 1
            print(f"= {ref}\t(no change)")
        else:
            changed += 1
            print(f"- {ref}\t{original}")
            print(f"+ {ref}\t{edited}")

    if multi or failed:
        bits = [f"{changed} changed", f"{unchanged} unchanged"]
        if failed:
            bits.append(f"{failed} failed")
        if args.dry_run:
            bits.append("dry-run")
        print(f"({', '.join(bits)})", file=sys.stderr)
    elif args.dry_run and changed:
        print("(dry run; not written)")

    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
