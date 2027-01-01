"""Keep the replacement JSON codec's security and serialization contracts."""

import datetime
import tomllib
from pathlib import Path

import meteorjson

from common.config import orjson_serializer


def test_colliding_object_keys_do_not_rewrite_authorization_fields() -> None:
    """Regression for the key-cache collision in CVE-2026-111182."""
    assert meteorjson.loads(b'{"admin":false,"group:tkim2bobgfja6gmln7n":true}') == {
        "admin": False,
        "group:tkim2bobgfja6gmln7n": True,
    }
    assert meteorjson.loads(b'{"group:tkim2bobgfja6gmln7n":true}') == {"group:tkim2bobgfja6gmln7n": True}


def test_logging_serializer_preserves_sorted_unicode_and_error_values() -> None:
    """The dependency replacement preserves the existing logging format."""
    result = orjson_serializer({"z": ValueError("bad input"), "a": "Björk"})
    assert result == '{"a":"Björk","z":"ValueError: bad input"}'


def test_meteorjson_is_replaced_before_its_maintenance_ends() -> None:
    """meteorjson is a temporary fork maintained until 2027-05-31: fail from 2027-05-01 while it is still required.

    The exit is orjson once it ships a fix for PYSEC-2026-4403 to PYSEC-2026-4406, or the standard library
    ``json``. See "meteorjson is a temporary fork" in docs/runtime.md.
    """
    pyproject = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())
    requires_it = any(dep.lower().startswith("meteorjson") for dep in pyproject["project"]["dependencies"])
    assert not requires_it or datetime.datetime.now(datetime.UTC).date() <= datetime.date(2027, 4, 30), (
        "meteorjson maintenance ends 2027-05-31: replace it (orjson once fixed, or the standard library json)"
    )
