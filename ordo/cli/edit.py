"""The single task-editing CLI. Targets one or many tasks by ref or 🆔 and edits
them via a subcommand. The pure logic lives in ``ordo.taskline`` (line edits)
and ``ordo.vault`` (safe read-modify-write); ids resolve through
``ordo.vaulttasks`` + ``ordo.taskquery`` (the same index ``tq`` uses).

Subcommands:
    set         change Tasks-plugin metadata (tags, priority, dates, id, …)
    complete    mark done, stamp ✅ today      (--toggle, --undo)
    cancel      mark cancelled [-], stamp ❌    (--undo)
    supersede   mark duplicate  [>], stamp ❌    (--undo)   # the "mark duplicate" idiom
    status      set a status by char or name    (--to / | in-progress | ! | important …)
    add         add a new task line to a note   (--under a ## section heading)
    move        move task(s) under a heading    (--under HEADING | --no-heading)

Targeting (every subcommand but ``add``, which takes a note path and the new
task's text): positional refs ``<vault-path>:<line>`` and/or
``--id ABC`` (repeatable) and/or ``--stdin`` (read the first tab-column of each
line — pipes straight from ``tq`` or ``tq --fields id --no-header``). A ref is
``path:line``; anything else is treated as an id and resolved (errors if missing
or carried by more than one task). ``--dry-run`` previews without writing.

    REF=Projects/Example.md:37
    te set $REF --priority high --due 2026-07-01 --add-tag '#blocked'
    te complete --id k3m9p2
    te cancel --id 3x6c54
    tm --duplicate-ids | cut -f2 | te supersede --stdin --dry-run
    tq --project alpha --grep draft --has-id --fields id --no-header | te cancel --stdin --dry-run
    te add Repositories/example/TODO.md 'ordo: Fix the thing #p/example #t1 🔽 ➕ 2026-11-23 🆔 k3m9p2'
    te move --id k3m9p2 --under 'In review' --create-heading
    te move --id k3m9p2 --no-heading

Recurring (🔁) tasks: completing one is refused (exit non-zero, nothing written)
— the Tasks plugin must roll it to the next occurrence in the Obsidian UI.
Cancelling an *open* recurring task is allowed (it ends the series).
"""

from __future__ import annotations

import argparse
import datetime
import sys

from ordo import __version__, taskedit, taskline, tasknote, taskquery, vault, vaulttasks
from ordo.cli import VAULT_ROOT_EPILOG, add_vault_arg


class UsageError(ValueError):
    """A user-facing argument error (e.g. no edit operation given).

    A raised, typed error rather than a ``sys.exit`` from deep in a builder, so
    the error surface is testable and ``main`` is the single place that exits.
    """


def add_targets(p: argparse.ArgumentParser) -> None:
    p.add_argument("refs", nargs="*", metavar="REF", help="task ref(s) <vault-path>:<line>")
    p.add_argument(
        "--id", dest="ids", action="append", default=[], metavar="ID", help="target a task by 🆔 (repeatable)"
    )
    p.add_argument("--stdin", action="store_true", help="read refs/ids from stdin (first tab-column of each line)")
    p.add_argument("--dry-run", action="store_true", help="preview without writing")
    p.add_argument(
        "--today",
        metavar="YYYY-MM-DD",
        type=datetime.date.fromisoformat,
        help="override today's date for ✅/❌ stamps (back-dating/testing)",
    )
    add_vault_arg(p)


EPILOG = f"""\
targeting (every subcommand except add, which takes NOTE TEXT):
  REF...      one or more <vault-path>:<line> refs (copy straight from tq output)
  --id ID     target by stable 🆔 (repeatable; prefer over a ref — line numbers
              drift as a file changes, ids don't)
  --stdin     read refs/ids from the first tab-column of each input line
              (pipe from `tq` or `tq --fields id --no-header`)
  --dry-run   preview the before/after lines without writing

dates are YYYY-MM-DD, or the literal `none` to clear the field.
status (status --to): a raw char (e.g. / ! - x) or a name (in-progress,
  important, cancelled, done, …) drawn from the vault's Tasks-plugin config.
recurring (🔁) tasks: `complete` is refused (roll the series in Obsidian);
  cancelling an open one is allowed (it ends the series).
placement (add/move): --under matches a ## (or deeper) heading by its exact
  text and appends at the end of that section; without --under (add) or with
  --no-heading (move), the task goes above every section. A missing --under
  heading is an error listing the sections, unless --create-heading appends
  it at the end of the note. `move` carries the lines indented under a task.

{VAULT_ROOT_EPILOG}"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="te",
        description=__doc__,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        # Freeze the option contract for scripted use (see tq's build_parser);
        # subparsers don't inherit it, so each add_parser repeats allow_abbrev.
        allow_abbrev=False,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s (ordo {__version__})")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser(
        "set",
        help="change task metadata",
        description="Change Tasks-plugin metadata (tags, priority, dates, id, "
        "recurrence, on-completion, dependencies) on the target task(s).",
        allow_abbrev=False,
    )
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
    s.add_argument(
        "--on-completion", choices=[*sorted(taskline.ON_COMPLETION_VALUES), "none"], help="🏁 on-completion action"
    )
    s.add_argument("--add-depends", action="append", metavar="ID", help="⛔ add dependency id (repeatable)")
    s.add_argument("--remove-depends", action="append", metavar="ID", help="⛔ remove dependency id (repeatable)")

    c = sub.add_parser(
        "complete",
        help="mark done, stamp ✅",
        description="Mark the target(s) done ([x]) and stamp ✅ today. Refused on a "
        "recurring (🔁) task — roll it in the Obsidian UI instead.",
        allow_abbrev=False,
    )
    add_targets(c)
    g = c.add_mutually_exclusive_group()
    g.add_argument("--toggle", action="store_true", help="toggle done/undone")
    g.add_argument("--undo", action="store_true", help="reopen to [ ], remove ✅")

    for name, helptext, desc in (
        ("cancel", "mark cancelled [-], stamp ❌", "Mark the target(s) cancelled ([-]) and stamp ❌ today."),
        (
            "supersede",
            "mark duplicate [>], stamp ❌",
            "Mark the target(s) as a superseded duplicate ([>]) and stamp ❌ today — "
            "the vault's 'mark duplicate' idiom.",
        ),
    ):
        x = sub.add_parser(name, help=helptext, description=desc, allow_abbrev=False)
        add_targets(x)
        x.add_argument("--undo", action="store_true", help="reopen to [ ], remove ❌")

    st = sub.add_parser(
        "status",
        help="set a status by char or name",
        description="Set an arbitrary checkbox status. apply_status still manages the "
        "terminal ✅/❌ stamp and guards recurring completion.",
        allow_abbrev=False,
    )
    add_targets(st)
    st.add_argument(
        "--to", required=True, metavar="STATUS", help="status char or name (e.g. / or in-progress, ! or important)"
    )

    a = sub.add_parser(
        "add",
        help="add a new task line to a note",
        description="Append a new '- [ ] ' task line to a note — at the end of the "
        "--under section, or above every section without it. TEXT is the task "
        "without the leading checkbox (description, tags, signifiers).",
        allow_abbrev=False,
    )
    a.add_argument("path", metavar="NOTE", help="vault-relative note path (e.g. Repositories/example/TODO.md)")
    a.add_argument("text", metavar="TEXT", help="the task text, without the leading '- [ ] '")
    a.add_argument("--under", metavar="HEADING", help="append at the end of this ## section")
    a.add_argument(
        "--create-heading", action="store_true", help="create a missing --under section at the end of the note"
    )
    a.add_argument("--dry-run", action="store_true", help="preview without writing")
    add_vault_arg(a)

    m = sub.add_parser(
        "move",
        help="move task(s) under a section heading",
        description="Move the target task(s) — each with the note lines indented "
        "under it — to the end of a ## section (--under) or above every section "
        "(--no-heading), within their own note.",
        allow_abbrev=False,
    )
    add_targets(m)
    where = m.add_mutually_exclusive_group(required=True)
    where.add_argument("--under", metavar="HEADING", help="the target ## section heading (exact text)")
    where.add_argument("--no-heading", action="store_true", help="move above every section")
    m.add_argument(
        "--create-heading", action="store_true", help="create a missing --under section at the end of the note"
    )

    return p


def _load_index(root: str) -> dict:
    """Build the live id -> [tasks] index (only called when ids need resolving)."""
    return taskquery.index_by_id(vaulttasks.load_active("all", root=root))


def make_transform(args, today: str, root: str):
    if args.cmd == "set":
        ops = [
            args.add_tag,
            args.remove_tag,
            args.priority is not None,
            args.start,
            args.scheduled,
            args.due,
            args.created,
            args.cancelled,
            args.task_id,
            args.recurrence,
            args.on_completion,
            args.add_depends,
            args.remove_depends,
        ]
        if not any(ops):
            raise UsageError("nothing to do: pass at least one edit operation")
        return lambda line: taskline.apply_edits(
            line,
            add_tags=args.add_tag or (),
            remove_tags=args.remove_tag or (),
            priority=args.priority,
            start=args.start,
            scheduled=args.scheduled,
            due=args.due,
            created=args.created,
            cancelled=args.cancelled,
            task_id=args.task_id,
            recurrence=args.recurrence,
            on_completion=args.on_completion,
            add_depends=args.add_depends or (),
            remove_depends=args.remove_depends or (),
        )

    if args.cmd == "complete":
        action = "todo" if args.undo else "toggle" if args.toggle else "done"
        return lambda line: taskline.apply_completion(line, action=action, today=today)

    if args.cmd in ("cancel", "supersede"):
        target = " " if args.undo else {"cancel": "-", "supersede": ">"}[args.cmd]
        return lambda line: taskline.apply_status(line, target=target, today=today)

    if args.cmd == "status":
        char = taskquery.resolve_status_char(args.to, vaulttasks.resolve_status_names(root))
        return lambda line: taskline.apply_status(line, target=char, today=today)

    raise AssertionError(f"unhandled cmd {args.cmd!r}")


def run_add(args, root: str) -> int:
    text = args.text.strip()
    if not text or "\n" in text or "\r" in text:
        sys.exit("task text must be one non-empty line")
    # Accept a full task line too (e.g. pasted after `--`), but the documented
    # form is the bare text: a leading '- [ ]' would otherwise nest a checkbox.
    line = text if taskline.is_task_line(text) else f"- [ ] {text}"
    try:
        line_no, _ = vault.rewrite_note(
            root,
            args.path,
            lambda lines: tasknote.add_task(lines, line, heading=args.under, create=args.create_heading),
            dry_run=args.dry_run,
        )
    except FileNotFoundError:
        sys.exit(f"file not found under {root}: {args.path}")
    except (vault.RefError, tasknote.PlacementError) as exc:
        sys.exit(str(exc))
    print(f"+ {args.path}:{line_no}\t{line}")
    if args.dry_run:
        print("(dry run; not written)")
    return 0


def run_move(args, root: str) -> int:
    heading = None if args.no_heading else args.under
    stdin_lines = list(sys.stdin) if args.stdin else []
    try:
        refs, expect_ids = taskedit.collect_targets_with_expectations(
            args.refs, args.ids, stdin_lines, lambda: _load_index(root)
        )
    except (taskedit.TargetError, vaulttasks.VaultError) as exc:
        sys.exit(str(exc))

    # Group targets by note and move each note's set in ONE read-modify-write:
    # a move changes line numbers, so editing the same file ref-by-ref (as the
    # single-line subcommands safely do) would drift every later target.
    grouped: dict[str, list[int]] = {}
    for ref in refs:
        try:
            path, line_no = vault.split_ref(ref)
        except vault.RefError as exc:
            sys.exit(str(exc))
        grouped.setdefault(path, []).append(line_no)

    changed = unchanged = failed = 0
    for path, line_nos in grouped.items():

        def transform(lines, path=path, line_nos=line_nos):
            for n in line_nos:
                vault.check_task_line(path, lines, n, expect_ids.get(f"{path}:{n}"))
            return tasknote.move_tasks(lines, line_nos, heading=heading, create=args.create_heading)

        try:
            moves, _ = vault.rewrite_note(root, path, transform, dry_run=args.dry_run)
        except FileNotFoundError:
            print(f"! {path}\tfile not found under {root}", file=sys.stderr)
            failed += len(line_nos)
            continue
        except (vault.RefError, tasknote.PlacementError) as exc:
            print(f"! {path}\t{exc}", file=sys.stderr)
            failed += len(line_nos)
            continue
        for n in line_nos:
            new = moves[n]
            if new is None:
                unchanged += 1
                where = f"already under {heading!r}" if heading else "already above every section"
                print(f"= {path}:{n}\t({where})")
            else:
                changed += 1
                print(f"~ {path}:{n} -> {path}:{new}")

    if len(refs) > 1 or failed:
        bits = [f"{changed} moved", f"{unchanged} unchanged"]
        if failed:
            bits.append(f"{failed} failed")
        if args.dry_run:
            bits.append("dry-run")
        print(f"({', '.join(bits)})", file=sys.stderr)
    elif args.dry_run and changed:
        print("(dry run; not written)")
    return 1 if failed else 0


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    try:
        root = vaulttasks.resolve_vault_root(args.vault)
    except vaulttasks.VaultError as exc:
        sys.exit(str(exc))
    if args.cmd == "add":
        sys.exit(run_add(args, root))
    if args.cmd == "move":
        sys.exit(run_move(args, root))

    today = (args.today or datetime.date.today()).isoformat()
    try:
        transform = make_transform(args, today, root)
    except (UsageError, ValueError) as exc:
        # ValueError = an unknown `status --to` name; surface it as a clean
        # message rather than a traceback.
        sys.exit(str(exc))
    stdin_lines = list(sys.stdin) if args.stdin else []
    try:
        refs, expect_ids = taskedit.collect_targets_with_expectations(
            args.refs, args.ids, stdin_lines, lambda: _load_index(root)
        )
    except (taskedit.TargetError, vaulttasks.VaultError) as exc:
        sys.exit(str(exc))
    multi = len(refs) > 1

    changed = unchanged = failed = 0
    for ref in refs:
        try:
            original, edited, _ = vault.edit_task_line(
                root,
                ref,
                transform,
                dry_run=args.dry_run,
                expect_id=expect_ids.get(ref),
            )
        except FileNotFoundError:
            print(f"! {ref}\tfile not found under {root}", file=sys.stderr)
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
