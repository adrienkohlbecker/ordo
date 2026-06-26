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

`is_active` matches those folders by **top-level prefix** (`Snippets/`,
`Archive/`), which is intentionally stricter than the plugin's substring
`does not include` — we only ever want to exclude the two folders at the vault
root, not an incidental nested `Projects/Snippets/…`. The dashboards rely on
this prefix semantics; keep it a prefix match.

Doing this in Python (not bash + jq) avoids three sharp edges:
  - the Obsidian CLI prints a two-line startup banner to *stdout*, which
    corrupts any naive `... | jq` pipe;
  - vault paths contain spaces and accents that break word-split shell loops;
  - emoji/tag membership is plain set logic in Python, and (unlike grep in this
    environment) matches multi-byte emoji reliably.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import time

import taskline
import taskquery

# The CLI ships inside the app bundle; allow an override for portability/tests.
OBSIDIAN_BIN = (
    os.environ.get("OBSIDIAN_BIN")
    or shutil.which("obsidian")
    or "/Applications/Obsidian.app/Contents/MacOS/obsidian"
)

# Startup noise the CLI writes to stdout when the installer is out of date.
BANNER_MARKERS = ("Loading updated app package", "installer is out of date")

# Canonical active-task exclusions, matched by top-level prefix (intentional —
# see module docstring; only the vault-root Snippets/ and Archive/ folders).
EXCLUDE_PREFIXES = ("Snippets/", "Archive/")
NOTASKS_TAG = "#notasks"

# Spawning the Electron binary dominates runtime (~0.5s); a stalled/hung app
# should fail with a clear error rather than block the CLI forever.
OBSIDIAN_TIMEOUT = 30
TASKS_PLUGIN_CONFIG = os.path.join(".obsidian", "plugins", "obsidian-tasks-plugin", "data.json")


class ObsidianError(RuntimeError):
    """Raised when the Obsidian CLI fails, times out, or is missing.

    A raisable error (rather than ``sys.exit`` from deep in the library) keeps
    this module composable and testable; the CLIs catch it at the top level.
    """


def obsidian(*args: str) -> str:
    """Run an obsidian CLI subcommand, returning stdout with the banner stripped."""
    try:
        proc = subprocess.run(
            [OBSIDIAN_BIN, *args], capture_output=True, text=True,
            timeout=OBSIDIAN_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ObsidianError(
            f"obsidian {' '.join(args)} timed out after {OBSIDIAN_TIMEOUT}s"
        ) from exc
    except FileNotFoundError as exc:
        raise ObsidianError(f"obsidian binary not found: {OBSIDIAN_BIN}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or "no output"
        raise ObsidianError(
            f"obsidian {' '.join(args)} failed (exit {proc.returncode}): {detail}"
        )
    return "\n".join(
        line
        for line in proc.stdout.splitlines()
        if not any(marker in line for marker in BANNER_MARKERS)
    )


# A read command on a populated vault always emits output (at minimum a `[]`
# array or the `tag verbose` header). Empty stdout means the app was momentarily
# busy — e.g. mid-write after an Advanced URI append — and returned only the
# stripped banner. That is a failed load, NOT an empty vault: treating it as
# "zero tasks" silently makes every dashboard 🆔 resolve as MISSING. Retry the
# transient, then fail loudly.
READ_RETRIES = 3
READ_RETRY_DELAY = 0.5


def obsidian_read(*args: str) -> str:
    """Run a read-only obsidian subcommand whose output is never legitimately
    empty, retrying a transient empty response before raising.

    Use this (not :func:`obsidian`) wherever empty stdout signals a failed load
    rather than a valid result.
    """
    for attempt in range(READ_RETRIES):
        out = obsidian(*args)
        if out.strip():
            return out
        if attempt < READ_RETRIES - 1:
            time.sleep(READ_RETRY_DELAY)
    raise ObsidianError(
        f"obsidian {' '.join(args)} returned no output after {READ_RETRIES} "
        "attempts (app busy or unresponsive?)"
    )


def _project_root() -> str:
    return os.environ.get("MISE_PROJECT_ROOT") or os.getcwd()


def load_status_types(root: str | None = None) -> dict[str, str]:
    """Return checkbox symbol -> Tasks status type from the plugin config."""
    path = os.path.join(root or _project_root(), TASKS_PLUGIN_CONFIG)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    settings = data.get("statusSettings", {})
    statuses = [
        *settings.get("coreStatuses", []),
        *settings.get("customStatuses", []),
    ]
    out: dict[str, str] = {}
    for status in statuses:
        symbol = status.get("symbol")
        typ = status.get("type")
        if isinstance(symbol, str) and len(symbol) == 1 and isinstance(typ, str):
            out[symbol] = typ
    return out


def configure_taskline_statuses(root: str | None = None) -> None:
    taskline.configure_status_types(load_status_types(root))


def notasks_files() -> set[str]:
    """Vault-relative paths of notes whose frontmatter tags include #notasks."""
    # Output: first line is "#notasks\t<count>", remaining lines are file paths.
    lines = obsidian_read("tag", f"name={NOTASKS_TAG}", "verbose").splitlines()
    return {line.strip() for line in lines[1:] if line.strip()}


def is_active(path: str, skip: set[str]) -> bool:
    if any(path.startswith(prefix) for prefix in EXCLUDE_PREFIXES):
        return False
    return path not in skip


def _note_text(path: str, root: str) -> str:
    """Read a vault note from disk, returning ``""`` if it can't be read.

    Used only to read a note's leading frontmatter for created-date inference;
    an unreadable note simply yields no inferred date. Reading from disk (rather
    than spawning the Obsidian CLI per file) keeps the loader cheap — the value
    inferred, a `created` property, is effectively immutable once written.
    """
    try:
        with open(os.path.join(root, path), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def load_active(status: str = "todo") -> list[taskline.Task]:
    """Return active tasks as parsed :class:`taskline.Task` records.

    ``status`` is ``"todo"`` (incomplete, default), ``"done"``, or ``"all"``.
    Each task's ``file`` and ``line`` are populated from the Obsidian CLI. A task
    without an explicit ``➕`` created date has one inferred from its note (a date
    in the file name, else the note's ``created`` frontmatter; see
    :func:`taskquery.created_from_filename` / :func:`taskquery.created_from_frontmatter`).
    Lines the parser rejects (should not happen for real tasks) are skipped.
    """
    args = ["tasks", "format=json"]
    if status in ("todo", "done"):
        args.append(status)
    configure_taskline_statuses()
    raw = obsidian_read(*args)
    try:
        rows = json.loads(raw)
    except json.JSONDecodeError as exc:
        preview = raw[:200].replace("\n", "\\n")
        raise ObsidianError(f"obsidian tasks returned malformed JSON: {preview!r}") from exc
    skip = notasks_files()
    root = _project_root()

    # Cache the frontmatter-derived date per note so a file is read at most once,
    # and only when its name carries no date (the common daily-note case is free).
    fm_created: dict[str, str | None] = {}

    def infer_created(path: str) -> str | None:
        from_name = taskquery.created_from_filename(path)
        if from_name is not None:
            return from_name
        if path not in fm_created:
            fm_created[path] = taskquery.created_from_frontmatter(_note_text(path, root))
        return fm_created[path]

    out: list[taskline.Task] = []
    for row in rows:
        path = row.get("file", "")
        if not is_active(path, skip):
            continue
        text = row.get("text", "")
        line_no = row.get("line")
        if not taskline.is_task_line(text):
            # Don't silently drop a real active line — a vanished task would
            # surface only as a confusing MISSING dashboard reference.
            print(f"warning: skipping unparseable active line {path}:{line_no}: {text!r}",
                  file=sys.stderr)
            continue
        task = taskline.parse(
            text,
            file=path,
            line_no=int(line_no) if line_no is not None else None,
        )
        if task.created is None:
            task.created = infer_created(path)
        out.append(task)
    return out


# Canonical serialised field order — the Task dataclass fields plus the two
# computed booleans. The single source of truth for both task_to_dict (--json)
# and the tq --fields projection, so adding a Task field never needs a second
# hand-maintained list.
TASK_FIELDS = [f.name for f in dataclasses.fields(taskline.Task)] + ["done", "recurring"]


def task_to_dict(task: taskline.Task) -> dict:
    """Serialise a Task to a JSON-friendly dict, derived from the dataclass.

    One canonical key per field (the raw line is ``raw``, not ``text``); plus the
    computed ``done``/``recurring`` booleans.
    """
    d = dataclasses.asdict(task)
    d["done"] = task.done
    d["recurring"] = task.recurring
    return d
