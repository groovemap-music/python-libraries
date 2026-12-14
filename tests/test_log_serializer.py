"""The JSON log serializer uses the standard library and writes what orjson used to write."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import textwrap
import tomllib
import uuid
from datetime import UTC, date, datetime, time, timedelta, timezone
from enum import Enum, IntEnum, StrEnum
from pathlib import Path
from typing import Any

import pytest

from common.config import json_serializer, orjson_serializer


REPO_ROOT = Path(__file__).resolve().parents[1]


class Colour(Enum):
    RED = "red"


class Level(IntEnum):
    ONE = 1


class Kind(StrEnum):
    A = "a"


@dataclasses.dataclass
class Point:
    x: int
    when: datetime


def test_logging_works_with_orjson_unavailable() -> None:
    """setup_logging must not import orjson: 3.13.0 has open dumps() heap-overflow advisories."""
    script = textwrap.dedent(
        """
        import sys
        sys.modules["orjson"] = None  # any `import orjson` now raises ImportError

        import structlog
        from common.config import setup_logging

        setup_logging("svc", level="INFO", log_file=None)
        structlog.get_logger("t").info("hello", items=["é", 1, None])
        """
    )
    result = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LOG_FILE": ""},
    )
    assert result.returncode == 0, result.stderr
    record = json.loads(result.stdout.splitlines()[-1])
    assert record["event"] == "hello"
    assert record["items"] == ["é", 1, None]
    assert "orjson" not in result.stderr


def test_orjson_is_not_a_runtime_dependency() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]
    declared = [*project["dependencies"], *(dep for deps in project["optional-dependencies"].values() for dep in deps)]
    assert not [dep for dep in declared if dep.lower().startswith("orjson")]


def test_output_is_compact_sorted_and_keeps_non_ascii() -> None:
    record = {"b": 1, "a": "é ünï 🎵", "n": None, "t": True, "f": 1.5, "l": [1, (2, 3)], "nest": {"z": 1, "y": 2}}

    assert json_serializer(record) == ('{"a":"é ünï 🎵","b":1,"f":1.5,"l":[1,[2,3]],"n":null,"nest":{"y":2,"z":1},"t":true}')


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime(2026, 12, 14, 10, 0, 0, 123456, tzinfo=UTC), "2026-12-14T10:00:00.123456+00:00"),
        (datetime(2026, 1, 2, 3, 4, 5), "2026-01-02T03:04:05"),
        (datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=-5))), "2026-01-01T00:00:00-05:00"),
        (date(2026, 1, 2), "2026-01-02"),
        (time(1, 2, 3), "01:02:03"),
        (uuid.UUID(int=5), "00000000-0000-0000-0000-000000000005"),
        (Colour.RED, "red"),
        (Level.ONE, 1),
        (Kind.A, "a"),
        (ValueError("boom"), "ValueError: boom"),
        (b"x", "b'x'"),
        ({1}, "{1}"),
    ],
)
def test_values_json_cannot_encode_are_written_as_orjson_wrote_them(value: Any, expected: Any) -> None:
    assert json.loads(json_serializer({"v": value})) == {"v": expected}


def test_dataclass_is_written_as_an_object() -> None:
    point = Point(1, datetime(2026, 1, 1, tzinfo=UTC))

    assert json_serializer({"p": point}) == '{"p":{"when":"2026-01-01T00:00:00+00:00","x":1}}'


def test_non_finite_floats_are_null_so_the_line_stays_valid_json() -> None:
    @dataclasses.dataclass
    class Reading:
        value: float

    line = json_serializer({"nan": float("nan"), "inf": [float("-inf")], "ok": 1.0, "r": Reading(float("inf"))})

    assert line == '{"inf":[null],"nan":null,"ok":1.0,"r":{"value":null}}'
    assert json.loads(line)["ok"] == 1.0


def test_circular_reference_still_raises() -> None:
    cyclic: dict[str, Any] = {}
    cyclic["self"] = cyclic

    with pytest.raises(ValueError, match="Circular reference"):
        json_serializer(cyclic)


def test_old_name_is_kept_for_existing_imports() -> None:
    assert orjson_serializer is json_serializer
