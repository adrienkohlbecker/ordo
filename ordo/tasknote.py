"""Pure placement edits over a whole note's lines: put a task under a heading.

Where :mod:`taskline` edits one task line in place, this module decides *where*
a task line lives in its note: appended at the end of a ``##`` section, or in
the region above every section (the note's title and preamble). No file or
process I/O — functions take the note's lines (``str.splitlines()``) and return
new lines, so they are fully unit-testable; ``ordo.vault`` does the read and
atomic write.

Sections are ATX headings of level 2 or deeper (``taskquery.SECTION_MIN_LEVEL``),
matched by their exact text; a ``#`` level-1 heading is the note's title, not a
section. A task is placed at the end of a section's *direct* block — before any
deeper subsection — and a new task block always keeps one blank line between
itself and adjacent prose or headings, matching how the vault's TODO lists are
laid out.
"""

from __future__ import annotations

from collections.abc import Sequence

from ordo import taskline, taskquery


class PlacementError(ValueError):
    """Raised for an unknown or ambiguous heading, or an unplaceable target."""


def _headings(lines: Sequence[str]) -> list[tuple[int, int, str]]:
    return taskquery.iter_headings("\n".join(lines))


def _sections(lines: Sequence[str]) -> list[tuple[int, int, str]]:
    return [h for h in _headings(lines) if h[1] >= taskquery.SECTION_MIN_LEVEL]


def find_section(lines: Sequence[str], heading: str) -> int:
    """The 1-based line of the unique section heading with text ``heading``.

    Raises :class:`PlacementError` when the heading is missing (the message
    lists the sections that do exist, so a caller's typo is self-correcting)
    or appears more than once (placement would be ambiguous).
    """
    matches = [n for n, _, text in _sections(lines) if text == heading]
    if not matches:
        names = ", ".join(repr(text) for _, _, text in _sections(lines))
        raise PlacementError(f"no section heading {heading!r} (sections: {names or 'none'})")
    if len(matches) > 1:
        raise PlacementError(f"section heading {heading!r} appears more than once")
    return matches[0]


def _region(lines: Sequence[str], heading: str | None) -> tuple[int, int]:
    """1-based inclusive line bounds of the target region for ``heading``.

    ``None`` is the no-section region: everything above the first section
    heading. A section's region is its *direct* block — it ends at the next
    heading of any level, so an appended task lands before any subsection.
    """
    if heading is None:
        sections = _sections(lines)
        return 1, (sections[0][0] - 1) if sections else len(lines)
    line_no = find_section(lines, heading)
    following = next((n for n, _, _ in _headings(lines) if n > line_no), None)
    return line_no, (following - 1) if following else len(lines)


def _anchor(lines: Sequence[str], lo: int, hi: int) -> int:
    """The 1-based line to insert after: the region's last non-blank line, 0 for none."""
    return next((i for i in range(hi, lo - 1, -1) if i >= 1 and lines[i - 1].strip()), 0)


def _insert_blocks(lines: list[str], blocks: list[list[str]], heading: str | None) -> tuple[list[str], list[int]]:
    """Insert ``blocks`` (each a task line plus its note lines) at the end of
    the ``heading`` region, keeping one blank line between the inserted run and
    an adjacent non-list line (prose, a heading) on either side.

    Returns the new lines and the 1-based position of each block's first line.
    """
    lo, hi = _region(lines, heading)
    anchor = _anchor(lines, lo, hi)
    splice: list[str] = []
    if anchor > 0:
        prev = lines[anchor - 1].lstrip()
        if not taskline.is_task_line(lines[anchor - 1]) and not prev.startswith(("- ", "* ", "+ ")):
            splice.append("")
    positions = []
    for block in blocks:
        positions.append(anchor + len(splice) + 1)
        splice.extend(block)
    # anchor is the last non-blank line of the region, so the first line after
    # it is blank, a heading, or past EOF — only a heading needs separating.
    if anchor < len(lines) and lines[anchor].strip():
        splice.append("")
    return lines[:anchor] + splice + lines[anchor:], positions


def _ensure_section(lines: Sequence[str], heading: str | None, create: bool) -> list[str]:
    """Return ``lines`` with the target section present, creating a ``##`` one
    at the end of the note when ``create`` is set and it is missing."""
    out = list(lines)
    if heading is None or not create or any(text == heading for _, _, text in _sections(lines)):
        return out
    if out and out[-1].strip():
        out.append("")
    out.append(f"## {heading}")
    return out


def _check_placeable(lines: Sequence[str], line_no: int) -> None:
    if not 1 <= line_no <= len(lines):
        raise PlacementError(f"no line {line_no} ({len(lines)} lines)")
    line = lines[line_no - 1]
    if not taskline.is_task_line(line):
        raise PlacementError(f"line {line_no} is not a task line:\n  {line}")
    if line != line.lstrip() or line.startswith(">"):
        # An indented task is someone's sub-task and a quoted one is prose
        # context; tearing either out of its surroundings would change meaning.
        raise PlacementError(f"line {line_no} is an indented or quoted task; move its top-level parent instead")


def add_task(lines: Sequence[str], task_line: str, *, heading: str | None = None, create: bool = False):
    """Insert the new ``task_line`` at the end of the ``heading`` section (or of
    the region above every section when ``None``).

    Returns ``(new_lines, line_no)`` — the note's new lines and the 1-based line
    the task landed on. ``create`` appends a missing ``## heading`` at the end
    of the note first. Raises :class:`PlacementError` for a missing/ambiguous
    heading or a ``task_line`` that is not a plain top-level task line.
    """
    if not taskline.is_task_line(task_line) or task_line != task_line.strip():
        raise PlacementError(f"not a top-level task line: {task_line!r}")
    out = _ensure_section(list(lines), heading, create)
    out, positions = _insert_blocks(out, [[task_line]], heading)
    return out, positions[0]


def move_tasks(lines: Sequence[str], line_nos: list[int], *, heading: str | None = None, create: bool = False):
    """Move the tasks at 1-based ``line_nos`` — each with the note lines
    indented under it — to the end of the ``heading`` section (``None`` = above
    every section), keeping their relative order.

    Returns ``(new_lines, moves)`` where ``moves`` maps each requested line to
    its new 1-based line, or to ``None`` when the task already sits under the
    target heading (left untouched). Raises :class:`PlacementError` for a
    missing/ambiguous heading or a target that is not a plain top-level task.
    """
    out = list(lines)
    for n in line_nos:
        _check_placeable(out, n)
    if heading is not None and not (create and not any(t == heading for _, _, t in _sections(out))):
        find_section(out, heading)  # fail on a missing/duplicate heading before touching anything

    headings = _headings(out)
    moves: dict[int, int | None] = {}
    moving = []
    for n in sorted(set(line_nos)):
        if taskquery.heading_for_line(headings, n) == heading:
            moves[n] = None
        else:
            notes = len(taskquery.notes_below(out, n))
            moving.append((n, out[n - 1 : n + notes]))
    if not moving:
        return out, moves

    out = _ensure_section(out, heading, create)
    for n, block in reversed(moving):
        start = n - 1
        del out[start : start + len(block)]
        # Collapse the seam the removal leaves: a doubled blank line mid-note,
        # or a dangling one at the start or end of the note.
        if start > 0 and not out[start - 1].strip() and (start == len(out) or not out[start].strip()):
            del out[start - 1]
        elif start == 0 and start < len(out) and not out[start].strip():
            del out[start]

    out, positions = _insert_blocks(out, [block for _, block in moving], heading)
    moves.update({n: pos for (n, _), pos in zip(moving, positions, strict=True)})
    return out, moves
