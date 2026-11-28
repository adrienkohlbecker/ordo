# ordo — query and edit Obsidian Tasks from the command line

[![PyPI](https://img.shields.io/pypi/v/ordo-tasks)](https://pypi.org/project/ordo-tasks/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE.md)

**A command-line toolkit for [Obsidian Tasks](https://publish.obsidian.md/tasks/).** It reads Markdown directly from the vault and understands the Tasks emoji format, including priorities, dates, recurrence, and `🆔` ids.

Three commands:

| Command | Does |
|---|---|
| `tq` | Filter and sort tasks by project, priority, dates, state, and other criteria |
| `te` | Edit tasks by ref or `🆔`, or add and move tasks under headings |
| `tm` | Generate and resolve ids, find duplicates, check dashboards, and review edits |

> **The name:** an *ordo* is the little booklet that lists, for each day, exactly which offices are to be said — *what to do next, today, in order*. A tool that pulls the day's tasks into a small ordered list is, fittingly, an ordo.

## Install

```bash
# Python 3.11 or newer. `pipx install ordo-tasks` also works.
uv tool install ordo-tasks

# If your shell can't find tq/te/tm afterwards:
uv tool update-shell
```

This installs three console scripts: `tq`, `te`, `tm`.

If you previously installed an editable checkout with `uv tool`, run `uv tool uninstall ordo` before switching to the PyPI package.

## Pointing it at your vault

Every command needs to know which Obsidian vault to operate on. Resolution order:

1. `--vault PATH` (on `tq`/`tm`; on `te` it follows the subcommand, e.g. `te complete --vault PATH …`)
2. `$ORDO_VAULT`
3. `$MISE_PROJECT_ROOT` (set automatically when run as a vault `mise` task)
4. the current working directory

The resolved path must contain an `.obsidian/` directory, or the command fails loudly rather than walking the wrong tree. The simplest setup is to export the vault once:

```bash
export ORDO_VAULT="$HOME/path/to/Vault"
tq --count
```

## Querying — `tq`

With no filters, `tq` prints every active incomplete task as `file:line<TAB>raw` — the `file:line` is a ready reference for `te`, and the raw line carries every signifier inline.

```bash
tq                                            # the whole active backlog
tq --project alpha --min-priority high        # one project, urgent only
tq --due overdue --fields ref,due,priority,description
tq --week next                                 # scheduled/due/start land next week
tq --unscheduled --project beta             # backlog not yet on any plan
tq --state in-progress                         # tasks marked [/]
tq --path Repositories/example/TODO.md                    # one note's tasks
tq --count                                     # just the number
tq --path Repositories/example/TODO.md --notes            # with the lines indented under each task
```

**Active set.** ordo excludes notes tagged `#notasks` in frontmatter. When the Tasks plugin sets a global filter such as `#task`, a checkbox line must contain that text to be loaded. [Vault folder filters](#vault-folder-filters) can narrow the scan further.

**Status scope.** `--status todo` selects `TODO` and `IN_PROGRESS`, `--status done` selects `DONE`, `CANCELLED`, and `NON_TASK`, and `--status all` selects every type. The default scope is `todo`. `--state` selects specific types, names, or checkbox symbols and widens the default scope to `all`.

**Output formats** (leanest first; pick the cheapest that answers the question):

- *default* — `file:line<TAB>raw`
- `--fields a,b,c` — TSV projection with a header row (`--no-header` to omit, e.g. piping into `te --stdin`)
- `--json` — compact ndjson, one record per line
- `--count` — the count only
- `--notes` — the default format, each task followed by its notes

**Notes under a task.** Lines indented under a task (sub-bullets, continuation text) are invisible to the Tasks plugin's queries, so they are a handy place for remarks about a task: "already done", a correction, a contact. `--notes` prints them under each task; `--json` and `--fields` carry them as `notes`.

**Start dates gate visibility.** A task whose `🛫` start date is in the future is hidden by default (it's not yet startable); `--start`/`--week`/`--include-future-start` reveal it.

**Creation dates.** An explicit `➕` date takes precedence. Otherwise, a recurring task uses its `🛫` start date when present, then ordo checks for a date at the start of the filename and finally the note's `created` frontmatter. Inferred dates are available for output and sorting.

**Filters.** See `tq --help` for accepted values and examples.

| Filter | Options |
|---|---|
| Status | `--status`, `--state` |
| Project, tags, effort | `--project`, `--tag` (alias `--tags`), `--effort` |
| Priority | `--priority`, `--min-priority` |
| Dates | `--scheduled`, `--due`, `--start`, `--week`, `--unscheduled`, `--include-future-start` |
| Recurrence and blocking | `--recurring` / `--no-recurring`, `--blocked` / `--no-blocked` |
| Text, path, and id | `--grep`, `--path`, `--has-id` / `--no-has-id`, `--exclude-id` |

Use `--sort` to order matches.

### Vault folder filters

To exclude folders from task loading, add `.obsidian/ordo.json` in the vault:

```json
{
  "exclude_folders": ["Snippets", "Archive"],
  "include_notes": ["Archive/*/Tasks.md"]
}
```

Both keys default to empty lists. Folder paths are literal and relative to the vault root, with `/` between segments. Exception patterns are also relative to the vault root. Wildcards such as `*` match within one path component. A matching exception bypasses the folder exclusion. The frontmatter and global filters still apply.

## Editing — `te`

`te` targets one or many tasks — positional `file:line` refs, `--id` (repeatable, stable `🆔`), and/or `--stdin` — and applies a subcommand. Prefer `--id` over a ref: ids are stable, line numbers drift.

```bash
te set Projects/Example.md:37 --priority high --due 2026-07-01 --add-tag '#blocked'
te complete --id k3m9p2
te cancel --id 3x6c54
te supersede --id 9f2k1a            # the "mark duplicate" idiom: [>] + ❌ today
te status --id k3m9p2 --to in-progress
```

Subcommands: `set` (metadata — tags, priority, dates, id, recurrence, on-completion, depends), `complete` (`--toggle`/`--undo`), `cancel`, `supersede`, `status --to <char|name>`, `add` and `move` (see below). `--dry-run` previews without writing.

**Headings.** A note can group its tasks under `##` section headings. `te add NOTE TEXT` appends a new task line (TEXT without the leading `- [ ] `) at the end of the `--under` section, or above every section without it; `te move` relocates existing tasks — with the lines indented under them — to the end of a section (`--under HEADING`) or above every section (`--no-heading`). Headings match by exact text; a missing one is an error listing the sections, unless `--create-heading` appends it to the note. `tq --fields heading` shows each task's section.

```bash
te add Repositories/example/TODO.md 'ordo: Fix the thing #p/example #t1 🔽 🆔 k3m9p2' --under Bugs
te move --id k3m9p2 --id 3x6c54 --under 'Later' --create-heading
te move --id k3m9p2 --no-heading
```

**Batch** by composing with `tq` — `te` reads the first tab-column of each `--stdin` line:

```bash
tm --duplicate-ids | cut -f2 | te supersede --stdin
tq --project alpha --grep draft | te cancel --stdin --dry-run
```

**Recurring (`🔁`) tasks** are never auto-completed: `complete` fails hard (the Tasks plugin must roll the series to its next occurrence in the Obsidian UI). Cancelling an *open* recurring task is allowed (it ends the series).

## Maintenance — `tm`

```bash
tm --resolve k3m9p2,x7q4wd          # ids -> file:line
tm --duplicate-ids                  # ids carried by >1 task (break id references)
tm --new-id                         # generate an id for a new task line
tm --check-dashboard Plans/2026-W26.md
```

`--new-id` prints a six-character id of lowercase letters and digits, checked against the active set across all statuses.

`--check-dashboard` parses a curated dashboard's `filter by function ['id', …]` arrays and reports each reference as `OK`/`MISSING`/`DONE`/`CANCELLED`/`MIGRATED`/`DUPLICATE`/`REPEAT`. Only `MISSING`/`DUPLICATE` are broken references (non-zero exit); `DONE`/`CANCELLED`/`MIGRATED` are expected (dashboards keep completed tasks visible by design) and `REPEAT` just notes an id referenced by more than one section.

### Reviewing edits

Notes are usually not versioned, so an edit made in Obsidian — a reworded description, a new priority, a remark indented under a task — leaves no trace. `tm` keeps a *baseline* of every task as it stood at the last review and reports what differs:

```bash
tm --changes                         # tasks added, removed, moved, edited, closed since the last review
tm --changes --path Repositories/example/       # one list only
tm --mark-reviewed                   # record the tasks as they are now (same --path to review one list)
```

Each change is a header line (`kind<TAB>file:line<TAB>reviewed DATE`) followed by the old line marked `-` and the new one marked `+`, then the notes under the task. A task is followed by its `🆔`; one without an id is matched by its exact text, so rewording it shows as one task removed and one added. The baseline is one JSON file per vault under `$XDG_STATE_HOME/ordo` (default `~/.local/state/ordo`), or `--baseline FILE`.

## Caveat

These commands edit the vault's markdown on disk directly, so avoid running an edit while the same note is open with unsaved changes in Obsidian (its in-memory buffer can re-save over your change).

## Development

See [AGENTS.md](AGENTS.md) for the architecture and development conventions. Run `mise run setup` after a fresh checkout, `mise run test` for the suite, and `mise run check` for lint, formatting, types, and tests before pushing.
