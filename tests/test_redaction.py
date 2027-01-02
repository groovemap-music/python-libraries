"""Tests for credential redaction in log text."""

import time

import pytest

from common.redaction import redact_secrets, redacted_exception_chain


SECRET = "zzsecret"


@pytest.mark.parametrize(
    "text",
    [
        f"amqp://u:{SECRET}@h:5672/%2F",
        f"postgresql://u:a/{SECRET}@h/db",
        f"bolt://u:a@{SECRET}@h",
        f"redis://:{SECRET}@h",
        f"amqp://u:a#{SECRET}@h",
        f"connection failed: host=h user=u password={SECRET} dbname=x",
        f"password='{SECRET} x' host=h",
        f"password='a\\'b {SECRET}' host=h",
        f'password="{SECRET} x" host=h',
        f"postgresql://h/db?user=u&password={SECRET}",
        f"PGPASSWORD={SECRET}",
        f"host=h sslpassword={SECRET}",
        f'{{\\"password\\": \\"{SECRET}\\"}}',
        f"Authorization: Bearer {SECRET}",
        f"proxy-authorization: Basic {SECRET}",
        f"sent Bearer {SECRET}abc to the gateway",
        f"amqp://u:a {SECRET}@h/x",
        f"amqp://u:a/b {SECRET}@h",
        f"amqp://u:{SECRET} @h",
        f"InvalidPassword: password='a {SECRET}'",
        f"InvalidToken: password: {SECRET}",
        f"Authorization: Negotiate {SECRET}",
        f"Authorization: AWS4-HMAC-SHA256 Credential={SECRET}, SignedHeaders=host",
        f'Authorization: Digest username="u", response="{SECRET}", nonce="n"',
        f'authorization="Bearer {SECRET}"',
        f"amqp://u:{'x' * 300} {SECRET}@h",
        f"password={SECRET}: refused",
        f"api_key=sk_token_{SECRET}==",
        f"token={SECRET}_abc=",
        f"auth=('u', '{SECRET}')",
        f'auth: ("u", "{SECRET}")',
        f"{{'password': '{SECRET}'}}",
        f'{{"password":"{SECRET}"}}',
        f"PASSWORD = {SECRET}",
        f"DB_PASSWORD={SECRET}",
        f"token={SECRET}",
        f"b'password={SECRET}'",
        f"password='{SECRET} never closed",
    ],
)
def test_secrets_are_removed(text: str) -> None:
    assert SECRET not in redact_secrets(text)
    assert SECRET not in redact_secrets(text.encode())


def test_host_port_and_database_stay_readable() -> None:
    out = redact_secrets(f"could not connect to postgresql://svc:{SECRET}@db.internal:5432/app")
    assert out == "could not connect to postgresql://***@db.internal:5432/app"
    out = redact_secrets(f"host=db.internal port=5432 dbname=app password={SECRET}")
    assert "host=db.internal port=5432 dbname=app" in out


def test_text_without_secrets_is_unchanged() -> None:
    text = "amqp://mq.internal:5672/%2F refused; retry in 5s (password rules apply)"
    assert redact_secrets(text) == text


@pytest.mark.parametrize(
    "unit",
    [
        "a",
        "password='",
        'password=\\"',
        'password=\\"x\\\\\\',
        "auth=('a',",
        "authorization:",
        "bearer ",
        "a://u:a ",
        "a://u:b b ",
        "apassword ",
        "a" * 50 + "password",
        "amqp://" + "x" * 5,
        "password=",
        "a@",
        "://",
        "token:\\",
    ],
)
def test_redaction_is_linear_on_hostile_input(unit: str) -> None:
    text = unit * (100_000 // len(unit))
    start = time.perf_counter()
    redact_secrets(text)
    assert time.perf_counter() - start < 2


def test_chain_covers_cause_context_notes_and_groups() -> None:
    def leaf(where: str) -> OSError:
        return OSError(f"dial postgresql://u:{SECRET}@{where}/db")

    try:
        try:
            raise leaf("a")
        except OSError as inner:
            raise RuntimeError("down") from inner
    except RuntimeError as caught:
        cause_text = redacted_exception_chain(caught)
    assert SECRET not in cause_text
    assert "OSError" in cause_text
    assert "@a/db" in cause_text

    noted = ValueError("x")
    noted.add_note(f"password={SECRET}")
    group = ExceptionGroup("many", [leaf("b"), noted])
    text = redacted_exception_chain(group)
    assert SECRET not in text
    assert "ExceptionGroup" in text
    assert "@b/db" in text


def test_chain_survives_a_cycle_and_an_unprintable_exception() -> None:
    class Bad(Exception):
        def __str__(self) -> str:
            raise RuntimeError("no")

    a, b = ValueError("a"), ValueError("b")
    a.__cause__, b.__cause__ = b, a
    assert "ValueError" in redacted_exception_chain(a)
    assert "<unprintable>" in redacted_exception_chain(Bad())
