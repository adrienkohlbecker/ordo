# Repository Guidelines

## Project Context

`ordo` is a Python package and CLI for querying and editing [Obsidian Tasks](https://publish.obsidian.md/tasks/) lines in a vault. It reads the vault's markdown directly (no Obsidian subprocess), parses each task line into a `Task` dataclass, and exposes three console scripts — `tq` (query), `te` (edit), `tm` (maintenance).

The design splits cleanly: a **pure core** that can be wrong only in pure functions (`taskline`, `taskquery`, `taskedit`, `tasknote`), **tiny isolated I/O** (`vault`, `vaulttasks`), and **thin CLIs** (`ordo/cli/`) that do argparse + wiring. That is what makes the fast unit tests possible — the parsers need no disk, and the loader runs against small temp vaults.

## Development

- Runtime minimum: Python 3.11 (`requires-python`); local development uses the Python 3.14 toolchain pinned by `mise`.
- Local toolchain is managed by `mise`; the repo venv is auto-created at `.venv`.
- After a fresh checkout: `mise install`, then `mise run setup` (a locked editable install with dev deps).
- `mise run test` runs pytest. `mise run lint` runs Ruff and Pyright. `mise run check` adds a format check and runs the tests as the pre-push gate.
- `mise run install` / `uninstall` — (un)install the global `tq`/`te`/`tm` CLIs from this checkout (editable).
- Console entry points: `tq = ordo.cli.query:main`, `te = ordo.cli.edit:main`, `tm = ordo.cli.maint:main`.

## Architecture choices

**Pure core, thin CLIs, isolated I/O.** All the logic that can be wrong lives in side-effect-free functions (`taskline`, `taskquery`, `taskedit`, `tasknote`), including the note scanning (`taskquery.parse_frontmatter`/`iter_task_lines`/`notes_below`, the last collecting the lines indented under a task for `tq --notes`), which take a note's text and return data. The two I/O modules are deliberately tiny: `vault.py` (one file read-modify-write) and `vaulttasks.py` (walk the vault, read each note, delegate the parsing).

**`today` is always injected, never read from the clock.** Every date-aware function takes `today="YYYY-MM-DD"` as a parameter; the CLIs fill it from `datetime.date.today()`, tests pass a fixed value. Don't reintroduce `date.today()` into the libs — it makes tests non-deterministic.

**Python, not bash + jq.** Shell pipelines are unreliable here: vault paths with spaces and accents (and macOS NFD vs NFC normalization), and emoji/signifier matching that `grep` botches. Python sidesteps all of it.

**Edit by stable `🆔`, not just by `file:line`.** Line numbers drift as a file changes, so `te` accepts `--id` and resolves it through the same index `tq` uses. Refs still work, but prefer ids. As a backstop, when a piped `tq` line carries an id, `te` passes it to `vault.edit_task_line` as `expect_id` and refuses the write if the target line no longer holds that id — so a drifted ref fails loudly instead of editing a neighbour. All ref paths are vault-contained (`vault.resolve_within`), rejecting `../` and absolute paths (refs can arrive from an untrusted `--stdin` pipe).

**One status primitive.** `taskline.apply_status` is the single function that changes a checkbox state and manages its terminal date (`✅` for done, `❌` for cancelled `-` / superseded `>`). `apply_completion` is a thin wrapper. The two terminal dates are mutually exclusive: entering a terminal state clears any stale `✅`/`❌`, so a line is never both done and cancelled.

**Parse from the trailing metadata run, not the first emoji.** `parse` only treats a signifier as metadata when the rest of the line (after the description) is a pure run of signifier tokens, so an emoji written in description prose (`remember the 🔼 button`) stays in the description and doesn't inject a phantom priority/date. Scheduled is read from both `⏳` and the plugin's `⌛` variant (we emit `⏳`).

**Emoji format only, not Dataview.** The Tasks plugin accepts two interchangeable on-disk syntaxes — emoji (`📅 2026-07-01`) and Dataview inline fields (`[due:: 2026-07-01]`, `[priority:: high]`, `[id:: …]`). `ordo` reads and writes **emoji only**; it supports emoji-format tasks. The cost of the assumption: a task written in Dataview format still matches `TASK_LINE_RE`, so it loads as a `Task` with `due`/`priority`/`id` all `None` — silently invisible to date/priority filters and to every `🆔`/dashboard lookup. If the vault ever adopts Dataview fields, `taskline.parse` must learn them (or `tm` must warn on stray `[due::…]` lines).

**Vault root resolution.** `vaulttasks.resolve_vault_root(explicit)` is the single place the CLIs find the vault: `--vault`, then `$ORDO_VAULT`, then `$MISE_PROJECT_ROOT`, then the cwd; it validates an `.obsidian/` exists and raises `VaultError` otherwise. `load_active(status, root=...)` takes the resolved root explicitly.

## Code Conventions

- Keep changes small and behavior-focused; this is intentionally a compact CLI.
- Preserve compatibility with the on-disk task format and the Obsidian Tasks signifiers unless the user explicitly asks for a breaking change.
- When touching parsing, query/sort, target resolution, or the vault walk, add or update regression tests in the relevant `tests/test_<area>.py` module.

## Footguns (the expensive-to-rediscover ones)

### Loading tasks (the vault walk)
`vaulttasks.load_active` is the only correct way to get the *active* set — don't reimplement the filter. Four subtleties it gets right:

- **macOS NFC normalization.** `os.walk` returns filenames in the filesystem's Unicode form (NFD on macOS — `Café` as `e` + combining accent); paths are normalized to **NFC** so they match the vault, dashboards, and refs. Skip this and an accented path silently never matches a `🆔`/ref. `open()` accepts either form, so editing still works.
- **Frontmatter + code fences are skipped.** `iter_task_lines` ignores task-looking lines in leading YAML frontmatter and inside ```` ``` ````/`~~~` fences — the Tasks plugin does too. Line numbers stay 1-based over `splitlines()` so they match what `vault.edit_task_line` rewrites.
- **The active filter.** Excludes `Snippets/`, `Archive/`, `Repositories/` (top-level prefix; `Repositories/<repo>/TODO.md`, a code repository's task list, stays active), and any note whose frontmatter `tags` include `#notasks` (read per-note via PyYAML).
- **The plugin's global filter.** `load_active` reads `globalFilter` from the Tasks plugin config. A nonempty filter must occur as a substring of the raw checkbox line.
- **Created dates can be inferred.** `load_active` keeps an explicit `➕`. Otherwise it uses the recurring task's start date, a leading date in the filename, or the `created` frontmatter, in that order. Inference populates `Task.created` in memory.
- **Status split is by Tasks status *type*.** `todo` is the actionable/open set (TODO + IN_PROGRESS, so `[/]` and `[!]` stay visible), `done` is the closed complement (DONE, CANCELLED, NON_TASK), `all` is both. The symbol→type map is read from the vault's `.obsidian/plugins/obsidian-tasks-plugin/data.json`, falling back to taskline's built-in defaults.
- **Empty result is fatal.** Finding *zero* notes means the resolved root is wrong; `load_active` raises `VaultError` rather than returning `[]` (which would make every dashboard `🆔` resolve as MISSING).

### Editing on disk
- **Open-buffer / cloud sync clobber.** Obsidian re-saves its in-memory buffer of any *open* note, which can silently revert a raw disk write; cloud sync sync adds races, and the today's note in particular flip-flops. Avoid editing a note that's open with unsaved changes.
- **Line-number refs are fragile.** They drift the moment lines are added/removed. Single-line edits (`apply_status`/`apply_edits`) preserve the line count, so batching by ref across one file is safe — but prefer `--id`. `te add`/`te move` change the line count, so `te move` groups its targets by note and moves each note's set in **one** `vault.rewrite_note` (validating every target, with its `expect_id`, against the same read); never loop a line-count-changing edit ref by ref.
- **The `✅` done date is owned by completion logic, not `apply_edits`.** `DATE_EMOJI` omits `✅`; only `apply_status` stamps/clears it. `set --cancelled` writes the `❌` date as raw metadata; the `cancel` subcommand stamps `❌` *and* sets `[-]` together.

### Recurring tasks (`🔁`)
- **Never auto-complete them.** `apply_status(guard_recurring=True)` (the default) raises `RecurringCompletionError` on any change that flips completion state — `te complete` fails hard (exit 1, nothing written). Roll recurrences in the Obsidian UI. Cancelling an *open* recurring task is a legitimate terminal action (it ends the series).

### Dashboards & ids
- **`DONE` references in a dashboard are expected, not stale.** Dashboards deliberately keep completed tasks visible. `tm --check-dashboard` treats only `MISSING`/`DUPLICATE` as broken (non-zero exit); `DONE`/`CANCELLED`/`MIGRATED` are informational.
- **Ambiguous ids break id features.** A `🆔` on >1 task makes `--id` edits and dashboard references ambiguous; `resolve_id` refuses them. Find them with `tm --duplicate-ids`.
- **New ids use the active set across all statuses.** `tm --new-id` passes that set to `taskquery.new_id(tasks, rng)`, which generates a six-character lowercase alphanumeric id and skips ids already in the set.
- **`--fields` prints a header row** that leaks into `te --stdin` as a bogus target. Pipe with `tq --fields id --no-header`, or use `tq`'s default output (no header).

### Shell / environment
- **Emoji matching via `grep` is unreliable.** Match bare text/ids in shell and do all emoji/signifier work in Python.
- **argparse + leading-dash values.** A flag value starting with `-` (e.g. `tq --sort -priority,due`) is parsed as an option; use `tq --sort=-priority,due`.

## Module quick reference

- **`taskline.py`** — one task line in, one out, no I/O. `parse(line, *, file=, line_no=) -> Task`; `apply_edits(...)` (metadata setters, does not touch `✅`); `apply_status(line, *, target, today, guard_recurring=True)` (status char + terminal date); `apply_completion` wraps it. Raises `TaskLineError`/`RecurringCompletionError`.
- **`taskquery.py`** — filter/sort/dashboards over `list[Task]`, no I/O. `query(tasks, *, today, …)` (all filters AND, incl. `week=`, `unscheduled=`, `state_match=`, `hide_future_start=`); `sort_tasks`; date specs via `match_date`/`resolve_range`/`resolve_week`; `dashboard_ids`/`check_dashboard`/`duplicate_ids`/`index_by_id`; the `state_predicate`/`resolve_status_char` helpers and `DEFAULT_STATUS_NAMES`.
- **`tasknote.py`** — place task lines in a note's line list, no I/O. `add_task(lines, task_line, heading=, create=)` and `move_tasks(lines, line_nos, heading=, create=)` (carries each task's indented notes, refuses indented/quoted tasks); sections are `##`-or-deeper headings by exact text (`taskquery.iter_headings`/`heading_for_line`, which also fill `Task.heading`). Raises `PlacementError`.
- **`taskedit.py`** — resolve edit targets, no I/O. `collect_targets_with_expectations` (refs + ids + stdin → deduped ref list plus the id-drift expectations; the id index is loaded lazily); `is_ref`/`first_column`/`resolve_id`. Raises `TargetError`.
- **`taskreview.py`** — the review baseline, no I/O: `record(tasks, today, baseline, path)` builds it, `changes(baseline, tasks, path)` lists what differs (keyed by `🆔`, else file + raw line). `tm --changes`/`--mark-reviewed` persist it outside the vault (`cli/maint.py`, atomic write, malformed file refused).
- **`vault.py`** — `edit_task_line(root, ref, transform, *, dry_run, expect_id=None)` (validated single-line read-modify-write, preserving newline style); `rewrite_note(root, path, transform, *, dry_run)` (the whole-note counterpart for line-count-changing edits); `check_task_line` (the shared range/task/drift validation); `resolve_within(root, path)` contains a path to the vault. Raises `RefError`/`FileNotFoundError`.
- **`vaulttasks.py`** — `load_active(status, root=None) -> list[Task]` (the only correct active-task loader; raises `VaultError` on an empty root); `resolve_vault_root(explicit)`; `load_status_types`/`load_status_names` (read the plugin `data.json`); `task_to_dict`/`TASK_FIELDS` (the canonical field list shared with `tq --fields`/`--json`).

## Verification

Before finishing code changes, run the narrowest useful check, then the full suite:

```bash
mise run test                          # full suite
mise run test -- tests/test_taskline.py   # one area module; extra args pass through to pytest
mise run lint
mise run check                         # lint + tests, the pre-push gate
```

## Project notes

`notes/` is the private notes repository (`project_notes` skill); keep its content out of this repository's files and commits.
