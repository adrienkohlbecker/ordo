"""Maintenance tools for id-based dashboards and task references.

These commands are intentionally separate from ``tq`` so everyday task querying
stays small, while dashboard repair/audit operations remain available.

Examples:
    tm --resolve aaaaaa,bbbbbb
    tm --duplicate-ids
    tm --check-dashboard Braindump.md
    tm --new-id
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys

from ordo import __version__, taskquery, vault, vaulttasks
from ordo.cli import VAULT_ROOT_EPILOG, add_vault_arg

DASHBOARD_MAX_BYTES = 1_000_000

EPILOG = f"""\
--check-dashboard reports each 🆔 reference in a dashboard's
`filter by function ['id', …]` arrays as one of:
  OK         resolves to exactly one live task
  MISSING    no task carries this id            (broken — non-zero exit)
  DUPLICATE  more than one task carries it      (broken — non-zero exit)
  REPEAT     referenced again in this dashboard (informational: same task, many views)
  DONE       resolves, task is completed        (expected: dashboards keep them visible)
  CANCELLED / MIGRATED   resolves to a [-] / [>] task   (informational)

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
    add_vault_arg(p)
    return p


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
    except (vaulttasks.VaultError, vault.RefError) as exc:
        sys.exit(str(exc))
    raise AssertionError("unhandled maintenance mode")


if __name__ == "__main__":
    main()
