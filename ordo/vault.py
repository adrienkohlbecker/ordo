"""Safe read-modify-write of a single task line in a vault file.

Used by the ``te`` (task-edit) CLI. Resolves a task ref
(``<vault-path>:<line>``), validates the target really is a task line, applies
a transform to just that line, and writes back preserving the file's newline
style and trailing newline.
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
    if not line.isdigit():
        raise RefError(f"ref line must be a number, got: {ref!r}")
    return path, int(line)


def _atomic_write(path: str, text: str) -> None:
    """Write ``text`` to ``path`` via a same-directory temp file + ``os.replace``.

    ``os.replace`` is atomic on one filesystem, so a reader always sees either the
    old or the new content, never a partial one. The temp file is fsynced before
    the rename and the directory afterwards, so a crash leaves the note holding
    fully one version rather than a truncated or empty file. The original file's
    permission bits are preserved.
    """
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".vault-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, os.stat(path).st_mode & 0o777)
        os.replace(tmp, path)
        # fsync the directory so the rename itself survives a crash, not just the
        # temp file's contents.
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        # Best-effort cleanup; a successful os.replace already consumed the temp
        # file, so its absence here is expected and benign.
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def resolve_within(root: str, path: str) -> str:
    """Resolve ``path`` under ``root``, refusing anything that escapes the tree.

    Guards against ``../`` traversal and absolute paths so a ref or dashboard
    path (which can arrive via ``--stdin`` from an untrusted pipe) can only touch
    files inside the vault. Returns the resolved absolute path.
    """
    root_real = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root_real, path))
    if full != root_real and os.path.commonpath([full, root_real]) != root_real:
        raise RefError(f"path escapes the vault root: {path!r}")
    return full


def edit_task_line(root, ref, transform, *, dry_run=False, expect_id=None):
    """Apply ``transform(line) -> line`` to the task at ``ref`` under ``root``.

    Returns ``(original, edited, written)``. Raises :class:`RefError` for a bad
    ref/range, ``FileNotFoundError`` if the file is missing, and
    :class:`taskline.TaskLineError` (from the transform) for invalid edits.

    When ``expect_id`` is given (the stable ``🆔`` the caller resolved this ref
    from), the target line must still carry that id or :class:`RefError` is
    raised — a guard against editing a neighbour when a line number has drifted.
    """
    path, line_no = split_ref(ref)
    abs_path = resolve_within(root, path)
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

    if expect_id is not None:
        found = taskline.parse(original).id
        if found != expect_id:
            raise RefError(
                f"{path}:{line_no} drifted: expected 🆔 {expect_id}, found "
                f"{found or 'none'} — re-resolve the ref (line numbers move)"
            )

    edited = transform(original)
    written = False
    if edited != original and not dry_run:
        # Re-check containment right before the write: a parent component could
        # have been swapped to a symlink since the initial resolve (TOCTOU), which
        # would otherwise let the temp file + rename land outside the vault.
        if resolve_within(root, path) != abs_path:
            raise RefError(f"{path} moved out of the vault root since it was resolved")
        lines[line_no - 1] = edited
        out = newline.join(lines) + (newline if had_trailing else "")
        _atomic_write(abs_path, out)
        written = True
    return original, edited, written
