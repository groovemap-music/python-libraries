"""Executable contract for the workspace-wide coverage floor."""

import re
import runpy
import tomllib
from pathlib import Path
from typing import Any

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
AGGREGATE_COVERAGE_FLOOR = 93
PER_FILE_CHECK = runpy.run_path(str(REPO_ROOT / "scripts/check-per-file-coverage.py"))


def _toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as file:
        return tomllib.load(file)


def test_workspace_packages_cannot_weaken_the_aggregate_coverage_floor() -> None:
    """Every package override must preserve the measured aggregate floor."""
    root_config = _toml(REPO_ROOT / "pyproject.toml")
    root_report = root_config["tool"]["coverage"]["report"]

    assert root_report["fail_under"] == AGGREGATE_COVERAGE_FLOOR
    assert root_report["precision"] == 2

    for member in root_config["tool"]["uv"]["workspace"]["members"]:
        member_report = _toml(REPO_ROOT / member / "pyproject.toml")["tool"]["coverage"]["report"]
        assert member_report["fail_under"] >= AGGREGATE_COVERAGE_FLOOR, member
        assert member_report["precision"] == root_report["precision"], member


def test_ci_uses_the_root_aggregate_coverage_gate() -> None:
    """The CI alias must retain one root-configured measurement across the namespace."""
    justfile = (REPO_ROOT / "Justfile").read_text()
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text()
    codecov = (REPO_ROOT / "codecov.yml").read_text()

    assert re.search(r"^test:\n    uv run pytest .* --cov=common ", justfile, flags=re.MULTILINE)
    assert re.search(r"^coverage: test$", justfile, flags=re.MULTILINE)
    assert "--cov-fail-under" not in justfile
    assert "coverage-command: just coverage" in workflow
    assert f"target: {AGGREGATE_COVERAGE_FLOOR}%" in codecov
    assert "threshold: 0%" in codecov


def test_the_coverage_gate_also_holds_every_file_to_the_floor() -> None:
    """`just test` (and so CI's `just coverage`) runs the per-file check right after measuring."""
    justfile = (REPO_ROOT / "Justfile").read_text()

    assert re.search(
        r"^test:\n    uv run pytest .* --cov=common .*\n    uv run python scripts/check-per-file-coverage\.py\n",
        justfile,
        flags=re.MULTILINE,
    )
    assert PER_FILE_CHECK["coverage_policy"](REPO_ROOT / "pyproject.toml") == (AGGREGATE_COVERAGE_FLOOR, 2)


def _file(percent: float, statements: int = 100) -> dict[str, Any]:
    return {"summary": {"percent_covered": percent, "num_statements": statements}}


@pytest.mark.parametrize(
    ("files", "floor", "precision", "below"),
    [
        # The reviewed scenario: one module far under the floor inside a passing aggregate.
        (
            {"src/common/config.py": _file(72.37), "src/common/batch.py": _file(99.0), "src/common/events.py": _file(100.0)},
            93.0,
            2,
            [("src/common/config.py", 72.37)],
        ),
        ({"a.py": _file(93.0), "b.py": _file(97.5)}, 93.0, 2, []),
        # Rounded to `precision` first, the way coverage.py gates the total.
        ({"a.py": _file(92.996)}, 93.0, 2, []),
        ({"a.py": _file(92.994)}, 93.0, 2, [("a.py", 92.994)]),
        ({"a.py": _file(92.6)}, 93.0, 0, []),
        # A 100% floor accepts nothing short of 100, however it rounds.
        ({"a.py": _file(99.999)}, 100.0, 2, [("a.py", 99.999)]),
        # A file with no statements has nothing to miss.
        ({"empty.py": _file(0.0, statements=0)}, 93.0, 2, []),
        ({"a.py": _file(10.0), "b.py": _file(50.0)}, 93.0, 2, [("a.py", 10.0), ("b.py", 50.0)]),
    ],
)
def test_files_below_floor(files: dict[str, Any], floor: float, precision: int, below: list[tuple[str, float]]) -> None:
    assert PER_FILE_CHECK["files_below_floor"](files, floor, precision) == below


def test_coverage_page_states_the_enforced_floor_and_no_stale_measurements() -> None:
    """`docs/coverage.md` documents the policy; it must agree with the config and carry no run results."""
    page = (REPO_ROOT / "docs/coverage.md").read_text()
    floor = _toml(REPO_ROOT / "pyproject.toml")["tool"]["coverage"]["report"]["fail_under"]

    assert re.findall(r"enforced floor is \*\*(\d+)%\*\*", page) == [str(floor)]
    # Per-run measurements go stale: no coverage percentages beyond the floor, no test counts, no revisions.
    assert not re.search(r"\d+\.\d{2}%", page.replace("93.39%", "")), "measured percentage in coverage.md"
    assert not re.search(r"\b\d[\d,]* (tests?|statements)\b", page), "test or statement count in coverage.md"
    assert not re.search(r"measured at `?[0-9a-f]{7,}", page), "measurement revision in coverage.md"
    assert "| Distribution |" not in page
