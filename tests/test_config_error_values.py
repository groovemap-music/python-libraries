"""A rejected setting must be explained without being repeated.

Services log these errors when they stop. A password put in the wrong setting would reach the log,
and ``redact_secrets`` cannot recognise it with nothing around it. Every value here is made up.
"""

from __future__ import annotations

import os
import traceback
from typing import TYPE_CHECKING

import pytest

from common import config
from common.redaction import redact_secrets, redacted_exception_chain


if TYPE_CHECKING:
    from collections.abc import Callable


WORD = "made-up-word"
NUMBER = "70000700"


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith(("NEO4J_", "POSTGRES_", "RABBITMQ_", "VALKEY_")):
            monkeypatch.delenv(name)


def rejected(call: Callable[[], object]) -> str:
    """Return the error's message after checking everything a service could log about it."""
    with pytest.raises(ValueError) as raised:
        call()
    error = raised.value
    linked, seen = [error], []
    while linked:
        current = linked.pop()
        seen.append(f"{current!s} {current!r} {getattr(current, 'filename', None)}")
        linked.extend(link for link in (current.__cause__, current.__context__) if link is not None and link is not current)
    logged = "\n".join([*seen, redacted_exception_chain(error), "".join(traceback.format_exception_only(error))])
    for value in (WORD, NUMBER):
        assert value not in logged
    # The advice must still be readable in a service that cleans the text before logging it.
    assert redact_secrets(str(error)) == str(error)
    return str(error)


@pytest.mark.parametrize("value", [f"someone:{WORD}@db", f"someone: {WORD}@db ", f"[::1]:{WORD}@db", f"some@one:{WORD}"])
def test_credentials_in_postgres_host_are_explained_but_not_repeated(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("POSTGRES_HOST", value)
    message = rejected(config.get_postgres_hostport)
    assert message.startswith("POSTGRES_HOST port must be an integer")
    assert "seems to hold a user name or password" in message
    assert "such as db:5432" in message
    assert "POSTGRES_USERNAME and POSTGRES_PASSWORD" in message


@pytest.mark.parametrize(
    ("name", "value", "call", "advice"),
    [
        ("POSTGRES_HOST", f"db:{WORD}", config.get_postgres_hostport, "POSTGRES_HOST port must be an integer between 1 and 65535, and it is not"),
        ("POSTGRES_HOST", f"db:{NUMBER}", config.get_postgres_hostport, "between 1 and 65535, and it is outside that range"),
        ("POSTGRES_PORT", WORD, config.get_postgres_hostport, "between 1 and 65535, and it is not a whole number"),
        ("POSTGRES_PORT", NUMBER, config.get_postgres_hostport, "between 1 and 65535, and it is outside that range"),
        ("VALKEY_DB", WORD, config.valkey_db, "between 0 and 255, and it is not a whole number"),
        ("VALKEY_DB", NUMBER, config.valkey_db, "between 0 and 255, and it is outside that range"),
        ("VALKEY_TLS", WORD, config.valkey_tls_query, "true/1/yes/on or false/0/no/off"),
        ("VALKEY_TLS_VERIFY_HOSTNAME", WORD, config.valkey_tls_query, "true/1/yes/on or false/0/no/off"),
        ("VALKEY_TLS_CA_FILE", WORD, config.valkey_tls_query, "the path of an existing file, not the contents"),
        ("VALKEY_TLS_CERT_FILE", WORD, config.valkey_tls_query, "the path of an existing file, not the contents"),
        ("VALKEY_TLS_KEY_FILE", WORD, config.valkey_tls_query, "the path of an existing file, not the contents"),
        ("NEO4J_TLS_ENABLED", WORD, config.neo4j_security_kwargs, "true/1/yes/on or false/0/no/off"),
        ("NEO4J_TLS_VERIFY", WORD, config.neo4j_security_kwargs, "true/1/yes/on or false/0/no/off"),
        ("RABBITMQ_PASSWORD_FILE", WORD, config.get_amqp_url, "(No such file or directory). RABBITMQ_PASSWORD_FILE must be the path"),
    ],
)
def test_a_rejected_setting_is_named_and_explained_but_not_repeated(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, call: Callable[[], object], advice: str
) -> None:
    monkeypatch.setenv("VALKEY_TLS", "true")
    monkeypatch.setenv("NEO4J_TLS_ENABLED", "true")
    monkeypatch.setenv(name, value)
    message = rejected(call)
    assert name in message
    assert advice in message


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (f"someone:{WORD}@db:5432", f"[someone:{WORD}@db:5432]:5432"),
        ("someone@db", "someone@db:5432"),
        ("someone@db:6432", "someone@db:6432"),
        ("someone@db:", "someone@db:5432"),
    ],
)
def test_host_values_that_were_accepted_before_still_are(monkeypatch: pytest.MonkeyPatch, value: str, expected: str) -> None:
    """A patch release must not stop a service that used to start, even on a host that looks wrong."""
    monkeypatch.setenv("POSTGRES_HOST", value)
    assert config.get_postgres_hostport() == expected
