"""Pure filtering, sorting and dashboard-integrity logic over parsed tasks.

This is the query brain: it operates only on lists of :class:`taskline.Task`
records and plain strings, with **no file or process I/O** (the loading lives in
``vaulttasks.py``), so every function here is deterministic and unit-testable.
``today`` is always passed in as a ``YYYY-MM-DD`` string rather than read from
the clock, for the same reason.

Three groups of helpers:

* **Dates / weeks** — resolve ``this-week`` / ``next-week`` / ``YYYY-Www`` /
  explicit ranges to ISO date bounds, and match a task's date field against a
  spec (``none`` / ``overdue`` / ``today`` / a week / a range).
* **Filtering & sorting** — :func:`query` applies the full filter set;
  :func:`sort_tasks` orders by one or more keys (``-`` prefix = descending),
  always sorting missing values last.
* **Dashboards** — :func:`dashboard_ids` pulls the ``🆔`` arrays out of a
  curated dashboard's ``filter by function [...]`` blocks, and
  :func:`check_dashboard` reports each referenced id as OK / MISSING / DONE /
  CANCELLED / MIGRATED / DUPLICATE / REPEAT so a re-planning edit can be verified.
"""

from __future__ import annotations

import datetime as _dt
import re
import string

import yaml

from ordo import taskline

# Prefer the libyaml-backed loader (several times faster — this runs once per
# note across the whole vault); fall back to the pure-Python loader, which has
# identical safe-loading semantics, when libyaml isn't built.
try:
    from yaml import CSafeLoader as _SafeLoader
except ImportError:
    from yaml import SafeLoader as _SafeLoader

# ---------------------------------------------------------------------------
# Dates and weeks
# ---------------------------------------------------------------------------

_ISO_WEEK_RE = re.compile(r"^(\d{4})-[Ww](\d{1,2})$")


def week_bounds(year: int, week: int) -> tuple[str, str]:
    """ISO (Mon..Sun) bounds of an ISO week, as ``YYYY-MM-DD`` strings."""
    monday = _dt.date.fromisocalendar(year, week, 1)
    sunday = _dt.date.fromisocalendar(year, week, 7)
    return monday.isoformat(), sunday.isoformat()


def resolve_week(spec: str, today: str) -> tuple[str, str]:
    """Resolve a week spec to ``(monday, sunday)`` ISO date strings.

    ``spec`` is ``"current"``/``"this-week"``, ``"next"``/``"next-week"``, or an
    ISO week label ``"YYYY-Www"``.
    """
    if spec in ("current", "this-week"):
        y, w, _ = _dt.date.fromisoformat(today).isocalendar()
        return week_bounds(y, w)
    if spec in ("next", "next-week"):
        y, w, _ = (_dt.date.fromisoformat(today) + _dt.timedelta(days=7)).isocalendar()
        return week_bounds(y, w)
    m = _ISO_WEEK_RE.match(spec)
    if m:
        return week_bounds(int(m.group(1)), int(m.group(2)))
    raise ValueError(f"not a week spec: {spec!r}")


def resolve_range(spec: str, today: str) -> tuple[str | None, str | None]:
    """Resolve a date-range spec to inclusive ``(lo, hi)`` ISO bounds.

    ``None`` on a side means open-ended. Accepts a week spec, a single date, or
    ``"<lo>:<hi>"`` (either side may be empty for an open range).
    """
    try:
        return resolve_week(spec, today)
    except ValueError:
        pass
    if ":" in spec:
        lo, _, hi = spec.partition(":")
        lo = lo.strip() or None
        hi = hi.strip() or None
        for side in (lo, hi):
            if side is not None and _valid_date(side) is None:
                raise ValueError(f"range bound must be a real YYYY-MM-DD date: {side!r}")
        if lo is not None and hi is not None and lo > hi:
            # A reversed range matches nothing; raise rather than exit 0 with
            # empty output, which is indistinguishable from a real no-match.
            raise ValueError(f"range start is after its end: {lo} > {hi}")
        return lo, hi
    if _valid_date(spec) is not None:
        return spec, spec
    raise ValueError(f"not a date range: {spec!r}")


def validate_date_spec(spec: str | None, today: str) -> None:
    """Raise ``ValueError`` if ``spec`` is not a recognised date filter."""
    if spec is None or spec in ("none", "any", "overdue", "today"):
        return
    resolve_range(spec, today)


def validate_week_spec(spec: str | None, today: str) -> None:
    """Raise ``ValueError`` if ``spec`` is not a recognised week filter."""
    if spec is not None:
        resolve_week(spec, today)


def match_date(value: str | None, spec: str, today: str) -> bool:
    """Test a task's date field (``value``, possibly ``None``) against ``spec``.

    Special specs: ``none`` (field absent), ``any`` (present), ``overdue``
    (before today), ``today``. Anything else is treated as a range via
    :func:`resolve_range` (week label, single date, or ``lo:hi``).
    """
    if spec == "none":
        return value is None
    if value is None:
        return False
    if spec == "any":
        return True
    if spec == "overdue":
        return value < today
    if spec == "today":
        return value == today
    lo, hi = resolve_range(spec, today)
    return (lo is None or value >= lo) and (hi is None or value <= hi)


# ---------------------------------------------------------------------------
# Note parsing — frontmatter + task-line scanning (pure; operate on note text)
# ---------------------------------------------------------------------------
#
# The loader (`vaulttasks.load_active`) reads each markdown note from disk and
# leans on these to (a) read its YAML frontmatter — for the ``#notasks`` exclusion
# and the ``created`` date — and (b) find its task lines. Keeping them here (pure,
# text-in/data-out) makes the scanning rules unit-testable without touching disk.

_EMBEDDED_DATE_RE = re.compile(taskline.DATE_PAT)
# A compact `YYYYMMDD` date, anchored to the start of the note name — the only
# place this form is a deliberate date stamp (`Misc/20251106-LLM Summary.md`).
# A bare 8-digit run elsewhere in a name is far more likely coincidental, so it
# is not treated as a date; the captured parts are validated before use.
_COMPACT_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})(?!\d)")
# A daily-note date stamp: an ISO date anchored to the start of the basename
# (`2026-06-14 Sun.md`). Anchored so a date *inside* a title — `Report on the
# 2026-06-14 outage.md` — is not mistaken for the note's created date.
_LEADING_DATE_RE = re.compile("^" + taskline.DATE_PAT + r"(?!\d)")
# Leading YAML frontmatter: from the opening `---` line to the first closing one.
_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---", re.DOTALL)
# A code-fence line: an optional blockquote prefix, then a run of >=3 backticks
# or tildes (group 1), then the rest (group 2 — an info string on the opener,
# which must be empty on a closer). Blockquote prefixes are stripped because the
# Tasks plugin (and taskline) treat blockquoted task lines as tasks, so a fenced
# example inside a blockquote must still be recognised as code.
_CODE_FENCE_RE = re.compile(r"^(?:[ \t]*>)*[ \t]*([`~]{3,})(.*)$")


def _valid_date(text: str | None) -> str | None:
    """Return ``text`` if it is a real ``YYYY-MM-DD`` calendar date, else ``None``."""
    if text and taskline.DATE_RE.match(text):
        try:
            _dt.date.fromisoformat(text)
        except ValueError:
            return None
        return text
    return None


def parse_frontmatter(text: str) -> dict:
    """Return a note's leading YAML frontmatter as a dict (``{}`` if absent/invalid).

    Only the leading ``---``-fenced block is parsed. Malformed YAML or a non-
    mapping document (e.g. a bare list) yields ``{}`` rather than raising, so one
    bad note never breaks a vault-wide load.
    """
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}
    try:
        data = yaml.load(m.group(1), Loader=_SafeLoader)
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def frontmatter_tags(meta: dict) -> list[str]:
    """Frontmatter ``tags`` (or ``tag``) as a list of bare strings (no leading ``#``).

    Accepts the YAML list form (``tags: ["#notasks"]``) and a scalar/space- or
    comma-separated string; anything else yields ``[]``. The leading ``#`` is
    stripped so membership checks work regardless of how the tag was written.
    """
    raw = meta.get("tags", meta.get("tag"))
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = re.split(r"[,\s]+", raw.strip())
    if not isinstance(raw, list):
        return []
    return [str(t).lstrip("#") for t in raw if t not in (None, "")]


def frontmatter_created(meta: dict) -> str | None:
    """The note's ``created`` frontmatter property as ``YYYY-MM-DD``, or ``None``.

    PyYAML decodes a bare ``created: 2026-06-14`` to a ``date`` and a datetime to
    a ``datetime``; a quoted/odd value stays a string and the leading
    ``YYYY-MM-DD`` is extracted. Absent/empty/unparseable yields ``None``.
    """
    val = meta.get("created")
    if val is None:
        return None
    if isinstance(val, _dt.datetime):
        return val.date().isoformat()
    if isinstance(val, _dt.date):
        return val.isoformat()
    m = _EMBEDDED_DATE_RE.search(str(val))
    return _valid_date(m.group(0)) if m else None


def created_from_filename(path: str | None) -> str | None:
    """Infer a created date from a date embedded in a path's basename, or ``None``.

    Matches the daily-note convention (``Daily/2026-06-14 Sun.md`` →
    ``2026-06-14``) as well as a compact ``YYYYMMDD`` prefix
    (``Misc/20251106-LLM Summary.md`` → ``2025-11-06``). Both forms must lead the
    basename — a date written elsewhere in a title is not a created stamp.
    Returns the date validated as a real calendar date, else ``None``.
    """
    if not path:
        return None
    base = path.rsplit("/", 1)[-1]
    m = _LEADING_DATE_RE.match(base)
    if m:
        return _valid_date(m.group(0))
    c = _COMPACT_DATE_RE.search(base)
    return _valid_date(f"{c.group(1)}-{c.group(2)}-{c.group(3)}") if c else None


# Why a hand-rolled scanner rather than a real Markdown parser: markdown-it-py
# (CommonMark, well maintained) was benchmarked as a drop-in and produced a
# byte-identical task set across every note in the vault — but it parses the whole
# vault in ~0.53 s vs ~0.011 s here, a ~48x slowdown that would erase the win of
# reading the files directly (the reason we stopped shelling out to Obsidian). The
# only construct this scanner can't see that markdown-it-py can is a task line
# inside an *indented* (4-space) code block — indistinguishable by heuristic from a
# nested list item, and absent from the vault. So the fast scanner is deliberate;
# revisit only if fenced/indented code examples start leaking into query results.
def iter_task_lines(text: str):
    """Yield ``(line_no, stripped_line)`` for each task line in a note's ``text``.

    ``line_no`` is 1-based over ``str.splitlines()`` so it matches the index
    :func:`vault.edit_task_line` uses to rewrite the line. The text is stripped
    of leading indentation and trailing whitespace, mirroring how the Obsidian
    CLI reported task text. Lines inside the leading YAML frontmatter and inside
    fenced code blocks (```` ``` ````/``~~~``) are skipped — the Tasks plugin
    ignores those, and skipping them keeps documentation examples out of the set.

    A fenced block is closed only by a same-character run at least as long as the
    one that opened it (CommonMark's rule), so an inner ```` ``` ```` does not
    prematurely end an outer ```` ```` ```` block and leak its contents.
    """
    return [(line_no, line.strip()) for line_no, line in iter_content_lines(text) if taskline.is_task_line(line)]


def iter_content_lines(text: str):
    """Yield ``(line_no, line)`` for each line outside frontmatter and code fences.

    The single scanner behind :func:`iter_task_lines` and :func:`iter_headings`,
    so both skip the same regions the Tasks plugin ignores. ``line_no`` is
    1-based over ``str.splitlines()``; lines are yielded unmodified. Fence
    delimiter lines themselves are not content.
    """
    in_frontmatter = False
    fence = None  # (char, length) of the open code fence, or None
    for line_no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if line_no == 1 and stripped == "---":
            in_frontmatter = True
            continue
        if in_frontmatter:
            if stripped == "---":
                in_frontmatter = False
            continue
        m = _CODE_FENCE_RE.match(line)
        if fence is None:
            if m:
                fence = (m.group(1)[0], len(m.group(1)))
            else:
                yield line_no, line
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1] and not m.group(2).strip():
            fence = None


# An ATX heading at the start of the line (the vault's style; an indented or
# quoted `#` is prose). Group 1 is the marker run (level), group 2 the text.
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")

# Headings of this level or deeper are *sections* a task can live under. Level 1
# is the note's title (`# Todo`), not a category, so a task above every `##` has
# no heading.
SECTION_MIN_LEVEL = 2


def iter_headings(text: str) -> list[tuple[int, int, str]]:
    """``(line_no, level, text)`` for each ATX heading, in note order.

    Skips frontmatter and fenced code blocks (:func:`iter_content_lines`), so a
    ``# comment`` inside a shell example is not read as a section.
    """
    out = []
    for line_no, line in iter_content_lines(text):
        m = HEADING_RE.match(line)
        if m:
            out.append((line_no, len(m.group(1)), m.group(2)))
    return out


def heading_for_line(headings: list[tuple[int, int, str]], line_no: int) -> str | None:
    """The section heading the line at ``line_no`` sits under, or ``None``.

    ``headings`` is :func:`iter_headings` output for the same text. The section
    is the nearest preceding heading of :data:`SECTION_MIN_LEVEL` or deeper; a
    level-1 heading starts a new title region, so it resets to ``None`` rather
    than leaking the previous section past it.
    """
    current = None
    for n, level, heading_text in headings:
        if n > line_no:
            break
        current = heading_text if level >= SECTION_MIN_LEVEL else None
    return current


def notes_below(lines: list[str], line_no: int) -> list[str]:
    """The lines indented under the task at 1-based ``line_no``, stripped.

    A task's notes are the lines that follow it with deeper indentation than
    its own (sub-bullets, continuation text, sub-tasks), up to the first blank
    line or line at the task's level. The Tasks plugin shows none of them, which
    makes them the place for remarks about a task that are not part of it.
    """

    def indent(line: str) -> int:
        return len(line) - len(line.lstrip())

    base = indent(lines[line_no - 1])
    notes = []
    for line in lines[line_no:]:
        if not line.strip() or indent(line) <= base:
            break
        notes.append(line.strip())
    return notes


# ---------------------------------------------------------------------------
# Filtering
# ---------------------------------------------------------------------------


# A task is "blocked" if explicitly tagged #blocked (the vault's convention for
# waiting-on-external-dependency) or if it declares an unresolved dependency on
# an existing open task.
def is_blocked(task: taskline.Task, dependency_index=None) -> bool:
    if "#blocked" in task.tags:
        return True
    if not task.depends or dependency_index is None:
        return False
    return any(any(taskline.is_open_status(t.status) for t in dependency_index.get(dep, [])) for dep in task.depends)


def _norm_priorities(priority) -> set[str]:
    if isinstance(priority, str):
        priority = [priority]
    return {p.lower() for p in priority}


# The Tasks-plugin standard status names, so `te status --to in-progress` sets `[/]`
# without memorising glyphs. A vault's custom names (e.g. important [!], migrated
# [>], journal [*], event [<]) are not baked in here; they load from its plugin
# data.json via ``vaulttasks.load_status_names`` and merge over these in
# ``vaulttasks.resolve_status_names``. In :func:`state_predicate` the type words
# below take precedence on a name clash (so `--state todo` matches the whole TODO
# type); in :func:`resolve_status_char` these concrete per-symbol names are used.
DEFAULT_STATUS_NAMES = {
    "todo": " ",
    "in-progress": "/",
    "done": "x",
    "cancelled": "-",
}

# State words resolved by Tasks-plugin status *type* (vault-independent): each maps
# a checkbox char to a bool. `open` is the actionable set (TODO + IN_PROGRESS), the
# complement of done/cancelled/non-task.
_STATE_TYPE_WORDS = {
    "open": taskline.is_open_status,
    "todo": lambda c: taskline.status_type(c) == "TODO",
    "in-progress": lambda c: taskline.status_type(c) == "IN_PROGRESS",
    "done": taskline.is_done_status,
    "cancelled": lambda c: taskline.status_type(c) == "CANCELLED",
    "non-task": lambda c: taskline.status_type(c) == "NON_TASK",
}


def state_predicate(states, symbol_names=None):
    """Build a ``fn(status_char) -> bool`` matching ANY of the given state tokens.

    Each token (case-insensitive for words) is one of: a status-*type* word
    (``open``/``todo``/``in-progress``/``done``/``cancelled``/``non-task``), a
    named status drawn from ``symbol_names`` (the vault's configured names, e.g.
    ``important``/``migrated``), or a literal single status character (``/``,
    ``!``, …). Type words win over names on a clash. Raises ``ValueError`` on an
    unknown token. ``symbol_names`` maps a slugified status name to its symbol and
    defaults to the standard :data:`DEFAULT_STATUS_NAMES`.

    The returned predicate reads ``taskline.status_type`` lazily, so configure the
    vault's status types (``vaulttasks.configure_taskline_statuses``) before using
    it if the defaults don't match.
    """
    names = DEFAULT_STATUS_NAMES if symbol_names is None else symbol_names
    checks = []
    for raw in states:
        token = raw.strip().lower()
        if token in _STATE_TYPE_WORDS:
            checks.append(_STATE_TYPE_WORDS[token])
        elif token in names:
            checks.append(lambda c, sym=names[token]: c == sym)
        elif len(raw) == 1:  # a literal status char (case preserved, e.g. x/X)
            checks.append(lambda c, ch=raw: c == ch)
        else:
            known = ", ".join(sorted(set(_STATE_TYPE_WORDS) | set(names)))
            raise ValueError(f"unknown status state: {raw!r} (expected one of {known}, or a single status char)")
    return lambda c: any(chk(c) for chk in checks)


def resolve_status_char(token: str, symbol_names=None) -> str:
    """Resolve a status token to the single checkbox char used to *set* a status.

    ``token`` is either a literal single character (returned unchanged, so
    ``te status --to /`` still works) or a status name (``in-progress``, ``done``,
    or a vault-configured name like ``important``) looked up in ``symbol_names``
    (defaults to the standard :data:`DEFAULT_STATUS_NAMES`). Unlike
    :func:`state_predicate` this must yield
    exactly one symbol, so only the concrete per-symbol names resolve — a type
    category spanning several symbols is not a valid name here. Raises
    ``ValueError`` on an unknown name.
    """
    if len(token) == 1:
        return token
    names = DEFAULT_STATUS_NAMES if symbol_names is None else symbol_names
    slug = token.strip().lower()
    if slug in names:
        return names[slug]
    known = ", ".join(sorted(names))
    raise ValueError(f"unknown status name: {token!r} (expected one of {known}, or a single status char)")


def query(
    tasks,
    *,
    today: str,
    done: bool | None = None,
    state_match=None,
    project=None,
    tags=(),
    priority=None,
    min_priority: str | None = None,
    effort=None,
    recurring: bool | None = None,
    blocked: bool | None = None,
    has_id: bool | None = None,
    scheduled: str | None = None,
    due: str | None = None,
    start: str | None = None,
    week: str | None = None,
    unscheduled: bool = False,
    hide_future_start: bool = False,
    grep: str | None = None,
    path: str | None = None,
    exclude_ids=(),
    dependency_index=None,
):
    """Return the subset of ``tasks`` matching every supplied criterion.

    ``None`` arguments are ignored. ``state_match`` is a ``fn(status_char)->bool``
    (see :func:`state_predicate`) keeping only tasks whose checkbox status matches.
    ``project``/``effort`` match the bare value
    (``"alpha"``, ``"t2"``). ``tags`` is an iterable that must *all* be present.
    ``priority`` is a name or iterable of names; ``min_priority`` is a single
    name and keeps tasks at least that urgent. ``scheduled``/``due``/``start``
    are date specs (see :func:`match_date`). ``week`` keeps tasks whose
    scheduled *or* due *or* start date falls in that week; ``unscheduled`` keeps
    tasks with neither a scheduled nor a due date. ``hide_future_start`` drops
    tasks whose ``🛫`` start date is after ``today`` (not yet startable — mirrors
    the weekly plan's ``starts on or before today`` gate); a task with no start
    date is always kept. ``grep`` is a case-insensitive substring matched against
    the raw line. ``path`` is a substring of the task's vault-relative file path
    (the plugin's ``path includes``). ``exclude_ids`` drops tasks by id.
    """
    project = project.removeprefix("#p/") if isinstance(project, str) else project
    effort = effort.lstrip("#") if isinstance(effort, str) else effort
    want_tags = [taskline.normalize_tag(t) for t in tags]
    prio_set = _norm_priorities(priority) if priority is not None else None
    min_rank = taskline.PRIORITY_RANK.get(min_priority.lower()) if min_priority else None
    if min_priority and min_rank is None:
        raise ValueError(f"unknown priority: {min_priority!r}")
    exclude = set(exclude_ids)
    needle = grep.casefold() if grep else None

    out = []
    for t in tasks:
        if done is not None and t.done != done:
            continue
        if state_match is not None and not state_match(t.status):
            continue
        if project is not None and t.project != project:
            continue
        if effort is not None and t.effort != effort:
            continue
        if want_tags and not all(tag in t.tags for tag in want_tags):
            continue
        if prio_set is not None and t.priority not in prio_set:
            continue
        if min_rank is not None and t.priority_rank < min_rank:
            continue
        if recurring is not None and t.recurring != recurring:
            continue
        if blocked is not None and is_blocked(t, dependency_index) != blocked:
            continue
        if has_id is not None and (t.id is not None) != has_id:
            continue
        if scheduled is not None and not match_date(t.scheduled, scheduled, today):
            continue
        if due is not None and not match_date(t.due, due, today):
            continue
        if start is not None and not match_date(t.start, start, today):
            continue
        if week is not None and not (
            match_date(t.scheduled, week, today) or match_date(t.due, week, today) or match_date(t.start, week, today)
        ):
            continue
        if unscheduled and (t.scheduled is not None or t.due is not None):
            continue
        if hide_future_start and t.start is not None and t.start > today:
            continue
        if needle is not None and needle not in t.raw.casefold():
            continue
        if path is not None and path not in (t.file or ""):
            continue
        if exclude and t.id in exclude:
            continue
        out.append(t)
    return out


# ---------------------------------------------------------------------------
# Sorting
# ---------------------------------------------------------------------------


def _casefold(value):
    """Case-fold a string sort value, leaving ``None`` (so it still sorts last).

    ``str.casefold`` (not ``lower``) is the Unicode-correct fold for the
    accented content this vault holds (``#santé``, German ``ß``)."""
    return value.casefold() if isinstance(value, str) else value


# Date keys are ISO strings (case-irrelevant); the user-facing text keys are
# case-folded so e.g. a project `Zoo` doesn't sort before `apple`.
_SORT_VALUE = {
    "priority": lambda t: t.priority_rank or None,  # 0 (unset) sorts last
    "due": lambda t: t.due,
    "scheduled": lambda t: t.scheduled,
    "start": lambda t: t.start,
    "created": lambda t: t.created,
    "cancelled": lambda t: t.cancelled,
    "project": lambda t: _casefold(t.project),
    "effort": lambda t: _casefold(t.effort),
    "file": lambda t: _casefold(t.file),
    "line": lambda t: t.line,
    "description": lambda t: _casefold(t.description),
    "id": lambda t: _casefold(t.id),
}


def sort_tasks(tasks, keys):
    """Stable multi-key sort. Each key is a field name, ``-`` prefix = descending.

    Recognised keys are those in :data:`_SORT_VALUE`. Tasks whose value for a key
    is missing always sort last, regardless of direction. Later keys are less
    significant (applied via successive stable sorts, least-significant first).
    """
    result = list(tasks)
    for key in reversed(list(keys)):
        desc = key.startswith("-")
        name = key[1:] if desc else key
        if name not in _SORT_VALUE:
            raise ValueError(f"unknown sort key: {name!r}")
        getter = _SORT_VALUE[name]
        present = [t for t in result if getter(t) is not None]
        absent = [t for t in result if getter(t) is None]
        present.sort(key=getter, reverse=desc)
        result = present + absent
    return result


# ---------------------------------------------------------------------------
# Dashboards
# ---------------------------------------------------------------------------

# `['a','b'].includes(task.id)` (filter) and `[...].indexOf(task.id)` (sort) hold
# the same ids; prefer the `includes` arrays so we don't double-count.
_INCLUDES_RE = re.compile(r"\[([^\]]*)\]\s*\.\s*includes\s*\(\s*task\.id\s*\)")
_INDEXOF_RE = re.compile(r"\[([^\]]*)\]\s*\.\s*indexOf\s*\(\s*task\.id\s*\)")
_ID_TOKEN_RE = re.compile(r"['\"]([" + taskline.ID_CHARS + r"]+)['\"]")
# A dashboard section is one fenced ```tasks``` code block. Anchor on the
# `tasks` info-string so an unrelated fenced block (a ```python snippet, a quoted
# doc example) that happens to contain `.includes(task.id)` isn't harvested as a
# real reference.
_TASKS_BLOCK_RE = re.compile(r"```tasks\b.*?```", re.DOTALL)


def dashboard_ids(text: str) -> list[str]:
    """Ordered list of task ids referenced by a dashboard's ``🆔`` arrays.

    Decision is **per section** (one ```` ```tasks ```` block): prefer that
    block's ``[...].includes(task.id)`` array, falling back to its ``.indexOf``
    sort array if it has no filter — so a section carrying only a sort array is
    still counted. Order follows the file; intra-dashboard duplicates are
    preserved so :func:`check_dashboard` can flag them.
    """
    ids: list[str] = []
    # Fall back to treating the whole text as one block (tests/callers may pass a
    # bare filter expression with no code fence).
    for block in _TASKS_BLOCK_RE.findall(text) or [text]:
        arrays = _INCLUDES_RE.findall(block) or _INDEXOF_RE.findall(block)
        for arr in arrays:
            ids.extend(_ID_TOKEN_RE.findall(arr))
    return ids


def index_by_id(tasks) -> dict[str, list[taskline.Task]]:
    """Group tasks by their ``🆔`` id (tasks without an id are skipped)."""
    by_id: dict[str, list[taskline.Task]] = {}
    for t in tasks:
        if t.id:
            by_id.setdefault(t.id, []).append(t)
    return by_id


ID_ALPHABET = string.ascii_lowercase + string.digits
ID_LENGTH = 6


def new_id(tasks, rng) -> str:
    """A fresh ``🆔`` that no task in ``tasks`` carries.

    Lowercase letters and digits only: a subset of the Tasks plugin's id
    alphabet that never needs quoting in a shell or a dashboard array. ``rng``
    supplies ``choice`` (``secrets`` in the CLI, a seeded ``random.Random`` in
    tests).
    """
    taken = index_by_id(tasks)
    while True:
        candidate = "".join(rng.choice(ID_ALPHABET) for _ in range(ID_LENGTH))
        if candidate not in taken:
            return candidate


def duplicate_ids(tasks) -> dict[str, list[taskline.Task]]:
    """Ids carried by more than one task — these break id-based references."""
    return {i: ts for i, ts in index_by_id(tasks).items() if len(ts) > 1}


def status_label(status: str) -> str:
    """Dashboard-facing label for a resolved task's checkbox ``status``.

    ``>`` (a superseded/migrated duplicate) is reported as ``MIGRATED`` even
    though its status *type* is ``CANCELLED``, so the dashboard audit can tell a
    deliberate migration apart from a plain cancellation. A ``DONE`` /
    ``CANCELLED`` / ``NON_TASK`` type returns its type name; anything still live
    (TODO/IN_PROGRESS) is ``OK``.
    """
    if status == ">":
        return "MIGRATED"
    typ = taskline.status_type(status)
    if typ in {"DONE", "CANCELLED", "NON_TASK"}:
        return typ
    return "OK"


def check_dashboard(text: str, tasks) -> list[dict]:
    """Verify every id a dashboard references against the vault's tasks.

    ``tasks`` should be *all* tasks (todo + done/cancelled) so completed ones can
    be told apart from missing ones. Returns one record per dashboard reference,
    in file order, each ``{"id", "status", "task"}`` where ``status`` is:

    * ``DUPLICATE`` — the id is carried by more than one task in the vault, so
      it can't be resolved unambiguously (``task`` is ``None``); a real break;
    * ``REPEAT`` — the dashboard references this id again (it already appeared
      in an earlier section); informational, not a break, since the same task
      legitimately shows in several views (``task`` is ``None``);
    * ``MISSING`` — no task in the vault has this id;
    * ``DONE`` / ``CANCELLED`` / ``MIGRATED`` — the task exists but is no longer
      live (a stale reference to clean up);
    * ``OK`` — exactly one live task carries the id.
    """
    by_id = index_by_id(tasks)
    seen: set[str] = set()
    results: list[dict] = []
    for ref in dashboard_ids(text):
        if ref in seen:
            results.append({"id": ref, "status": "REPEAT", "task": None})
            continue
        seen.add(ref)
        matches = by_id.get(ref, [])
        if not matches:
            results.append({"id": ref, "status": "MISSING", "task": None})
        elif len(matches) > 1:
            results.append({"id": ref, "status": "DUPLICATE", "task": None})
        else:
            task = matches[0]
            label = status_label(task.status)
            results.append({"id": ref, "status": label, "task": task})
    return results
