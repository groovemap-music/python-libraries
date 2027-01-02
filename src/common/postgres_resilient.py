"""Resilient PostgreSQL connection management with circuit breaker and retry logic."""

import asyncio
import contextlib
import logging
import weakref
from collections.abc import AsyncIterator  # noqa: TC003 - runtime annotation introspection needs this name.
from contextlib import asynccontextmanager
from time import monotonic, perf_counter
from typing import Any, cast

import psycopg
from psycopg.errors import DatabaseError, DataError, IntegrityError, InterfaceError, OperationalError

from common import runtime_metrics, tracing
from common.delivery import FailureKind
from common.redaction import redact_secrets

from .db_resilience import (
    AsyncResilientConnection,
    CircuitBreaker,
    CircuitBreakerConfig,
    ConnectionEstablishmentError,
    DatabaseUnavailableError,
    ExponentialBackoff,
)


logger = logging.getLogger(__name__)

# SQLSTATE classes of OperationalError that are caused by the data or statement itself, so
# retrying the same record can never succeed. Deliberately an explicit allow-list: dead-lettering
# a healthy record is worse than retrying a doomed one, so every other class stays transient.
#   54 program limit exceeded (index row size, too many columns/arguments, statement too complex).
# Not listed, so retried: 08 connection, 28 invalid authorization (credentials/session, not the
# record), 40 rollback, 53 resources, 55 prerequisite state, 57 operator intervention, 58 system,
# F0 config, HV foreign-data wrapper, and any class not yet reviewed.
PERMANENT_SQLSTATE_CLASSES = frozenset({"54"})


# TCP liveness defaults for every connection this module opens. A peer that vanished mid-statement (host down, route
# lost, NAT entry dropped) never closes the socket, so a connection reading its reply waits forever. Kernel keepalives
# make the socket fail after roughly idle + interval * count = 60s of silence, and ``tcp_user_timeout`` bounds how
# long sent-but-unacknowledged data may linger. Neither limits how long a statement may RUN: a healthy server
# acknowledges keepalives, so a long loader batch or analytics query completes with all its results.
LIVENESS_DEFAULTS: dict[str, int] = {
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "tcp_user_timeout": 90_000,  # milliseconds
}


def with_liveness_defaults(params: dict[str, Any]) -> dict[str, Any]:
    """Return ``params`` plus the TCP liveness defaults; anything the caller set (key or conninfo string) wins."""
    conninfo = str(params.get("conninfo") or "")
    merged = dict(params)
    for key, value in LIVENESS_DEFAULTS.items():
        if key not in merged and key not in conninfo:
            merged[key] = value
    return merged


def is_permanent_operational_error(error: BaseException) -> bool:
    """True for an ``OperationalError`` whose SQLSTATE class is known to be caused by the data.

    psycopg raises e.g. ``ProgramLimitExceeded`` (54000, "index row size exceeds btree maximum")
    as an ``OperationalError`` subclass. It comes from the record, not the connection, so retrying
    can never help. An ``OperationalError`` with no SQLSTATE, or with any class outside
    ``PERMANENT_SQLSTATE_CLASSES``, is not permanent.
    """
    if not isinstance(error, OperationalError):
        return False
    sqlstate = getattr(error, "sqlstate", None)
    if not isinstance(sqlstate, str) or len(sqlstate) != 5:
        return False
    return sqlstate[:2] in PERMANENT_SQLSTATE_CLASSES


class PostgreSQLFailureClassifier:
    """Map PostgreSQL failures onto the shared retry taxonomy (``FailureClassifier``).

    An ``OperationalError`` is deterministic only for SQLSTATE classes listed in
    ``PERMANENT_SQLSTATE_CLASSES`` (class 54); every other ``OperationalError`` and
    ``InterfaceError`` is transient, including class 28 and unknown classes. ``DataError``, ``IntegrityError``, ``ValueError`` and
    ``RuntimeError`` are deterministic. Unknown exceptions stay transient so a valid record is
    never dead-lettered by an unrecognised infrastructure failure.
    """

    _DETERMINISTIC = (DataError, IntegrityError, ValueError, RuntimeError)

    def __call__(self, error: BaseException) -> FailureKind:
        if is_permanent_operational_error(error):
            return FailureKind.DETERMINISTIC
        if isinstance(error, (InterfaceError, OperationalError, DatabaseUnavailableError)):
            return FailureKind.TRANSIENT
        if isinstance(error, self._DETERMINISTIC):
            return FailureKind.DETERMINISTIC
        return FailureKind.TRANSIENT


class AsyncResilientPostgreSQL(AsyncResilientConnection[Any]):
    """Async resilient PostgreSQL connection with automatic reconnection."""

    def __init__(self, connection_params: dict[str, Any], max_retries: int = 5):
        self.connection_params = connection_params

        # Circuit breaker for PostgreSQL failures
        circuit_breaker = CircuitBreaker(
            CircuitBreakerConfig(
                name="AsyncPostgreSQL",
                system="postgresql",
                failure_threshold=3,
                recovery_timeout=30,
                expected_exception=(DatabaseError, InterfaceError, OperationalError, DatabaseUnavailableError),
            )
        )

        # Exponential backoff for retries
        backoff = ExponentialBackoff(initial_delay=0.5, max_delay=30.0, exponential_base=2.0)

        super().__init__(
            connection_factory=self._create_connection,
            connection_test=self._test_connection,
            circuit_breaker=circuit_breaker,
            backoff=backoff,
            max_retries=max_retries,
            name="AsyncPostgreSQL",
            system="postgresql",
        )

    def _probe_timeout_is_busy(self, connection: Any) -> bool:
        """A probe queues behind a statement currently executing on this connection: that is work, not a hung peer.

        An idle or merely in-transaction connection has nothing ahead of the probe, so its silence is a failure."""
        try:
            return bool(connection.info.transaction_status == psycopg.pq.TransactionStatus.ACTIVE)
        except Exception:
            return False

    async def _create_connection(self) -> Any:
        """Create a new async PostgreSQL connection."""
        logger.info("🐘 Creating new async PostgreSQL connection")
        conn = await psycopg.AsyncConnection.connect(**with_liveness_defaults(self.connection_params))
        # connect() returning means a real backend is live. If set_autocommit
        # raises, close it before re-raising rather than orphaning it to
        # unreliable/delayed GC.
        try:
            await conn.set_autocommit(True)
        except BaseException:
            with contextlib.suppress(Exception):
                await conn.close()
            raise
        return conn

    async def _test_connection(self, conn: Any) -> bool:
        """Test if the connection is healthy."""
        try:
            if conn.closed:
                return False
            async with conn.cursor() as cursor:
                await cursor.execute("SELECT 1")
                result = await cursor.fetchone()
                return result is not None and result[0] == 1
        except Exception:
            return False


class AsyncPostgreSQLPool:
    """Async PostgreSQL connection pool with circuit breaker and health checks.

    Manages a pool of async PostgreSQL connections for concurrent operations.
    """

    def __init__(
        self,
        connection_params: dict[str, Any],
        max_connections: int = 20,
        min_connections: int = 2,
        max_retries: int = 5,
        health_check_interval: int = 30,
        checkout_probe_ttl: float = 30.0,
        idle_timeout: float | None = 300.0,
        max_lifetime: float | None = 1800.0,
        pool_name: str = "postgresql",
    ):
        self.connection_params = connection_params
        self.max_connections = max_connections
        self.min_connections = min_connections
        self.max_retries = max_retries
        self.health_check_interval = health_check_interval
        # A pooled connection verified (probe or successful use) within this many seconds is handed out
        # without the ``SELECT 1`` round trip. 0 restores the probe on every checkout.
        self.checkout_probe_ttl = checkout_probe_ttl
        # Idle connections beyond ``min_connections`` are closed after ``idle_timeout`` seconds unused, and any idle
        # connection older than ``max_lifetime`` seconds is recycled. None disables the respective rule.
        self.idle_timeout = idle_timeout
        self.max_lifetime = max_lifetime
        self.pool_name = pool_name
        self._created_at: weakref.WeakKeyDictionary[psycopg.AsyncConnection[Any], float] = weakref.WeakKeyDictionary()
        self._idle_since: weakref.WeakKeyDictionary[psycopg.AsyncConnection[Any], float] = weakref.WeakKeyDictionary()
        self._pending = 0  # checkouts currently waiting for a connection
        self._verified_at: weakref.WeakKeyDictionary[psycopg.AsyncConnection[Any], float] = weakref.WeakKeyDictionary()

        # Connection pool using asyncio.Queue
        # Async primitives are created lazily in initialize() to bind to the correct event loop.
        # After initialize(), these are guaranteed non-None.
        self.connections: asyncio.Queue[psycopg.AsyncConnection[Any]] = None  # type: ignore[assignment]
        self.active_connections = 0
        self._lock: asyncio.Lock = None  # type: ignore[assignment]
        self._closed = False

        # Circuit breaker for database failures
        self.circuit_breaker = CircuitBreaker(
            CircuitBreakerConfig(
                name="AsyncPostgreSQL",
                system="postgresql",
                failure_threshold=3,
                recovery_timeout=30,
                expected_exception=(DatabaseError, InterfaceError, OperationalError, DatabaseUnavailableError),
            )
        )

        # Exponential backoff for retries
        self.backoff = ExponentialBackoff(initial_delay=0.5, max_delay=30.0, exponential_base=2.0)

        # Health check task
        self._health_check_task: asyncio.Task[None] | None = None
        self._initialized = False
        # Dedicated lock for initialize() to prevent TOCTOU race when multiple
        # coroutines call connection() on an uninitialized pool concurrently.
        # This is safe to create in __init__ because it's only used as a gate —
        # it doesn't protect event-loop-bound state.
        self._init_lock: asyncio.Lock | None = None
        runtime_metrics.register_pool(self)

    async def initialize(self) -> None:
        """Initialize the connection pool with minimum connections."""
        if self._initialized:
            return

        # Lazy-create the init gate lock. The check-and-assign has no await
        # between them, so asyncio's cooperative scheduling guarantees atomicity.
        if self._init_lock is None:
            self._init_lock = asyncio.Lock()

        async with self._init_lock:
            await self._do_initialize()

    async def _do_initialize(self) -> None:
        """Perform actual initialization. Must be called under _init_lock."""
        # Double-check after acquiring lock — another coroutine may have
        # completed initialization while we waited.
        if self._initialized:
            return

        # Create async primitives in the running event loop (not at __init__ time).
        # These are assigned as None in __init__ to avoid binding to the wrong loop.
        self.connections = asyncio.Queue(maxsize=self.max_connections)
        self._lock = asyncio.Lock()

        logger.info(f"🐘 Initializing async PostgreSQL connection pool (min: {self.min_connections}, max: {self.max_connections})")

        # Create initial connections
        for _ in range(self.min_connections):
            try:
                conn = await self._create_connection()
                if conn:
                    await self.connections.put(conn)
                    self.active_connections += 1
            except asyncio.QueueFull:
                break
            except Exception as e:
                logger.warning(f"⚠️ Failed to create initial connection: {redact_secrets(str(e))}")

        # Start health check task
        self._health_check_task = asyncio.create_task(self._health_check_loop())
        self._initialized = True

    async def _create_connection(self) -> psycopg.AsyncConnection[Any]:
        """Create a new async PostgreSQL connection, routed through the circuit breaker.

        Every checkout path (initialize, the checkout retry loop, and the
        health-loop replenish) calls this method directly, so routing it
        through ``circuit_breaker.call_async`` here — instead of each caller
        wrapping its own call — makes the breaker actually participate in
        every connection attempt. Previously the breaker was constructed but
        never invoked: during a sustained outage every caller independently
        walked the full 5-attempt retry ladder instead of fast-failing after
        3 failures.
        """
        return cast("psycopg.AsyncConnection[Any]", await self.circuit_breaker.call_async(self._raw_create_connection))

    async def _raw_create_connection(self) -> psycopg.AsyncConnection[Any]:
        """Open and validate a new async PostgreSQL connection (no breaker wrapping)."""
        logger.info("🐘 Creating new async PostgreSQL connection")
        conn = await psycopg.AsyncConnection.connect(**with_liveness_defaults(self.connection_params))
        # connect() returning means a real backend is live. If set_autocommit
        # or the SELECT 1 probe raises, close it before re-raising — otherwise
        # the connection is orphaned and only reclaimed by unreliable/delayed
        # __del__ GC, pinning a backend against the shared PgBouncer
        # session-mode cap for the GC-delay window.
        # active_connections itself is already rolled back by every caller of
        # this method on failure; this closes the underlying OS resource too.
        try:
            await conn.set_autocommit(True)
            # Test the connection
            async with conn.cursor() as cursor:
                await cursor.execute("SELECT 1")
        except BaseException:
            with contextlib.suppress(Exception):
                await conn.close()
            raise
        self._mark_verified(conn)
        now = monotonic()
        self._created_at[conn] = now
        self._idle_since[conn] = now
        return conn

    def pool_stats(self) -> tuple[int, int, int]:
        """Return (idle, in_use, pending checkouts) for the pool gauges."""
        idle = self.connections.qsize() if self.connections is not None else 0
        return idle, max(0, self.active_connections - idle), self._pending

    async def _test_connection(self, conn: psycopg.AsyncConnection[Any]) -> bool:
        """Test if a connection is healthy, recording a pass so the checkout can skip a re-probe."""
        try:
            if conn.closed:
                return False
            async with conn.cursor() as cursor:
                await cursor.execute("SELECT 1")
                result = await cursor.fetchone()
                healthy = result is not None and result[0] == 1
        except Exception:
            return False
        if healthy:
            self._mark_verified(conn)
        return healthy

    def _mark_verified(self, conn: psycopg.AsyncConnection[Any]) -> None:
        with contextlib.suppress(TypeError):  # not weak-referenceable: simply always re-probed
            self._verified_at[conn] = monotonic()

    def _recently_verified(self, conn: psycopg.AsyncConnection[Any]) -> bool:
        """True when the checkout probe can be skipped: verified inside the TTL and locally not closed or broken."""
        if self.checkout_probe_ttl <= 0 or conn.closed or getattr(conn, "broken", False) is True:
            return False
        verified = self._verified_at.get(conn)
        return verified is not None and monotonic() - verified < self.checkout_probe_ttl

    def _retire_reason(self, conn: psycopg.AsyncConnection[Any], *, keep_floor_ok: bool) -> str | None:
        """Why an idle, healthy connection should be closed now: ``lifetime``, ``idle`` or None to keep it.

        Lifetime recycling always applies (the replenish step restores ``min_connections``); idle shrinking only
        applies while the pool would still hold ``min_connections`` afterwards.
        """
        now = monotonic()
        created = self._created_at.get(conn)
        if self.max_lifetime is not None and created is not None and now - created >= self.max_lifetime:
            return "lifetime"
        idle_since = self._idle_since.get(conn)
        if self.idle_timeout is not None and keep_floor_ok and idle_since is not None and now - idle_since >= self.idle_timeout:
            return "idle"
        return None

    async def _health_check_loop(self) -> None:
        """Background task to check connection health periodically."""
        while not self._closed:
            await asyncio.sleep(self.health_check_interval)

            # Check and remove unhealthy connections
            healthy_connections: list[psycopg.AsyncConnection[Any]] = []
            check_count = min(self.connections.qsize(), self.max_connections)

            for checked in range(check_count):
                try:
                    conn = self.connections.get_nowait()
                    if await self._test_connection(conn):
                        retire = self._retire_reason(
                            conn, keep_floor_ok=len(healthy_connections) + (check_count - checked - 1) >= self.min_connections
                        )
                        if retire is None:
                            healthy_connections.append(conn)
                        else:
                            logger.info(f"🐘 Closing pooled connection ({retire})")
                            runtime_metrics.record_pool_connection_closed(self.pool_name, retire)
                            with contextlib.suppress(Exception):
                                await conn.close()
                            async with self._lock:
                                self.active_connections = max(0, self.active_connections - 1)
                    else:
                        logger.warning("⚠️ Removing unhealthy connection from pool")
                        with contextlib.suppress(Exception):
                            await conn.close()
                        async with self._lock:
                            self.active_connections = max(0, self.active_connections - 1)
                except asyncio.QueueEmpty:
                    break

            # Put healthy connections back
            for conn in healthy_connections:
                try:
                    self.connections.put_nowait(conn)
                except asyncio.QueueFull:
                    await conn.close()
                    async with self._lock:
                        self.active_connections = max(0, self.active_connections - 1)

            # Ensure minimum connections — but never mint past max_connections. qsize() counts
            # only IDLE connections; checked-out connections are not in the queue, so gating on
            # queue size alone mints fresh backends on every tick while the pool is saturated and
            # blows past the shared PgBouncer session-mode backend cap. Reserve the slot under the
            # lock first (active_connections < max_connections), mirroring the checkout path.
            current_size = self.connections.qsize()
            if current_size < self.min_connections:
                logger.info(f"🔄 Replenishing connection pool ({current_size}/{self.min_connections} connections)")
                for _ in range(self.min_connections - current_size):
                    reserved = False
                    async with self._lock:
                        if self.active_connections < self.max_connections:
                            self.active_connections += 1
                            reserved = True
                    if not reserved:
                        break
                    try:
                        conn = await self._create_connection()
                    except Exception as e:
                        async with self._lock:
                            self.active_connections = max(0, self.active_connections - 1)
                        logger.warning(f"⚠️ Failed to replenish connection: {redact_secrets(str(e))}")
                        break
                    try:
                        self.connections.put_nowait(conn)
                    except asyncio.QueueFull:
                        await conn.close()
                        async with self._lock:
                            self.active_connections = max(0, self.active_connections - 1)
                        break

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
        """Get a connection from the pool, timing the whole checkout-to-return span."""
        started = perf_counter()
        error_type: str | None = None
        try:
            with tracing.db_span("postgresql", "session"):
                async with self._pooled_connection() as conn:
                    yield conn
        except Exception as exc:
            error_type = runtime_metrics.error_type_of(exc)
            raise
        finally:
            runtime_metrics.record_db_operation("postgresql", "session", perf_counter() - started, error_type)

    @asynccontextmanager
    async def _pooled_connection(self) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
        """Get a connection from the pool with retry logic."""
        if self._closed:
            raise RuntimeError("Connection pool is closed")

        if not self._initialized:
            await self.initialize()

        conn = None
        retry_count = 0
        last_error = None

        wait_started = perf_counter()
        wait_error: str | None = None
        self._pending += 1
        try:
            while retry_count < self.max_retries:
                try:
                    # Try to get existing connection (non-blocking)
                    try:
                        conn = self.connections.get_nowait()
                    except asyncio.QueueEmpty:
                        # Pool is empty - try to create a new connection
                        created = False
                        async with self._lock:
                            if self.active_connections < self.max_connections:
                                self.active_connections += 1
                                created = True

                        if created:
                            try:
                                conn = await self._create_connection()
                            except BaseException:
                                # BaseException (not just Exception) so asyncio.CancelledError —
                                # which derives from BaseException in Python 3.13 and can land inside
                                # AsyncConnection.connect() when the caller task is cancelled — also
                                # rolls back the reserved slot instead of leaking capacity permanently.
                                async with self._lock:
                                    self.active_connections = max(0, self.active_connections - 1)
                                raise
                        else:
                            # Pool exhausted - wait for a connection to be returned
                            try:
                                conn = await asyncio.wait_for(
                                    self.connections.get(),
                                    timeout=self.backoff.get_delay(retry_count),
                                )
                            except TimeoutError:
                                retry_count += 1
                                if retry_count < self.max_retries:
                                    logger.warning(
                                        f"⚠️ Connection pool exhausted (attempt {retry_count}/{self.max_retries}), waiting for available connection..."
                                    )
                                continue

                    # Test connection health. Guard the probe against BaseException
                    # (e.g. asyncio.CancelledError): if the acquiring task is cancelled while
                    # health-checking a checked-out connection, close it and release its slot so
                    # the capacity is not stranded (active_connections leaked) forever.
                    try:
                        healthy = True if conn is None else (self._recently_verified(conn) or await self._test_connection(conn))
                    except BaseException:
                        if conn is not None:
                            with contextlib.suppress(Exception):
                                await conn.close()
                            async with self._lock:
                                self.active_connections = max(0, self.active_connections - 1)
                            conn = None
                        raise
                    if conn and not healthy:
                        logger.warning("⚠️ Got unhealthy connection from pool, creating new one")
                        with contextlib.suppress(Exception):
                            await conn.close()
                        # Drop the stale reference before attempting a replacement. If the
                        # replacement create fails on every retry, `conn` must stay falsy so the
                        # post-loop `if not conn` guard fires and raises the intended "Failed to
                        # get PostgreSQL connection" error instead of yielding a CLOSED connection
                        # (which would also cause active_connections to be decremented twice).
                        conn = None
                        # Replace unhealthy connection — no net change to active_connections
                        # Keep counter stable to prevent TOCTOU races. Catch BaseException so a
                        # CancelledError landing in the replacement create also releases the slot
                        # that belonged to the discarded connection instead of leaking it.
                        try:
                            conn = await self._create_connection()
                        except BaseException:
                            async with self._lock:
                                self.active_connections = max(0, self.active_connections - 1)
                            raise

                    if conn:
                        break

                except Exception as e:
                    last_error = e
                    retry_count += 1

                    if retry_count < self.max_retries:
                        delay = self.backoff.get_delay(retry_count - 1)
                        logger.warning(
                            f"⚠️ PostgreSQL connection attempt {retry_count} failed: {redact_secrets(str(e))}. Retrying in {delay:.1f} seconds..."
                        )
                        await asyncio.sleep(delay)

            if not conn:
                raise ConnectionEstablishmentError(f"Failed to get PostgreSQL connection after {self.max_retries} attempts") from last_error
        except Exception as exc:
            wait_error = runtime_metrics.error_type_of(exc)
            raise
        finally:
            self._pending -= 1
            runtime_metrics.record_pool_wait(self.pool_name, perf_counter() - wait_started, wait_error)

        try:
            yield conn
        except OperationalError as e:
            if is_permanent_operational_error(e):
                # The server answered with a verdict about the statement or data (e.g.
                # ProgramLimitExceeded), not a connection problem. Say so; the connection is
                # still discarded below because its transaction state is unknown.
                logger.warning(
                    f"⚠️ Permanent database error during operation (SQLSTATE {e.sqlstate}), not a connection failure: {redact_secrets(str(e))}"
                )
            else:
                logger.warning(f"⚠️ Connection error during operation: {redact_secrets(str(e))}")
            # A dead connection reached the caller inside the probe TTL; its idle siblings were most
            # likely lost with it (server restart, failover), so make the next checkouts probe again.
            self._verified_at.clear()
            with contextlib.suppress(Exception):
                await conn.close()
            async with self._lock:
                self.active_connections = max(0, self.active_connections - 1)
            conn = None
            raise
        except InterfaceError as e:
            # Connection error during use - don't return to pool
            logger.warning(f"⚠️ Connection error during operation: {redact_secrets(str(e))}")
            self._verified_at.clear()
            with contextlib.suppress(Exception):
                await conn.close()
            async with self._lock:
                self.active_connections = max(0, self.active_connections - 1)
            conn = None
            raise
        finally:
            # Return connection to pool if it's still good
            if conn and not conn.closed and not self._closed:
                autocommit_ok = True
                try:
                    # Restore autocommit=True before returning to pool
                    # Callers using conn.transaction() must set autocommit=False,
                    # and we reset it here to prevent poisoning the pool
                    await conn.set_autocommit(True)
                except Exception:
                    # set_autocommit failed — connection is dead, discard it.
                    # Fall through WITHOUT `return`: a bare `return` in a `finally`
                    # block silently swallows any exception propagating from the
                    # `yield conn` body, so use a guard flag to skip the put-back
                    # instead of short-circuiting the whole finally clause.
                    autocommit_ok = False
                    with contextlib.suppress(Exception):
                        await conn.close()
                    async with self._lock:
                        self.active_connections = max(0, self.active_connections - 1)
                if autocommit_ok:
                    self._mark_verified(conn)  # it just served a caller without a connection error
                    self._idle_since[conn] = monotonic()
                    try:
                        self.connections.put_nowait(conn)
                    except asyncio.QueueFull:
                        # Pool is full, close connection
                        with contextlib.suppress(Exception):
                            await conn.close()
                        async with self._lock:
                            self.active_connections = max(0, self.active_connections - 1)
            elif conn:
                # Close bad connections
                with contextlib.suppress(Exception):
                    await conn.close()
                async with self._lock:
                    self.active_connections = max(0, self.active_connections - 1)

    async def close(self) -> None:
        """Close all connections in the pool."""
        logger.info("🔧 Closing async PostgreSQL connection pool")
        self._closed = True

        # Cancel health check task
        if self._health_check_task:
            self._health_check_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._health_check_task

        # Close all connections
        while self.connections is not None and not self.connections.empty():
            with contextlib.suppress(Exception):
                conn = self.connections.get_nowait()
                await conn.close()

        logger.info("✅ Async PostgreSQL connection pool closed")
