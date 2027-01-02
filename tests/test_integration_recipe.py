"""Contract for `just test-integration` and the maintaining guide instructions for running it."""

import re
import runpy
from pathlib import Path
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK = runpy.run_path(str(REPO_ROOT / "scripts/check-integration-ran.py"))
ENV_READ = re.compile(r"""environ\.get\(\s*["']([A-Z0-9_]+)["']""")


def _integration_files() -> list[Path]:
    return sorted(
        path for path in (REPO_ROOT / "tests").glob("test_*.py") if path.name != Path(__file__).name and "pytest.mark.integration" in path.read_text()
    )


def _report(tmp_path: Path, cases: dict[str, list[str]]) -> Path:
    """Write a JUnit report from `{test file: [outcome, ...]}` with outcomes passed|skipped|failed."""
    body = []
    for name, outcomes in cases.items():
        for index, outcome in enumerate(outcomes):
            inner = {"passed": "", "skipped": "<skipped/>", "failed": "<failure/>"}[outcome]
            body.append(f'<testcase classname="tests.{name}" name="t{index}">{inner}</testcase>')
    report = tmp_path / "junit.xml"
    report.write_text(f"<testsuites><testsuite>{''.join(body)}</testsuite></testsuites>")
    return report


def test_recipe_checks_that_the_selected_tests_actually_ran() -> None:
    justfile = (REPO_ROOT / "Justfile").read_text()

    assert re.search(
        r"^test-integration:\n    uv run pytest -m integration --junitxml=(\S+)\n"
        r"    uv run python scripts/check-integration-ran\.py \1\n",
        justfile,
        flags=re.MULTILINE,
    )


def test_a_run_where_every_test_skipped_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = _report(tmp_path, {"test_a": ["skipped", "skipped"], "test_b": ["passed"]})

    assert CHECK["main"](["check", str(report)]) == 1
    assert "none ran in: test_a.py" in capsys.readouterr().err


def test_a_file_that_ran_may_still_skip_some_of_its_tests(tmp_path: Path) -> None:
    report = _report(tmp_path, {"test_a": ["passed", "skipped"], "test_b": ["passed"]})

    assert CHECK["main"](["check", str(report)]) == 0


def test_an_empty_selection_and_a_missing_argument_fail(tmp_path: Path) -> None:
    assert CHECK["main"](["check", str(_report(tmp_path, {}))]) == 1
    assert CHECK["main"](["check"]) == 2


def test_a_failing_test_is_not_counted_as_having_run(tmp_path: Path) -> None:
    files = CHECK["outcomes_by_file"](_report(tmp_path, {"test_a": ["failed"]}))

    assert CHECK["files_that_ran_nothing"](files) == ["test_a.py"]


def test_the_maintaining_guide_documents_every_integration_file_and_variable() -> None:
    readme = (REPO_ROOT / "docs/maintaining.md").read_text()
    files = _integration_files()

    assert len(files) == 7
    for path in files:
        assert f"`tests/{path.name}`" in readme, f"maintaining guide does not list {path.name}"
        for variable in ENV_READ.findall(path.read_text()):
            assert f"`{variable}`" in readme, f"maintaining guide does not document {variable} (read by {path.name})"


def test_the_maintaining_guide_gives_the_same_container_commands_as_ci() -> None:
    readme = (REPO_ROOT / "docs/maintaining.md").read_text()
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text()

    for image in re.findall(r"(?:rabbitmq|postgres|neo4j):[\w.-]+@sha256:[0-9a-f]{64}", workflow):
        assert image in readme, f"maintaining guide does not use the image CI pins: {image}"


def test_maintaining_guide_states_no_test_counts() -> None:
    """Counts of integration tests drift with every new test; the recipe reports the real ones."""
    guide = (REPO_ROOT / "docs/maintaining.md").read_text()
    section = guide.split("## Integration tests", 1)[1].split("\n## ", 1)[0]

    assert not re.search(r"\b\d+\s+(?:\w+\s+)?tests?\b", section), "say what a run needs, not how many tests it has"
