"""A rejected setting must be explained, and never repeated where a secret is easily pasted.

Services log these errors when they stop. A password in ``POSTGRES_HOST``, a private key file or a
``_FILE`` setting would reach the log, and ``redact_secrets`` cannot recognise it with nothing around
it. Other settings show their value, so a typo is easy to find. Every value here is made up.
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


@pytest.mark.parametrize(
    "value",
    [
        f"someone:{WORD}@db",
        f"someone:{WORD}@db:5432",
        f"{WORD}@db",
        f"{WORD}@db:5432",
        f"{WORD}@db:",
        f"someone: {WORD}@db ",
        f":{WORD}@db",
        f"someone:{WORD}:more@db:5432",
        f"someone:{WORD}@[::1]:5432",
        f"[someone:{WORD}@db]:5432",
        f"[::1]:{WORD}@db",
        f"some@one:{WORD}",
        f"postgresql://someone:{WORD}@db:5432/app",
        # Several hosts: a comma in the password must not pass for a socket entry.
        f"db1,{WORD}@db2",
        f"someone:{WORD},/more@db:5432",
        f"someone:{WORD},@db:5432",
    ],
)
def test_credentials_in_postgres_host_are_rejected_explained_and_not_repeated(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("POSTGRES_HOST", value)
    message = rejected(config.get_postgres_hostport)
    assert message.startswith("POSTGRES_HOST contains '@'")
    assert "seems to hold a user name or password" in message
    assert "such as db:5432" in message
    assert "POSTGRES_USERNAME and POSTGRES_PASSWORD" in message


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/var/run/postgresql", ("/var/run/postgresql", 5432)),
        ("/run/made@up", ("/run/made@up", 5432)),
        ("/run/made@up:6432", ("/run/made@up", 6432)),
        ("@abstract", ("@abstract", 5432)),
        ("@abstract:6432", ("@abstract", 6432)),
        ("@made@up", ("@made@up", 5432)),
        ("db1,@abstract", ("db1,@abstract", 5432)),
        ("::1,@abstract", ("::1,@abstract", 5432)),
        ("db1,db2", ("db1,db2", 5432)),
    ],
)
def test_unix_sockets_and_host_lists_are_left_alone(value: str, expected: tuple[str, int]) -> None:
    """libpq reads a leading "/" as a socket directory and a leading "@" as an abstract socket."""
    assert config.parse_postgres_host_port(value) == expected


@pytest.mark.parametrize(
    ("name", "value", "call", "advice"),
    [
        ("POSTGRES_HOST", f"db:{WORD}", config.get_postgres_hostport, "between 1 and 65535, and it is not a whole number"),
        ("POSTGRES_HOST", f"@abstract:{WORD}", config.get_postgres_hostport, "between 1 and 65535, and it is not a whole number"),
        ("POSTGRES_HOST", f"db:{NUMBER}", config.get_postgres_hostport, "between 1 and 65535, and it is outside that range"),
        ("VALKEY_TLS_KEY_FILE", WORD, config.valkey_tls_query, "the path of an existing file, not the contents"),
        ("RABBITMQ_PASSWORD_FILE", WORD, config.get_amqp_url, "(No such file or directory). RABBITMQ_PASSWORD_FILE must be the path"),
    ],
)
def test_a_setting_that_may_hold_a_secret_is_explained_but_not_repeated(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, call: Callable[[], object], advice: str
) -> None:
    monkeypatch.setenv("VALKEY_TLS", "true")
    monkeypatch.setenv(name, value)
    message = rejected(call)
    assert name in message
    assert advice in message
    assert message.endswith("The value is not shown because it may hold a secret.")


@pytest.mark.parametrize(
    ("name", "value", "call", "expected"),
    [
        ("POSTGRES_PORT", "54e2", config.get_postgres_hostport, "POSTGRES_PORT must be an integer, got '54e2'"),
        ("POSTGRES_PORT", "70000", config.get_postgres_hostport, "POSTGRES_PORT must be between 1 and 65535, got 70000"),
        ("VALKEY_DB", "one", config.valkey_db, "VALKEY_DB must be an integer, got 'one'"),
        ("VALKEY_DB", "999", config.valkey_db, "VALKEY_DB must be between 0 and 255, got 999"),
        ("VALKEY_TLS", "ture", config.valkey_tls_query, "VALKEY_TLS must be one of true/1/yes/on or false/0/no/off, got 'ture'"),
        (
            "VALKEY_TLS_VERIFY_HOSTNAME",
            "ture",
            config.valkey_tls_query,
            "VALKEY_TLS_VERIFY_HOSTNAME must be one of true/1/yes/on or false/0/no/off, got 'ture'",
        ),
        ("NEO4J_TLS_ENABLED", "ture", config.neo4j_security_kwargs, "NEO4J_TLS_ENABLED must be one of true/1/yes/on or false/0/no/off, got 'ture'"),
        ("NEO4J_TLS_VERIFY", "ture", config.neo4j_security_kwargs, "NEO4J_TLS_VERIFY must be one of true/1/yes/on or false/0/no/off, got 'ture'"),
        ("VALKEY_TLS_CA_FILE", "/no/ca.pem", config.valkey_tls_query, "VALKEY_TLS_CA_FILE must point to an existing file, got '/no/ca.pem'"),
        ("VALKEY_TLS_CERT_FILE", "/no/c.pem", config.valkey_tls_query, "VALKEY_TLS_CERT_FILE must point to an existing file, got '/no/c.pem'"),
    ],
)
def test_a_typo_in_another_setting_is_shown(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, call: Callable[[], object], expected: str
) -> None:
    monkeypatch.setenv("VALKEY_TLS", "true")
    monkeypatch.setenv("NEO4J_TLS_ENABLED", "true")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError) as raised:
        call()
    assert str(raised.value) == expected
