"""The documented examples run as written, and the docs show exactly the files that run.

Each example under ``docs/examples`` is executed as a script. The pages quote them verbatim, so a
page cannot drift from the code that the test ran.
"""

from __future__ import annotations

import runpy
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "docs" / "examples"
PAGES = {
    "run_delivery.py": "docs/runtime.md",
    "async_batch_engine.py": "docs/runtime.md",
    "write_admission.py": "docs/runtime.md",
    "async_postgresql_pool.py": "docs/runtime.md",
    "health_server.py": "docs/runtime.md",
    "agent_tools_search.py": "docs/agent-tools.md",
}


def _fake_connection() -> AsyncMock:
    connection = AsyncMock()
    connection.closed = False
    connection.broken = False
    cursor = AsyncMock()
    cursor.fetchone = AsyncMock(return_value=(1,))
    cursor.__aenter__ = AsyncMock(return_value=cursor)
    cursor.__aexit__ = AsyncMock(return_value=None)
    connection.cursor = Mock(return_value=cursor)
    return connection


def test_every_example_is_listed_and_listed_examples_exist() -> None:
    assert {path.name for path in EXAMPLES.glob("*.py")} == set(PAGES)


@pytest.mark.parametrize("name", sorted(PAGES))
def test_example_runs_as_written(name: str) -> None:
    with patch("common.postgres_resilient.psycopg.AsyncConnection.connect", AsyncMock(side_effect=lambda **_: _fake_connection())):
        runpy.run_path(str(EXAMPLES / name), run_name="__main__")


@pytest.mark.parametrize("name", sorted(PAGES))
def test_example_is_short_enough_to_read(name: str) -> None:
    lines = [line for line in (EXAMPLES / name).read_text().splitlines() if line.strip()]
    assert 10 <= len(lines) <= 25, f"{name} has {len(lines)} non-blank lines"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_page_quotes_the_example_verbatim(name: str) -> None:
    source = (EXAMPLES / name).read_text()
    assert f"```python\n{source}```" in (ROOT / PAGES[name]).read_text(), f"{PAGES[name]} must quote docs/examples/{name} as is"
