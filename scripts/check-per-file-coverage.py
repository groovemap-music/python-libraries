"""Fail when any one measured file's coverage is below the aggregate floor.

`[tool.coverage.report] fail_under` only gates the total, so a module can sit far below it while
the rest of the workspace carries the aggregate over the line (`src/common/config.py` once sat at
72% under a 96% total). This check applies that same `fail_under`, with the same `precision`
rounding coverage.py uses for the total, to every file in the data `just test` just recorded.

Run it after `pytest --cov`, from the repository root: it reads `.coverage` there.
"""

from __future__ import annotations

import json
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

import coverage


ROOT = Path(__file__).resolve().parents[1]


def coverage_policy(pyproject: Path) -> tuple[float, int]:
    """Return `(fail_under, precision)` from `[tool.coverage.report]`."""
    with pyproject.open("rb") as file:
        report = tomllib.load(file)["tool"]["coverage"]["report"]
    return float(report["fail_under"]), int(report.get("precision", 0))


def files_below_floor(files: dict[str, Any], floor: float, precision: int) -> list[tuple[str, float]]:
    """Return `(path, percent)` for each file in a coverage JSON `files` map that is below `floor`.

    Mirrors coverage.py's own fail-under test: the percentage is rounded to `precision` places
    before the comparison, and a floor of 100 accepts nothing short of 100. Files with no
    statements count as fully covered, as coverage.py reports them.
    """
    below = []
    for path, entry in sorted(files.items()):
        summary = entry["summary"]
        percent = float(summary["percent_covered"]) if summary["num_statements"] else 100.0
        failed = percent != 100.0 if floor == 100.0 else round(percent, precision) < floor
        if failed:
            below.append((path, percent))
    return below


def measured_files(data_file: Path, config_file: Path) -> dict[str, Any]:
    """Return the per-file section of a JSON report rendered from `data_file` under `config_file`."""
    if not data_file.is_file():
        raise SystemExit(f"ERROR no coverage data at {data_file}; run the tests with --cov first")
    cov = coverage.Coverage(data_file=str(data_file), config_file=str(config_file))
    cov.load()
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "coverage.json"
        cov.json_report(outfile=str(report))
        files: dict[str, Any] = json.loads(report.read_text())["files"]
    return files


def main() -> int:
    pyproject = ROOT / "pyproject.toml"
    floor, precision = coverage_policy(pyproject)
    files = measured_files(ROOT / ".coverage", pyproject)
    if not files:
        print("ERROR the coverage data measured no files", file=sys.stderr)
        return 1
    below = files_below_floor(files, floor, precision)
    for path, percent in below:
        print(f"ERROR {path} coverage {percent:.{precision}f}% is below the per-file floor of {floor:g}%", file=sys.stderr)
    if below:
        return 1
    print(f"Every one of {len(files)} measured files meets the per-file coverage floor of {floor:g}%.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
