"""Command-line entry points: ``tq`` (query), ``te`` (edit), ``tm`` (maint).

Holds the small surface the three CLIs share verbatim — the ``--vault`` root
argument and the vault-root epilog paragraph — so the precedence and wording
stay in one place instead of drifting across three copies.
"""

from __future__ import annotations

import argparse

# The trailing epilog paragraph documenting how the vault root is resolved,
# identical across tq/te/tm. Mirrors vaulttasks.resolve_vault_root's precedence.
VAULT_ROOT_EPILOG = """\
vault root: --vault, else $ORDO_VAULT, else $MISE_PROJECT_ROOT, else the cwd
  (must contain an .obsidian/ directory).
"""


def add_vault_arg(parser: argparse.ArgumentParser) -> None:
    """Add the shared ``--vault`` root option (identical across tq/te/tm)."""
    parser.add_argument(
        "--vault", metavar="PATH", help="Obsidian vault root (default: $ORDO_VAULT, else the current directory)"
    )
