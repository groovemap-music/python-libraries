"""Keep the replacement JSON codec's security and serialization contracts."""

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
