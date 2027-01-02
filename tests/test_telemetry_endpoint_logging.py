"""The OTLP endpoint may be logged, but never its user name, password or query string.

The second half sends the exporters to a closed local port, so the messages checked are the real
ones, not a copy of their wording. Every value here is made up.
"""

from __future__ import annotations

import logging
import socket
from typing import TYPE_CHECKING

import pytest
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics.export import MetricsData

from common import telemetry


if TYPE_CHECKING:
    from collections.abc import Iterator


SECRETS = ("someone", "made-up-word", "made-up-query")
HANDLES = ("_provider", "_sdk_provider", "_tracer_provider", "_sdk_tracer_provider")


@pytest.fixture(autouse=True)
def isolated_telemetry(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in HANDLES:
        monkeypatch.setattr(telemetry, name, None)
    yield
    for name in HANDLES:
        monkeypatch.setattr(telemetry, name, None)


@pytest.fixture
def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.mark.parametrize(
    ("endpoint", "shown"),
    [
        ("http://collector:4318", "http://collector:4318"),
        ("https://collector:4318/otlp", "https://collector:4318/otlp"),
        ("http://someone:made-up-word@collector:4318/otlp?key=made-up-query", "http://collector:4318/otlp"),
        ("http://someone@collector:4318", "http://collector:4318"),
        ("http://collector:4318?key=made-up-query", "http://collector:4318"),
        ("http://collector:4318#made-up-query", "http://collector:4318"),
        # A password that was not percent-encoded, and an endpoint without its scheme.
        ("http://someone:a/made-up-word@c@collector:4318", "http://collector:4318"),
        # An "@" after the "?" or "#" may end a password or belong to the query string.
        ("http://someone:a?made-up-word@collector:4318", "http://***"),
        ("http://collector:4318/?user=a@b&key=made-up-query", "http://***"),
        ("http://collector:4318/#a@b&key=made-up-query", "http://***"),
        ("collector:4318/?user=a@b&key=made-up-query", "***"),
        ("someone:made-up-word@collector:4318", "collector:4318"),
        ("someone:x://made-up-word@collector:4318", "collector:4318"),
    ],
)
@pytest.mark.parametrize("separate", [False, True])
def test_the_startup_lines_show_the_endpoint_without_its_secrets(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, endpoint: str, shown: str, separate: bool
) -> None:
    class Provider:
        pass

    monkeypatch.setattr(telemetry, "_build_sdk_provider", lambda *_: Provider())
    monkeypatch.setattr(telemetry, "_build_sdk_tracer_provider", lambda *_: Provider())
    monkeypatch.setattr(telemetry, "_install_runtime_metrics", lambda *_: True)
    monkeypatch.setattr(telemetry, "metrics", None)
    monkeypatch.setattr(telemetry, "trace", None)
    for name in ("METRICS_ENDPOINT", "TRACES_ENDPOINT") if separate else ("ENDPOINT",):
        monkeypatch.setenv(f"OTEL_EXPORTER_OTLP_{name}", endpoint)

    with caplog.at_level(logging.INFO, logger=telemetry.__name__):
        telemetry._install_meter_provider("svc", "1")
        telemetry._install_tracer_provider("svc", "1")

    lines = [record.getMessage() for record in caplog.records if "exporting to" in record.getMessage()]
    assert [line.partition(" exporting to ")[2] for line in lines] == [shown, shown]


@pytest.mark.parametrize(
    ("template", "reason"),
    [
        ("http://someone:made-up-word@127.0.0.1:{port}/?key=made-up-query", "Connection refused"),
        ("http://127.0.0.1:{port}/?key=made-up-query with space", "Connection refused"),
        ("someone:made-up-word@127.0.0.1:{port}", "No connection adapters were found"),
        ("http://someone:made-up-word/x@127.0.0.1:{port}", "is not a valid host or port"),
        ("http://127.0.0.1:{port}/?user=a@b&key=made-up-query", "Connection refused"),
        ("http://127.0.0.1:{port}/?user=a'b c&key=made-up-query", "Connection refused"),
        ("127.0.0.1:{port}/?user=a@b&key=made-up-query", "No connection adapters were found"),
        ("http://someone:zq?made-up-word@127.0.0.1:{port}", "is not a valid host or port"),
        ("http://127.0.0.1:{port}", "Connection refused"),
    ],
)
def test_a_failed_export_gives_its_reason_without_the_secrets(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, closed_port: int, template: str, reason: str
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", template.format(port=closed_port))
    # Retry at once: the line that names the connection error is only logged before a retry.
    monkeypatch.setattr("opentelemetry.exporter.otlp.common.http._OTLPHTTPClient._compute_backoff", lambda *_: 0.01)
    monkeypatch.setenv("OTEL_METRIC_EXPORT_INTERVAL", "600000")
    meter_provider = telemetry._build_sdk_provider("svc", "1")
    tracer_provider = telemetry._build_sdk_tracer_provider("svc", "1")
    try:
        with caplog.at_level(logging.WARNING):
            OTLPMetricExporter().export(MetricsData(resource_metrics=[]))
            OTLPSpanExporter().export([])
    finally:
        meter_provider.shutdown()
        tracer_provider.shutdown()

    for exporter in (OTLPMetricExporter, OTLPSpanExporter):
        logged = "\n".join(record.getMessage() for record in caplog.records if record.name == exporter.__module__)
        assert reason in logged
        for secret in SECRETS:
            assert secret not in logged
