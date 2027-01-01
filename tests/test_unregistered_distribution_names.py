"""Consumer docs must say the distribution names are unregistered and show the git sources.

The scenario from the ship-readiness review: the docs told consumers to require
`groovemap-runtime==<version>` while both names return 404 on PyPI, and nothing said that the
`[tool.uv.sources]` git entries are the only thing that resolves them.
"""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text()
POLICY = (ROOT / "docs/compatibility-and-releases.md").read_text()


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_readme_snippet_sources_both_distributions_from_git() -> None:
    """Both required names are redirected to the git repository, never to an index."""
    for name in ("groovemap-runtime", "groovemap-agent-tools"):
        assert re.search(rf'^{name} = \{{ git = "https://github\.com/groovemap-music/python-libraries\.git"', README, re.M)


def test_readme_warns_the_names_are_unregistered_and_sources_must_stay() -> None:
    """A consumer is told what happens when a source entry is lost."""
    text = _flat(README)
    assert "not registered on PyPI" in text
    assert "Keep both `[tool.uv.sources]` entries" in text
    assert "whatever a stranger uploads" in text


def test_release_policy_records_names_unregistered_and_publishing_needs_approval() -> None:
    """The policy states the name status and that claiming names is an approved publish step."""
    text = _flat(POLICY)
    assert "not registered on PyPI" in text
    assert "Claiming the names is a publish step" in text


def test_readme_snippet_pins_a_release_tag_not_a_bare_commit() -> None:
    """The version shows in the consumer's own pyproject.toml, since uv ignores ==<version> for a git source."""
    assert 'tag = "v<version>"' in README
    assert "rev = " not in README
