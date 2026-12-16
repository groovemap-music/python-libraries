"""The repository tells a reader how to report a vulnerability and how to contribute.

The scenario from the ship-readiness review: no SECURITY.md or CONTRIBUTING.md existed, so a
reporter had no private route and a contributor had no setup steps.
"""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SLUG = "groovemap-music/python-libraries"


def test_security_policy_names_a_private_route_and_no_invented_contact() -> None:
    text = (ROOT / "SECURITY.md").read_text()
    assert f"https://github.com/{SLUG}/security/advisories/new" in text
    assert "public issue" in text
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text), "SECURITY.md must not carry an email address"


def test_contributing_guide_gives_the_setup_commands_in_order() -> None:
    text = (ROOT / "CONTRIBUTING.md").read_text()
    positions = [text.find(cmd) for cmd in ("mise install", "just setup", "just check")]
    assert all(p >= 0 for p in positions)
    assert positions == sorted(positions)


def test_contributing_commands_exist_in_the_justfile() -> None:
    recipes = set(re.findall(r"^([a-z][\w-]*)\b.*:", (ROOT / "Justfile").read_text(), re.MULTILINE))
    assert {"setup", "check"} <= recipes


def test_files_exist_and_are_linked_from_the_readme() -> None:
    assert (ROOT / "SECURITY.md").is_file() and (ROOT / "CONTRIBUTING.md").is_file()
    readme = (ROOT / "README.md").read_text()
    assert "(SECURITY.md)" in readme and "(CONTRIBUTING.md)" in readme
