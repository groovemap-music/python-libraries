"""Resilient RabbitMQ connection management with circuit breaker and retry logic."""

import asyncio
import contextlib
import inspect
import logging
import warnings
from collections.abc import Callable, Mapping  # noqa: TC003 - runtime annotation introspection needs these names.
from copy import copy
from time import perf_counter
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aio_pika
from aio_pika import connect_robust
from aio_pika.exceptions import AMQPChannelError, AMQPConnectionError, ConnectionClosed
from pika import BasicProperties, BlockingConnection, URLParameters
from pika.exceptions import AMQPChannelError as PikaChannelError
from pika.exceptions import AMQPConnectionError as PikaConnectionError

from common import runtime_metrics, tracing
from common.delivery import DeliveryObserver, DeliveryResult, FailureKind, Settlement, broker_handouts, run_delivery
from common.redaction import redact_secrets

from .db_resilience import (
    CircuitBreaker,
    CircuitBreakerConfig,
    ExponentialBackoff,
    ResilientConnection,
)


logger = logging.getLogger(__name__)


class ResilientRabbitMQConnection(ResilientConnection[BlockingConnection]):
    """Resilient RabbitMQ blocking connection with automatic reconnection."""

    def __init__(self, connection_url: str, max_retries: int = 5, heartbeat: int = 600, blocked_connection_timeout: int = 300):
        self.connection_url = connection_url
        self.heartbeat = heartbeat
        self.blocked_connection_timeout = blocked_connection_timeout

        circuit_breaker = CircuitBreaker(
            CircuitBreakerConfig(
                name="RabbitMQ",
                system="rabbitmq",
                failure_threshold=3,
                recovery_timeout=30,
                expected_exception=(PikaConnectionError, PikaChannelError, ConnectionClosed),
            )
        )

        backoff = ExponentialBackoff(initial_delay=1.0, max_delay=60.0, exponential_base=2.0)

        super().__init__(
            connection_factory=self._create_connection,
            connection_test=self._test_connection,
            circuit_breaker=circuit_breaker,
            backoff=backoff,
            max_retries=max_retries,
            name="RabbitMQ",
            system="rabbitmq",
        )

        self._channel: Any | None = None

    def _create_connection(self) -> BlockingConnection:
        """Create a new RabbitMQ blocking connection."""
        safe_url = redact_secrets(self.connection_url)
        logger.info(f"🐰 Creating new RabbitMQ connection to {safe_url}")

        params = URLParameters(self.connection_url)
        params.heartbeat = self.heartbeat
        params.blocked_connection_timeout = self.blocked_connection_timeout

        return BlockingConnection(params)

    def _test_connection(self, connection: BlockingConnection) -> bool:
        """Test if the connection is healthy."""
        try:
            return connection.is_open and not connection.is_closed
        except Exception:
            return False

    def channel(self) -> Any:
        """Get a channel with resilient connection."""
        connection = self.get_connection()

        with self._lock:
            if self._channel and self._channel.is_open:
                return self._channel

            logger.info("🐰 Creating new RabbitMQ channel")
            self._channel = connection.channel()
            return self._channel

    def publish(self, routing_key: str, body: bytes, *, exchange: str = "", properties: Any = None, mandatory: bool = False) -> None:
        """Publish one message through the resilient channel.

        Times the publish, opens the PRODUCER span, and injects the W3C trace context into the
        message headers, so the consumer that picks this message up joins this trace rather
        than starting its own.

        Args:
            routing_key: Queue name for the default exchange, or the binding key otherwise.
            body: Already-encoded message body.
            exchange: Exchange name; the default exchange ("") routes straight to a queue.
            properties: Optional ``BasicProperties``; a copy carries the trace context.
            mandatory: Ask the broker to return an unroutable message rather than drop it.
        """
        destination = _publish_destination(exchange, routing_key)
        started = perf_counter()
        error_type: str | None = None
        try:
            with tracing.publish_span(destination):
                self.channel().basic_publish(
                    exchange=exchange,
                    routing_key=routing_key,
                    body=body,
                    properties=_with_trace_context(properties),
                    mandatory=mandatory,
                )
        except Exception as exc:
            error_type = runtime_metrics.error_type_of(exc)
            raise
        finally:
            runtime_metrics.record_sent_message(destination, perf_counter() - started, error_type)

    def close(self) -> None:
        """Close the RabbitMQ connection and channel."""
        with self._lock:
            if self._channel and self._channel.is_open:
                try:
                    self._channel.close()
                    logger.info("✅ RabbitMQ channel closed")
                except Exception as e:
                    logger.warning(f"⚠️ Error closing RabbitMQ channel: {redact_secrets(str(e))}")
                finally:
                    self._channel = None

            if self._connection and self._connection.is_open:
                try:
                    self._connection.close()
                    logger.info("✅ RabbitMQ connection closed")
                except Exception as e:
                    logger.warning(f"⚠️ Error closing RabbitMQ connection: {redact_secrets(str(e))}")
            # Clear the handle and any healthy verdict even when the connection was already closed.
            self._connection = None
            self._reset_health_state()


def _publish_destination(exchange: str, routing_key: str) -> str:
    """Return the low-cardinality destination a message was published to.

    A named exchange is the destination; on the default exchange the routing key is the queue
    name and takes its place. Both are configuration, never per-message values.
    """
    return exchange or routing_key or "unknown"


def _inject_into_message(message: Any) -> None:
    """Write the current trace context into an aio-pika message's headers, in place.

    Unlike the synchronous path there is nothing to copy: an ``aio_pika.Message`` is built per
    publish and owns its header dict, so injecting in place is what puts the context on the
    wire.
    """
    headers = message.headers
    if headers is None:  # pragma: no cover - aio-pika always initializes this to a dict
        headers = {}
        message.headers = headers
    tracing.inject_headers(headers)


def _with_trace_context(properties: Any) -> Any:
    """Return a copy of ``properties`` whose headers carry the current trace context.

    The properties object is copied rather than mutated: publishers commonly build one
    ``BasicProperties`` and reuse it, and injecting in place would pin every later message to
    the first message's trace.
    """
    carried = copy(properties) if properties is not None else BasicProperties()
    headers = dict(getattr(carried, "headers", None) or {})
    tracing.inject_headers(headers)
    carried.headers = headers
    return carried


def _with_amqp_params(url: str, **params: str) -> str:
    """Merge tuning parameters into an AMQP URL's query string.

    aio-pika 10 removed ``**kwargs`` from ``connect_robust()``: its signature now
    accepts only url/host/port/login/password/virtualhost/ssl/loop/ssl_options/
    ssl_context/timeout/client_properties/connection_class. Everything else --
    including ``heartbeat`` and the RobustConnection-specific
    ``reconnect_interval`` -- is supplied as AMQP URL query parameters.

    Parameters already present in the URL win, so an operator can override any of
    these per-deployment via RABBITMQ_* connection settings.
    """
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    for key, value in params.items():
        query.setdefault(key, value)
    return urlunsplit(parts._replace(query=urlencode(query)))


class AsyncResilientRabbitMQ:
    """Async resilient RabbitMQ connection using aio_pika's robust connection."""

    def __init__(self, connection_url: str, max_retries: int = 5, heartbeat: int = 600, connection_attempts: int = 10, retry_delay: float = 5.0):
        self.connection_url = connection_url
        self.max_retries = max_retries
        self.heartbeat = heartbeat
        self.connection_attempts = connection_attempts
        self.retry_delay = retry_delay

        # aio-pika 10 takes these as URL query parameters rather than kwargs.
        # `retry_delay` maps to RobustConnection's `reconnect_interval` -- the delay
        # between its own reconnect attempts after an established connection drops.
        #
        # `connection_attempts` has NO aio-pika equivalent: RobustConnection retries
        # indefinitely (bounded only by `fail_fast` on the very first attempt). Initial
        # connection attempts are bounded by the `max_retries` loop in connect() below,
        # which is the authoritative retry policy here. The parameter is retained for
        # call-site compatibility.
        self._connect_url = _with_amqp_params(
            connection_url,
            heartbeat=str(heartbeat),
            reconnect_interval=str(retry_delay),
        )

        self._connection: aio_pika.abc.AbstractRobustConnection | None = None
        self._channel: aio_pika.abc.AbstractChannel | None = None
        self._lock: asyncio.Lock | None = None

        self.circuit_breaker = CircuitBreaker(
            CircuitBreakerConfig(
                name="AsyncRabbitMQ",
                system="rabbitmq",
                failure_threshold=5,
                recovery_timeout=60,
                expected_exception=(AMQPConnectionError, AMQPChannelError, ConnectionClosed),
            )
        )

        self.backoff = ExponentialBackoff(initial_delay=1.0, max_delay=60.0, exponential_base=2.0)

        self._reconnect_callbacks: list[Callable] = []

    async def connect(self) -> aio_pika.abc.AbstractRobustConnection:
        """Get or create a robust connection."""
        if self._lock is None:
            self._lock = asyncio.Lock()

        retry_count = 0
        last_error = None

        while retry_count < self.max_retries:
            async with self._lock:
                if self._connection and not self._connection.is_closed:
                    return self._connection

            try:
                logger.info(f"🐰 Creating robust RabbitMQ connection (attempt {retry_count + 1}/{self.max_retries})")

                async def create_connection() -> Any:
                    connection = await connect_robust(self._connect_url)
                    connection.reconnect_callbacks.add(self._on_reconnect)
                    return connection

                new_connection = await self.circuit_breaker.call_async(create_connection)

                async with self._lock:
                    if self._connection and not self._connection.is_closed:
                        with contextlib.suppress(Exception):
                            await new_connection.close()
                        return self._connection
                    self._connection = new_connection

                logger.info("✅ Robust RabbitMQ connection established")

                await self._notify_reconnect_callbacks("connect")

                return self._connection

            except Exception as e:
                last_error = e
                retry_count += 1

                if retry_count >= self.max_retries:
                    logger.error("❌ All RabbitMQ connection attempts failed")

            if retry_count < self.max_retries:
                delay = self.backoff.get_delay(retry_count - 1)
                logger.warning(
                    f"⚠️ RabbitMQ connection attempt {retry_count} failed: {redact_secrets(str(last_error))}. Retrying in {delay:.1f} seconds..."
                )
                await asyncio.sleep(delay)

        raise Exception(f"Failed to establish RabbitMQ connection after {self.max_retries} attempts") from last_error

    async def channel(self) -> aio_pika.abc.AbstractChannel:
        """Get or create a robust channel."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        connection = await self.connect()

        async with self._lock:
            if self._channel and not self._channel.is_closed:
                return self._channel

            logger.info("🐰 Creating robust RabbitMQ channel")
            self._channel = await connection.channel()
            return self._channel

    async def _notify_reconnect_callbacks(self, event: str) -> None:
        """Invoke every registered callback, isolating failures.

        Must be called with ``self._lock`` NOT held: a callback that re-establishes
        state typically calls back into :meth:`channel`, which takes the same lock.
        """
        for callback in self._reconnect_callbacks:
            try:
                if inspect.iscoroutinefunction(callback):
                    await callback()
                else:
                    callback()
            except Exception as e:
                logger.error(f"❌ Error in reconnect callback ({event}): {redact_secrets(str(e))}")

    async def _on_reconnect(self, *_args: Any, **_kwargs: Any) -> None:
        """Handle an aio-pika auto-reconnect: reset the channel, then notify callbacks.

        RobustConnection reports ``is_closed == False`` across its own internal
        reconnects, so :meth:`connect` early-returns and never re-runs its notify
        block. This hook is the ONLY place a caller-visible reconnect is observable,
        so it is where ``add_reconnect_callback`` subscribers have to be fired —
        otherwise the API is a no-op exactly when re-registration is needed.
        """
        logger.info("🔄 RabbitMQ connection re-established")
        runtime_metrics.record_reconnect("rabbitmq")
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            self._channel = None

        await self._notify_reconnect_callbacks("reconnect")

    def add_reconnect_callback(self, callback: Callable) -> None:
        """Add a callback invoked on every connection establishment.

        Fires both when :meth:`connect` establishes a connection and when aio-pika's
        RobustConnection transparently re-establishes a dropped one. Callbacks must
        therefore be idempotent. Exceptions are logged and swallowed so one bad
        subscriber cannot break connection recovery for the others.
        """
        self._reconnect_callbacks.append(callback)

    def remove_reconnect_callback(self, callback: Callable) -> None:
        """Remove a reconnect callback."""
        if callback in self._reconnect_callbacks:
            self._reconnect_callbacks.remove(callback)

    async def publish(
        self,
        message: aio_pika.abc.AbstractMessage,
        routing_key: str,
        *,
        exchange: aio_pika.abc.AbstractExchange | None = None,
    ) -> Any:
        """Publish one message through the resilient channel.

        Times the publish, opens the PRODUCER span, and injects the W3C trace context into the
        message's own headers, so the consumer that picks it up joins this trace. Without an
        ``exchange`` the channel's default exchange is used, which routes ``routing_key``
        straight to the queue of that name.
        """
        target = exchange if exchange is not None else (await self.channel()).default_exchange
        destination = _publish_destination(getattr(target, "name", "") or "", routing_key)
        started = perf_counter()
        error_type: str | None = None
        try:
            with tracing.publish_span(destination):
                _inject_into_message(message)
                return await target.publish(message, routing_key=routing_key)
        except Exception as exc:
            error_type = runtime_metrics.error_type_of(exc)
            raise
        finally:
            runtime_metrics.record_sent_message(destination, perf_counter() - started, error_type)

    async def close(self) -> None:
        """Close the RabbitMQ connection and channel."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._channel and not self._channel.is_closed:
                try:
                    await self._channel.close()
                    logger.info("✅ RabbitMQ channel closed")
                except Exception as e:
                    logger.warning(f"⚠️ Error closing RabbitMQ channel: {redact_secrets(str(e))}")
                finally:
                    self._channel = None

            if self._connection and not self._connection.is_closed:
                try:
                    await self._connection.close()
                    logger.info("✅ RabbitMQ connection closed")
                except Exception as e:
                    logger.warning(f"⚠️ Error closing RabbitMQ connection: {redact_secrets(str(e))}")
                finally:
                    self._connection = None


def _destination_name(message: Any) -> str:
    """Return the low-cardinality queue name a message was consumed from.

    Falls back to "unknown" rather than to anything message-specific: a routing key can carry
    ids, and a metric attribute must never be high-cardinality.
    """
    for attribute in ("consumer_tag", "routing_key", "exchange"):
        value = getattr(message, attribute, None)
        if isinstance(value, str) and value:
            return value
    return "unknown"


async def process_message_with_retry(
    message: aio_pika.abc.AbstractIncomingMessage,
    handler: Callable,
    max_retries: int = 3,
    backoff: ExponentialBackoff | None = None,
    requeue_on_error: bool = True,
) -> None:
    """Deprecated compatibility wrapper that performs one handler attempt.

    ``max_retries`` is retained for source compatibility only. Broker redelivery, not an
    in-process loop, is now the retry authority.
    """
    warnings.warn(
        "process_message_with_retry is deprecated; use common.run_delivery",
        DeprecationWarning,
        stacklevel=2,
    )
    if backoff is None:
        backoff = ExponentialBackoff(initial_delay=1.0, max_delay=30.0)
    destination = _destination_name(message)
    caught: Exception | None = None

    class _Observer(DeliveryObserver):
        def consume(self, observed_destination: str, headers: object | None) -> contextlib.AbstractContextManager[Any]:
            return tracing.consume_span(observed_destination, cast("Mapping[str, Any] | None", headers))

        def settled(self, *, entity: str, result: DeliveryResult, duration_s: float, span: Any) -> None:
            del entity
            tracing.set_retry_count(span, 1 if result.error_type else 0)
            if caught is not None:
                tracing._mark_error(span, caught)
            runtime_metrics.record_consumed_message(destination, duration_s, result.error_type)

    async def operation() -> DeliveryResult:
        nonlocal caught
        try:
            value = handler(message)
            if inspect.isawaitable(value):
                await value
        except Exception as error:
            caught = error
            raise
        return DeliveryResult(Settlement.ACK, "processed")

    async def wait() -> None:
        # Growing with the broker's count, so the default redelivery budget buys hours, not minutes.
        await asyncio.sleep(backoff.get_delay(broker_handouts(message)))

    class _Classifier:
        def __call__(self, error: BaseException) -> FailureKind:
            del error
            return FailureKind.TRANSIENT if requeue_on_error else FailureKind.DETERMINISTIC

    del max_retries
    await run_delivery(
        message,
        operation,
        classifier=_Classifier(),
        observer=_Observer(),
        destination=destination,
        entity="message",
        headers=getattr(message, "headers", None),
        wait_before_requeue=wait if requeue_on_error else None,
    )
    if caught is not None:
        raise caught
