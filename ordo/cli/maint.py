"""Maintenance tools for id-based dashboards and task references.

These commands are intentionally separate from ``tq`` so everyday task querying
stays small, while dashboard repair/audit operations remain available.

Examples:
    tm --resolve aaaaaa,bbbbbb
    tm --duplicate-ids
    tm --check-dashboard Braindump.md
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from ordo import taskquery, vault, vaulttasks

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
    p.add_argument("--vault", metavar="PATH",
                   help="Obsidian vault root (default: $ORDO_VAULT, else the "
                        "current directory)")
    return p


def resolve(ids_arg: str, root: str) -> int:
    ids = [i.strip() for i in ids_arg.split(",") if i.strip()]
    found = taskquery.resolve(vaulttasks.load_active("all", root=root), ids)
    for i, t in found.items():
        if t is None:
            print(f"{i}\tMISSING")
        else:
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


def check_dashboard(path: str, root: str) -> int:
    try:
        full = vault.resolve_within(root, path)
    except vault.RefError as exc:
        sys.exit(str(exc))
    if not os.path.exists(full):
        sys.exit(f"dashboard not found: {path}")
    if os.path.getsize(full) > DASHBOARD_MAX_BYTES:
        sys.exit(f"dashboard too large: {path}")
    text = Path(full).read_text(encoding="utf-8")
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
        if args.check_dashboard:
            sys.exit(check_dashboard(args.check_dashboard, root))
    except vaulttasks.VaultError as exc:
        sys.exit(str(exc))
    raise AssertionError("unhandled maintenance mode")


if __name__ == "__main__":
    main()
