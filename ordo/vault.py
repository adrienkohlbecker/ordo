"""Safe read-modify-write of a single task line in a vault file.

Used by the ``te`` (task-edit) CLI. Resolves a task ref
(``<vault-path>:<line>``), validates the target really is a task line, applies
a transform to just that line, and writes it back atomically, preserving the
file's newline style and trailing newline.
"""

from __future__ import annotations

import contextlib
import os
import tempfile

from ordo import taskline


class RefError(ValueError):
    """Raised for a malformed or out-of-range task reference."""


def split_ref(ref: str) -> tuple[str, int]:
    if ":" not in ref:
        raise RefError(f"ref must be '<path>:<line>', got: {ref!r}")
    path, _, line = ref.rpartition(":")
    if not path:
        # e.g. a stray ":5" token piped via --stdin — would otherwise resolve to
        # the vault root and raise an opaque IsADirectoryError on open.
        raise RefError(f"ref must be '<path>:<line>', got: {ref!r}")
    if not (line.isascii() and line.isdigit()):
        # str.isdigit() is True for non-ASCII digits (², ⑤) that int() then
        # rejects with a bare ValueError; refs may arrive from an untrusted
        # --stdin pipe, so keep the grammar to plain ASCII digits and fail as a
        # RefError the per-ref handler can catch.
        raise RefError(f"ref line must be a number, got: {ref!r}")
    return path, int(line)


def resolve_within(root: str, path: str) -> str:
    """Resolve ``path`` under ``root``, refusing anything that escapes the tree.

    ``os.path.realpath`` resolves ``..`` and symlinks before the containment
    check, so a ref or dashboard path — which can arrive via ``--stdin`` — can
    only ever touch a file inside the vault: ``../`` traversal, an absolute path,
    and a symlink pointing outside the vault are all rejected. A symlink that
    stays inside the vault resolves to its target and is allowed. Returns the
    resolved absolute path.
    """
    root_real = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root_real, path))
    if full != root_real and os.path.commonpath([full, root_real]) != root_real:
        raise RefError(f"path escapes the vault root: {path!r}")
    return full


def _atomic_write(path: str, text: str, mode: int) -> None:
    """Atomically replace ``path`` with ``text``, applying ``mode`` (its bits).

    Writes a temp file in the same directory, fsyncs it, then ``os.replace``s it
    onto ``path`` — atomic within one filesystem, so a reader always sees either
    the old or the new content and a crash never leaves a truncated or empty
    note. The temp file is removed on any failure before the rename.
    """
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".vault-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            os.fchmod(fh.fileno(), mode)
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        # Best-effort cleanup; a successful os.replace already consumed the temp
        # file, so its absence on the error path is expected and benign.
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _read_note(root, path):
    """Read the note at vault-relative ``path`` for a later line-level rewrite.

    Returns ``(full, lines, newline, had_trailing, mode)`` — everything needed
    to write the lines back byte-faithfully (newline style, trailing newline,
    permission bits).
    """
    full = resolve_within(root, path)
    with open(full, encoding="utf-8") as fh:
        content = fh.read()
        mode = os.fstat(fh.fileno()).st_mode & 0o777
    newline = "\r\n" if "\r\n" in content else "\n"
    had_trailing = content.endswith(("\n", "\r"))
    return full, content.splitlines(), newline, had_trailing, mode


def check_task_line(path, lines, line_no, expect_id=None) -> str:
    """Validate that ``lines[line_no - 1]`` is an editable task line; return it.

    Raises :class:`RefError` when the line is out of range or not a task line,
    and — when ``expect_id`` is given (the stable ``🆔`` the caller resolved
    this target from) — when the line no longer carries that id: a guard
    against editing a neighbour after the line number has drifted.
    """
    if not 1 <= line_no <= len(lines):
        raise RefError(f"{path} has {len(lines)} lines; no line {line_no}")
    original = lines[line_no - 1]
    if not taskline.is_task_line(original):
        raise RefError(f"{path}:{line_no} is not a task line:\n  {original}")
    if expect_id is not None:
        found = taskline.parse(original).id
        if found != expect_id:
            raise RefError(
                f"{path}:{line_no} drifted: expected 🆔 {expect_id}, found "
                f"{found or 'none'} — re-resolve the ref (line numbers move)"
            )
    return original


def rewrite_note(root, path, transform, *, dry_run=False):
    """Apply ``transform(lines) -> (new_lines, result)`` to the whole note.

    The line-count-changing counterpart of :func:`edit_task_line`, for edits
    that insert, remove or reorder lines. Returns ``(result, written)``;
    whatever ``transform`` raises propagates. The write preserves the newline
    style and trailing newline and is atomic (:func:`_atomic_write`), so a
    concurrent reader (Obsidian, a sync client) never sees a half-written note.
    """
    full, lines, newline, had_trailing, mode = _read_note(root, path)
    new_lines, result = transform(lines)
    written = False
    if new_lines != lines and not dry_run:
        out = newline.join(new_lines) + (newline if had_trailing else "")
        _atomic_write(full, out, mode)
        written = True
    return result, written


def edit_task_line(root, ref, transform, *, dry_run=False, expect_id=None):
    """Apply ``transform(line) -> line`` to the task at ``ref`` under ``root``.

    Returns ``(original, edited, written)``. Raises :class:`RefError` for a bad
    ref/range or a path escaping the vault, ``FileNotFoundError`` if the file is
    missing, and :class:`taskline.TaskLineError` (from the transform) for invalid
    edits. ``expect_id`` guards against line drift (:func:`check_task_line`).

    The write is atomic (:func:`_atomic_write`), so a concurrent reader (Obsidian,
    a sync client) never sees a half-written note.
    """
    path, line_no = split_ref(ref)
    full, lines, newline, had_trailing, mode = _read_note(root, path)
    original = check_task_line(path, lines, line_no, expect_id)

    edited = transform(original)
    written = False
    if edited != original and not dry_run:
        lines[line_no - 1] = edited
        out = newline.join(lines) + (newline if had_trailing else "")
        _atomic_write(full, out, mode)
        written = True
    return original, edited, written
