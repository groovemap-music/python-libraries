"""Contracts for the publication-hygiene recipe copied from groovemap-music/automation."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
# The `hygiene` recipe is automation's interface guide recipe ("Run publication hygiene locally"),
# with one deliberate local change: it reads the pin through scripts/verify-automation-pin.py, and
# `--fetch` verifies that the SHA is the commit its `# vX.Y.Z` tag peels to before fetching it. Its
# block (comment through the `exec` line) must stay byte-identical to that, so this digest is the
# only thing that may change it, and only in step with the documented recipe.
DOCUMENTED_HYGIENE_RECIPE_SHA256 = "5436a119361c2e8018411fd81075ab5183578d5b768e51b980c72f5950cf71d1"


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
    """The recipe is the documented one plus the pin verification; any edit must be a deliberate, re-documented change."""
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
