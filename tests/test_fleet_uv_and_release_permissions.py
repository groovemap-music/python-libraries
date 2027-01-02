"""The two failures that stopped v0.3.0: a lock written by another uv, and a release caller that grants too little.

CI's `Require the fleet uv version` step rejected `uv.lock` revision 3 (written by `just bump`
through the `uv` on `PATH`, not the `.mise.toml` pin), and the release run ended in
`startup_failure` because `release.yml` did not grant the `packages: write` that the pinned
reusable workflow declares. `just check` now applies both rules before CI does.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest


if TYPE_CHECKING:
    from types import ModuleType


ROOT = Path(__file__).resolve().parents[1]
GIT = ("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fleet = _load("check-fleet-uv")
permissions = _load("check-release-permissions")


def _repository(root: Path, *, revision: int, extra_lock: int | None = None) -> Path:
    (root / ".mise.toml").write_text('[tools]\nuv = "0.13.7"\n')
    (root / "uv.lock").write_text(f"version = 1\nrevision = {revision}\n")
    if extra_lock is not None:
        (root / "agent-tools").mkdir()
        (root / "agent-tools/uv.lock").write_text(f"version = 1\nrevision = {extra_lock}\n")
    subprocess.run([*GIT, "init", "--quiet"], cwd=root, check=True)  # noqa: S603
    subprocess.run([*GIT, "add", "."], cwd=root, check=True)  # noqa: S603
    return root


def test_lock_revision_written_by_another_uv_is_refused(tmp_path: Path) -> None:
    """8300858's lock (revision 3, written by the PATH uv during `just bump`) must fail."""
    problems = fleet.problems(_repository(tmp_path, revision=3), running="0.13.7")
    assert problems == ["uv.lock has lock revision 3, but fleet uv 0.13.7 writes 5; run `mise exec -- uv lock --refresh`"]


def test_every_tracked_lock_is_checked(tmp_path: Path) -> None:
    problems = fleet.problems(_repository(tmp_path, revision=5, extra_lock=3), running="0.13.7")
    assert [line.split(" has ")[0] for line in problems] == ["agent-tools/uv.lock"]


def test_fleet_uv_and_revision_pass(tmp_path: Path) -> None:
    assert fleet.problems(_repository(tmp_path, revision=5, extra_lock=5), running="0.13.7") == []


def test_another_uv_on_path_is_refused(tmp_path: Path) -> None:
    problems = fleet.problems(_repository(tmp_path, revision=5), running="0.12.1")
    assert len(problems) == 1
    assert "runs uv 0.12.1" in problems[0]


def test_bump_checks_the_uv_before_and_the_lock_after() -> None:
    """`cz bump` relocks with the PATH uv, so the recipe must refuse a wrong uv before it runs."""
    recipe = re.search(r"^bump:\n((?:    .*\n)+)", (ROOT / "Justfile").read_text(), re.MULTILINE)
    assert recipe is not None
    commands = [line.strip() for line in recipe.group(1).splitlines() if line.strip() and not line.strip().startswith("#")]
    guard = "python3 -I scripts/check-fleet-uv.py"
    assert commands[0] == guard
    assert commands[1] == "uv run python scripts/bump_keeping_release_notes.py"
    assert commands[-1] == guard


def test_check_runs_the_fleet_uv_guard_before_anything_syncs() -> None:
    """`just check` starts with `setup`, which depends on the guard, so no uv command runs before it."""
    lines = (ROOT / "Justfile").read_text().splitlines()
    assert next(line for line in lines if line.startswith("check:")).split()[1] == "setup"
    assert next(line for line in lines if line.startswith("setup:")).split()[1] == "fleet-uv-check"


def test_guard_script_fails_under_a_wrong_uv(tmp_path: Path) -> None:
    """End to end, as `just` runs it: a `uv` that reports another version makes the script exit 1."""
    shim = tmp_path / "uv"
    shim.write_text('#!/bin/sh\necho "uv 0.12.1 (test)"\n')
    shim.chmod(0o755)
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(ROOT / "scripts/check-fleet-uv.py")],
        cwd=ROOT,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "this shell runs uv 0.12.1" in result.stderr


def test_committed_locks_have_the_fleet_revision() -> None:
    assert fleet.problems(ROOT, check_tool=False) == []


CALLEE = """\
name: Release
on:
  workflow_call:
permissions:
  attestations: write
  contents: read
  id-token: write
  packages: write
jobs:
  release:
    runs-on: ubuntu-24.04
    steps: []
"""
OLD_CALLER = """\
permissions:
  attestations: write
  contents: read
  id-token: write
jobs:
  release:
    uses: groovemap-music/automation/.github/workflows/reusable-release.yml@0123456789abcdef0123456789abcdef01234567 # v0.0.1
"""


def test_old_release_caller_is_refused() -> None:
    """v0.3.0's release.yml (no `packages: write`) is what GitHub refused to start."""
    assert permissions.shortfalls(OLD_CALLER, CALLEE) == [
        "packages: write is declared by the reusable workflow, but .github/workflows/release.yml grants none"
    ]


def test_read_grant_is_not_enough_for_write() -> None:
    caller = OLD_CALLER.replace("  id-token: write\n", "  id-token: write\n  packages: read\n")
    assert permissions.shortfalls(caller, CALLEE) == [
        "packages: write is declared by the reusable workflow, but .github/workflows/release.yml grants read"
    ]


def test_job_level_permissions_of_the_callee_count() -> None:
    callee = CALLEE.replace("  packages: write\njobs:", "jobs:").replace("    runs-on", "    permissions:\n      packages: write\n    runs-on")
    assert permissions.shortfalls(OLD_CALLER, callee) != []


def test_current_release_caller_grants_what_the_callee_declares() -> None:
    assert permissions.shortfalls((ROOT / ".github/workflows/release.yml").read_text(), CALLEE) == []


@pytest.mark.parametrize("caller", [OLD_CALLER])
def test_script_exits_nonzero_on_the_old_caller(tmp_path: Path, caller: str) -> None:
    callee = tmp_path / "callee.yml"
    callee.write_text(CALLEE)
    assert permissions.shortfalls(caller, callee.read_text())


def _python3_scripts() -> list[Path]:
    """The scripts a recipe starts with the bare `python3` on PATH, which may be older than the pinned one."""
    justfile = (ROOT / "Justfile").read_text(encoding="utf-8")
    return sorted({ROOT / name for name in re.findall(r"python3 (?:-\w+ )*(scripts/[\w.-]+\.py)", justfile)})


def test_scripts_run_by_bare_python3_avoid_syntax_newer_than_python_3_8() -> None:
    """`except A, B:` without parentheses is Python 3.14 only: on an older `python3` it is a SyntaxError."""
    scripts = _python3_scripts()
    assert ROOT / "scripts/check-fleet-uv.py" in scripts
    for script in scripts:
        assert not re.search(r"^\s*except\s+[\w.]+\s*,", script.read_text(encoding="utf-8"), re.MULTILINE), script.name


_OLD_PYTHON = Path("/usr/bin/python3")


@pytest.mark.skipif(
    not _OLD_PYTHON.is_file() or subprocess.run([str(_OLD_PYTHON), "-c", "import tomllib"], check=False, capture_output=True).returncode == 0,  # noqa: S603
    reason="no python3 older than 3.11 at /usr/bin/python3",
)
def test_old_python3_stops_with_one_plain_line_not_a_syntax_error() -> None:
    result = subprocess.run([str(_OLD_PYTHON), "-I", str(ROOT / "scripts/check-fleet-uv.py")], check=False, capture_output=True, text=True)  # noqa: S603

    assert result.returncode == 1
    assert "SyntaxError" not in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    assert "needs Python 3.11 or newer" in result.stderr
    assert "mise exec -- just setup" in result.stderr
