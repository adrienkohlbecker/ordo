"""Read active tasks from a vault for the query, edit, and maintenance CLIs.

The vault may configure folder exclusions and note exceptions. Frontmatter
tags and the Tasks plugin's global filter also limit which tasks are loaded.

Paths use NFC to match task refs on filesystems that return decomposed names.
The note parser skips checkboxes inside code fences and leading frontmatter.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import unicodedata
from pathlib import PurePosixPath

from ordo import taskline, taskquery, vault

NOTASKS_TAG = "#notasks"
TASKS_PLUGIN_CONFIG = os.path.join(".obsidian", "plugins", "obsidian-tasks-plugin", "data.json")
ORDO_CONFIG = os.path.join(".obsidian", "ordo.json")

# Directories never walked for tasks: Obsidian's own state/trash, VCS, the
# project venv, and Python caches. Any other dotfile-prefixed directory is
# skipped too (see :func:`iter_markdown_files`).
WALK_SKIP_DIRS = {"__pycache__"}


class VaultError(RuntimeError):
    """Raised when the vault can't be read as expected (e.g. a wrong root).

    A raisable error (rather than ``sys.exit`` from deep in the library) keeps
    this module composable and testable; the CLIs catch it at the top level.
    """


def _project_root() -> str:
    return os.environ.get("ORDO_VAULT") or os.environ.get("MISE_PROJECT_ROOT") or os.getcwd()


def resolve_vault_root(explicit: str | None = None) -> str:
    """Resolve and validate the Obsidian vault root for a CLI invocation.

    Precedence: an explicit ``--vault`` path, else ``$ORDO_VAULT``, else
    ``$MISE_PROJECT_ROOT`` (set when run as a vault mise task), else the current
    working directory. Raises :class:`VaultError` if the result is not an
    Obsidian vault (no ``.obsidian/``), so a mistargeted run fails loudly rather
    than walking the wrong tree.
    """
    root = os.path.abspath(explicit or _project_root())
    if not os.path.isdir(os.path.join(root, ".obsidian")):
        raise VaultError(f"not an Obsidian vault (no .obsidian/ under {root})")
    return root


def _load_note_filters(root: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return folder prefixes and anchored exception patterns for this vault."""
    path = os.path.join(root, ORDO_CONFIG)
    try:
        with open(path, encoding="utf-8") as fh:
            config = json.load(fh)
    except FileNotFoundError:
        # Folder filters are optional.
        return (), ()
    except (OSError, ValueError) as exc:
        raise VaultError(f"could not read {ORDO_CONFIG}: {exc}") from exc

    keys = ("exclude_folders", "include_notes")
    if not isinstance(config, dict) or config.keys() - set(keys):
        raise VaultError(f"{ORDO_CONFIG} must be an object with optional exclude_folders and include_notes keys")

    filters = []
    for key in keys:
        entries = config.get(key, [])
        if not isinstance(entries, list) or any(
            not isinstance(entry, str) or "\\" in entry or any(part in {"", ".", ".."} for part in entry.split("/"))
            for entry in entries
        ):
            raise VaultError(f"{ORDO_CONFIG}: {key} must be a list of vault-relative paths using /")
        filters.append(tuple(unicodedata.normalize("NFC", entry) for entry in entries))

    folders, notes = filters
    return tuple(f"{folder}/" for folder in folders), tuple(f"/{note}" for note in notes)


def _load_plugin_data(root: str | None = None) -> dict:
    """The Tasks plugin's ``data.json`` as a dict, or ``{}`` if absent/malformed.

    The single read of the plugin config, shared by the status views and the
    global-filter lookup below. A missing or unreadable file or invalid JSON
    yields ``{}`` so callers fall back to their defaults rather than raising.
    OSError covers a missing/unreadable file (FileNotFoundError is a subclass);
    JSONDecodeError covers malformed JSON.
    """
    path = os.path.join(root or _project_root(), TASKS_PLUGIN_CONFIG)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _status_entries(root: str | None = None) -> list[dict]:
    """The Tasks plugin's status definitions (core + custom), or ``[]`` if absent.

    A single source for both the symbol→type and name→symbol views below.
    """
    settings = _load_plugin_data(root).get("statusSettings", {})
    if not isinstance(settings, dict):
        return []
    return [*settings.get("coreStatuses", []), *settings.get("customStatuses", [])]


def load_global_filter(root: str | None = None) -> str:
    """The Tasks plugin's global filter, or ``""`` when unset.

    When non-empty (e.g. ``#task``), only checkbox lines that contain it are real
    tasks — ordinary markdown checkboxes are ignored, matching the plugin's
    behaviour. An empty filter adds no restriction.
    """
    gf = _load_plugin_data(root).get("globalFilter", "")
    return gf.strip() if isinstance(gf, str) else ""


def _valid_symbol_entries(root: str | None = None):
    """Yield ``(symbol, entry)`` for plugin status entries with a 1-char symbol.

    The single place the symbol-validity rule lives, shared by the type and name
    views below so it can't drift between them.
    """
    for status in _status_entries(root):
        symbol = status.get("symbol")
        if isinstance(symbol, str) and len(symbol) == 1:
            yield symbol, status


def load_status_types(root: str | None = None) -> dict[str, str]:
    """Return checkbox symbol -> Tasks status type from the plugin config."""
    out: dict[str, str] = {}
    for symbol, status in _valid_symbol_entries(root):
        typ = status.get("type")
        if isinstance(typ, str):
            out[symbol] = typ
    return out


def load_status_names(root: str | None = None) -> dict[str, str]:
    """Return slugified status name -> checkbox symbol from the plugin config.

    Lets ``tq --state <name>`` address a status by its human name (``important``,
    ``migrated``, …). Names are lower-cased with internal whitespace collapsed to
    a single hyphen (``"In Progress"`` -> ``in-progress``); later definitions win.
    Empty when the config is absent — callers merge it over
    :data:`taskquery.DEFAULT_STATUS_NAMES`.
    """
    out: dict[str, str] = {}
    for symbol, status in _valid_symbol_entries(root):
        name = status.get("name")
        if isinstance(name, str) and name.strip():
            out[re.sub(r"\s+", "-", name.strip().lower())] = symbol
    return out


def resolve_status_names(root: str | None = None) -> dict[str, str]:
    """Status name -> symbol with the vault's config layered over the defaults.

    The single correct way to map a ``--state <name>`` to a checkbox symbol: the
    vault's plugin config must override, not replace, :data:`taskquery.DEFAULT_STATUS_NAMES`
    (so built-in names like ``important``/``migrated`` survive a vault that only
    redefines a few). Callers should use this rather than merging by hand.
    """
    return {**taskquery.DEFAULT_STATUS_NAMES, **load_status_names(root)}


def configure_taskline_statuses(root: str | None = None) -> None:
    """Load the vault's checkbox symbol→type map into :mod:`taskline`.

    Wires :func:`load_status_types` into :func:`taskline.configure_status_types`
    so status-type queries (open/done/cancelled) honour the vault's plugin
    config. Call once before parsing; :func:`load_active` does this for callers.
    """
    taskline.configure_status_types(load_status_types(root))


def iter_markdown_files(root: str):
    """Yield ``(relpath, abspath)`` for every ``.md`` note under ``root``.

    ``relpath`` is vault-relative and **NFC-normalized** (see module docstring).
    Dotfile-prefixed directories (``.obsidian``, ``.git``, ``.trash``, ``.venv``,
    …) and :data:`WALK_SKIP_DIRS` are pruned — the same set the Obsidian indexer
    ignores — so nothing under them is read.
    """
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in WALK_SKIP_DIRS and not d.startswith(".")]
        for filename in filenames:
            if filename.endswith(".md"):
                abspath = os.path.join(dirpath, filename)
                relpath = unicodedata.normalize("NFC", os.path.relpath(abspath, root))
                # Skip a note whose real path escapes the vault (a file symlink
                # pointing outside — os.walk already prunes directory symlinks),
                # so the read side matches the write side's containment and `tq`
                # can't surface a file `te` would refuse to edit.
                try:
                    vault.resolve_within(root, relpath)
                except vault.RefError:
                    continue
                yield relpath, abspath


# The load scope splits on the Tasks-plugin status *type*, not raw checkbox
# emptiness: `todo` is the actionable/open set (TODO + IN_PROGRESS, so an
# in-progress `[/]` or important `[!]` task stays visible after you start it),
# and `done` is its complement (DONE, CANCELLED, NON_TASK). `all` keeps both.
def _status_matches(status_char: str, want: str) -> bool:
    if want == "all":
        return True
    is_open = taskline.is_open_status(status_char)
    return is_open if want == "todo" else not is_open


def load_active(status: str = "todo", root: str | None = None) -> list[taskline.Task]:
    """Return active tasks as parsed :class:`taskline.Task` records.

    ``status`` is ``"todo"`` (default), ``"done"``, or ``"all"`` (see
    :func:`_status_matches`). Each task's ``file`` is the NFC vault-relative path
    and ``line`` is its 1-based line number; ``notes`` holds the lines indented
    under it and ``heading`` the ``##`` section it sits under (``None`` when
    above every section). A task without an explicit ``➕``
    created date has one inferred — for a recurring task, from its ``🛫`` start
    date; otherwise from its note (a date in the file name, else the note's
    ``created`` frontmatter, read here for free alongside the ``#notasks`` check).

    Raises :class:`VaultError` if no markdown notes are found at all, which means
    the resolved root is wrong — failing loudly beats silently returning zero
    tasks (which would make every dashboard ``🆔`` resolve as MISSING).
    """
    root = root or _project_root()
    excluded_folders, included_notes = _load_note_filters(root)
    configure_taskline_statuses(root)
    global_filter = load_global_filter(root)
    notasks_tag = NOTASKS_TAG.lstrip("#")

    out: list[taskline.Task] = []
    seen_any_note = False
    for relpath, abspath in iter_markdown_files(root):
        seen_any_note = True
        note_path = relpath.replace(os.sep, "/")
        if note_path.startswith(excluded_folders):
            # Rooting both paths makes match() anchor the glob at the vault root.
            rooted = PurePosixPath(f"/{note_path}")
            if not any(rooted.match(pattern) for pattern in included_notes):
                continue
        try:
            with open(abspath, encoding="utf-8") as fh:
                text = fh.read()
        except FileNotFoundError:
            # Raced with a deletion between the walk and the read; the note is
            # simply gone, so it legitimately contributes no tasks. Any *other*
            # read failure (permissions, a file unavailable locally) would
            # silently drop real tasks and corrupt id/dashboard lookups, so
            # fail loudly rather than undercount.
            continue
        except OSError as exc:
            raise VaultError(f"could not read note {relpath!r}: {exc}") from exc
        meta = taskquery.parse_frontmatter(text)
        if notasks_tag in taskquery.frontmatter_tags(meta):
            continue
        inferred_created = taskquery.created_from_filename(relpath) or taskquery.frontmatter_created(meta)
        lines = text.splitlines()
        headings = taskquery.iter_headings(text)
        for line_no, line in taskquery.iter_task_lines(text):
            if global_filter and global_filter not in line:
                # The plugin's global filter: a checkbox line counts as a task
                # only if it carries the filter; otherwise it's a plain checkbox.
                continue
            task = taskline.parse(line, file=relpath, line_no=line_no)
            if not _status_matches(task.status, status):
                continue
            task.notes = taskquery.notes_below(lines, line_no)
            task.heading = taskquery.heading_for_line(headings, line_no)
            if task.created is None:
                # A recurring task's 🛫 start anchors when the series began — a
                # better "created" signal than the note it lives in.
                if task.recurring and task.start is not None:
                    task.created = task.start
                else:
                    task.created = inferred_created
            out.append(task)

    if not seen_any_note:
        raise VaultError(f"no markdown notes found under {root!r} — is the vault root correct?")
    return out


# Canonical serialised field order — the Task dataclass fields plus the computed
# values. The single source of truth for both task_to_dict (--json) and the tq
# --fields projection, so adding a Task field never needs a second hand-maintained
# list. ``state`` is the semantic status type (paired with the raw ``status`` char).
TASK_FIELDS = [f.name for f in dataclasses.fields(taskline.Task)] + ["done", "recurring", "state"]


def task_to_dict(task: taskline.Task) -> dict:
    """Serialise a Task to a JSON-friendly dict, derived from the dataclass.

    One canonical key per field (the raw line is ``raw``, not ``text``); plus the
    computed ``done``/``recurring`` booleans and the ``state`` status-type word.
    """
    d = dataclasses.asdict(task)
    d["done"] = task.done
    d["recurring"] = task.recurring
    d["state"] = task.state
    return d
