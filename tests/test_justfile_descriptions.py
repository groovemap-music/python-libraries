"""`just --list` shows only the last comment line above a recipe, so each recipe needs a complete one."""

import re
from pathlib import Path


JUSTFILE = Path(__file__).resolve().parents[1] / "Justfile"
RECIPE = re.compile(r"^(?P<name>[A-Za-z][\w-]*)(?: [^:\n]*)?:(?!=)")
MAX_LENGTH = 85
# `hygiene` is copied byte-for-byte from the automation repository (see test_publication_hygiene_wiring.py).
VERBATIM = {"hygiene"}


def _descriptions() -> dict[str, list[str]]:
    """Map each recipe to the comment lines directly above it, in file order."""
    found: dict[str, list[str]] = {}
    comments: list[str] = []
    for line in JUSTFILE.read_text().splitlines():
        if line.startswith("#"):
            comments.append(line[1:].strip())
            continue
        match = RECIPE.match(line)
        if match and not line.startswith("set "):
            found[match["name"]] = comments
        comments = []
    return found


def test_every_recipe_has_one_complete_short_description() -> None:
    problems = []
    for name, comments in _descriptions().items():
        if len(comments) != 1:
            problems.append(f"{name}: needs exactly one comment line above it, found {len(comments)}")
            continue
        text = comments[0]
        if not text[:1].isupper() or not text.endswith("."):
            problems.append(f"{name}: not a complete sentence ({text!r}); `just --list` shows only the last comment line")
        if len(text) > MAX_LENGTH and name not in VERBATIM:
            problems.append(f"{name}: {len(text)} characters, over {MAX_LENGTH}")
    assert not problems, "\n".join(problems)


def test_the_check_sees_the_recipes() -> None:
    assert {"check", "test", "bump", "identifier-vocabulary-check", "hygiene"} <= set(_descriptions())
