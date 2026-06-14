"""Load the vault's *active* tasks via the Obsidian CLI, as parsed records.

This is the I/O half of task querying (the pure filtering/sorting logic lives in
``taskquery.py``, and single-line parsing in ``taskline.py``). It is shared by
``_mise/tasks/task-query.py`` (the ``tq`` CLI).

"Active" mirrors the Tasks-plugin dashboard query used across the vault:

    path does not include Templates
    path does not include Archive
    filter by function ! task.file.property('tags').includes('#notasks')

i.e. every task except those in Snippets/ or Archive/, or in a note whose
frontmatter `tags` include #notasks. The #notasks set is resolved live via
`obsidian tag name=#notasks verbose`, so it stays correct as notes change.

Doing this in Python (not bash + jq) avoids three sharp edges:
  - the Obsidian CLI prints a two-line startup banner to *stdout*, which
    corrupts any naive `... | jq` pipe;
  - vault paths contain spaces and accents that break word-split shell loops;
  - emoji/tag membership is plain set logic in Python, and (unlike grep in this
    environment) matches multi-byte emoji reliably.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import taskline

# The CLI ships inside the app bundle; allow an override for portability/tests.
OBSIDIAN_BIN = (
    os.environ.get("OBSIDIAN_BIN")
    or shutil.which("obsidian")
    or "/Applications/Obsidian.app/Contents/MacOS/obsidian"
)

# Startup noise the CLI writes to stdout when the installer is out of date.
BANNER_MARKERS = ("Loading updated app package", "installer is out of date")

# Canonical active-task exclusions (see module docstring).
EXCLUDE_PREFIXES = ("Snippets/", "Archive/")
NOTASKS_TAG = "#notasks"


def obsidian(*args: str) -> str:
    """Run an obsidian CLI subcommand, returning stdout with the banner stripped."""
    proc = subprocess.run([OBSIDIAN_BIN, *args], capture_output=True, text=True)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or "no output"
        sys.exit(f"obsidian {' '.join(args)} failed (exit {proc.returncode}): {detail}")
    return "\n".join(
        line
        for line in proc.stdout.splitlines()
        if not any(marker in line for marker in BANNER_MARKERS)
    )


def notasks_files() -> set[str]:
    """Vault-relative paths of notes whose frontmatter tags include #notasks."""
    # Output: first line is "#notasks\t<count>", remaining lines are file paths.
    lines = obsidian("tag", f"name={NOTASKS_TAG}", "verbose").splitlines()
    return {line.strip() for line in lines[1:] if line.strip()}


def is_active(path: str, skip: set[str]) -> bool:
    if any(path.startswith(prefix) for prefix in EXCLUDE_PREFIXES):
        return False
    return path not in skip


def load_active(status: str = "todo") -> list[taskline.Task]:
    """Return active tasks as parsed :class:`taskline.Task` records.

    ``status`` is ``"todo"`` (incomplete, default), ``"done"``, or ``"all"``.
    Each task's ``file`` and ``line`` are populated from the Obsidian CLI. Lines
    the parser rejects (should not happen for real tasks) are skipped.
    """
    args = ["tasks", "format=json"]
    if status in ("todo", "done"):
        args.append(status)
    raw = obsidian(*args)
    rows = json.loads(raw) if raw.strip() else []
    skip = notasks_files()

    out: list[taskline.Task] = []
    for row in rows:
        path = row.get("file", "")
        if not is_active(path, skip):
            continue
        text = row.get("text", "")
        if not taskline.is_task_line(text):
            continue
        line_no = row.get("line")
        out.append(
            taskline.parse(
                text,
                file=path,
                line_no=int(line_no) if line_no is not None else None,
            )
        )
    return out


def task_to_dict(task: taskline.Task) -> dict:
    """Serialise a Task to a JSON-friendly dict, using the current field names.

    One canonical key per field (the raw line is ``raw``, not ``text``); plus the
    computed ``done``/``recurring`` booleans.
    """
    return {
        "file": task.file,
        "line": task.line,
        "status": task.status,
        "description": task.description,
        "raw": task.raw,
        "tags": task.tags,
        "project": task.project,
        "effort": task.effort,
        "priority": task.priority,
        "priority_rank": task.priority_rank,
        "start": task.start,
        "scheduled": task.scheduled,
        "due": task.due,
        "created": task.created,
        "cancelled": task.cancelled,
        "done_date": task.done_date,
        "recurrence": task.recurrence,
        "id": task.id,
        "on_completion": task.on_completion,
        "depends": task.depends,
        "done": task.done,
        "recurring": task.recurring,
        "block_ref": task.block_ref,
    }
