"""Preview the next release with Commitizen, except while a bumped release waits for its tag.

This repository bumps first and tags after the bump lands (`docs/compatibility-and-releases.md`).
Between those two steps Commitizen has no tag for the version in `pyproject.toml`, so
`cz bump --dry-run --changelog` exits 16 (`No tag found to do an incremental changelog`) and
`just check` could never pass on the bump commit itself.

This script accepts exactly one extra state: the current version has no tag, an earlier release
tag is reachable from `HEAD`, and the newest non-merge commit on the first-parent line is the `bump: version X → <current>`
commit. Then it prints `release v<version> pending tag` and exits 0. Every other state, including
a repository with no release tag at all, runs the Commitizen preview unchanged and returns its
exit code.
"""

from __future__ import annotations

import re
import subprocess
import sys

from commitizen import git
from commitizen.config import read_cfg
from commitizen.providers import get_provider
from commitizen.tags import TagRules
from commitizen.version_schemes import InvalidVersion, get_version_scheme


PREVIEW = ("cz", "--no-raise", "3,21", "bump", "--dry-run", "--changelog", "--yes", "--check-consistency")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout  # noqa: S603, S607 -- fixed git argv


def pending_tag_version() -> str | None:
    """Return the current version when it is bumped, untagged and nothing but merges followed the bump."""
    config = read_cfg()
    settings = config.settings
    scheme = get_version_scheme(settings)
    rules = TagRules.from_settings(settings)
    current = scheme(get_provider(config).get_version())

    reachable = []
    for tag in rules.get_version_tags(git.get_tags(reachable_only=True)):
        try:
            reachable.append(rules.extract_version(tag))
        except InvalidVersion:
            continue
    if not reachable or current in reachable:
        return None

    pattern = re.compile(rf"^bump: version \S+ → {re.escape(str(current))}$")
    newest = _git("log", "--first-parent", "--no-merges", "-n1", "--format=%H%x00%s").rstrip("\n")
    sha, _, subject = newest.partition("\0")
    if not sha or not pattern.match(subject):
        return None
    return str(current)


def main() -> int:
    """Pass for a bumped release awaiting its tag; otherwise run the Commitizen preview."""
    version = pending_tag_version()
    if version is not None:
        print(f"release v{version} pending tag")
        return 0
    return subprocess.run(PREVIEW, check=False).returncode  # noqa: S603 -- fixed argv


if __name__ == "__main__":
    sys.exit(main())
