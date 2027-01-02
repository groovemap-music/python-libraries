"""No connection failure written by this library may carry a credential.

Each test makes a connect, a retry, a breaker and a close fail with an error whose message and
whose cause hold a made-up password, then checks everything the logging system captured, tracebacks
included. The exception that reaches the caller is left as it was raised.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, Mock, patch

import pytest
from neo4j.exceptions import ServiceUnavailable
from psycopg import OperationalError

from common import runtime_metrics, tracing
from common.db_resilience import (
    AsyncResilientConnection,
    CircuitBreakerConfig,
    ConnectionEstablishmentError,
    ExponentialBackoff,
    ResilientConnection,
)
from common.neo4j_resilient import ResilientNeo4jDriver, with_async_neo4j_retry, with_neo4j_retry
from common.postgres_resilient import AsyncPostgreSQLPool
from common.rabbitmq_resilient import AsyncResilientRabbitMQ, ResilientRabbitMQConnection
from common.redaction import redacted_traceback


SECRET = "zz-made-up-pw-91"
FAST = ExponentialBackoff(initial_delay=0.001, max_delay=0.002, jitter=False)
# Text that holds no secret and must reach the log word for word.
PLAIN = (
    'connection to server at "db.internal" (10.0.0.5), port 5432 failed: FATAL: password authentication failed for user "groovemap" (SQLSTATE 28P01)'
)


def leaky(kind: type[Exception] = OSError) -> Exception:
    """An error that quotes a connection string, with a second copy in its cause."""
    inner = OSError(f"dial amqp://svc:{SECRET}@broker:5672/vh failed; password={SECRET}")
    outer = kind(f"{PLAIN}; conninfo=postgresql://svc:{SECRET}@db.internal:5432/app?sslpassword={SECRET}")
    outer.__cause__ = inner
    return outer


def captured(caplog: pytest.LogCaptureFixture) -> str:
    """Everything logging recorded: messages, arguments and formatted tracebacks."""
    formatter = logging.Formatter()
    return "\n".join(f"{formatter.format(r)}\n{r.args!r}\n{r.__dict__.get('exc_text')}" for r in caplog.records)


def assert_clean(caplog: pytest.LogCaptureFixture) -> str:
    text = captured(caplog)
    assert text.strip()
    assert SECRET not in text
    return text


def assert_caller_sees_original(caught: BaseException) -> None:
    """Only what the library writes is cleaned: the raised chain keeps its text."""
    chain, seen = [], caught
    while seen is not None:
        chain.append(str(seen))
        seen = seen.__cause__
    assert SECRET in " ".join(chain)


@pytest.fixture(autouse=True)
def _log_everything(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)


class TestPostgres:
    @pytest.mark.asyncio
    async def test_connect_retry_breaker_and_close(self, caplog: pytest.LogCaptureFixture) -> None:
        params = {"host": "h", "port": 5432, "dbname": "d", "user": "u", "password": SECRET}
        err = leaky(OperationalError)
        with patch("common.postgres_resilient.psycopg.AsyncConnection.connect", side_effect=err):
            pool = AsyncPostgreSQLPool(connection_params=params, min_connections=1, max_connections=2, max_retries=2)
            pool.backoff = FAST
            await pool.initialize()
            with pytest.raises(ConnectionEstablishmentError) as caught:
                async with pool.connection():
                    pass
            assert_caller_sees_original(caught.value)
            for _ in range(pool.circuit_breaker.config.failure_threshold + 1):
                with pytest.raises(Exception):  # noqa: B017
                    await pool._create_connection()
            await pool.close()
        text = assert_clean(caplog)
        assert "password authentication failed for user" in text
        assert "SQLSTATE 28P01" in text
        assert "db.internal" in text
        assert "Circuit breaker OPEN" in text
        assert "connection attempt 1 failed" in text

    @pytest.mark.asyncio
    async def test_a_message_without_a_secret_is_unchanged(self, caplog: pytest.LogCaptureFixture) -> None:
        with patch("common.postgres_resilient.psycopg.AsyncConnection.connect", side_effect=OperationalError(PLAIN)):
            pool = AsyncPostgreSQLPool(connection_params={"host": "h"}, min_connections=1, max_connections=1, max_retries=1)
            pool.backoff = FAST
            await pool.initialize()
            await pool.close()
        assert f"Failed to create initial connection: {PLAIN}" in captured(caplog)


class TestDbResilience:
    def _config(self) -> CircuitBreakerConfig:
        return CircuitBreakerConfig(name="X", failure_threshold=2, expected_exception=(Exception,))

    def test_sync_connect_retry_breaker_test_and_close(self, caplog: pytest.LogCaptureFixture) -> None:
        err = leaky()
        conn = Mock()
        conn.close.side_effect = leaky()
        conn_test = Mock(side_effect=leaky())
        resilient = ResilientConnection(
            connection_factory=Mock(side_effect=err),
            connection_test=conn_test,
            circuit_breaker=None,
            backoff=FAST,
            max_retries=2,
            name="DB",
        )
        with pytest.raises(ConnectionEstablishmentError) as caught:
            resilient.get_connection()
        assert_caller_sees_original(caught.value)
        for _ in range(2):
            with pytest.raises(Exception):  # noqa: B017
                resilient.get_connection()
        assert resilient._test_connection(conn) is False
        resilient._close_connection(conn)
        text = assert_clean(caplog)
        assert "Connection attempt 1 failed" in text
        assert "Connection test failed" in text
        assert "Error closing connection" in text

    @pytest.mark.asyncio
    async def test_async_connect_retry_and_test(self, caplog: pytest.LogCaptureFixture) -> None:
        resilient = AsyncResilientConnection(
            connection_factory=AsyncMock(side_effect=leaky()),
            connection_test=AsyncMock(side_effect=leaky()),
            circuit_breaker=None,
            backoff=FAST,
            max_retries=2,
            name="ADB",
        )
        with pytest.raises(ConnectionEstablishmentError) as caught:
            await resilient.get_connection()
        assert_caller_sees_original(caught.value)
        assert await resilient._test_connection(Mock()) is False
        bad = AsyncMock()
        bad.aclose.side_effect = leaky()
        resilient._connection = bad
        await resilient.close()
        text = assert_clean(caplog)
        assert "Connection attempt 1 failed" in text
        assert "Connection test failed" in text
        assert "Error closing connection" in text


class TestNeo4j:
    @patch("common.neo4j_resilient.GraphDatabase")
    def test_uri_connect_retry_breaker_health_and_close(self, graph_db: Mock, caplog: pytest.LogCaptureFixture) -> None:
        driver_obj = Mock()
        driver_obj.session.side_effect = leaky()
        driver_obj.close.side_effect = leaky()
        graph_db.driver.return_value = driver_obj
        resilient = ResilientNeo4jDriver(f"bolt://neo4j:{SECRET}@graph.internal:7687", ("neo4j", SECRET), max_retries=2, backoff=FAST)
        for _ in range(4):
            with pytest.raises(ConnectionEstablishmentError):
                resilient.get_connection()
        resilient._connection = driver_obj
        resilient.close()
        text = assert_clean(caplog)
        assert "graph.internal:7687" in text
        assert "Neo4j health check failed" in text
        assert "Error closing Neo4j driver" in text

    def test_transaction_retry_log_and_raised_error(self, caplog: pytest.LogCaptureFixture) -> None:
        func = Mock(side_effect=leaky(ServiceUnavailable))
        with pytest.raises(ServiceUnavailable) as caught:
            with_neo4j_retry(func, max_retries=2, backoff=FAST)()
        assert_caller_sees_original(caught.value)
        assert "Neo4j transaction failed (attempt 1/2)" in assert_clean(caplog)

    @pytest.mark.asyncio
    async def test_async_transaction_retry_log(self, caplog: pytest.LogCaptureFixture) -> None:
        func = AsyncMock(side_effect=leaky(ServiceUnavailable))
        with pytest.raises(ServiceUnavailable):
            await with_async_neo4j_retry(func, max_retries=2, backoff=FAST)()
        assert "Async Neo4j transaction failed (attempt 1/2)" in assert_clean(caplog)


class TestRabbitMQ:
    @patch("common.rabbitmq_resilient.BlockingConnection")
    def test_url_connect_retry_test_and_close(self, blocking: Mock, caplog: pytest.LogCaptureFixture) -> None:
        blocking.side_effect = leaky()
        conn = ResilientRabbitMQConnection(connection_url=f"amqp://svc:{SECRET}@broker.internal:5672/vh", max_retries=2)
        conn.backoff = FAST
        with pytest.raises(ConnectionEstablishmentError) as caught:
            conn.get_connection()
        assert_caller_sees_original(caught.value)
        for _ in range(3):
            with pytest.raises(Exception):  # noqa: B017
                conn.get_connection()
        bad = Mock()
        bad.close.side_effect = leaky()
        bad.is_open = True
        conn._connection = bad
        conn.close()
        text = assert_clean(caplog)
        assert "broker.internal:5672" in text
        assert "Error closing RabbitMQ" in text or "connection attempt" in text

    @pytest.mark.asyncio
    @patch("common.rabbitmq_resilient.connect_robust")
    async def test_async_connect_retry_callback_and_close(self, robust: Mock, caplog: pytest.LogCaptureFixture) -> None:
        robust.side_effect = leaky()
        conn = AsyncResilientRabbitMQ(connection_url=f"amqp://svc:{SECRET}@broker.internal:5672/vh", max_retries=2, retry_delay=0.001)
        with pytest.raises(Exception, match="Failed to establish") as caught:
            await conn.connect()
        assert_caller_sees_original(caught.value)

        async def boom() -> None:
            raise leaky()

        conn.add_reconnect_callback(lambda _event: boom())
        await conn._notify_reconnect_callbacks("connect")
        bad_channel, bad_conn = AsyncMock(), AsyncMock()
        bad_channel.close.side_effect = bad_conn.close.side_effect = leaky()
        bad_channel.is_closed = bad_conn.is_closed = False
        conn._channel, conn._connection = bad_channel, bad_conn
        await conn.close()
        text = assert_clean(caplog)
        assert "RabbitMQ connection attempt 1 failed" in text
        assert "Error in reconnect callback" in text
        assert "Error closing RabbitMQ" in text


class TestOtherWriters:
    def test_traceback_helper_cleans_chain_and_frames(self) -> None:
        try:
            try:
                raise leaky()
            except OSError as inner:
                raise RuntimeError("wrapper") from inner
        except RuntimeError as exc:
            text = redacted_traceback(exc)
        assert SECRET not in text
        assert "RuntimeError: wrapper" in text
        assert "password authentication failed for user" in text

    def test_spans_and_metrics_carry_only_the_exception_type(self) -> None:
        span = Mock()
        tracing._mark_error(span, leaky())
        recorded = " ".join(repr(c) for c in span.method_calls)
        assert SECRET not in recorded
        assert "OSError" in recorded
        assert SECRET not in runtime_metrics.error_type_of(leaky())
