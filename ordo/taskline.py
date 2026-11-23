"""Pure, side-effect-free editing of a single Tasks-plugin markdown line.

Everything here operates on one task line (no trailing newline) and returns a
new string — no file or process I/O — so it is fully unit-testable. The CLI
wrapper in ``ordo.cli.edit`` (with file I/O in ``ordo.vault``) handles argument
parsing and calls :func:`apply_edits`.

Task metadata is encoded as Obsidian Tasks "emoji format" signifiers:

    priority  🔺 highest  ⏫ high  🔼 medium  🔽 low  ⏬ lowest
    🆔 id   ⛔ depends-on (comma-separated ids)   🔁 recurrence (rule text)
    🛫 start   ⏳ scheduled   📅 due   ➕ created   ✅ done   ❌ cancelled
    (all dates as YYYY-MM-DD)   🏁 on-completion (delete | keep)

Tags are ``#word`` tokens that live with the description. A trailing block
reference (`` ^id``) is always kept at the very end of the line. The ``✅``
done date is owned by the completion logic (:func:`apply_completion`), not
:func:`apply_edits`.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field

_QUOTE_PREFIX = r"(?:[ \t]*> ?)*[ \t]*"
_LIST_MARKER = r"(?:[-*+]|\d+[.)])"
TASK_LINE_RE = re.compile(r"^" + _QUOTE_PREFIX + _LIST_MARKER + r" \[.\] ")
DATE_PAT = r"\d{4}-\d{2}-\d{2}"
DATE_RE = re.compile("^" + DATE_PAT + "$")
_OPT_VS = "\ufe0f?"

# Priority levels, ordered most → least urgent. This single declaration is the
# source of truth; the name→emoji map, emoji→name reverse, and sortable rank are
# all derived from it so they can never drift out of sync.
_PRIORITY_LEVELS = (
    ("highest", "🔺"),
    ("high", "⏫"),
    ("medium", "🔼"),
    ("low", "🔽"),
    ("lowest", "⏬"),
)
PRIORITY = dict(_PRIORITY_LEVELS)
PRIORITY_EMOJI = "".join(PRIORITY.values())
PRIORITY_RE = re.compile(r"\s*[" + PRIORITY_EMOJI + r"]" + _OPT_VS)
# Reverse map (emoji -> name) and a sortable rank (higher = more urgent; 0 = unset).
PRIORITY_BY_EMOJI = {emoji: name for name, emoji in _PRIORITY_LEVELS}
PRIORITY_RANK = {name: rank for rank, (name, _) in enumerate(reversed(_PRIORITY_LEVELS), 1)}

# Date-valued signifiers (date as YYYY-MM-DD). ``done`` (✅) is managed by
# apply_completion, so it is intentionally not in this edit map.
DATE_EMOJI = {
    "start": "🛫",
    "scheduled": "⏳",
    "due": "📅",
    "created": "➕",
    "cancelled": "❌",
}
# The Tasks plugin also accepts ⌛ for the scheduled date; we read both but only
# ever emit the canonical ⏳.
SCHEDULED_ALT_EMOJI = "⌛"
DONE_DATE_EMOJI = "✅"
RECURRENCE_EMOJI = "🔁"
ID_EMOJI = "🆔"
DEPENDS_EMOJI = "⛔"
ON_COMPLETION_EMOJI = "🏁"

ON_COMPLETION_VALUES = {"delete", "keep"}
# The 🆔 / dependency-id alphabet — one definition every id pattern is built from.
# Keep the literal '-' last in any char class so it isn't read as a range.
ID_CHARS = "A-Za-z0-9_-"
ID_RE = re.compile(r"^[" + ID_CHARS + r"]+$")  # ids and dependency references

# A trailing `` ^id`` block reference. Obsidian permits the same id alphabet as
# 🆔/depends (including ``_``), so build it from ID_CHARS rather than a narrower
# hand-written class that would leave ``^foo_bar`` glued to the description.
BLOCK_REF_RE = re.compile(r"(\s+\^[" + ID_CHARS + r"]+)\s*$")

# The ``#tag`` alphabet (project ``#p/x``, effort ``#t2``, ``#blocked``, …). One
# definition shared by :data:`TAG_RE` and the trailing-metadata-run token below,
# so a tag interleaved with signifiers is still recognised as metadata. ``\w``
# (Unicode by default for str patterns) keeps accented tags — ``#santé``,
# ``#priorité`` — which the Tasks plugin allows and this French vault uses.
_TAG_CHARS = r"\w/-"

# Characters of every signifier emoji — used both to find where the description
# ends (insert tags before it) and to bound a recurrence rule, which runs until
# the next signifier.
_SIGNIFIER_CHARS = PRIORITY_EMOJI + "🔁🛫⏳⌛📅➕✅❌🆔⛔🏁"
SIGNIFIER_RE = re.compile(r"[" + _SIGNIFIER_CHARS + r"]")

_ID_PAT = r"[" + ID_CHARS + r"]+"
_DEPENDS_PAT = r"[," + ID_CHARS + r"]+"
# A recurrence rule runs until the next signifier. It may contain spaces but
# must not swallow the whitespace before the following token, so it ends on a
# non-space, non-signifier character.
_RECURRENCE_PAT = r"[^" + _SIGNIFIER_CHARS + r"\^]*[^" + _SIGNIFIER_CHARS + r"\^\s]"

# The trailing metadata region is a whitespace-separated run of these tokens.
# Used to locate where the description ends: a signifier only starts the metadata
# region if the rest of the line parses as a pure run of these (so a signifier
# emoji written inside the description text is left in the description, not
# mistaken for a priority/date/etc.). A *valued* signifier (date, id, depends,
# on-completion) only counts when followed by a valid value; bare priority emoji
# stand alone; 🔁 consumes free text up to the next signifier. A ``#tag`` is also
# accepted so a tag written between signifiers (e.g. ``🛫 2026-02-19 #p/x ⏫``)
# doesn't break the run and silently drop the surrounding dates.
_META_TOKEN_RES = (
    re.compile(r"[" + PRIORITY_EMOJI + r"]" + _OPT_VS),
    re.compile(r"[🛫⏳⌛📅➕✅❌]" + _OPT_VS + r"\s+" + DATE_PAT),
    re.compile(re.escape(ID_EMOJI) + _OPT_VS + r"\s+" + _ID_PAT),
    re.compile(re.escape(DEPENDS_EMOJI) + _OPT_VS + r"\s+" + _DEPENDS_PAT),
    re.compile(re.escape(ON_COMPLETION_EMOJI) + _OPT_VS + r"\s+\S+"),
    re.compile(re.escape(RECURRENCE_EMOJI) + _OPT_VS + r"\s+" + _RECURRENCE_PAT),
    re.compile(r"#[" + _TAG_CHARS + r"]+"),
)


def _is_metadata_run(s: str) -> bool:
    """True if ``s`` is entirely a whitespace-separated run of signifier tokens."""
    pos = 0
    while pos < len(s):
        if s[pos].isspace():
            pos += 1
            continue
        for tok in _META_TOKEN_RES:
            m = tok.match(s, pos)
            if m and m.end() > pos:
                pos = m.end()
                break
        else:
            return False
    return True


def metadata_start(content: str) -> int | None:
    """Index where the trailing metadata run begins in ``content``, else ``None``.

    A signifier counts as metadata only when it sits at a whitespace/start
    boundary *and* the remainder of the line parses as a pure run of signifier
    tokens (:func:`_is_metadata_run`).
    """
    for m in SIGNIFIER_RE.finditer(content):
        i = m.start()
        if (i == 0 or content[i - 1].isspace()) and _is_metadata_run(content[i:]):
            return i
    return None


def _split_checkbox(body: str) -> tuple[str, str]:
    """Split ``body`` into its ``- [.] `` checkbox prefix and the content after."""
    m = STATUS_RE.match(body)
    return (body[: m.end()], body[m.end() :]) if m else ("", body)


def _normalize_spacing(body: str) -> str:
    """Tidy spacing a setter may have left behind, without touching description text.

    Collapses runs of 2+ spaces only in the trailing *metadata* region (where
    removing a signifier can leave a gap) and normalises the description→metadata
    seam to a single space, but preserves intentional internal spacing in the
    description (e.g. a Markdown hard line-break or deliberate double space).
    """
    prefix, content = _split_checkbox(body)
    start = metadata_start(content)
    if start is None:
        return (prefix + content).rstrip()
    desc = content[:start].rstrip()
    meta = re.sub(r"[ \t]{2,}", " ", content[start:])
    joined = f"{desc} {meta}" if desc else meta
    return (prefix + joined).rstrip()


# The checkbox of a task line: ``- [`` <char> ``] ``.
STATUS_RE = re.compile(r"^(" + _QUOTE_PREFIX + _LIST_MARKER + r" \[)(.)(\] )")
# The Tasks-plugin standard statuses (a fresh install): Todo, In Progress, Done,
# Cancelled — plus the universal uppercase done glyph [X]. A vault's *custom*
# statuses (e.g. important [!], migrated [>], journal [*]) are not baked in here;
# they load from its plugin data.json via :func:`configure_status_types`
# (wired by ``vaulttasks.configure_taskline_statuses``).
DEFAULT_STATUS_TYPES = {
    " ": "TODO",
    "/": "IN_PROGRESS",
    "x": "DONE",
    "X": "DONE",
    "-": "CANCELLED",
}
_STATUS_TYPES = dict(DEFAULT_STATUS_TYPES)


def configure_status_types(mapping: dict[str, str] | None = None) -> None:
    """Configure checkbox status semantics from the Tasks plugin settings."""
    global _STATUS_TYPES
    _STATUS_TYPES = dict(DEFAULT_STATUS_TYPES)
    if mapping:
        _STATUS_TYPES.update(mapping)
        # Preserve the plugin's common uppercase done variant when only `x` is
        # configured, matching the historical parser behavior.
        if "x" in _STATUS_TYPES and "X" not in mapping:
            _STATUS_TYPES["X"] = _STATUS_TYPES["x"]


def status_type(char: str) -> str:
    """The Tasks status *type* for a checkbox char (an unknown char is TODO).

    Reads the configured map (:func:`configure_status_types`), falling back to
    :data:`DEFAULT_STATUS_TYPES`. An unrecognised symbol is treated as ``TODO``
    so a custom checkbox the plugin config doesn't define still counts as open
    rather than silently vanishing from the actionable set.
    """
    return _STATUS_TYPES.get(char, "TODO")


def is_done_status(char: str) -> bool:
    return status_type(char) == "DONE"


def is_open_status(char: str) -> bool:
    return status_type(char) not in {"DONE", "CANCELLED", "NON_TASK"}


# A ``#tag`` token (project ``#p/x``, effort ``#t2``, ``#blocked``, …). Tags
# live with the description; emoji signifiers never match this pattern.
TAG_RE = re.compile(r"(?<!\S)(#[" + _TAG_CHARS + r"]+)")
# Effort tags this vault uses, #t0..#t3 (light → heavy). One declaration drives
# both the parser (EFFORT_RE) and the `tq --effort` choices (EFFORT_LEVELS), so
# the CLI can never accept a level the parser won't produce — and a stray #t4..#t9
# stays an ordinary tag rather than a phantom effort value.
_EFFORT_DIGITS = "0123"
EFFORT_RE = re.compile(r"^#t[" + _EFFORT_DIGITS + r"]$")
EFFORT_LEVELS = tuple(f"t{d}" for d in _EFFORT_DIGITS)


class TaskLineError(ValueError):
    """Raised for invalid edit input (bad tag, bad date, unknown priority)."""


class RecurringCompletionError(TaskLineError):
    """Raised when the completion status of a 🔁 recurring task would change.

    We do not implement recurrence (rolling a task to its next occurrence), so
    rather than silently break a recurring task we refuse and point the user at
    the Obsidian UI, which does it correctly.
    """


def is_task_line(text: str) -> bool:
    return bool(TASK_LINE_RE.match(text))


def normalize_tag(tag: str) -> str:
    tag = tag.strip()
    if not tag.startswith("#"):
        tag = "#" + tag
    if len(tag) < 2 or re.search(r"\s", tag):
        raise TaskLineError(f"invalid tag: {tag!r}")
    return tag


def split_block_ref(text: str) -> tuple[str, str]:
    """Separate a trailing `` ^id`` block reference from the line body."""
    match = BLOCK_REF_RE.search(text)
    if match:
        return text[: match.start()], match.group(1)
    return text, ""


def append_token(body: str, token: str) -> str:
    return body.rstrip() + " " + token


def insert_tag(body: str, tag: str) -> str:
    """Insert a tag with the description, just before the metadata run.

    Anchors on :func:`metadata_start` (the *trailing* signifier run), not the
    first signifier char, so a prose emoji in the description (``check the 📅
    calendar``) doesn't cause the tag to land mid-sentence.
    """
    prefix, content = _split_checkbox(body)
    start = metadata_start(content)
    if start is not None:
        head = content[:start].rstrip()
        meta = content[start:]
        joined = f"{head} {tag} {meta}" if head else f"{tag} {meta}"
        return prefix + joined
    return append_token(body, tag)


def has_tag(body: str, tag: str) -> bool:
    return re.search(r"(?<!\S)" + re.escape(tag) + r"(?!\S)", body) is not None


def remove_tag(body: str, tag: str) -> str:
    return re.sub(r"\s*(?<!\S)" + re.escape(tag) + r"(?!\S)", "", body)


def _emoji_pat(emoji: str) -> str:
    return re.escape(emoji) + _OPT_VS


def _metadata_region(body: str) -> tuple[str, str]:
    """Split ``body`` into prefix/description and trailing metadata region."""
    prefix, content = _split_checkbox(body)
    start = metadata_start(content)
    if start is None:
        return body, ""
    return prefix + content[:start], content[start:]


def _remove_signifier(body: str, emoji: str, value_pat: str) -> str:
    head, meta = _metadata_region(body)
    if not meta:
        return body
    meta = re.sub(r"\s*" + _emoji_pat(emoji) + r"\s*" + value_pat, "", meta)
    return head + meta


def _set_signifier(body: str, emoji: str, value: str, value_pat: str) -> str:
    return append_token(_remove_signifier(body, emoji, value_pat), f"{emoji} {value}")


def remove_date(body: str, emoji: str) -> str:
    return _remove_signifier(body, emoji, DATE_PAT)


def set_date(body: str, emoji: str, date: str) -> str:
    return _set_signifier(body, emoji, date, DATE_PAT)


def remove_scheduled_date(body: str) -> str:
    return remove_date(remove_date(body, DATE_EMOJI["scheduled"]), SCHEDULED_ALT_EMOJI)


def set_scheduled_date(body: str, date: str) -> str:
    return append_token(remove_scheduled_date(body), f"{DATE_EMOJI['scheduled']} {date}")


def set_id(body: str, value: str) -> str:
    if not ID_RE.match(value):
        raise TaskLineError(f"invalid id (use letters, digits, '-', '_'): {value!r}")
    return _set_signifier(body, ID_EMOJI, value, _ID_PAT)


def remove_id(body: str) -> str:
    return _remove_signifier(body, ID_EMOJI, _ID_PAT)


def set_on_completion(body: str, value: str) -> str:
    if value not in ON_COMPLETION_VALUES:
        raise TaskLineError(f"on-completion must be one of {sorted(ON_COMPLETION_VALUES)}, got: {value!r}")
    return _set_signifier(body, ON_COMPLETION_EMOJI, value, r"\S+")


def remove_on_completion(body: str) -> str:
    return _remove_signifier(body, ON_COMPLETION_EMOJI, r"\S+")


def remove_recurrence(body: str) -> str:
    return _remove_signifier(body, RECURRENCE_EMOJI, _RECURRENCE_PAT)


def set_recurrence(body: str, rule: str) -> str:
    rule = rule.strip()
    if not rule:
        raise TaskLineError("recurrence rule must not be empty")
    # A signifier emoji, block-ref caret, or newline in the rule would corrupt
    # how the line re-parses (the rule runs until the next signifier).
    if SIGNIFIER_RE.search(rule) or re.search(r"[\^\r\n]", rule):
        raise TaskLineError(f"recurrence rule has a reserved character: {rule!r}")
    return append_token(remove_recurrence(body), f"{RECURRENCE_EMOJI} {rule}")


def get_depends(body: str) -> list[str]:
    """Return the list of dependency ids from the ``⛔`` signifier."""
    _, meta = _metadata_region(body)
    match = re.search(_emoji_pat(DEPENDS_EMOJI) + r"\s*(" + _DEPENDS_PAT + r")", meta)
    return [dep for dep in match.group(1).split(",") if dep] if match else []


def _write_depends(body: str, ids) -> str:
    body = _remove_signifier(body, DEPENDS_EMOJI, _DEPENDS_PAT)
    if ids:
        body = append_token(body, f"{DEPENDS_EMOJI} {','.join(ids)}")
    return body


def add_dependency(body: str, dep: str) -> str:
    if not ID_RE.match(dep):
        raise TaskLineError(f"invalid dependency id: {dep!r}")
    ids = get_depends(body)
    if dep not in ids:
        ids = [*ids, dep]
    return _write_depends(body, ids)


def remove_dependency(body: str, dep: str) -> str:
    return _write_depends(body, [d for d in get_depends(body) if d != dep])


def apply_edits(
    line: str,
    *,
    add_tags=(),
    remove_tags=(),
    priority: str | None = None,
    start: str | None = None,
    scheduled: str | None = None,
    due: str | None = None,
    created: str | None = None,
    cancelled: str | None = None,
    task_id: str | None = None,
    recurrence: str | None = None,
    on_completion: str | None = None,
    add_depends=(),
    remove_depends=(),
) -> str:
    """Return ``line`` with the requested metadata edits applied.

    - ``add_tags`` / ``remove_tags``: iterables of tags (leading ``#`` optional).
    - ``priority``: a key of :data:`PRIORITY`, ``"none"`` to clear, or ``None``.
    - ``start`` / ``scheduled`` / ``due`` / ``created`` / ``cancelled``:
      ``YYYY-MM-DD`` to set, ``"none"`` to remove, or ``None`` to leave alone.
    - ``task_id``: an id (``[A-Za-z0-9_-]+``), ``"none"`` to remove, or ``None``.
    - ``recurrence``: a rule string (e.g. ``"every week"``), ``"none"``, or ``None``.
    - ``on_completion``: ``"delete"`` / ``"keep"``, ``"none"``, or ``None``.
    - ``add_depends`` / ``remove_depends``: iterables of dependency ids.

    Raises :class:`TaskLineError` on invalid input.
    """
    body, block_ref = split_block_ref(line)

    for tag in remove_tags:
        body = remove_tag(body, normalize_tag(tag))
    for tag in add_tags:
        tag = normalize_tag(tag)
        if not has_tag(body, tag):
            body = insert_tag(body, tag)

    for dep in remove_depends:
        body = remove_dependency(body, dep)
    for dep in add_depends:
        body = add_dependency(body, dep)

    if task_id is not None:
        body = remove_id(body) if task_id == "none" else set_id(body, task_id)

    if recurrence is not None:
        body = remove_recurrence(body) if recurrence == "none" else set_recurrence(body, recurrence)

    if priority is not None:
        if priority != "none" and priority not in PRIORITY:
            raise TaskLineError(f"unknown priority: {priority!r}")
        head, meta = _metadata_region(body)
        if meta:
            body = head + PRIORITY_RE.sub("", meta)
        if priority != "none":
            body = append_token(body, PRIORITY[priority])

    date_edits = {
        "start": start,
        "scheduled": scheduled,
        "due": due,
        "created": created,
        "cancelled": cancelled,
    }
    for kind, value in date_edits.items():
        if value is None:
            continue
        emoji = DATE_EMOJI[kind]
        if value == "none":
            body = remove_scheduled_date(body) if kind == "scheduled" else remove_date(body, emoji)
        elif DATE_RE.match(value):
            # DATE_RE only checks the shape; reject format-valid but impossible
            # dates (2026-02-30, 2026-13-01) so they never reach the vault.
            try:
                _dt.date.fromisoformat(value)
            except ValueError:
                raise TaskLineError(f"{kind} is not a real calendar date: {value!r}") from None
            body = set_scheduled_date(body, value) if kind == "scheduled" else set_date(body, emoji, value)
            if kind == "cancelled":
                # ✅ and ❌ are mutually exclusive; setting the cancelled date
                # clears any stale done date so a line is never both done and
                # cancelled (apply_status enforces this for status changes, but
                # `set --cancelled` writes ❌ as raw metadata).
                body = remove_date(body, DONE_DATE_EMOJI)
        else:
            raise TaskLineError(f"{kind} must be YYYY-MM-DD or 'none', got: {value!r}")

    if on_completion is not None:
        body = remove_on_completion(body) if on_completion == "none" else set_on_completion(body, on_completion)

    return _normalize_spacing(body) + block_ref


def get_status(line: str) -> str:
    """Return the single status character inside the checkbox."""
    match = STATUS_RE.match(line)
    if not match:
        raise TaskLineError(f"not a task line: {line!r}")
    return match.group(2)


# Characters that would corrupt the checkbox or splice the line if used as a
# status. A literal space is a valid status (todo), so it is not forbidden.
_FORBIDDEN_STATUS_CHARS = frozenset("[]\n\r\t")


def _check_status_char(char: str) -> None:
    if len(char) != 1:
        raise TaskLineError(f"status must be a single character, got: {char!r}")
    if char in _FORBIDDEN_STATUS_CHARS:
        raise TaskLineError(f"invalid status character: {char!r}")


def set_status(line: str, char: str) -> str:
    _check_status_char(char)
    return STATUS_RE.sub(lambda m: m.group(1) + char + m.group(3), line, count=1)


def is_recurring(line: str) -> bool:
    """True if the line carries a 🔁 recurrence in its trailing metadata run.

    Uses the same trailing-metadata-run rule as :func:`parse` (not a bare
    line-wide search), so a 🔁 glued to prose or not in the metadata run is not
    mistaken for a recurrence — keeping the recurring-completion guard consistent
    with what ``tq --recurring`` reports.
    """
    _, content = _split_checkbox(split_block_ref(line)[0])
    start = metadata_start(content)
    return start is not None and re.search(_emoji_pat(RECURRENCE_EMOJI), content[start:]) is not None


@dataclass(slots=True)
class Task:
    """A parsed Tasks-plugin line. The read-side counterpart of the setters above.

    ``description`` is the human text with tags and signifiers stripped.
    ``project``/``effort`` are the bare values (``"alpha"``, ``"t2"``) derived
    from the ``#p/…``/``#t…`` tags, which also remain in ``tags``. Date fields
    and ``id``/``recurrence``/``on_completion`` are ``None`` when absent.
    ``priority_rank`` is sortable (5 = highest … 1 = lowest, 0 = unset).
    ``file``/``line``, ``notes`` (the lines indented under the task) and
    ``heading`` (the ``##`` section the task sits under, ``None`` when above
    every section) are populated by the loader, not by :func:`parse`.
    """

    raw: str
    status: str
    description: str
    tags: list[str] = field(default_factory=list)
    project: str | None = None
    effort: str | None = None
    priority: str | None = None
    priority_rank: int = 0
    start: str | None = None
    scheduled: str | None = None
    due: str | None = None
    created: str | None = None
    cancelled: str | None = None
    done_date: str | None = None
    recurrence: str | None = None
    id: str | None = None
    on_completion: str | None = None
    depends: list[str] = field(default_factory=list)
    block_ref: str = ""
    file: str | None = None
    line: int | None = None
    notes: list[str] = field(default_factory=list)
    heading: str | None = None

    @property
    def done(self) -> bool:
        return is_done_status(self.status)

    @property
    def recurring(self) -> bool:
        return self.recurrence is not None

    @property
    def state(self) -> str:
        """Status *type* as a lowercase word (``todo``/``in-progress``/``done``/
        ``cancelled``/``non-task``) — the semantic category of the checkbox,
        paired with the raw ``status`` char (which keeps important/migrated/…
        distinct within a type)."""
        return status_type(self.status).lower().replace("_", "-")


def parse(line: str, *, file: str | None = None, line_no: int | None = None) -> Task:
    """Parse one task line into a :class:`Task`. Raises if it is not a task line."""
    if not is_task_line(line):
        raise TaskLineError(f"not a task line: {line!r}")

    status = get_status(line)
    body, block_ref = split_block_ref(line)
    _, content = _split_checkbox(body)

    tags = TAG_RE.findall(content)
    project = next((t.removeprefix("#p/") for t in tags if t.startswith("#p/")), None)
    effort = next((t.removeprefix("#") for t in tags if EFFORT_RE.match(t)), None)

    start = metadata_start(content)
    desc_part = content if start is None else content[:start]
    meta = "" if start is None else content[start:]
    description = re.sub(r"\s{2,}", " ", TAG_RE.sub("", desc_part)).strip()

    def value(emoji: str, pat: str = DATE_PAT) -> str | None:
        m = re.search(_emoji_pat(emoji) + r"\s*(" + pat + r")", meta)
        return m.group(1) if m else None

    # If a line carries more than one priority signifier, the Tasks plugin uses
    # the highest, not the first encountered — match that.
    found = [PRIORITY_BY_EMOJI[m.group(1)] for m in re.finditer(r"([" + PRIORITY_EMOJI + r"])" + _OPT_VS, meta)]
    priority = max(found, key=PRIORITY_RANK.__getitem__) if found else None

    return Task(
        raw=line,
        status=status,
        description=description,
        tags=tags,
        project=project,
        effort=effort,
        priority=priority,
        priority_rank=PRIORITY_RANK[priority] if priority else 0,
        start=value(DATE_EMOJI["start"]),
        scheduled=value(DATE_EMOJI["scheduled"]) or value(SCHEDULED_ALT_EMOJI),
        due=value(DATE_EMOJI["due"]),
        created=value(DATE_EMOJI["created"]),
        cancelled=value(DATE_EMOJI["cancelled"]),
        done_date=value(DONE_DATE_EMOJI),
        recurrence=value(RECURRENCE_EMOJI, _RECURRENCE_PAT),
        id=value(ID_EMOJI, _ID_PAT),
        on_completion=value(ON_COMPLETION_EMOJI, r"\S+"),
        depends=get_depends(meta),
        block_ref=block_ref.strip(),
        file=file,
        line=line_no,
    )


# The terminal date a task stamps when it enters a given status: done → ✅,
# cancelled (-) and superseded/migrated-duplicate (>) → ❌. Other statuses
# (todo, in-progress …) carry no terminal date.
STATUS_STAMP = {
    "x": DONE_DATE_EMOJI,
    "X": DONE_DATE_EMOJI,
    "-": DATE_EMOJI["cancelled"],
    ">": DATE_EMOJI["cancelled"],
}

# The two terminal date stamps are mutually exclusive: a task is done (✅) or
# cancelled/superseded (❌), never both.
TERMINAL_STAMPS = (DONE_DATE_EMOJI, DATE_EMOJI["cancelled"])


def apply_status(line: str, *, target: str, today: str, guard_recurring: bool = True) -> str:
    """Set a task's status to ``target``, managing its terminal date signifier.

    Entering a terminal state stamps its date (``✅`` for done, ``❌`` for
    cancelled ``-`` / superseded ``>``); leaving one removes the now-stale stamp.
    Reopening (``target=" "``) just clears the terminal date. ``today`` is
    ``YYYY-MM-DD``.

    When ``guard_recurring`` is set, *changing the completion state* of a 🔁
    recurring task raises :class:`RecurringCompletionError` (we do not roll
    recurrences — do it in the Obsidian UI). Cancelling an open recurring task is
    not a completion change, so it is allowed.
    """
    _check_status_char(target)

    current = get_status(line)
    changes_completion = is_done_status(target) != is_done_status(current)
    if guard_recurring and changes_completion and is_recurring(line):
        raise RecurringCompletionError(
            "refusing to change completion of a 🔁 recurring task — "
            "complete it in the Obsidian UI so the next occurrence is created"
        )

    body, block_ref = split_block_ref(line)
    body = set_status(body, target)

    new_stamp = STATUS_STAMP.get(target)
    # Clear any stale terminal stamp (✅/❌) — including one written independently
    # by `set --cancelled` — so done and cancelled can never coexist on a line.
    for stamp in TERMINAL_STAMPS:
        if stamp != new_stamp:
            body = remove_date(body, stamp)
    if new_stamp and current != target and not re.search(_emoji_pat(new_stamp) + r"\s*" + DATE_PAT, body):
        # Stamp today only when the new terminal date isn't already present. A
        # same-type glyph change (x↔X, -↔>) keeps its real completion/cancellation
        # date instead of having it silently overwritten with today's.
        body = set_date(body, new_stamp, today)

    return _normalize_spacing(body) + block_ref


def apply_completion(line: str, *, action: str, today: str) -> str:
    """Set a task's completion status (thin wrapper over :func:`apply_status`).

    ``action`` is ``"done"``, ``"todo"``, or ``"toggle"``. Resolves the action to
    a target status character and delegates the date management and recurring
    guard to :func:`apply_status`. For an arbitrary status character, call
    :func:`apply_status` directly (the public route the CLIs use).
    """
    done_now = is_done_status(get_status(line))
    if action == "done":
        target = "x"
    elif action == "todo":
        target = " "
    elif action == "toggle":
        target = " " if done_now else "x"
    else:
        raise TaskLineError(f"unknown action: {action!r}")
    return apply_status(line, target=target, today=today)
