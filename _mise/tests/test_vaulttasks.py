"""Unit tests for the I/O layer in vaulttasks.py — the filesystem walk that
loads active tasks by reading the vault's markdown directly.

Run with `mise run test`, or `python3 -m unittest` from the project root.
"""

import os
import sys
import tempfile
import unicodedata
import unittest
from unittest import mock

# This file lives at <root>/_mise/tests/; the shared lib is at <root>/_mise/lib.
_DOT_MISE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_DOT_MISE, "lib"))

import vaulttasks  # noqa: E402


def _vault(files: dict[str, str]) -> str:
    """Write ``{relpath: content}`` into a fresh temp vault and return its root."""
    root = tempfile.mkdtemp()
    for rel, content in files.items():
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)
    return root


def _load(root: str, status: str = "all"):
    # configure_taskline_statuses reads .obsidian config; the temp vault has none,
    # which is fine (defaults apply) — but stub it so the test is hermetic.
    with mock.patch.object(vaulttasks, "configure_taskline_statuses"), \
            mock.patch.object(vaulttasks, "_project_root", return_value=root):
        return vaulttasks.load_active(status)


class LoadActiveWalkTest(unittest.TestCase):
    def test_finds_tasks_with_paths_and_line_numbers(self):
        root = _vault({
            "Projects/Example.md": "## H\n- [ ] one 🆔 aaaaaa\nprose\n- [x] two 🆔 bbbbbb\n",
        })
        by_id = {t.id: t for t in _load(root)}
        self.assertEqual((by_id["aaaaaa"].file, by_id["aaaaaa"].line), ("Projects/Example.md", 2))
        self.assertEqual((by_id["bbbbbb"].file, by_id["bbbbbb"].line), ("Projects/Example.md", 4))

    def test_excludes_templates_archive_and_notasks_and_dotdirs(self):
        root = _vault({
            "Daily/x.md": "- [ ] keep 🆔 keep01\n",
            "Snippets/t.md": "- [ ] tmpl 🆔 drop01\n",
            "Archive/c.md": "- [ ] archived 🆔 drop02\n",
            "Projects/Waiting.md": '---\ntags:\n  - "#notasks"\n---\n- [ ] dash 🆔 drop03\n',
            ".obsidian/junk.md": "- [ ] hidden 🆔 drop04\n",
        })
        ids = {t.id for t in _load(root)}
        self.assertEqual(ids, {"keep01"})

    def test_status_partition_matches_blank_checkbox(self):
        # todo == blank box only; done == anything non-blank (mirrors the old CLI).
        root = _vault({
            "Daily/x.md": "- [ ] todo 🆔 t00000\n- [/] prog 🆔 p00000\n"
                          "- [x] done 🆔 d00000\n- [-] canc 🆔 c00000\n",
        })
        self.assertEqual({t.id for t in _load(root, "todo")}, {"t00000"})
        self.assertEqual({t.id for t in _load(root, "done")}, {"p00000", "d00000", "c00000"})
        self.assertEqual({t.id for t in _load(root, "all")},
                         {"t00000", "p00000", "d00000", "c00000"})

    def test_nfc_path_normalization(self):
        # Build the dir name in NFD (decomposed é); the loader must report NFC.
        nfd_name = unicodedata.normalize("NFD", "Café")
        root = _vault({f"{nfd_name}/note.md": "- [ ] accented 🆔 aaaaaa\n"})
        task = next(t for t in _load(root) if t.id == "aaaaaa")
        self.assertEqual(task.file, unicodedata.normalize("NFC", f"Café/note.md"))
        self.assertNotIn("Café", task.file)  # not the decomposed form

    def test_empty_root_raises_vaulterror(self):
        root = tempfile.mkdtemp()  # no markdown at all
        with mock.patch.object(vaulttasks, "configure_taskline_statuses"), \
                mock.patch.object(vaulttasks, "_project_root", return_value=root):
            with self.assertRaises(vaulttasks.VaultError):
                vaulttasks.load_active("all")


class CreatedInferenceLoadTest(unittest.TestCase):
    """load_active fills a missing ➕ created date from the note (name/frontmatter)."""

    def test_infers_created_from_name_and_frontmatter(self):
        root = _vault({
            "Daily/2026-06-14 Sun.md": (
                "- [ ] from daily 🆔 aaaaaa\n"
                "- [ ] explicit ➕ 2024-01-01 🆔 cccccc\n"
            ),
            "Projects/Sample.md": "---\ncreated: 2025-01-02 09:00\n---\n- [ ] from project 🆔 bbbbbb\n",
            "Projects/NoFm.md": "- [ ] nothing to infer 🆔 dddddd\n",
        })
        by_id = {t.id: t for t in _load(root)}
        self.assertEqual(by_id["aaaaaa"].created, "2026-06-14")  # from the dated file name
        self.assertEqual(by_id["bbbbbb"].created, "2025-01-02")  # from the note frontmatter
        self.assertEqual(by_id["cccccc"].created, "2024-01-01")  # explicit ➕ is left untouched
        self.assertIsNone(by_id["dddddd"].created)               # nothing to infer


if __name__ == "__main__":
    unittest.main()
