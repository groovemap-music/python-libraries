"""Fail when `just test-integration` selected integration tests but a test file ran none of them.

Every integration test skips itself when its backing service is not configured, and pytest exits 0
when everything skipped. A run with no `RABBITMQ_HOST` or `POSTGRES_HOST` therefore looked green
while proving nothing (`40 skipped`). This check reads the JUnit report of that run and requires
every test file that has integration tests to have passed at least one of them. A single skipped
test inside a file that did run is fine. In CI a test whose service is missing fails instead of skipping
(`tests/conftest.py`), so this check is the second guard, for a whole file that ran nothing.

Run it after `pytest -m integration --junitxml=<report>`: `scripts/check-integration-ran.py <report>`.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def outcomes_by_file(report: Path) -> dict[str, dict[str, int]]:
    """Return `{test file: {"passed": n, "skipped": n, "failed": n}}` from a JUnit report."""
    files: dict[str, dict[str, int]] = {}
    for case in ET.parse(report).getroot().iter("testcase"):  # noqa: S314
        parts = case.get("classname", "").split(".")
        name = next((part for part in parts if part.startswith("test_")), parts[-1])
        counts = files.setdefault(name + ".py", {"passed": 0, "skipped": 0, "failed": 0})
        if case.find("skipped") is not None:
            counts["skipped"] += 1
        elif case.find("failure") is not None or case.find("error") is not None:
            counts["failed"] += 1
        else:
            counts["passed"] += 1
    return files


def files_that_ran_nothing(files: dict[str, dict[str, int]]) -> list[str]:
    """Return the test files in which no integration test passed, sorted."""
    return sorted(name for name, counts in files.items() if counts["passed"] == 0)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check-integration-ran.py <junit.xml>", file=sys.stderr)
        return 2
    files = outcomes_by_file(Path(argv[1]))
    if not files:
        print("no integration tests were selected; is the `integration` marker still applied?", file=sys.stderr)
        return 1
    idle = files_that_ran_nothing(files)
    for name in sorted(files):
        counts = files[name]
        print(f"{name}: {counts['passed']} passed, {counts['skipped']} skipped, {counts['failed']} failed")
    if idle:
        print(
            "integration tests were selected but none ran in: "
            + ", ".join(idle)
            + ". Start the services and export the variables docs/maintaining.md lists under 'Integration tests'.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
