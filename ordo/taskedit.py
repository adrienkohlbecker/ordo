"""Pure target-resolution for the task-edit CLI.

Turns a mix of positional refs, ``--id`` values and ``--stdin`` lines into a
deduped list of ``<path>:<line>`` refs. Kept free of I/O (the vault index is
passed in via a lazy loader callback) so it is fully unit-testable.

A *ref* is ``<path>:<line>`` (paths may contain spaces); anything else is an
*id* and is resolved through the vault's 🆔 index — erroring if the id is missing
or carried by more than one task.
"""

from __future__ import annotations

import re

from ordo import taskline

REF_RE = re.compile(r"^.+:\d+$")


class TargetError(ValueError):
    """Raised for an unresolvable target (no targets, missing/ambiguous id)."""


def is_ref(token: str) -> bool:
    return bool(REF_RE.match(token))


def first_column(line: str) -> str:
    """The first tab-delimited column of a line, stripped.

    Handles both ``tq`` default output (``file:line<TAB>raw``, where the path may
    contain spaces) and a bare single-column id, by splitting on tab only.
    """
    return line.split("\t", 1)[0].strip()


def resolve_id(task_id: str, index: dict) -> str:
    """Resolve one id to a ``file:line`` ref via ``index`` (id -> [tasks])."""
    matches = index.get(task_id, [])
    if not matches:
        raise TargetError(f"id not found: {task_id}")
    if len(matches) > 1:
        where = ", ".join(f"{m.file}:{m.line}" for m in matches)
        raise TargetError(f"id {task_id} is ambiguous — carried by {len(matches)} tasks: {where}")
    t = matches[0]
    return f"{t.file}:{t.line}"


def collect_targets_with_expectations(positional, explicit_ids, stdin_lines, load_index):
    """Resolve targets to ``(refs, expected_ids)``.

    ``expected_ids`` maps refs resolved from ids to the stable id used for that
    resolution, so the final file edit can detect line drift.
    """
    tokens = list(positional)
    for raw in stdin_lines:
        tok = first_column(raw)
        if tok:
            tokens.append(tok)

    refs, ids = [], list(explicit_ids)
    expected: dict[str, str] = {}
    for tok in tokens:
        if is_ref(tok):
            refs.append(tok)
        elif taskline.ID_RE.match(tok):
            ids.append(tok)
        else:
            # Not a ``<path>:<line>`` ref nor a valid 🆔 — almost always a stray
            # non-task line in the pipe (a header, prose, a path missing :line).
            raise TargetError(f"not a task ref (<path>:<line>) or 🆔: {tok!r}")

    if ids:
        index = load_index()
        for i in ids:
            ref = resolve_id(i, index)
            refs.append(ref)
            expected.setdefault(ref, i)

    if not refs:
        raise TargetError("no targets: pass a ref, --id, or --stdin")
    return list(dict.fromkeys(refs)), expected


def collect_targets(positional, explicit_ids, stdin_lines, load_index) -> list[str]:
    """Resolve all target sources to a deduped, order-preserving list of refs.

    ``positional`` and ``explicit_ids`` are the CLI's ``REF``/``--id`` values;
    ``stdin_lines`` is an iterable of raw lines (empty if ``--stdin`` was not
    given); ``load_index`` is a zero-arg callable returning the id index, invoked
    *only* when there is at least one id to resolve (so ref-only runs do no I/O).
    Raises :class:`TargetError` if nothing resolves.
    """
    refs, _ = collect_targets_with_expectations(positional, explicit_ids, stdin_lines, load_index)
    return refs
