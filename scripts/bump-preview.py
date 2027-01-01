"""Preview the next release with Commitizen, except while a bumped release waits for its tag.

This repository bumps first and tags after the bump lands (`docs/compatibility-and-releases.md`).
Between those two steps Commitizen has no tag for the version in `pyproject.toml`, so
`cz bump --dry-run --changelog` exits 16 (`No tag found to do an incremental changelog`) and
`just check` could never pass on the bump commit itself.

This script accepts exactly one extra state: the current version has no tag, an earlier release
tag is reachable from `HEAD`, and the newest `bump: version X → <current>` commit in
`<last release tag>..HEAD` exists. Every non-merge commit in `HEAD` that is not in that bump's history
(`git log --no-merges <bump>..HEAD`, so a commit merged beside the bump counts too) must then leave
the version alone: no commit may raise it by Commitizen's own rule (its `bump_pattern` and `bump_map`
over the whole message, so `type!:` and a `BREAKING CHANGE` footer count) and none may be another
bump. Merges, `ci:`, `docs:`, `chore:` and `test:` commits may follow the bump, however the release
was merged. Then it prints `release v<version> pending tag` and exits 0. Every other state,
including a repository with no release tag at all, runs the Commitizen preview unchanged and
returns its exit code.
"""

from __future__ import annotations

import re
import subprocess
import sys

from commitizen import git
from commitizen.config import read_cfg
from commitizen.factory import committer_factory
from commitizen.providers import get_provider
from commitizen.tags import TagRules
from commitizen.version_increment import VersionIncrement
from commitizen.version_schemes import InvalidVersion, get_version_scheme


PREVIEW = ("cz", "--no-raise", "3,21", "bump", "--dry-run", "--changelog", "--yes", "--check-consistency")


def _commits(*args: str, fmt: str) -> list[tuple[str, str, str]]:
    """Return `(sha, subject, body)` for each commit of `git log`, newest first."""
    out = _git("log", f"--format=%x01{fmt}", *args)
    rows = []
    for entry in out.split("\x01")[1:]:
        fields = entry.split("\0", 2)
        fields += [""] * (3 - len(fields))
        rows.append((fields[0], fields[1].strip(), fields[2].strip()))
    return rows


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout  # noqa: S603, S607 -- fixed git argv


def pending_tag_version() -> str | None:
    """Return the current version when it is bumped, untagged and nothing after the bump raises the version."""
    config = read_cfg()
    settings = config.settings
    scheme = get_version_scheme(settings)
    rules = TagRules.from_settings(settings)
    current = scheme(get_provider(config).get_version())

    released = {}
    for tag in rules.get_version_tags(git.get_tags(reachable_only=True)):
        try:
            released[rules.extract_version(tag)] = tag.name
        except InvalidVersion:
            continue
    if not released or current in released:
        return None
    last_release = released[max(released)]

    pattern = re.compile(rf"^bump: version \S+ → {re.escape(str(current))}$")
    bump = next(
        (sha for sha, subject, _ in _commits("--no-merges", f"{last_release}..HEAD", fmt="%H%x00%s") if pattern.match(subject)),
        None,
    )
    if bump is None:
        return None

    cz = committer_factory(config)
    for _, subject, message in _commits("--no-merges", f"{bump}..HEAD", fmt="%H%x00%s%x00%B"):
        if subject.startswith("bump: version ") or VersionIncrement.from_message(message, cz.bump_pattern, cz.bump_map) != VersionIncrement.NONE:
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
