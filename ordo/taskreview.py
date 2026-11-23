"""Tell what changed in the vault's tasks since they were last reviewed. Pure.

Notes are not versioned, so an edit made in Obsidian leaves no trace: a reworded
description, a changed priority, a remark indented under a task. A *baseline*
fills that gap — a record of every task as it stood at the last review, which
:func:`changes` compares to the tasks as they are now. The caller persists the
baseline (``tm --mark-reviewed``); this module only builds and compares it.

A task is followed across edits by its ``🆔``. One without an id is matched by
its file and exact text, so rewording it reads as one task removed and another
added.
"""

from __future__ import annotations

from dataclasses import dataclass

from ordo import taskline


def key(task: taskline.Task) -> str:
    """The baseline key that follows ``task`` from one review to the next."""
    return f"id:{task.id}" if task.id else f"line:{task.file}\t{task.raw}"


def _in_scope(file: str | None, path: str | None) -> bool:
    return path is None or path in (file or "")


def record(tasks, today: str, baseline: dict | None = None, path: str | None = None) -> dict:
    """The baseline after reviewing ``tasks`` on ``today``.

    ``path`` (a substring of the note's vault path, as in ``tq --path``) limits
    the review to those notes: their entries are replaced, and the rest of
    ``baseline`` is kept as it was, so reviewing one list leaves the edits made
    elsewhere still to be reviewed.
    """
    kept = {k: v for k, v in (baseline or {}).items() if not _in_scope(v["file"], path)}
    reviewed = {
        key(t): {"file": t.file, "raw": t.raw, "state": t.state, "notes": list(t.notes), "at": today}
        for t in tasks
        if _in_scope(t.file, path)
    }
    return {**kept, **reviewed}


@dataclass
class Change:
    """One task that differs from the baseline.

    ``kind`` is ``added``, ``removed``, ``moved`` (to another note), ``edited``
    (its line changed), ``notes`` (only the lines under it changed), or the
    task's new state (``done``, ``cancelled``, ``todo``, …) when that changed.
    ``before`` is the baseline entry (``None`` when added) and ``after`` the
    task now (``None`` when removed).
    """

    kind: str
    before: dict | None
    after: taskline.Task | None

    @property
    def raw(self) -> str:
        """The task's line now, or its last reviewed line once it is removed."""
        if self.after is not None:
            return self.after.raw
        assert self.before is not None, "a change has a before or an after"
        return self.before["raw"]

    @property
    def where(self) -> str:
        """``file:line`` of the task now, or the note it was removed from."""
        if self.after is not None:
            return f"{self.after.file}:{self.after.line}"
        assert self.before is not None, "a change has a before or an after"
        return self.before["file"]


def changes(baseline: dict, tasks, path: str | None = None) -> list[Change]:
    """The tasks under ``path`` that differ from ``baseline``, in vault order.

    ``tasks`` must be every task of the vault whatever its status, so a task
    that was closed or moved out of ``path`` is told apart from a deleted one.
    """
    current = {key(t): t for t in tasks}
    out = []
    for k, task in current.items():
        if not _in_scope(task.file, path):
            continue
        before = baseline.get(k)
        if before is None:
            kind = "added"
        elif before["state"] != task.state:
            kind = task.state
        elif before["raw"] != task.raw:
            kind = "edited"
        elif before["notes"] != task.notes:
            kind = "notes"
        elif before["file"] != task.file:
            kind = "moved"
        else:
            continue
        out.append(Change(kind, before, task))
    out.sort(key=lambda c: (c.after.file or "", c.after.line or 0))
    for k, before in baseline.items():
        if not _in_scope(before["file"], path):
            continue
        task = current.get(k)
        if task is None:
            out.append(Change("removed", before, None))
        elif not _in_scope(task.file, path):
            out.append(Change("moved", before, task))
    return out
