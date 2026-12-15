"""Fail when a commit since the last release tag is marked breaking and the version has not moved for it.

`just bump-preview` asks Commitizen what the next release would be. When a commit since the last
release tag is marked breaking (`feat!:`, or a `BREAKING CHANGE:` footer), that preview reports a
`### BREAKING CHANGE` section and the increment the break needs, and Commitizen exits 0. But the
release policy says a breaking change carries its version bump in the same change, because
consumers pin a commit together with an exact version: if the version still equals the last tag,
two commits claim that version and disagree.

`scripts/check-public-api.py` catches breaks it can see in the recorded signatures. This check
covers the breaks a commit declares, including the ones no signature shows (a return shape, a
default value, behavior). It reads the commits since the newest release tag reachable from `HEAD`,
picks the ones Commitizen's own rules classify as breaking (a `MAJOR` increment under the
configured rule's `bump_map`), and fails unless the current version has reached the version that
tag takes for them: the minor version while `major_version_zero` holds, the major version after.

With no reachable release tag there is no release to compare with; `cz bump --dry-run` reports that.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from commitizen import factory, git
from commitizen.config import read_cfg
from commitizen.providers import get_provider
from commitizen.tags import TagRules
from commitizen.version_increment import VersionIncrement
from commitizen.version_schemes import InvalidVersion, get_version_scheme


if TYPE_CHECKING:
    from collections.abc import Mapping

    from commitizen.config.base_config import BaseConfig
    from commitizen.version_schemes import Increment, VersionProtocol


@dataclass(frozen=True)
class Verdict:
    """What the commits since the last release tag require of the current version."""

    tag: str
    tag_version: VersionProtocol
    current: VersionProtocol
    required: VersionProtocol | None
    breaking: list[git.GitCommit]

    @property
    def ok(self) -> bool:
        return self.required is None or self.current >= self.required


def last_release_tag(rules: TagRules) -> tuple[git.GitTag, VersionProtocol] | None:
    """Return the highest-versioned release tag reachable from HEAD, with its version."""
    found: list[tuple[VersionProtocol, git.GitTag]] = []
    for tag in rules.get_version_tags(git.get_tags(reachable_only=True)):
        try:
            found.append((rules.extract_version(tag), tag))
        except InvalidVersion:
            continue
    if not found:
        return None
    version, tag = max(found, key=lambda item: item[0])
    return tag, version


def evaluate(config: BaseConfig) -> Verdict | None:
    """Compare the current version with what the breaking commits since the last release tag need."""
    settings = config.settings
    scheme = get_version_scheme(settings)
    rules = TagRules.from_settings(settings)
    cz = factory.committer_factory(config)
    if not cz.bump_pattern or not cz.bump_map or not cz.bump_map_major_version_zero:
        raise SystemExit(f"ERROR the commit rule {settings['name']!r} defines no bump rules to find breaking commits with")

    current = scheme(get_provider(config).get_version())
    last = last_release_tag(rules)
    if last is None:
        return None
    tag, tag_version = last

    commits = cz.filter_commits_before_bump(git.get_commits(tag.name))
    # A breaking commit is one the rule's plain bump map raises to MAJOR; the map in effect then
    # says what that break costs here (MINOR while `major_version_zero` keeps 0.x).
    breaking = [commit for commit in commits if VersionIncrement.from_message(commit.message, cz.bump_pattern, cz.bump_map) == VersionIncrement.MAJOR]
    if not breaking:
        return Verdict(tag.name, tag_version, current, None, [])
    effective: Mapping[str, str | None] = cz.bump_map_major_version_zero if settings["major_version_zero"] else cz.bump_map
    increment = VersionIncrement.get_highest_by_messages((commit.message for commit in breaking), cz.bump_pattern, effective)
    required = tag_version.bump(cast("Increment", str(increment)))
    return Verdict(tag.name, tag_version, current, required, breaking)


def main() -> int:
    """Check the current version against the breaking commits since the last release tag."""
    verdict = evaluate(read_cfg())
    if verdict is None:
        print("No release tag is reachable from HEAD, so no breaking change can be unbumped yet.")
        return 0
    if verdict.ok:
        if verdict.breaking:
            print(f"The version {verdict.current} carries the bump for the breaking changes since {verdict.tag}.")
        else:
            print(f"No commit since {verdict.tag} is marked breaking.")
        return 0
    sys.stderr.write(
        f"ERROR {len(verdict.breaking)} commit(s) since {verdict.tag} are marked breaking, but the version is"
        f" still {verdict.current}; a breaking change needs at least {verdict.required}:\n"
        + "".join(f"  {commit.rev[:12]} {commit.title}\n" for commit in verdict.breaking)
        + "A breaking change carries the version bump in the same change: run `just bump`"
        " (minor on 0.x, major from 1.0) and commit the result. If a commit is not breaking,"
        " its message must not say so.\n"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
