"""Simple health check server for monitoring services."""

import json
import logging
import re
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit


if TYPE_CHECKING:
    from collections.abc import Callable


logger = logging.getLogger(__name__)

#: Fixed reason served on ``/health`` when the health function raises. The exception text never leaves the process.
HEALTH_CHECK_FAILED = "health_check_failed"

_URL_CREDENTIALS = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^\s/@]*@")


def _redact(text: str) -> str:
    """Remove the ``user:password@`` part of any URL in ``text``."""
    return _URL_CREDENTIALS.sub(r"\1***@", text)


def _describe(exc: BaseException) -> str:
    """Describe an exception and its causes with URL credentials removed, for the log only."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append(f"{type(current).__name__}: {_redact(str(current))}")
        current = current.__cause__ or current.__context__
    return " <- ".join(parts)


class HealthHandler(BaseHTTPRequestHandler):
    """HTTP request handler for health checks and optional Prometheus metrics."""

    # Bound how long a connected-but-silent peer (e.g. a TCP-connect port scan or a
    # half-open connection after a network partition) can hold this handler's
    # rfile.readline() before it is dropped. Without this, a single such peer blocks
    # indefinitely; combined with a threading server this only ties up one worker
    # thread instead of wedging the entire accept loop.
    timeout = 5

    def _route(self) -> str:
        """Return the request path without its query string or a trailing slash."""
        path = urlsplit(self.path).path
        return path.rstrip("/") or "/"

    def _send_health(self, *, head: bool) -> None:
        # Get health data from the server instance
        health_data = cast("HealthServer", self.server).get_health_data()

        # Only report HTTP 200 for a genuinely healthy service. Any other status
        # (e.g. "unhealthy", "starting") must return a non-2xx code so `curl -f`
        # healthchecks (and Docker Compose's condition: service_healthy gating)
        # actually reflect degraded/not-ready state instead of always reading green.
        status_code = 200 if health_data.get("status") == "healthy" else 503
        body = json.dumps(health_data).encode()
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_GET(self) -> None:
        """Handle GET requests."""
        route = self._route()
        if route == "/health":
            self._send_health(head=False)
        elif route == "/metrics" and cast("HealthServer", self.server).metrics_enabled:
            from prometheus_client import CONTENT_TYPE_LATEST, generate_latest  # noqa: PLC0415

            payload = generate_latest()
            self.send_response(200)
            self.send_header("Content-Type", CONTENT_TYPE_LATEST)
            self.end_headers()
            self.wfile.write(payload)
        else:
            self.send_response(404)
            self.end_headers()

    def do_HEAD(self) -> None:
        """Handle HEAD requests for ``/health`` with the GET status and headers but no body."""
        if self._route() == "/health":
            self._send_health(head=True)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress default HTTP logging."""
        pass


class HealthServer(ThreadingHTTPServer):
    """HTTP server with health check endpoint and optional Prometheus metrics endpoint.

    Uses ThreadingHTTPServer (rather than the single-threaded HTTPServer) so one
    connection stuck in a blocking read (see HealthHandler.timeout) cannot wedge the
    accept loop for every other client — each connection gets its own daemon thread.
    """

    daemon_threads = True

    def __init__(
        self,
        port: int,
        health_func: Callable[[], dict[str, Any]],
        metrics_enabled: bool = False,
        host: str = "0.0.0.0",  # noqa: S104  # nosec B104
    ):
        """Initialize health server.

        Args:
            port: Port to listen on
            health_func: Function that returns current health data
            metrics_enabled: If True, serve Prometheus metrics at GET /metrics
            host: Address to bind. The default ``0.0.0.0`` keeps containers checkable from
                outside; pass ``127.0.0.1`` to keep a local run off the network.
        """
        super().__init__((host, port), HealthHandler)
        self.health_func = health_func
        self.metrics_enabled = metrics_enabled
        self.thread: Thread | None = None
        self._lifecycle = Lock()

    def get_health_data(self) -> dict[str, Any]:
        """Get current health data."""
        try:
            return self.health_func()
        except Exception as e:
            logger.error("❌ Error getting health data: %s", _describe(e))
            return {
                "status": "unhealthy",
                "error": HEALTH_CHECK_FAILED,
                "timestamp": datetime.now(UTC).isoformat(),
            }

    def start_background(self) -> None:
        """Start the server in a background thread. A second call while it runs does nothing.

        Raises:
            OSError: If the server was already closed (for example by ``stop()``).
        """

        def run_server() -> None:
            logger.info(f"🏥 Health server listening on port {self.server_address[1]}")
            self.serve_forever()

        with self._lifecycle:
            if self.thread is not None and self.thread.is_alive():
                return
            if self.socket.fileno() == -1:
                raise OSError("health server is closed; create a new HealthServer")
            self.thread = Thread(target=run_server, daemon=True)
            self.thread.start()

    def stop(self) -> None:
        """Stop the health server and release its listening socket.

        Safe to call at any time, any number of times: before ``start_background()``,
        twice, or after a start that failed. ``shutdown()`` blocks until a running
        ``serve_forever()`` exits, so it is only called while the background thread is
        alive; ``server_close()`` always runs to release the bound socket.
        """
        with self._lifecycle:
            thread = self.thread
        try:
            if thread is not None and thread.is_alive():
                self.shutdown()
                thread.join(timeout=5)
        finally:
            self.server_close()
