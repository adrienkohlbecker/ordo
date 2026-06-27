"""Safe read-modify-write of a single task line in a vault file.

Used by the ``te`` (task-edit) CLI. Resolves a task ref
(``<vault-path>:<line>``), validates the target really is a task line, applies
a transform to just that line, and writes back preserving the file's newline
style and trailing newline.
"""

from __future__ import annotations

import contextlib
import errno
import os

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


def _open_dir_nofollow(root: str, relpath: str) -> tuple[int, str]:
    """Open ``relpath``'s parent directory by walking down from ``root``, refusing
    a symlink at every component, and return ``(dir_fd, name)``.

    The vault root is trusted (it comes from config, not the untrusted ref), so it
    is opened by name; every component *below* it is opened
    ``O_NOFOLLOW | O_DIRECTORY`` relative to its parent's fd. The returned fd thus
    pins the real parent-directory inode: a parent swapped to a symlink after this
    walk cannot redirect a later ``openat``/``renameat`` outside the vault, which
    is what closes the TOCTOU window between resolution and the write.

    The caller owns ``dir_fd`` and must close it. Raises :class:`RefError` if a
    component is a symlink (untrusted refs may not traverse them).
    """
    parts = [p for p in relpath.split(os.sep) if p not in ("", os.curdir)]
    if not parts or os.pardir in parts:
        raise RefError(f"bad vault path: {relpath!r}")
    *dirs, name = parts
    dir_fd = os.open(os.path.realpath(root), os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in dirs:
            try:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise RefError(f"{relpath!r} traverses a symlink — refusing to edit through it") from exc
                raise
            os.close(dir_fd)
            dir_fd = nxt
    except BaseException:
        os.close(dir_fd)
        raise
    return dir_fd, name


def _atomic_write_at(dir_fd: int, name: str, text: str, mode: int) -> None:
    """Atomically replace ``name`` within the directory held open as ``dir_fd``.

    Every step resolves ``name`` relative to ``dir_fd`` (``openat``/``renameat``)
    rather than re-walking a path string, so a parent component swapped to a
    symlink after ``dir_fd`` was opened cannot redirect the write outside the
    vault — and ``os.replace`` onto the name (never *through* it) means a final
    component swapped to a symlink is overwritten, not followed.

    ``os.replace`` is atomic within one directory, so a reader always sees either
    the old or the new content, never a partial one. The temp file is fsynced
    before the rename and the directory afterwards, so a crash leaves the note
    holding fully one version rather than a truncated or empty file. ``mode`` (the
    original file's permission bits) is applied to the replacement.
    """
    tmp = ".vault-" + os.urandom(8).hex() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            os.fchmod(fh.fileno(), mode)
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        os.fsync(dir_fd)
    except BaseException:
        # Best-effort cleanup; a successful os.replace already consumed the temp
        # file, so its absence here is expected and benign.
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=dir_fd)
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

    The read and the write share one pinned parent-directory fd
    (:func:`_open_dir_nofollow`), so the path is walked once and a parent or final
    component swapped to a symlink afterwards cannot redirect the I/O outside the
    vault. Editing through any symlink is refused (:class:`RefError`).
    """
    path, line_no = split_ref(ref)
    resolve_within(root, path)  # reject ../ and absolute refs with a clear message

    dir_fd, name = _open_dir_nofollow(root, path)
    try:
        try:
            read_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise RefError(f"{path} is a symlink — refusing to edit through it") from exc
            raise
        with os.fdopen(read_fd, encoding="utf-8") as fh:
            content = fh.read()
            mode = os.fstat(fh.fileno()).st_mode & 0o777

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
            lines[line_no - 1] = edited
            out = newline.join(lines) + (newline if had_trailing else "")
            _atomic_write_at(dir_fd, name, out, mode)
            written = True
    finally:
        os.close(dir_fd)
    return original, edited, written
