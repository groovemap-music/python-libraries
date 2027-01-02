"""The Neo4j wrappers against a real Neo4j server, which a mock cannot stand in for.

Needs ``NEO4J_URI`` and ``NEO4J_PASSWORD`` (``NEO4J_USER`` defaults to ``neo4j``). Without them a test skips on a
workstation and fails in CI, where the integration job starts the pinned Neo4j image.

Every connection goes through :class:`_Proxy`, a small TCP forwarder in front of the server, so a test can refuse
connections ("the server is down"), bring them back, and cut the open ones ("the server dropped the connection")
without stopping the shared server or needing ``docker``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import pytest
from neo4j.exceptions import DriverError

from common.db_resilience import DatabaseUnavailableError
from common.neo4j_resilient import (
    AsyncResilientNeo4jDriver,
    ResilientNeo4jDriver,
    with_async_neo4j_retry,
    with_neo4j_retry,
)


if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("require_live_neo4j")]

WRONG_PASSWORD = "not-the-password-of-this-server"  # nosec B105
DRIVER_OPTIONS: dict[str, Any] = {"connection_timeout": 3.0, "connection_acquisition_timeout": 10.0}


def _user() -> str:
    return os.environ.get("NEO4J_USER", "neo4j")


def _password() -> str:
    return os.environ.get("NEO4J_PASSWORD", "")


class _Proxy:
    """Forward 127.0.0.1:<port> to the server in ``NEO4J_URI``; can refuse, resume and cut connections."""

    def __init__(self) -> None:
        target = urlsplit(os.environ["NEO4J_URI"])
        self._target = (target.hostname or "127.0.0.1", target.port or 7687)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="neo4j-test-proxy", daemon=True)
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self.port = 0

    @property
    def uri(self) -> str:
        return f"bolt://127.0.0.1:{self.port}"

    def _run(self, coroutine: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout=15)

    async def _pipe(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except ConnectionError, OSError:
            pass
        finally:
            writer.close()
            self._writers.discard(writer)

    async def _serve(self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
        try:
            server_reader, server_writer = await asyncio.open_connection(*self._target)
        except OSError:
            client_writer.close()
            return
        self._writers.update({client_writer, server_writer})
        await asyncio.gather(self._pipe(client_reader, server_writer), self._pipe(server_reader, client_writer))

    async def _listen(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def _unlisten(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _cut(self) -> None:
        for writer in list(self._writers):
            writer.close()
        self._writers.clear()

    def start(self) -> None:
        self._thread.start()
        self._run(self._listen())

    def refuse(self) -> None:
        """Stop listening: new connections are refused, as when the server is down. Open ones stay."""
        self._run(self._unlisten())

    def resume(self) -> None:
        self._run(self._listen())

    def cut(self) -> None:
        """Close every open connection, as when the server or a network device drops them."""
        self._run(self._cut())

    def stop(self) -> None:
        self._run(self._unlisten())
        self._run(self._cut())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=10)
        self._loop.close()


@pytest.fixture
def proxy() -> Iterator[_Proxy]:
    forwarder = _Proxy()
    forwarder.start()
    try:
        yield forwarder
    finally:
        forwarder.stop()


def _sync_driver(uri: str, password: str | None = None, **kwargs: Any) -> ResilientNeo4jDriver:
    return ResilientNeo4jDriver(uri, (_user(), _password() if password is None else password), **{**DRIVER_OPTIONS, **kwargs})


def _async_driver(uri: str, password: str | None = None, **kwargs: Any) -> AsyncResilientNeo4jDriver:
    return AsyncResilientNeo4jDriver(uri, (_user(), _password() if password is None else password), **{**DRIVER_OPTIONS, **kwargs})


def _read_one(driver: ResilientNeo4jDriver) -> int:
    with driver.session(database="neo4j") as session:
        record = session.run("RETURN 1 AS n").single()
        assert record is not None
        return int(record["n"])


async def _read_one_async(driver: AsyncResilientNeo4jDriver) -> int:
    async with driver.session(database="neo4j") as session:
        result = await session.run("RETURN 1 AS n")
        record = await result.single()
        assert record is not None
        return int(record["n"])


# connect


def test_sync_driver_connects_and_runs_a_query(proxy: _Proxy) -> None:
    driver = _sync_driver(proxy.uri)
    try:
        assert _read_one(driver) == 1
    finally:
        driver.close()


@pytest.mark.asyncio
async def test_async_driver_connects_and_runs_a_query(proxy: _Proxy) -> None:
    driver = _async_driver(proxy.uri)
    try:
        assert await _read_one_async(driver) == 1
    finally:
        await driver.close()


# a transient error that a retry recovers from: the server is unreachable at first and comes back


def test_sync_driver_retries_until_the_server_is_reachable(proxy: _Proxy) -> None:
    proxy.refuse()
    threading.Timer(1.5, proxy.resume).start()
    driver = _sync_driver(proxy.uri, max_retries=6)
    started = time.monotonic()
    try:
        assert _read_one(driver) == 1
        assert time.monotonic() - started >= 1.0, "the first attempt should have met a refused connection"
    finally:
        driver.close()


@pytest.mark.asyncio
async def test_async_driver_retries_until_the_server_is_reachable(proxy: _Proxy) -> None:
    proxy.refuse()
    threading.Timer(1.5, proxy.resume).start()
    driver = _async_driver(proxy.uri, max_retries=6)
    started = time.monotonic()
    try:
        assert await _read_one_async(driver) == 1
        assert time.monotonic() - started >= 1.0, "the first attempt should have met a refused connection"
    finally:
        await driver.close()


# a wrong password


def test_sync_driver_rejects_a_wrong_password_without_echoing_it(proxy: _Proxy, caplog: pytest.LogCaptureFixture) -> None:
    driver = _sync_driver(proxy.uri, WRONG_PASSWORD, max_retries=1)
    with caplog.at_level(logging.DEBUG), pytest.raises(DatabaseUnavailableError) as raised:
        driver.get_connection()
    assert WRONG_PASSWORD not in str(raised.value)
    assert WRONG_PASSWORD not in caplog.text
    driver.close()


@pytest.mark.asyncio
async def test_async_driver_rejects_a_wrong_password_without_echoing_it(proxy: _Proxy, caplog: pytest.LogCaptureFixture) -> None:
    driver = _async_driver(proxy.uri, WRONG_PASSWORD, max_retries=1)
    with caplog.at_level(logging.DEBUG), pytest.raises(DatabaseUnavailableError) as raised:
        await driver.get_connection()
    assert WRONG_PASSWORD not in str(raised.value)
    assert WRONG_PASSWORD not in caplog.text
    await driver.close()


# a server that is down


def test_sync_driver_reports_a_server_that_is_down(proxy: _Proxy) -> None:
    proxy.refuse()
    driver = _sync_driver(proxy.uri, max_retries=1)
    started = time.monotonic()
    with pytest.raises(DatabaseUnavailableError):
        _read_one(driver)
    assert time.monotonic() - started < 20
    driver.close()


@pytest.mark.asyncio
async def test_async_driver_reports_a_server_that_is_down(proxy: _Proxy) -> None:
    proxy.refuse()
    driver = _async_driver(proxy.uri, max_retries=1)
    started = time.monotonic()
    with pytest.raises(DatabaseUnavailableError):
        await _read_one_async(driver)
    assert time.monotonic() - started < 20
    await driver.close()


# a session after the server drops the connection


def test_sync_driver_serves_a_session_after_the_server_drops_the_connection(proxy: _Proxy) -> None:
    driver = _sync_driver(proxy.uri)
    try:
        assert _read_one(driver) == 1
        proxy.cut()
        # The pooled socket is dead. The first use may fail with ServiceUnavailable or SessionExpired, which is
        # what the retry decorator exists for; the retry must then get a fresh connection.
        assert with_neo4j_retry(_read_one, max_retries=4)(driver) == 1
    finally:
        driver.close()


@pytest.mark.asyncio
async def test_async_driver_serves_a_session_after_the_server_drops_the_connection(proxy: _Proxy) -> None:
    driver = _async_driver(proxy.uri)
    try:
        assert await _read_one_async(driver) == 1
        proxy.cut()
        assert await with_async_neo4j_retry(_read_one_async, max_retries=4)(driver) == 1
    finally:
        await driver.close()


# close


def test_sync_driver_close_releases_the_connection_and_can_be_repeated(proxy: _Proxy) -> None:
    driver = _sync_driver(proxy.uri)
    raw = driver.get_connection()
    assert _read_one(driver) == 1
    driver.close()
    driver.close()
    assert driver._connection is None
    with pytest.raises(DriverError), contextlib.closing(raw.session(database="neo4j")) as session:
        session.run("RETURN 1").consume()
    assert _read_one(driver) == 1, "a closed wrapper connects again on next use"
    driver.close()


@pytest.mark.asyncio
async def test_async_driver_close_releases_the_connection_and_can_be_repeated(proxy: _Proxy) -> None:
    driver = _async_driver(proxy.uri)
    raw = await driver.get_connection()
    assert await _read_one_async(driver) == 1
    await driver.close()
    await driver.close()
    assert driver._connection is None
    with pytest.raises(DriverError):
        async with raw.session(database="neo4j") as session:
            await (await session.run("RETURN 1")).consume()
    assert await _read_one_async(driver) == 1, "a closed wrapper connects again on next use"
    await driver.close()
