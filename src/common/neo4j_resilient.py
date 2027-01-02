"""Resilient Neo4j connection management with circuit breaker and retry logic."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator  # noqa: TC003 - Python 3.14 runtime annotation introspection needs this name.
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Any

from neo4j import AsyncGraphDatabase, GraphDatabase
from neo4j.exceptions import Neo4jError, ServiceUnavailable, SessionExpired

from common import runtime_metrics, tracing
from common.redaction import redact_secrets

from .db_resilience import (
    AsyncResilientConnection,
    CircuitBreaker,
    CircuitBreakerConfig,
    DatabaseUnavailableError,
    ExponentialBackoff,
    ResilientConnection,
)


logger = logging.getLogger(__name__)


class ResilientNeo4jDriver(ResilientConnection[Any]):
    """Resilient Neo4j driver with automatic reconnection and circuit breaker."""

    def __init__(self, uri: str, auth: tuple[str, str], max_retries: int = 5, **driver_kwargs: Any):
        # Neo4j driver configuration
        self.uri = uri
        self.auth = auth
        self.driver_kwargs = {
            "max_connection_lifetime": 30 * 60,  # 30 minutes
            "max_connection_pool_size": 50,
            "connection_acquisition_timeout": 60.0,
            "keep_alive": True,  # Enable keep-alive
            **driver_kwargs,
        }

        # Circuit breaker for Neo4j failures
        circuit_breaker = CircuitBreaker(
            CircuitBreakerConfig(
                name="Neo4j",
                system="neo4j",
                failure_threshold=3,
                recovery_timeout=30,
                expected_exception=(Neo4jError, ServiceUnavailable, SessionExpired, DatabaseUnavailableError),
            )
        )

        # Exponential backoff for retries
        backoff = ExponentialBackoff(initial_delay=1.0, max_delay=30.0, exponential_base=2.0)

        super().__init__(
            connection_factory=self._create_driver,
            connection_test=self._test_driver,
            circuit_breaker=circuit_breaker,
            backoff=backoff,
            max_retries=max_retries,
            name="Neo4j",
            system="neo4j",
            # A Neo4j probe opens a session and runs a query: worth trusting for a while.
            health_check_ttl=30.0,
        )

        # Health check query
        self.health_check_query = "RETURN 1 as healthy"

    def _create_driver(self) -> Any:
        """Create a new Neo4j driver instance."""
        logger.info(f"🔗 Creating new Neo4j driver connection to {redact_secrets(str(self.uri))}")
        driver = GraphDatabase.driver(self.uri, auth=self.auth, **self.driver_kwargs)
        return driver

    def _test_driver(self, driver: Any) -> bool:
        """Test if the driver connection is healthy."""
        try:
            with driver.session(database="neo4j") as session:
                result = session.run(self.health_check_query)
                record = result.single()
                return record is not None and record["healthy"] == 1
        except Exception as e:
            logger.warning(f"⚠️ Neo4j health check failed: {redact_secrets(str(e))}")
            return False

    def session(self, **kwargs: Any) -> Any:
        """Get a Neo4j session with resilient connection."""
        started = perf_counter()
        error_type: str | None = None
        try:
            with tracing.db_span("neo4j", "session"):
                driver = self.get_connection()
                return driver.session(**kwargs)
        except (ServiceUnavailable, SessionExpired) as exc:
            self.note_borrower_error()
            error_type = runtime_metrics.error_type_of(exc)
            raise
        except Exception as exc:
            error_type = runtime_metrics.error_type_of(exc)
            raise
        finally:
            runtime_metrics.record_db_operation("neo4j", "session", perf_counter() - started, error_type)

    def close(self) -> None:
        """Close the Neo4j driver."""
        with self._lock:
            if self._connection:
                try:
                    self._connection.close()
                    logger.info("✅ Neo4j driver closed")
                except Exception as e:
                    logger.warning(f"⚠️ Error closing Neo4j driver: {redact_secrets(str(e))}")
                finally:
                    self._connection = None
            self._reset_health_state()


class AsyncResilientNeo4jDriver(AsyncResilientConnection[Any]):
    """Async resilient Neo4j driver with automatic reconnection and circuit breaker."""

    # Class defaults so partially constructed instances still behave; __init__ sets per-instance values.
    _open_sessions = 0
    _last_session_activity_at = 0.0
    busy_progress_window = 120.0

    def __init__(self, uri: str, auth: tuple[str, str], max_retries: int = 5, busy_progress_window: float = 120.0, **driver_kwargs: Any):
        """``busy_progress_window``: seconds a fully lent-out pool may go without a session completing and still count as busy.

        Raise it when a service legitimately runs ``max_connection_pool_size`` sessions at once, all longer than this.
        """
        if busy_progress_window <= 0:
            raise ValueError("busy_progress_window must be positive")
        # Neo4j driver configuration
        self.uri = uri
        self.auth = auth
        self.driver_kwargs = {
            "max_connection_lifetime": 30 * 60,  # 30 minutes
            "max_connection_pool_size": 50,
            "connection_acquisition_timeout": 60.0,
            "keep_alive": True,  # Enable keep-alive
            **driver_kwargs,
        }

        # Circuit breaker for Neo4j failures
        circuit_breaker = CircuitBreaker(
            CircuitBreakerConfig(
                name="AsyncNeo4j",
                system="neo4j",
                failure_threshold=3,
                recovery_timeout=30,
                expected_exception=(Neo4jError, ServiceUnavailable, SessionExpired, DatabaseUnavailableError),
            )
        )

        # Exponential backoff for retries
        backoff = ExponentialBackoff(initial_delay=1.0, max_delay=30.0, exponential_base=2.0)

        super().__init__(
            connection_factory=self._create_driver,
            connection_test=self._test_driver,
            circuit_breaker=circuit_breaker,
            backoff=backoff,
            max_retries=max_retries,
            name="AsyncNeo4j",
            system="neo4j",
        )

        # Health check query
        self.health_check_query = "RETURN 1 as healthy"
        # Sessions borrowed through session(): when they fill the Bolt pool, a probe that cannot get a
        # connection is waiting its turn behind real work, not talking to a hung peer.
        self._open_sessions = 0
        self._last_session_activity_at = time.monotonic()
        self.busy_progress_window = busy_progress_window

    def _probe_timeout_is_busy(self, connection: Any) -> bool:  # noqa: ARG002
        """Busy only if every Bolt connection is lent out AND sessions are still completing successfully.

        A hung peer freezes its borrowers too, so activity stops; once nothing has started or finished for
        ``busy_progress_window`` seconds, saturation no longer explains an unanswered probe.
        """
        pool_size = int(self.driver_kwargs["max_connection_pool_size"])
        saturated = 0 < pool_size <= self._open_sessions
        return saturated and time.monotonic() - self._last_session_activity_at < self.busy_progress_window

    async def _create_driver(self) -> Any:
        """Create a new async Neo4j driver instance."""
        logger.info(f"🔗 Creating new async Neo4j driver connection to {redact_secrets(str(self.uri))}")
        driver = AsyncGraphDatabase.driver(self.uri, auth=self.auth, **self.driver_kwargs)
        return driver

    async def _test_driver(self, driver: Any) -> bool:
        """Test if the driver connection is healthy."""
        try:
            async with driver.session(database="neo4j") as session:
                result = await session.run(self.health_check_query)
                record = await result.single()
                return record is not None and record["healthy"] == 1
        except Exception as e:
            logger.warning(f"⚠️ Async Neo4j health check failed: {redact_secrets(str(e))}")
            return False

    @asynccontextmanager
    async def session(self, **kwargs: Any) -> AsyncIterator[Any]:
        """Get an async Neo4j session with resilient connection."""
        started = perf_counter()
        error_type: str | None = None
        try:
            with tracing.db_span("neo4j", "session"):
                driver = await self.get_connection()
                self._open_sessions += 1
                try:
                    async with driver.session(**kwargs) as session:
                        yield session
                    # Reached only when the block completed: that is the evidence the server answered. Opening a
                    # session, or ending one with ServiceUnavailable, SessionExpired or an acquisition timeout,
                    # is not progress.
                    self._last_session_activity_at = time.monotonic()
                finally:
                    self._open_sessions -= 1
        except (ServiceUnavailable, SessionExpired) as exc:
            self.note_borrower_error()
            error_type = runtime_metrics.error_type_of(exc)
            raise
        except Exception as exc:
            error_type = runtime_metrics.error_type_of(exc)
            raise
        finally:
            runtime_metrics.record_db_operation("neo4j", "session", perf_counter() - started, error_type)

    async def close(self) -> None:
        """Close the async Neo4j driver."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            # Drivers replaced by a reconnect are closed on a grace timer; an
            # explicit shutdown closes them now.
            await self._drain_deferred_closes()
            if self._connection:
                try:
                    await self._connection.close()
                    logger.info("✅ Async Neo4j driver closed")
                except Exception as e:
                    logger.warning(f"⚠️ Error closing async Neo4j driver: {redact_secrets(str(e))}")
                finally:
                    self._connection = None
            self._last_healthy_at = 0.0
            self._failed_probes = 0


# Helper function to handle transaction retries
def with_neo4j_retry(func: Any, max_retries: int = 3, backoff: ExponentialBackoff | None = None) -> Any:
    """Decorator to add retry logic to Neo4j transactions."""
    if backoff is None:
        backoff = ExponentialBackoff()

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        last_error = None
        for attempt in range(max_retries):
            try:
                return func(*args, **kwargs)
            except (ServiceUnavailable, SessionExpired) as e:
                last_error = e
                if attempt < max_retries - 1:
                    delay = backoff.get_delay(attempt)
                    logger.warning(
                        f"⚠️ Neo4j transaction failed (attempt {attempt + 1}/{max_retries}): {redact_secrets(str(e))}. Retrying in {delay:.1f} seconds..."
                    )
                    time.sleep(delay)
                else:
                    logger.error(f"❌ Neo4j transaction failed after {max_retries} attempts")

        if last_error:
            raise last_error
        else:
            raise Exception("Failed after retries")

    return wrapper


# Async version
def with_async_neo4j_retry(func: Any, max_retries: int = 3, backoff: ExponentialBackoff | None = None) -> Any:
    """Async decorator to add retry logic to Neo4j transactions."""
    if backoff is None:
        backoff = ExponentialBackoff()

    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        last_error = None
        for attempt in range(max_retries):
            try:
                return await func(*args, **kwargs)
            except (ServiceUnavailable, SessionExpired) as e:
                last_error = e
                if attempt < max_retries - 1:
                    delay = backoff.get_delay(attempt)
                    logger.warning(
                        f"⚠️ Async Neo4j transaction failed (attempt {attempt + 1}/{max_retries}): {redact_secrets(str(e))}. Retrying in {delay:.1f} seconds..."
                    )
                    await asyncio.sleep(delay)
                else:
                    logger.error(f"❌ Async Neo4j transaction failed after {max_retries} attempts")

        if last_error:
            raise last_error
        else:
            raise Exception("Failed after retries")

    return wrapper
