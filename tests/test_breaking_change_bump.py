"""`just bump-preview` fails when a commit marked breaking has not moved the version off the last tag.

The scenario from the ship-readiness review: the version equals the last release tag, a commit
since then renames a keyword argument and says so (`feat!:`), and `just check` still exited 0
while its `bump-preview` step printed `### BREAKING CHANGE` and `0.1.0 → 0.2.0`. Each test builds
a throwaway repository with this repository's own Commitizen configuration.

The guard runs in a subprocess, as `just` runs it: importing `commitizen` calls
`logging.config.dictConfig(..., disable_existing_loggers=True)`, which would silence the `common`
loggers other tests capture.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check-breaking-change-bump.py"
GIT = ("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false")


def _commitizen_table(*, major_version_zero: bool) -> str:
    """Return this repository's `[tool.commitizen]` table, without the monorepo changelog start."""
    text = (ROOT / "pyproject.toml").read_text()
    table = re.search(r"^\[tool\.commitizen\]\n.*?(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL)
    assert table is not None
    lines = [line for line in table.group(0).splitlines() if not line.startswith("changelog_start_rev")]
    if not major_version_zero:
        lines = [line for line in lines if not line.startswith("major_version_zero")]
    return "\n".join(lines) + "\n"


class Repository:
    """A throwaway repository versioned like this one."""

    def __init__(self, root: Path, *, major_version_zero: bool) -> None:
        self.root = root
        self.major_version_zero = major_version_zero

    def git(self, *args: str) -> str:
        return subprocess.run([*GIT, *args], cwd=self.root, check=True, capture_output=True, text=True).stdout  # noqa: S603 -- fixed git argv in a temporary repository

    def set_version(self, version: str) -> None:
        (self.root / "pyproject.toml").write_text(
            f'[project]\nname = "groovemap-runtime"\nversion = "{version}"\n\n' + _commitizen_table(major_version_zero=self.major_version_zero)
        )
        (self.root / "agent-tools").mkdir(exist_ok=True)
        (self.root / "agent-tools/pyproject.toml").write_text(
            f'[project]\nname = "groovemap-agent-tools"\nversion = "{version}"\ndependencies = ["groovemap-runtime=={version}"]\n'
        )

    def commit(self, message: str) -> None:
        with (self.root / "work.txt").open("a") as handle:
            handle.write(message + "\n")
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", message)

    def release(self, version: str) -> None:
        self.set_version(version)
        self.commit(f"bump: version {version}")
        self.git("tag", "--annotate", f"v{version}", "-m", f"v{version}")

    def guard(self) -> subprocess.CompletedProcess[str]:
        """Run the breaking-change guard in this repository."""
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=self.root, capture_output=True, text=True, check=False)  # noqa: S603


def _repository(root: Path, *, major_version_zero: bool = True) -> Repository:
    repo = Repository(root, major_version_zero=major_version_zero)
    repo.git("init", "--quiet", "--initial-branch=main")
    (root / "CHANGELOG.md").write_text("# Changelog\n")
    return repo


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    repo = _repository(tmp_path)
    repo.release("0.1.0")
    return repo


def _run_bump_preview(cwd: Path) -> list[subprocess.CompletedProcess[str]]:
    """Run each command of the `bump-preview` recipe the way `just` would, stopping at the first failure."""
    justfile = (ROOT / "Justfile").read_text()
    recipe = re.search(r"^bump-preview:\n((?:    .*\n)+)", justfile, re.MULTILINE)
    assert recipe is not None
    environment = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    results = []
    for line in recipe.group(1).splitlines():
        words = shlex.split(line.strip().removeprefix("uv run "))
        command = [str(ROOT / word) if word.startswith("scripts/") else word for word in words]
        result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, check=False)  # noqa: S603
        results.append(result)
        if result.returncode != 0:
            break
    return results


def test_bump_preview_fails_on_an_unbumped_breaking_rename(repository: Repository) -> None:
    """Before the fix, every command of the recipe exited 0 in this scenario."""
    repository.commit("feat(agent-tools): rename search(redis=) to search(valkey=)\n\nBREAKING CHANGE: search() takes valkey= instead of redis=")

    results = _run_bump_preview(repository.root)

    preview = results[0]
    assert preview.returncode == 0, preview.stderr
    assert "### BREAKING CHANGE" in preview.stdout
    assert "0.1.0 → 0.2.0" in preview.stdout
    guard = results[-1]
    assert len(results) == 2
    assert guard.returncode == 1
    assert "since v0.1.0 are marked breaking, but the version is still 0.1.0" in guard.stderr
    assert "needs at least 0.2.0" in guard.stderr
    assert "rename search(redis=) to search(valkey=)" in guard.stderr
    assert "just bump" in guard.stderr


def test_a_bang_subject_counts_as_breaking(repository: Repository) -> None:
    repository.commit("fix: close the pool on shutdown")
    repository.commit("feat(agent-tools)!: rename search(redis=) to search(valkey=)")

    result = repository.guard()

    assert result.returncode == 1
    assert "1 commit(s) since v0.1.0 are marked breaking" in result.stderr
    assert "feat(agent-tools)!: rename search(redis=) to search(valkey=)" in result.stderr
    assert "close the pool" not in result.stderr


def test_the_bump_in_the_same_change_satisfies_the_guard(repository: Repository) -> None:
    repository.commit("feat(agent-tools)!: rename search(redis=) to search(valkey=)")
    repository.set_version("0.2.0")
    repository.commit("bump: version 0.1.0 → 0.2.0")

    result = repository.guard()

    assert result.returncode == 0, result.stderr
    assert "0.2.0 carries the bump for the breaking changes since v0.1.0" in result.stdout


def test_a_patch_bump_is_not_enough_for_a_break_on_0_x(repository: Repository) -> None:
    repository.commit("fix!: return None instead of an empty list")
    repository.set_version("0.1.1")
    repository.commit("bump: version 0.1.0 → 0.1.1")

    result = repository.guard()

    assert result.returncode == 1
    assert "the version is still 0.1.1; a breaking change needs at least 0.2.0" in result.stderr


def test_compatible_changes_leave_the_version_alone(repository: Repository) -> None:
    repository.commit("feat(agent-tools): add an optional limit to search()")
    repository.commit("fix: close the pool on shutdown")

    result = repository.guard()

    assert result.returncode == 0, result.stderr
    assert "No commit since v0.1.0 is marked breaking." in result.stdout


def test_breaks_released_under_an_earlier_tag_do_not_count(repository: Repository) -> None:
    repository.commit("feat!: drop the redis= keyword")
    repository.release("0.2.0")
    repository.commit("fix: close the pool on shutdown")

    result = repository.guard()

    assert result.returncode == 0, result.stderr
    assert "No commit since v0.2.0 is marked breaking." in result.stdout


def test_a_break_from_1_0_needs_the_major_bump(tmp_path: Path) -> None:
    repository = _repository(tmp_path, major_version_zero=False)
    repository.release("1.2.0")
    repository.commit("feat!: drop the redis= keyword")
    repository.set_version("1.3.0")
    repository.commit("bump: version 1.2.0 → 1.3.0")

    result = repository.guard()
    assert result.returncode == 1
    assert "a breaking change needs at least 2.0.0" in result.stderr

    repository.set_version("2.0.0")
    repository.commit("bump: version 1.3.0 → 2.0.0")
    assert repository.guard().returncode == 0


def test_without_a_release_tag_there_is_nothing_to_compare(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    repository.set_version("0.1.0")
    repository.commit("feat!: first cut")

    result = repository.guard()

    assert result.returncode == 0, result.stderr
    assert "No release tag is reachable from HEAD" in result.stdout


def test_a_bumped_release_waiting_for_its_tag_passes(repository: Repository) -> None:
    repository.commit("feat: add an optional limit to search()")
    repository.set_version("0.2.0")
    repository.commit("bump: version 0.1.0 → 0.2.0")

    results = _run_bump_preview(repository.root)

    assert [result.returncode for result in results] == [0, 0], results[-1].stderr
    assert "release v0.2.0 pending tag" in results[0].stdout


def _merge_branch(repo: Repository, name: str, message: str, *, start: str = "main", body: str = "") -> None:
    """Commit `message` on a new branch off `start` and merge it into `main` with a merge commit."""
    repo.git("switch", "--quiet", "--create", name, start)
    (repo.root / f"{name}.txt").write_text(f"{name}\n")
    repo.git("add", "-A")
    repo.git("commit", "--quiet", "-m", message + (f"\n\n{body}" if body else ""))
    repo.git("switch", "--quiet", "main")
    repo.git("merge", "--quiet", "--no-ff", "-m", f"chore(merge): {name}", name)


def _bumped_on_branch(repo: Repository) -> None:
    """Land `bump: version 0.1.0 → 0.2.0` on main through a merge commit, as releases do here."""
    repo.git("switch", "--quiet", "--create", "release")
    repo.commit("feat: add an optional limit to search()")
    repo.set_version("0.2.0")
    repo.commit("bump: version 0.1.0 → 0.2.0")
    repo.git("switch", "--quiet", "main")
    repo.git("merge", "--quiet", "--no-ff", "-m", "chore(merge): release", "release")


def _passes(repo: Repository) -> bool:
    return "release v0.2.0 pending tag" in _run_bump_preview(repo.root)[0].stdout


def test_a_merged_bump_on_the_second_parent_passes(repository: Repository) -> None:
    """Releases land with a merge commit, so the bump is the tip of the merge's second parent."""
    (repository.root / "main.txt").write_text("main\n")
    repository.git("add", "-A")
    repository.git("commit", "--quiet", "-m", "docs: explain the pool")
    _bumped_on_branch(repository)

    results = _run_bump_preview(repository.root)

    assert [result.returncode for result in results] == [0, 0], results[-1].stderr
    assert "release v0.2.0 pending tag" in results[0].stdout


def test_a_bump_merged_through_an_epic_branch_passes(repository: Repository) -> None:
    """A bead branch merged into an epic branch, merged into main: the second parent's tip is a merge."""
    repository.git("switch", "--quiet", "--create", "epic")
    repository.git("switch", "--quiet", "--create", "bead")
    repository.commit("feat: add an optional limit to search()")
    repository.set_version("0.2.0")
    repository.commit("bump: version 0.1.0 → 0.2.0")
    repository.git("switch", "--quiet", "epic")
    repository.git("merge", "--quiet", "--no-ff", "-m", "chore(merge): bead", "bead")
    repository.git("switch", "--quiet", "main")
    repository.git("merge", "--quiet", "--no-ff", "-m", "chore(merge): epic", "epic")

    assert _passes(repository)


def test_a_fix_merged_after_the_bump_fails(repository: Repository) -> None:
    _bumped_on_branch(repository)
    _merge_branch(repository, "later", "fix: a real fix after the bump")

    assert not _passes(repository)


def test_a_fix_merged_beside_the_bump_fails(repository: Repository) -> None:
    """Branched before the bump, merged after it: the fix is not in the bump's history."""
    repository.git("branch", "side")
    _bumped_on_branch(repository)
    repository.git("switch", "--quiet", "side")
    (repository.root / "side.txt").write_text("side\n")
    repository.git("add", "-A")
    repository.git("commit", "--quiet", "-m", "fix: close the pool on shutdown")
    repository.git("switch", "--quiet", "main")
    repository.git("merge", "--quiet", "--no-ff", "-m", "chore(merge): side", "side")

    assert not _passes(repository)


def test_a_docs_commit_with_a_breaking_change_footer_fails(repository: Repository) -> None:
    _bumped_on_branch(repository)
    _merge_branch(repository, "later", "docs: describe the new flow", body="BREAKING CHANGE: the flow changed")

    assert not _passes(repository)


def test_a_commit_that_does_not_raise_the_version_merged_after_the_bump_passes(repository: Repository) -> None:
    _bumped_on_branch(repository)
    _merge_branch(repository, "later", "ci: let the preview pass on a merged bump")

    assert _passes(repository)


def test_a_second_bump_after_the_first_fails(repository: Repository) -> None:
    _bumped_on_branch(repository)
    repository.commit("bump: version 0.2.0 → 0.2.1")

    results = _run_bump_preview(repository.root)

    assert "pending tag" not in results[0].stdout


def test_an_untagged_version_without_a_bump_commit_still_fails(repository: Repository) -> None:
    repository.commit("feat: add an optional limit to search()")
    repository.set_version("0.2.0")
    repository.commit("chore: set the version by hand")

    results = _run_bump_preview(repository.root)

    assert "pending tag" not in results[0].stdout


def test_a_commit_after_the_bump_still_fails(repository: Repository) -> None:
    repository.set_version("0.2.0")
    repository.commit("bump: version 0.1.0 → 0.2.0")
    repository.commit("fix: close the pool on shutdown")

    results = _run_bump_preview(repository.root)

    assert "pending tag" not in results[0].stdout


def test_a_commit_that_does_not_raise_the_version_may_follow_the_bump(repository: Repository) -> None:
    repository.set_version("0.2.0")
    repository.commit("bump: version 0.1.0 → 0.2.0")
    repository.commit("ci: let the preview pass on a merged bump")

    results = _run_bump_preview(repository.root)

    assert [result.returncode for result in results] == [0, 0], results[-1].stderr
    assert "release v0.2.0 pending tag" in results[0].stdout


def test_a_bump_to_another_version_does_not_count(repository: Repository) -> None:
    repository.set_version("0.3.0")
    repository.commit("bump: version 0.1.0 → 0.2.0")

    results = _run_bump_preview(repository.root)

    assert "pending tag" not in results[0].stdout


def test_without_any_release_tag_the_preview_is_unchanged(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    repository.set_version("0.1.0")
    repository.commit("bump: version 0.0.1 → 0.1.0")

    results = _run_bump_preview(repository.root)

    assert "pending tag" not in results[0].stdout


def test_bump_preview_runs_the_guard_inside_check() -> None:
    justfile = (ROOT / "Justfile").read_text()
    check_line = next(line for line in justfile.splitlines() if line.startswith("check: "))

    assert " bump-preview " in check_line
    assert "bump-preview:\n    uv run python scripts/bump-preview.py\n    uv run python scripts/check-breaking-change-bump.py\n" in justfile
