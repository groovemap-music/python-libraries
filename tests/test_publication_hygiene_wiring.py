"""Contracts for the publication-hygiene recipe copied from groovemap-music/automation."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
# The `hygiene` recipe is copied unchanged from automation's interface guide ("Run publication
# hygiene locally"). Its block (comment through the `exec` line) must stay byte-identical to the
# documented recipe, so this digest is the only thing that may change it, and only in step with it.
DOCUMENTED_HYGIENE_RECIPE_SHA256 = "0b09f84286a595276841a08ab99f3572495ce9f69f1b605807d60a9b91c063a6"


def hygiene_recipe(justfile: str) -> str:
    """Return the hygiene recipe block, from its comment through its `exec` line."""
    match = re.search(
        r"^# CI's required publication-hygiene step.*?^    exec python3 -I -B \"\$script\" \"\$@\"\n",
        justfile,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match is not None, "the Justfile must define the documented hygiene recipe"
    return match.group(0)


def test_hygiene_recipe_is_the_documented_recipe_verbatim() -> None:
    """The recipe is copied unchanged; any edit must be a deliberate, re-documented change."""
    block = hygiene_recipe((ROOT / "Justfile").read_text(encoding="utf-8"))

    assert hashlib.sha256(block.encode("utf-8")).hexdigest() == DOCUMENTED_HYGIENE_RECIPE_SHA256


def test_setup_fetches_the_pinned_hygiene_script_and_check_runs_it_offline() -> None:
    """Setup is the only network step; check runs the fetched script against origin/main."""
    justfile = (ROOT / "Justfile").read_text(encoding="utf-8")

    assert re.search(r"^setup: fleet-uv-check\n    just hygiene --fetch\n", justfile, flags=re.MULTILINE)
    check_line = next(line for line in justfile.splitlines() if line.startswith("check: "))
    assert check_line.endswith('&& (hygiene "--base" "origin/main")')
    assert "--fetch" not in check_line


def test_hygiene_is_declared_as_a_repository_extension() -> None:
    """The recipe is local to this repository and is documented as its declared extension."""
    readme = (ROOT / "docs/maintaining.md").read_text(encoding="utf-8")

    assert "`hygiene`" in readme
    assert "repository extension" in readme
