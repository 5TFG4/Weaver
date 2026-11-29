"""
Tests for Health Endpoint

F-30: ``/healthz`` used to return a constant ``ok`` and could never fail, so it
proved nothing.  It now runs ``SELECT 1`` against the application's database and
returns **503** when that probe fails.

Boundary that must not erode: the probe covers the database only.  Market data and
broker dependencies do not belong here — this endpoint is the compose healthcheck,
and a degraded broker must not make a healthy API look dead.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient


class _RefusedConnection:
    """An async connection whose ``__aenter__`` fails, like a refused Postgres."""

    async def __aenter__(self) -> Any:
        raise OSError("connection refused")

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _HangingConnection:
    """An async connection that never completes — the black-hole case, not refused."""

    async def __aenter__(self) -> Any:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _RecordingConnection:
    """An async connection that records what the probe actually executed."""

    def __init__(self, sink: list[str]) -> None:
        self._sink = sink

    async def __aenter__(self) -> Any:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def execute(self, statement: Any) -> None:
        self._sink.append(str(statement))


class _StubEngine:
    """An ``engine``-shaped object whose ``connect()`` the test chooses."""

    def __init__(self, connection_factory: Callable[[], Any]) -> None:
        self._connection_factory = connection_factory

    def connect(self) -> Any:
        return self._connection_factory()


class _StubDatabase:
    """A ``Database``-shaped stand-in: an engine the test controls, plus ``close``.

    ``close()`` exists because the app lifespan calls it on shutdown, and these
    tests replace ``app.state.database`` with this object.
    """

    def __init__(self, connection_factory: Callable[[], Any]) -> None:
        self.engine = _StubEngine(connection_factory)

    async def close(self) -> None:
        return None


def _unreachable_database() -> _StubDatabase:
    return _StubDatabase(_RefusedConnection)


def _hanging_database() -> _StubDatabase:
    return _StubDatabase(_HangingConnection)


def _recording_database(sink: list[str]) -> _StubDatabase:
    return _StubDatabase(lambda: _RecordingConnection(sink))


class TestHealthEndpointDatabaseDown:
    """F-30: with the database unreachable the probe must fail, loudly."""

    def test_returns_503_when_database_unreachable(self, client: TestClient) -> None:
        """GET /api/v1/healthz must not report a healthy service without a database."""
        client.app.state.database = _unreachable_database()  # type: ignore[union-attr]

        response = client.get("/api/v1/healthz")

        assert response.status_code == 503

    def test_status_is_not_ok_when_database_unreachable(self, client: TestClient) -> None:
        """The body must not claim ``ok`` while the probe is failing."""
        client.app.state.database = _unreachable_database()  # type: ignore[union-attr]

        response = client.get("/api/v1/healthz")

        assert response.json()["status"] != "ok"

    def test_reason_is_visible_when_database_unreachable(self, client: TestClient) -> None:
        """A 503 with no reason is a second lie: the operator needs the cause."""
        client.app.state.database = _unreachable_database()  # type: ignore[union-attr]

        response = client.get("/api/v1/healthz")

        detail = response.json()["detail"]
        assert detail
        assert "connection refused" in detail

    def test_hanging_database_fails_the_probe_too(self, client: TestClient) -> None:
        """A black-holed database must time out into a 503, not hang the healthcheck."""
        client.app.state.database = _hanging_database()  # type: ignore[union-attr]

        response = client.get("/api/v1/healthz")

        assert response.status_code == 503

    def test_missing_database_fails_the_probe(self, client: TestClient) -> None:
        """No database configured is not a healthy service."""
        del client.app.state.database  # type: ignore[union-attr]

        response = client.get("/api/v1/healthz")

        assert response.status_code == 503


class TestHealthEndpointDatabaseReachable:
    """The other half: with a reachable database the probe must pass.

    The 200 cases run against the throwaway Postgres the suite is pointed at, so the
    check being asserted is a real query and not a stub returning True.
    """

    def test_returns_200_with_reachable_database(self, client: TestClient) -> None:
        """GET /api/v1/healthz returns 200 only because ``SELECT 1`` came back."""
        response = client.get("/api/v1/healthz")

        assert response.status_code == 200

    def test_returns_status_ok_with_reachable_database(self, client: TestClient) -> None:
        """Response should contain status: ok."""
        response = client.get("/api/v1/healthz")

        assert response.json()["status"] == "ok"

    def test_returns_version(self, client: TestClient) -> None:
        """Response should carry the application version, not a second hardcoded copy."""
        response = client.get("/api/v1/healthz")

        assert response.json()["version"] == client.app.version  # type: ignore[union-attr]

    def test_response_matches_schema(self, client: TestClient) -> None:
        """The body is HealthResponse: status, version, and a reason that is empty on success."""
        response = client.get("/api/v1/healthz")
        data = response.json()

        assert set(data.keys()) == {"status", "version", "detail"}
        assert isinstance(data["status"], str)
        assert isinstance(data["version"], str)
        assert data["detail"] is None

    def test_probe_asks_the_database_for_select_one(self, client: TestClient) -> None:
        """The claim is a database check, so the statement it sends must be SELECT 1."""
        statements: list[str] = []
        client.app.state.database = _recording_database(statements)  # type: ignore[union-attr]

        response = client.get("/api/v1/healthz")

        assert response.status_code == 200
        assert any("SELECT 1" in statement.upper() for statement in statements), statements


class TestHealthzBoundary:
    """F-30's limit: the probe is the database and nothing else."""

    @pytest.mark.parametrize("broker_attribute", ["veda_service", "market_data_service"])
    def test_broker_and_market_data_are_not_probed(
        self, client: TestClient, broker_attribute: str
    ) -> None:
        """A dead broker or market-data client must not fail the compose healthcheck."""
        setattr(client.app.state, broker_attribute, object())

        response = client.get("/api/v1/healthz")

        assert response.status_code == 200
