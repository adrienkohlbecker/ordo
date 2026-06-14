"""Safe read-modify-write of a single task line in a vault file.

Shared by the ``complete`` and ``task-edit`` mise tasks. Resolves a task ref
(``<vault-path>:<line>``), validates the target really is a task line, applies
a transform to just that line, and writes back preserving the file's newline
style and trailing newline.
"""

from __future__ import annotations

import os

import taskline


class RefError(ValueError):
    """Raised for a malformed or out-of-range task reference."""


def split_ref(ref: str) -> tuple[str, int]:
    if ":" not in ref:
        raise RefError(f"ref must be '<path>:<line>', got: {ref!r}")
    path, _, line = ref.rpartition(":")
    if not line.isdigit():
        raise RefError(f"ref line must be a number, got: {ref!r}")
    return path, int(line)


def edit_task_line(root, ref, transform, *, dry_run=False):
    """Apply ``transform(line) -> line`` to the task at ``ref`` under ``root``.

    Returns ``(original, edited, written)``. Raises :class:`RefError` for a bad
    ref/range, ``FileNotFoundError`` if the file is missing, and
    :class:`taskline.TaskLineError` (from the transform) for invalid edits.
    """
    path, line_no = split_ref(ref)
    abs_path = os.path.join(root, path)
    with open(abs_path, encoding="utf-8") as fh:
        content = fh.read()

    newline = "\r\n" if "\r\n" in content else "\n"
    had_trailing = content.endswith(("\n", "\r"))
    lines = content.splitlines()
    if not 1 <= line_no <= len(lines):
        raise RefError(f"{path} has {len(lines)} lines; no line {line_no}")

    original = lines[line_no - 1]
    if not taskline.is_task_line(original):
        raise RefError(f"{path}:{line_no} is not a task line:\n  {original}")

    edited = transform(original)
    written = False
    if edited != original and not dry_run:
        lines[line_no - 1] = edited
        out = newline.join(lines) + (newline if had_trailing else "")
        with open(abs_path, "w", encoding="utf-8", newline="") as fh:
            fh.write(out)
        written = True
    return original, edited, written
