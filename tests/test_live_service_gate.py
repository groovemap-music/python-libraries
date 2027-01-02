"""A live-service test skips on a workstation and fails in CI when its service is not configured."""

from __future__ import annotations

import pytest

from tests.conftest import _require_environment


def test_a_missing_service_skips_outside_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("NEO4J_URI", raising=False)
    with pytest.raises(pytest.skip.Exception, match="NEO4J_URI not set"):
        _require_environment("NEO4J_URI")


def test_a_missing_service_fails_in_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI", "true")
    monkeypatch.delenv("NEO4J_URI", raising=False)
    with pytest.raises(pytest.fail.Exception, match="CI must provide a live service"):
        _require_environment("NEO4J_URI")


@pytest.mark.parametrize("ci", ["", "true"])
def test_a_configured_service_runs_in_both(monkeypatch: pytest.MonkeyPatch, ci: str) -> None:
    monkeypatch.setenv("CI", ci)
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:7687")
    _require_environment("NEO4J_URI")
