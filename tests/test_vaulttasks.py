"""Unit tests for the I/O layer in vaulttasks.py — the filesystem walk that
loads active tasks by reading the vault's markdown directly.
"""

import json
import os
import unicodedata
import unittest
from unittest import mock

import pytest

from ordo import taskline, vaulttasks

# Sample custom statuses for tests that exercise nonstandard symbols.
VAULT_STATUS_TYPES = {"!": "TODO", ">": "CANCELLED", "*": "NON_TASK", "<": "NON_TASK"}

# pytest's session temp factory, bound per-test by the autouse fixture below so
# the module-level vault builders create their dirs under pytest's managed root
# (cleaned on success, kept on failure per tmp_path_retention_policy in pyproject).
_tmp_factory: pytest.TempPathFactory | None = None


@pytest.fixture(autouse=True)
def _bind_tmp_factory(tmp_path_factory):
    global _tmp_factory
    _tmp_factory = tmp_path_factory


def _mktemp() -> str:
    assert _tmp_factory is not None, "autouse fixture _bind_tmp_factory did not run"
    return str(_tmp_factory.mktemp("vault"))


def _vault(files: dict[str, str]) -> str:
    """Write ``{relpath: content}`` into a fresh temp vault and return its root."""
    root = _mktemp()
    for rel, content in files.items():
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)
    return root


def _load(root: str, status: str = "all"):
    # configure_taskline_statuses reads .obsidian config; the temp vault has none,
    # which is fine (defaults apply) — but stub it so the test is hermetic.
    with (
        mock.patch.object(vaulttasks, "configure_taskline_statuses"),
        mock.patch.object(vaulttasks, "_project_root", return_value=root),
    ):
        return vaulttasks.load_active(status)


class LoadActiveWalkTest(unittest.TestCase):
    def test_finds_tasks_with_paths_and_line_numbers(self):
        root = _vault(
            {
                "Projects/Example.md": "## H\n- [ ] one 🆔 aaaaaa\nprose\n- [x] two 🆔 bbbbbb\n",
            }
        )
        by_id = {t.id: t for t in _load(root)}
        self.assertEqual((by_id["aaaaaa"].file, by_id["aaaaaa"].line), ("Projects/Example.md", 2))
        self.assertEqual((by_id["bbbbbb"].file, by_id["bbbbbb"].line), ("Projects/Example.md", 4))

    def test_applies_configured_folder_exclusions_and_note_exceptions(self):
        root = _vault(
            {
                ".obsidian/ordo.json": json.dumps(
                    {
                        "exclude_folders": ["Snippets", "Archive", "Repositories"],
                        "include_notes": ["Repositories/*/TODO.md"],
                    }
                ),
                "Daily/x.md": "- [ ] keep 🆔 keep01\n",
                "Snippets/t.md": "- [ ] sample 🆔 drop01\n",
                "Archive/c.md": "- [ ] archived 🆔 drop02\n",
                "Repositories/sample/SOMEDAY.md": "- [ ] repo backlog 🆔 drop05\n",
                "Repositories/sample/TODO.md": "- [ ] repo todo 🆔 keep03\n",
                "Repositories/sample/archive/TODO.md": "- [ ] nested todo 🆔 drop06\n",
                "Repositories/TODO.md": "- [ ] no repo 🆔 drop07\n",
                "Archive/Repositories/sample/TODO.md": "- [ ] different root 🆔 drop08\n",
                "Projects/Repositories/x.md": "- [ ] nested folder 🆔 keep02\n",
                "Repositories/skipped/TODO.md": "---\ntags: [notasks]\n---\n- [ ] tagged note 🆔 drop09\n",
                "Projects/Waiting.md": '---\ntags:\n  - "#notasks"\n---\n- [ ] dash 🆔 drop03\n',
                ".obsidian/junk.md": "- [ ] hidden 🆔 drop04\n",
            }
        )
        ids = {t.id for t in _load(root)}
        self.assertEqual(ids, {"keep01", "keep02", "keep03"})

    def test_does_not_assume_a_folder_layout(self):
        root = _vault({"Code/guide.md": "- [ ] review 🆔 keep01\n", "Templates/sample.md": "- [ ] proof 🆔 keep02\n"})
        self.assertEqual({t.id for t in _load(root)}, {"keep01", "keep02"})

    def test_refuses_invalid_note_filters(self):
        for config in ('{"exclude_folders": "Archive"}', '{"include_notes": ["../TODO.md"]}', "{", "[]"):
            with self.subTest(config=config):
                root = _vault({".obsidian/ordo.json": config, "Tasks.md": "- [ ] one 🆔 keep01\n"})
                with self.assertRaisesRegex(vaulttasks.VaultError, r"ordo\.json"):
                    _load(root)

    def test_loads_the_lines_indented_under_a_task_as_its_notes(self):
        root = _vault({"Projects/a.md": "- [ ] noted 🆔 keep01\n    - already booked\n- [ ] bare 🆔 keep02\n"})
        notes = {t.id: t.notes for t in _load(root)}
        self.assertEqual(notes, {"keep01": ["- already booked"], "keep02": []})

    def test_loads_the_section_heading_a_task_sits_under(self):
        root = _vault({"Projects/a.md": "# Todo\n\n- [ ] above 🆔 keep01\n\n## Parsing\n\n- [ ] parsed 🆔 keep02\n"})
        headings = {t.id: t.heading for t in _load(root)}
        self.assertEqual(headings, {"keep01": None, "keep02": "Parsing"})

    def test_skips_file_symlink_escaping_the_vault(self):
        root = _vault({"Projects/real.md": "- [ ] inside 🆔 keep01\n"})
        outside = _mktemp()
        secret = os.path.join(outside, "secret.md")
        with open(secret, "w", encoding="utf-8") as fh:
            fh.write("- [ ] leaked 🆔 leak01\n")
        os.symlink(secret, os.path.join(root, "Projects", "link.md"))
        ids = {t.id for t in _load(root)}
        self.assertEqual(ids, {"keep01"})

    def test_status_partition_by_type(self):
        # todo == open/actionable (TODO + IN_PROGRESS, incl important [!]); done ==
        # the closed complement (DONE, CANCELLED, NON_TASK). _load mocks out the
        # reconfigure, so set the vault's custom statuses ([!], [*]) by hand here.
        taskline.configure_status_types(VAULT_STATUS_TYPES)
        self.addCleanup(taskline.configure_status_types)
        root = _vault(
            {
                "Daily/x.md": "- [ ] todo 🆔 t00000\n- [/] prog 🆔 p00000\n"
                "- [!] imp 🆔 i00000\n- [x] done 🆔 d00000\n"
                "- [-] canc 🆔 c00000\n- [*] jrnl 🆔 j00000\n",
            }
        )
        self.assertEqual({t.id for t in _load(root, "todo")}, {"t00000", "p00000", "i00000"})
        self.assertEqual({t.id for t in _load(root, "done")}, {"d00000", "c00000", "j00000"})
        self.assertEqual(
            {t.id for t in _load(root, "all")}, {"t00000", "p00000", "i00000", "d00000", "c00000", "j00000"}
        )

    def test_nfc_path_normalization(self):
        # Build the dir name in NFD (decomposed é); the loader must report NFC.
        nfd_name = unicodedata.normalize("NFD", "Café")
        root = _vault({f"{nfd_name}/note.md": "- [ ] accented 🆔 aaaaaa\n"})
        task = next(t for t in _load(root) if t.id == "aaaaaa")
        assert task.file is not None
        self.assertEqual(task.file, unicodedata.normalize("NFC", "Café/note.md"))
        self.assertNotIn("Café", task.file)  # not the decomposed form

    def test_empty_root_raises_vaulterror(self):
        root = _mktemp()  # no markdown at all
        with (
            mock.patch.object(vaulttasks, "configure_taskline_statuses"),
            mock.patch.object(vaulttasks, "_project_root", return_value=root),
            self.assertRaises(vaulttasks.VaultError),
        ):
            vaulttasks.load_active("all")

    def test_unreadable_note_raises_vaulterror(self):
        # A read failure other than a mid-walk deletion would silently drop tasks
        # and corrupt id/dashboard lookups, so it must fail loudly.
        root = _vault({"Daily/x.md": "- [ ] one 🆔 aaaaaa\n"})
        real_open = open

        def boom(path, *a, **k):
            if str(path).endswith("x.md"):
                raise PermissionError(13, "Permission denied")
            return real_open(path, *a, **k)

        with (
            mock.patch.object(vaulttasks, "configure_taskline_statuses"),
            mock.patch.object(vaulttasks, "_project_root", return_value=root),
            mock.patch("builtins.open", side_effect=boom),
            self.assertRaises(vaulttasks.VaultError),
        ):
            vaulttasks.load_active("all")

    def test_deleted_note_mid_walk_is_skipped(self):
        # FileNotFoundError (the note vanished between walk and read) is benign:
        # it contributes no tasks but doesn't abort the whole load.
        root = _vault(
            {
                "Daily/x.md": "- [ ] keep 🆔 keep01\n",
                "Daily/gone.md": "- [ ] vanished 🆔 drop01\n",
            }
        )
        real_open = open

        def vanish(path, *a, **k):
            if str(path).endswith("gone.md"):
                raise FileNotFoundError(2, "No such file")
            return real_open(path, *a, **k)

        with (
            mock.patch.object(vaulttasks, "configure_taskline_statuses"),
            mock.patch.object(vaulttasks, "_project_root", return_value=root),
            mock.patch("builtins.open", side_effect=vanish),
        ):
            ids = {t.id for t in vaulttasks.load_active("all")}
        self.assertEqual(ids, {"keep01"})


class CreatedInferenceLoadTest(unittest.TestCase):
    """load_active fills a missing ➕ created date from the note (name/frontmatter)."""

    def test_infers_created_from_name_and_frontmatter(self):
        root = _vault(
            {
                "Daily/2026-06-14 Sun.md": ("- [ ] from daily 🆔 aaaaaa\n- [ ] explicit ➕ 2024-01-01 🆔 cccccc\n"),
                "Projects/Sample.md": "---\ncreated: 2025-01-02 09:00\n---\n- [ ] from project 🆔 bbbbbb\n",
                "Projects/NoFm.md": "- [ ] nothing to infer 🆔 dddddd\n",
            }
        )
        by_id = {t.id: t for t in _load(root)}
        self.assertEqual(by_id["aaaaaa"].created, "2026-06-14")  # from the dated file name
        self.assertEqual(by_id["bbbbbb"].created, "2025-01-02")  # from the note frontmatter
        self.assertEqual(by_id["cccccc"].created, "2024-01-01")  # explicit ➕ is left untouched
        self.assertIsNone(by_id["dddddd"].created)  # nothing to infer

    def test_recurring_created_from_start(self):
        root = _vault(
            {
                # Undated project note, no created frontmatter: note inference is blank,
                # so a recurring task draws its created date from its 🛫 start instead.
                "Projects/Example.md": (
                    "- [ ] review the queue 🔁 every week 🛫 2025-03-01 🆔 aaaaaa\n"
                    "- [ ] one-off, no start 🆔 bbbbbb\n"
                    "- [ ] non-recurring with start 🛫 2025-03-01 🆔 cccccc\n"
                ),
            }
        )
        by_id = {t.id: t for t in _load(root)}
        self.assertEqual(by_id["aaaaaa"].created, "2025-03-01")  # recurring → from 🛫
        self.assertIsNone(by_id["bbbbbb"].created)  # nothing to infer
        self.assertIsNone(by_id["cccccc"].created)  # start only helps recurring

    def test_recurring_start_overrides_note_inference(self):
        # A recurring task in a dated daily note: its own 🛫 start wins over the
        # note's date, as the start anchors the series.
        root = _vault(
            {
                "Daily/2026-06-14 Sun.md": "- [ ] weekly 🔁 every week 🛫 2026-01-05 🆔 aaaaaa\n",
            }
        )
        by_id = {t.id: t for t in _load(root)}
        self.assertEqual(by_id["aaaaaa"].created, "2026-01-05")


class StatusConfigTest(unittest.TestCase):
    """Reading the Tasks-plugin status definitions (symbol↔type, name→symbol)."""

    CONFIG = json.dumps(
        {
            "statusSettings": {
                "coreStatuses": [{"symbol": " ", "type": "TODO", "name": "Todo"}],
                "customStatuses": [
                    {"symbol": "/", "type": "IN_PROGRESS", "name": "In Progress"},
                    {"symbol": "!", "type": "TODO", "name": "important"},
                ],
            }
        }
    )

    def test_load_status_names_slugifies(self):
        root = _vault({"_": "x"})  # any non-config file so the dir exists
        os.makedirs(os.path.join(root, ".obsidian", "plugins", "obsidian-tasks-plugin"))
        with open(os.path.join(root, vaulttasks.TASKS_PLUGIN_CONFIG), "w") as fh:
            fh.write(self.CONFIG)
        names = vaulttasks.load_status_names(root)
        self.assertEqual(names["in-progress"], "/")
        self.assertEqual(names["important"], "!")
        self.assertEqual(names["todo"], " ")

    def test_load_status_names_absent_is_empty(self):
        self.assertEqual(vaulttasks.load_status_names(_mktemp()), {})


class GlobalFilterTest(unittest.TestCase):
    """When the plugin sets a global filter, only matching checkbox lines load."""

    def _vault_with_filter(self, gf: str) -> str:
        root = _vault({"Daily/x.md": "- [ ] tagged #task 🆔 keep01\n- [ ] untagged 🆔 drop01\n"})
        os.makedirs(os.path.join(root, ".obsidian", "plugins", "obsidian-tasks-plugin"))
        with open(os.path.join(root, vaulttasks.TASKS_PLUGIN_CONFIG), "w") as fh:
            fh.write(json.dumps({"globalFilter": gf}))
        return root

    def test_filter_excludes_lines_without_the_tag(self):
        ids = {t.id for t in _load(self._vault_with_filter("#task"))}
        self.assertEqual(ids, {"keep01"})

    def test_empty_filter_keeps_every_checkbox(self):
        ids = {t.id for t in _load(self._vault_with_filter(""))}
        self.assertEqual(ids, {"keep01", "drop01"})


if __name__ == "__main__":
    unittest.main()
