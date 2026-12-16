"""Hand-written changelog notes name their commit, and breaking notes come first.

The scenario from the ship-readiness review: `## Unreleased` was one flat list of entries with no
commit hashes, with the breaking entry in the middle, so a consumer raising a pin from one commit
to another had to read the Git log to learn which entries applied.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest


CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
HASHES = re.compile(r"\(`[0-9a-f]{7,40}`(?:, `[0-9a-f]{7,40}`)*\)$")


def _release_notes() -> list[tuple[str, list[str]]]:
    """Return (section title, bullet texts) for every `### Release notes` block."""
    blocks: list[tuple[str, list[str]]] = []
    section = ""
    in_notes = False
    for line in CHANGELOG.read_text().splitlines():
        if line.startswith("## "):
            section, in_notes = line[3:], False
        elif line.startswith("### "):
            in_notes = line == "### Release notes"
            if in_notes:
                blocks.append((section, []))
        elif in_notes and line.startswith("- "):
            blocks[-1][1].append(line[2:])
        elif in_notes and line.startswith("  ") and blocks[-1][1]:
            blocks[-1][1][-1] += "\n" + line.strip()
    return blocks


def test_release_notes_are_found() -> None:
    sections = [title for title, bullets in _release_notes() if bullets]
    assert any(title.startswith("v") for title in sections)


@pytest.mark.parametrize("section", [title for title, _ in _release_notes()])
def test_every_note_ends_with_its_commit_hash(section: str) -> None:
    bullets = dict(_release_notes())[section]
    missing = [b.split("\n", 1)[0] for b in bullets if not HASHES.search(b.rstrip())]
    assert not missing, f"{section}: notes without a trailing commit hash: {missing}"


@pytest.mark.parametrize("section", [title for title, _ in _release_notes()])
def test_breaking_notes_come_first(section: str) -> None:
    flags = [b.startswith("**BREAKING:**") for b in dict(_release_notes())[section]]
    assert flags == sorted(flags, reverse=True), f"{section}: a breaking note follows a non-breaking one"
