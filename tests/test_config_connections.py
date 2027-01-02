"""Behaviour tables for the connection helpers in `common.config`.

`parse_postgres_host_port` and `neo4j_security_kwargs` are public names, and the second decides
whether a service's Bolt connection verifies the server certificate. The secret-file reader and
the URL builders feed every service's connection to RabbitMQ, Neo4j and PostgreSQL. Each case
below states the result a service must get, not merely that no error is raised.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import neo4j
import pytest

from common import config


if TYPE_CHECKING:
    from pathlib import Path


_SETTINGS = (
    "NEO4J_HOST",
    "NEO4J_PORT",
    "NEO4J_TLS_ENABLED",
    "NEO4J_TLS_VERIFY",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "POSTGRES_POOL_MAX_SIZE",
    "POSTGRES_POOL_MIN_SIZE",
    "RABBITMQ_HOST",
    "RABBITMQ_PASSWORD",
    "RABBITMQ_PASSWORD_FILE",
    "RABBITMQ_PORT",
    "RABBITMQ_USERNAME",
    "RABBITMQ_USERNAME_FILE",
    "TEST_SECRET",
    "TEST_SECRET_FILE",
)


@pytest.fixture(autouse=True)
def isolated_connection_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Machine settings must not leak into any case."""
    for name in _SETTINGS:
        monkeypatch.delenv(name, raising=False)


def _set(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]) -> None:
    for name, value in settings.items():
        monkeypatch.setenv(name, value)


# --- parse_postgres_host_port -------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "default_port", "expected"),
    [
        # The forms the docstring promises.
        ("db", 5432, ("db", 5432)),
        ("pgbouncer:6432", 5432, ("pgbouncer", 6432)),
        ("[::1]", 5432, ("::1", 5432)),
        ("[::1]:6432", 5432, ("::1", 6432)),
        ("::1", 5432, ("::1", 5432)),
        ("", 5432, ("localhost", 5432)),
        (None, 5432, ("localhost", 5432)),
        # The embedded port wins over the default; the two are never concatenated.
        ("pgbouncer:6432", 5433, ("pgbouncer", 6432)),
        ("db", 5433, ("db", 5433)),
        ("[2001:db8::7]:6432", 5433, ("2001:db8::7", 6432)),
        ("2001:db8::7", 5433, ("2001:db8::7", 5433)),
        # Surrounding whitespace (a compose file's trailing space) is not part of the value.
        ("  pgbouncer:6432\n", 5432, ("pgbouncer", 6432)),
        ("   ", 5433, ("localhost", 5433)),
        # A port with no host before it keeps the default host.
        (":6432", 5432, ("localhost", 6432)),
        # The host is stripped, and an empty port uses the default.
        (" host : 6432 ", 5432, ("host", 6432)),
        ("[ ::1 ]:6432", 5432, ("::1", 6432)),
        ("host:", 5433, ("host", 5433)),
        ("host:1", 5432, ("host", 1)),
        ("host:65535", 5432, ("host", 65535)),
    ],
)
def test_parse_postgres_host_port(value: str | None, default_port: int, expected: tuple[str, int]) -> None:
    assert config.parse_postgres_host_port(value, default_port) == expected


@pytest.mark.parametrize("value", ["host:99999", "host:65536", "host:-5", "host:0", "host:abc", "[::1]:99999", "[::1]:x"])
def test_parse_postgres_host_port_rejects_bad_ports(value: str) -> None:
    with pytest.raises(ValueError, match="POSTGRES_HOST port"):
        config.parse_postgres_host_port(value)


@pytest.mark.parametrize("port", ["0", "70000", "abc"])
def test_build_postgres_connstr_rejects_a_bad_postgres_port(monkeypatch: pytest.MonkeyPatch, port: str) -> None:
    _set(monkeypatch, {"POSTGRES_PORT": port})
    with pytest.raises(ValueError, match="POSTGRES_PORT"):
        config.get_postgres_hostport()


def test_parse_postgres_host_port_defaults_to_the_standard_port() -> None:
    assert config.parse_postgres_host_port("db") == ("db", 5432)
    assert config.parse_postgres_host_port(None) == ("localhost", 5432)


# --- _build_postgres_connstr ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, "localhost:5432"),
        ({"POSTGRES_HOST": "db"}, "db:5432"),
        ({"POSTGRES_PORT": "5433"}, "localhost:5433"),
        ({"POSTGRES_HOST": "db", "POSTGRES_PORT": "5433"}, "db:5433"),
        # An embedded port wins over POSTGRES_PORT and is never concatenated with it.
        ({"POSTGRES_HOST": "pgbouncer:6432"}, "pgbouncer:6432"),
        ({"POSTGRES_HOST": "pgbouncer:6432", "POSTGRES_PORT": "5433"}, "pgbouncer:6432"),
        # IPv6 hosts come back bracketed so the result parses again.
        ({"POSTGRES_HOST": "::1"}, "[::1]:5432"),
        ({"POSTGRES_HOST": "[::1]", "POSTGRES_PORT": "5433"}, "[::1]:5433"),
        ({"POSTGRES_HOST": "[2001:db8::7]:6432", "POSTGRES_PORT": "5433"}, "[2001:db8::7]:6432"),
        ({"POSTGRES_HOST": "db", "POSTGRES_PORT": " 5433 "}, "db:5433"),
    ],
)
def test_build_postgres_connstr(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], expected: str) -> None:
    _set(monkeypatch, settings)
    assert config.get_postgres_hostport() == expected


@pytest.mark.parametrize("host", ["db", "pgbouncer:6432", "::1", "[::1]:6432", "2001:db8::7"])
def test_postgres_connstr_round_trips_through_the_parser(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    monkeypatch.setenv("POSTGRES_HOST", host)
    monkeypatch.setenv("POSTGRES_PORT", "5433")
    expected = config.parse_postgres_host_port(host, 5433)
    assert config.parse_postgres_host_port(config.get_postgres_hostport(), 1) == expected


# --- resolve_postgres_pool_sizes ------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "defaults", "expected"),
    [
        ({}, (2, 10), (2, 10)),
        ({"POSTGRES_POOL_MIN_SIZE": "1", "POSTGRES_POOL_MAX_SIZE": "4"}, (2, 10), (1, 4)),
        ({"POSTGRES_POOL_MAX_SIZE": " 6 "}, (2, 10), (2, 6)),
        # The fleet-wide max clamps a per-service default min that would exceed it.
        ({"POSTGRES_POOL_MAX_SIZE": "3"}, (5, 10), (3, 3)),
        ({"POSTGRES_POOL_MIN_SIZE": "8", "POSTGRES_POOL_MAX_SIZE": "4"}, (2, 10), (4, 4)),
        # Values that are not positive integers keep the service default.
        ({"POSTGRES_POOL_MIN_SIZE": "0", "POSTGRES_POOL_MAX_SIZE": "-3"}, (2, 10), (2, 10)),
        ({"POSTGRES_POOL_MIN_SIZE": "two", "POSTGRES_POOL_MAX_SIZE": ""}, (2, 10), (2, 10)),
        ({"POSTGRES_POOL_MAX_SIZE": "2.5"}, (1, 10), (1, 10)),
        # Defaults a caller gets wrong are still clamped to 1 <= min <= max.
        ({}, (0, 0), (1, 1)),
        ({}, (-3, 5), (1, 5)),
        ({}, (8, 4), (4, 4)),
    ],
)
def test_resolve_postgres_pool_sizes(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], defaults: tuple[int, int], expected: tuple[int, int]
) -> None:
    _set(monkeypatch, settings)
    assert config.resolve_postgres_pool_sizes(*defaults) == expected


# --- get_secret -----------------------------------------------------------------------------


def test_get_secret_reads_the_file_named_by_the_file_variable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_text("  from-file \n")
    monkeypatch.setenv("TEST_SECRET_FILE", str(secret))
    monkeypatch.setenv("TEST_SECRET", "from-env")

    assert config.get_secret("TEST_SECRET") == "from-file"
    assert config.get_secret("TEST_SECRET", "fallback") == "from-file"


def test_get_secret_fails_rather_than_falling_back_when_the_file_is_unreadable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    monkeypatch.setenv("TEST_SECRET_FILE", str(missing))
    monkeypatch.setenv("TEST_SECRET", "from-env")

    with pytest.raises(ValueError, match=r"Cannot read secret file for TEST_SECRET \(No such file or directory\)") as raised:
        config.get_secret("TEST_SECRET", "fallback")
    assert isinstance(raised.value.__cause__, FileNotFoundError)


def test_get_secret_does_not_put_the_secret_in_the_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TEST_SECRET_FILE", str(tmp_path))  # a directory: reading it fails
    monkeypatch.setenv("TEST_SECRET", "env-secret-value")

    with pytest.raises(ValueError, match="Cannot read secret file") as raised:
        config.get_secret("TEST_SECRET")
    assert "env-secret-value" not in str(raised.value)


@pytest.mark.parametrize(
    ("settings", "default", "expected"),
    [
        ({"TEST_SECRET": "from-env"}, None, "from-env"),
        ({"TEST_SECRET": "from-env"}, "fallback", "from-env"),
        ({}, "fallback", "fallback"),
        ({}, None, None),
        # An empty _FILE variable means "not set", not "read the current directory".
        ({"TEST_SECRET_FILE": "", "TEST_SECRET": "from-env"}, None, "from-env"),
        ({"TEST_SECRET_FILE": ""}, "fallback", "fallback"),
    ],
)
def test_get_secret_without_a_file(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], default: str | None, expected: str | None) -> None:
    _set(monkeypatch, settings)
    assert config.get_secret("TEST_SECRET", default) == expected


# --- _build_amqp_url ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({"RABBITMQ_PASSWORD": "pw"}, "amqp://groovemap:pw@rabbitmq:5672/%2F"),
        (
            {"RABBITMQ_USERNAME": "svc", "RABBITMQ_PASSWORD": "pw", "RABBITMQ_HOST": "mq.internal", "RABBITMQ_PORT": "5671"},
            "amqp://svc:pw@mq.internal:5671/%2F",
        ),
        # Credentials are quoted so a reserved character cannot change the URL's structure.
        ({"RABBITMQ_USERNAME": "a@b", "RABBITMQ_PASSWORD": "p:/@?#% w"}, "amqp://a%40b:p%3A%2F%40%3F%23%25%20w@rabbitmq:5672/%2F"),
    ],
)
def test_build_amqp_url(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], expected: str) -> None:
    _set(monkeypatch, settings)
    assert config.get_amqp_url() == expected


@pytest.mark.parametrize("settings", [{}, {"RABBITMQ_PASSWORD": ""}, {"RABBITMQ_PASSWORD_FILE": ""}, {"RABBITMQ_USERNAME": "svc"}])
def test_build_amqp_url_without_a_password_stops(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]) -> None:
    _set(monkeypatch, settings)
    with pytest.raises(ValueError, match=r"^RABBITMQ_PASSWORD is not set: set RABBITMQ_PASSWORD or RABBITMQ_PASSWORD_FILE$"):
        config.get_amqp_url()


def test_build_amqp_url_with_an_empty_password_file_stops(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "password").write_text("\n")
    monkeypatch.setenv("RABBITMQ_PASSWORD_FILE", str(tmp_path / "password"))
    monkeypatch.setenv("RABBITMQ_PASSWORD", "env-pass")
    with pytest.raises(ValueError, match="RABBITMQ_PASSWORD is not set"):
        config.get_amqp_url()


def test_build_amqp_url_reads_credentials_from_secret_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "user").write_text("file-user\n")
    (tmp_path / "password").write_text("file:pass\n")
    monkeypatch.setenv("RABBITMQ_USERNAME_FILE", str(tmp_path / "user"))
    monkeypatch.setenv("RABBITMQ_PASSWORD_FILE", str(tmp_path / "password"))
    monkeypatch.setenv("RABBITMQ_PASSWORD", "env-pass")

    assert config.get_amqp_url() == "amqp://file-user:file%3Apass@rabbitmq:5672/%2F"


# --- _build_neo4j_uri -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, "bolt://localhost:7687"),
        ({"NEO4J_HOST": "neo4j"}, "bolt://neo4j:7687"),
        ({"NEO4J_HOST": "neo4j", "NEO4J_PORT": "7688"}, "bolt://neo4j:7688"),
        # A full URI passes through unchanged: its scheme and port win over NEO4J_PORT.
        ({"NEO4J_HOST": "neo4j+s://xxxxx.databases.neo4j.io", "NEO4J_PORT": "7688"}, "neo4j+s://xxxxx.databases.neo4j.io"),
        ({"NEO4J_HOST": "neo4j://cluster:7690"}, "neo4j://cluster:7690"),
        ({"NEO4J_HOST": "bolt+ssc://graph:7687"}, "bolt+ssc://graph:7687"),
    ],
)
def test_build_neo4j_uri(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], expected: str) -> None:
    _set(monkeypatch, settings)
    assert config.get_neo4j_uri() == expected


# --- neo4j_security_kwargs ------------------------------------------------------------------


@pytest.mark.parametrize("enabled", [None, "", "false", "0", "no", "off", "FALSE"])
def test_neo4j_tls_off_leaves_the_driver_defaults(monkeypatch: pytest.MonkeyPatch, enabled: str | None) -> None:
    if enabled is not None:
        monkeypatch.setenv("NEO4J_TLS_ENABLED", enabled)
    monkeypatch.setenv("NEO4J_TLS_VERIFY", "false")  # irrelevant while TLS is off

    assert config.neo4j_security_kwargs() == {}


@pytest.mark.parametrize("enabled", ["true", "1", "yes", "on", "ON", "TRUE", "Yes", " true "])
@pytest.mark.parametrize("verify", [None, "", "true", "1", "yes", "on", "TRUE"])
def test_neo4j_tls_verifies_the_certificate_unless_verification_is_explicitly_off(
    monkeypatch: pytest.MonkeyPatch, enabled: str, verify: str | None
) -> None:
    """Verification is on by default and with every truthy spelling, so TLS is never MITM-able by accident."""
    monkeypatch.setenv("NEO4J_TLS_ENABLED", enabled)
    if verify is not None:
        monkeypatch.setenv("NEO4J_TLS_VERIFY", verify)

    with patch.object(config.logger, "warning") as warning:
        kwargs = config.neo4j_security_kwargs()

    assert set(kwargs) == {"encrypted", "trusted_certificates"}
    assert kwargs["encrypted"] is True
    assert isinstance(kwargs["trusted_certificates"], neo4j.TrustSystemCAs)
    warning.assert_not_called()


@pytest.mark.parametrize("verify", ["false", "0", "no", "off", "OFF", "FALSE", " No "])
def test_neo4j_tls_without_verification_trusts_any_certificate_and_says_so(monkeypatch: pytest.MonkeyPatch, verify: str) -> None:
    monkeypatch.setenv("NEO4J_TLS_ENABLED", "true")
    monkeypatch.setenv("NEO4J_TLS_VERIFY", verify)

    with patch.object(config.logger, "warning") as warning:
        kwargs = config.neo4j_security_kwargs()

    assert set(kwargs) == {"encrypted", "trusted_certificates"}
    assert kwargs["encrypted"] is True
    assert isinstance(kwargs["trusted_certificates"], neo4j.TrustAll)
    warning.assert_called_once()
    assert "WITHOUT certificate verification" in warning.call_args.args[0]


@pytest.mark.parametrize("name", ["NEO4J_TLS_ENABLED", "NEO4J_TLS_VERIFY"])
@pytest.mark.parametrize("value", ["enable", "tru", "y", "2", "disabled", "of"])
def test_neo4j_tls_flags_reject_unrecognized_values(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    """A typo must fail loudly, never leave Bolt in plaintext or silently drop verification."""
    monkeypatch.setenv("NEO4J_TLS_ENABLED", "true")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        config.neo4j_security_kwargs()


def test_neo4j_tls_on_enables_encryption(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reported case: NEO4J_TLS_ENABLED=on used to return {} (plaintext)."""
    monkeypatch.setenv("NEO4J_TLS_ENABLED", "on")

    kwargs = config.neo4j_security_kwargs()

    assert kwargs["encrypted"] is True
    assert isinstance(kwargs["trusted_certificates"], neo4j.TrustSystemCAs)


def test_neo4j_security_kwargs_are_accepted_by_the_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    """The kwargs construct a real driver (no connection is opened until first use)."""
    monkeypatch.setenv("NEO4J_TLS_ENABLED", "true")
    driver = neo4j.GraphDatabase.driver("bolt://localhost:7687", auth=("neo4j", "unused"), **config.neo4j_security_kwargs())
    driver.close()


# --- the private names services still import ------------------------------------------------


def test_the_private_connection_helpers_answer_like_the_public_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_HOST", "pg:6432")
    monkeypatch.setenv("RABBITMQ_HOST", "mq")
    monkeypatch.setenv("RABBITMQ_PASSWORD", "pw")
    monkeypatch.setenv("NEO4J_HOST", "graph")
    monkeypatch.setenv("VALKEY_HOST", "cache")

    assert config._build_postgres_connstr() == config.get_postgres_hostport() == "pg:6432"
    assert config._build_amqp_url() == config.get_amqp_url()
    assert config._build_neo4j_uri() == config.get_neo4j_uri()
    assert config._build_valkey_url() == config.get_valkey_url()


@pytest.mark.parametrize(
    ("value", "expected"), [("true", True), (" YES ", True), ("1", True), ("on", False), ("false", False), ("", False), (None, False)]
)
def test_is_truthy_keeps_the_permissive_parsing_services_import(value: str | None, expected: bool) -> None:
    assert config._is_truthy(value) is expected
