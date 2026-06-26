#!/usr/bin/env -S uv run --quiet python
#MISE description="Task maintenance: resolve ids, find duplicate ids, and check curated dashboards"
#MISE alias=["tm"]
# >>> generated usage spec — run `mise run gen-usage` after editing argparse >>>
#USAGE flag "--resolve" {
#USAGE   help "look up comma-separated ids -> file:line"
#USAGE   arg "<IDS>"
#USAGE }
#USAGE flag "--duplicate-ids" help="list ids carried by more than one task" default=#false
#USAGE flag "--check-dashboard" {
#USAGE   help "verify a dashboard's 🆔 references"
#USAGE   arg "<FILE>"
#USAGE }
#USAGE complete "IDS" run="mise -q run tq -- --status all --fields id --no-header 2>/dev/null"
#USAGE complete "FILE" run="find . -path ./.obsidian -prune -o -name '*.md' -print | sed 's#^./##'"
# <<< end generated usage spec <<<
"""Maintenance tools for id-based dashboards and task references.

These commands are intentionally separate from ``tq`` so everyday task querying
stays small, while dashboard repair/audit operations remain available.

Examples:
    mise run tm -- --resolve aaaaaa,bbbbbb
    mise run tm -- --duplicate-ids
    mise run tm -- --check-dashboard Braindump.md
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))  # <root>/_mise/lib

from _bootstrap import PROJECT_ROOT  # noqa: E402
import taskquery  # noqa: E402
import vault  # noqa: E402
import vaulttasks  # noqa: E402

DASHBOARD_MAX_BYTES = 1_000_000


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="task-maint",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--resolve", metavar="IDS", help="look up comma-separated ids -> file:line")
    mode.add_argument("--duplicate-ids", action="store_true", help="list ids carried by more than one task")
    mode.add_argument("--check-dashboard", metavar="FILE", help="verify a dashboard's 🆔 references")

    p.usage_completions = [
        ('IDS', 'run="mise -q run tq -- --status all --fields id --no-header 2>/dev/null"'),
        ('FILE', 'run="find . -path ./.obsidian -prune -o -name \'*.md\' -print | sed \'s#^./##\'"'),
    ]
    return p


def resolve(ids_arg: str) -> int:
    ids = [i.strip() for i in ids_arg.split(",") if i.strip()]
    found = taskquery.resolve(vaulttasks.load_active("all"), ids)
    for i, t in found.items():
        if t is None:
            print(f"{i}\tMISSING")
        else:
            print(f"{i}\t{t.file}:{t.line}\t{t.raw}")
    return 0


def duplicate_ids() -> int:
    dups = taskquery.duplicate_ids(vaulttasks.load_active("all"))
    if not dups:
        print("no duplicate ids", file=sys.stderr)
        return 0
    for i, ts in sorted(dups.items()):
        for t in ts:
            print(f"{i}\t{t.file}:{t.line}\t{t.description}")
    return 0


def check_dashboard(path: str) -> int:
    try:
        full = vault.resolve_within(PROJECT_ROOT, path)
    except vault.RefError as exc:
        sys.exit(str(exc))
    if not os.path.exists(full):
        sys.exit(f"dashboard not found: {path}")
    if os.path.getsize(full) > DASHBOARD_MAX_BYTES:
        sys.exit(f"dashboard too large: {path}")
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
    try:
        if args.resolve:
            sys.exit(resolve(args.resolve))
        if args.duplicate_ids:
            sys.exit(duplicate_ids())
        if args.check_dashboard:
            sys.exit(check_dashboard(args.check_dashboard))
    except vaulttasks.VaultError as exc:
        sys.exit(str(exc))
    raise AssertionError("unhandled maintenance mode")


if __name__ == "__main__":
    main()
