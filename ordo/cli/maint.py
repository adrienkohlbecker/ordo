"""Maintenance tools for id-based dashboards, task references and reviews.

These commands are intentionally separate from ``tq`` so everyday task querying
stays small, while dashboard repair/audit operations remain available.

Examples:
    tm --resolve aaaaaa,bbbbbb
    tm --duplicate-ids
    tm --check-dashboard Braindump.md
    tm --new-id
    tm --changes                   # what changed since the last review
    tm --mark-reviewed             # record the tasks as reviewed
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import secrets
import sys
import tempfile

from ordo import __version__, taskquery, taskreview, vault, vaulttasks
from ordo.cli import VAULT_ROOT_EPILOG, add_vault_arg

DASHBOARD_MAX_BYTES = 1_000_000
BASELINE_VERSION = 1

EPILOG = f"""\
--check-dashboard reports each 🆔 reference in a dashboard's
`filter by function ['id', …]` arrays as one of:
  OK         resolves to exactly one live task
  MISSING    no task carries this id            (broken — non-zero exit)
  DUPLICATE  more than one task carries it      (broken — non-zero exit)
  REPEAT     referenced again in this dashboard (informational: same task, many views)
  DONE       resolves, task is completed        (expected: dashboards keep them visible)
  CANCELLED / MIGRATED   resolves to a [-] / [>] task   (informational)

--changes compares every task to the baseline --mark-reviewed last recorded and
prints the ones that differ: added, removed, moved, edited, notes (the lines
indented under it), or its new state (done, cancelled, …). Old text is marked
`-`, new text `+`. Notes are not versioned, so this is the only record of an
edit made in Obsidian. --path limits both to the notes whose vault path
contains TEXT; the baseline lives outside the vault (see --baseline).

{VAULT_ROOT_EPILOG}"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="tm",
        description=__doc__,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        # Freeze the option contract for scripted use (see tq's build_parser).
        allow_abbrev=False,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s (ordo {__version__})")
    # tm's operations are a required mutually-exclusive flag group rather
    # than subparsers (as te uses): they take no positional operands beyond a
    # single value, so flags keep the tiny tool's surface flat and discoverable.
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--resolve", metavar="IDS", help="look up comma-separated ids -> file:line")
    mode.add_argument("--duplicate-ids", action="store_true", help="list ids carried by more than one task")
    mode.add_argument("--check-dashboard", metavar="FILE", help="verify a dashboard's 🆔 references")
    mode.add_argument("--new-id", action="store_true", help="print a fresh 🆔 no task carries yet")
    mode.add_argument("--changes", action="store_true", help="list the tasks changed since the last review")
    mode.add_argument("--mark-reviewed", action="store_true", help="record the tasks as they are now as reviewed")
    p.add_argument("--path", metavar="TEXT", help="limit --changes/--mark-reviewed to notes whose vault path has TEXT")
    p.add_argument(
        "--baseline",
        metavar="FILE",
        help="the review baseline (default: one file per vault under $XDG_STATE_HOME/ordo, else ~/.local/state/ordo)",
    )
    add_vault_arg(p)
    return p


def default_baseline_path(root: str) -> str:
    """The baseline file of the vault at ``root``, outside the vault itself."""
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    digest = hashlib.sha256(root.encode()).hexdigest()[:8]
    return os.path.join(state, "ordo", f"baseline_{os.path.basename(root)}_{digest}.json")


def load_baseline(path: str) -> dict | None:
    """The recorded baseline, or ``None`` when no review was ever recorded.

    Raises ``ValueError`` on a file that is not a baseline of this version: a
    comparison against a half-read baseline would report edits that never
    happened.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except json.JSONDecodeError as exc:
        raise ValueError(f"baseline {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != BASELINE_VERSION or not isinstance(data.get("tasks"), dict):
        raise ValueError(f"baseline {path} is not a version {BASELINE_VERSION} baseline")
    return data["tasks"]


def save_baseline(path: str, tasks: dict) -> None:
    """Write the baseline atomically, so an interrupted run keeps the previous one."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=os.path.dirname(path), delete=False) as fh:
        json.dump({"version": BASELINE_VERSION, "tasks": tasks}, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
        tmp = fh.name
    try:
        if load_baseline(tmp) != tasks:
            raise ValueError(f"baseline written to {tmp} does not read back")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def changes(root: str, baseline_path: str, path: str | None) -> int:
    baseline = load_baseline(baseline_path)
    if baseline is None:
        raise ValueError(f"no review recorded yet ({baseline_path}): run tm --mark-reviewed first")
    found = taskreview.changes(baseline, vaulttasks.load_active("all", root=root), path)
    for c in found:
        before, after = c.before, c.after
        since = f"\treviewed {before['at']}" if before else ""
        print(f"{c.kind}\t{c.where}{since}")
        old_raw, new_raw = (before["raw"] if before else None), (after.raw if after else None)
        if old_raw == new_raw:
            print(f"    {new_raw}")
        else:
            if old_raw is not None:
                print(f"  - {old_raw}")
            if new_raw is not None:
                print(f"  + {new_raw}")
        old_notes, new_notes = (before["notes"] if before else []), (after.notes if after else [])
        for note in old_notes:
            if note not in new_notes:
                print(f"      - {note}")
        for note in new_notes:
            print(f"      {'+' if note not in old_notes else ' '} {note}")
    print(f"{len(found)} changed task(s)", file=sys.stderr)
    return 0


def mark_reviewed(root: str, baseline_path: str, path: str | None, today: str) -> int:
    tasks = vaulttasks.load_active("all", root=root)
    baseline = taskreview.record(tasks, today, load_baseline(baseline_path), path)
    save_baseline(baseline_path, baseline)
    scoped = sum(1 for v in baseline.values() if v["at"] == today and (path is None or path in v["file"]))
    print(f"recorded {scoped} task(s) as reviewed on {today}", file=sys.stderr)
    return 0


def resolve(ids_arg: str, root: str) -> int:
    ids = [i.strip() for i in ids_arg.split(",") if i.strip()]
    by_id = taskquery.index_by_id(vaulttasks.load_active("all", root=root))
    for i in ids:
        matches = by_id.get(i, [])
        if not matches:
            print(f"{i}\tMISSING")
        elif len(matches) > 1:
            # Don't collapse a duplicated id to MISSING — the fix is to
            # de-duplicate, not to hunt for a non-existent task.
            where = ", ".join(f"{m.file}:{m.line}" for m in matches)
            print(f"{i}\tDUPLICATE\t{where}")
        else:
            t = matches[0]
            print(f"{i}\t{t.file}:{t.line}\t{t.raw}")
    return 0


def duplicate_ids(root: str) -> int:
    dups = taskquery.duplicate_ids(vaulttasks.load_active("all", root=root))
    if not dups:
        print("no duplicate ids", file=sys.stderr)
        return 0
    for i, ts in sorted(dups.items()):
        for t in ts:
            print(f"{i}\t{t.file}:{t.line}\t{t.description}")
    return 0


def new_id(root: str) -> int:
    print(taskquery.new_id(vaulttasks.load_active("all", root=root), secrets))
    return 0


def check_dashboard(path: str, root: str) -> int:
    full = vault.resolve_within(root, path)
    if not os.path.exists(full):
        raise vault.RefError(f"dashboard not found: {path}")
    if not os.path.isfile(full):
        # An in-vault directory (or an empty path resolving to the root) would
        # otherwise reach read_text and raise a raw IsADirectoryError traceback.
        raise vault.RefError(f"dashboard is not a file: {path}")
    if os.path.getsize(full) > DASHBOARD_MAX_BYTES:
        raise vault.RefError(f"dashboard too large: {path}")
    with open(full, encoding="utf-8") as fh:
        text = fh.read()
    tasks = vaulttasks.load_active("all", root=root)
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
    try:
        root = vaulttasks.resolve_vault_root(args.vault)
        if args.resolve:
            sys.exit(resolve(args.resolve, root))
        if args.duplicate_ids:
            sys.exit(duplicate_ids(root))
        if args.new_id:
            sys.exit(new_id(root))
        if args.check_dashboard:
            sys.exit(check_dashboard(args.check_dashboard, root))
        baseline_path = args.baseline or default_baseline_path(root)
        if args.changes:
            sys.exit(changes(root, baseline_path, args.path))
        if args.mark_reviewed:
            sys.exit(mark_reviewed(root, baseline_path, args.path, datetime.date.today().isoformat()))
    except (vaulttasks.VaultError, vault.RefError, ValueError) as exc:
        sys.exit(str(exc))
    raise AssertionError("unhandled maintenance mode")


if __name__ == "__main__":
    main()
