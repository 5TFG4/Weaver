"""
Tests for the /status endpoint (D5 item 2).

``/status`` is the operator's answer to "what is this app actually running on".  Its
whole surface is the trading mode — ``paper | mock | not_configured`` — and the D4
provenance banner.  These tests pin that surface so it cannot quietly grow into a
polling endpoint, a history store, or an alert feed.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.config import AlpacaConfig, get_test_config
from src.veda.ingest import source_banner


class TestStatusEndpoint:
    """GET /api/v1/status returns mode plus source label, and nothing else."""

    def test_returns_200(self, client: TestClient) -> None:
        """The endpoint exists and answers."""
        response = client.get("/api/v1/status")

        assert response.status_code == 200

    def test_surface_is_exactly_mode_and_source_label(self, client: TestClient) -> None:
        """Two fields.  No polling, history or alert fields may be added here."""
        response = client.get("/api/v1/status")

        assert set(response.json().keys()) == {"mode", "source_label"}

    def test_mode_is_one_of_the_three_declared_values(self, client: TestClient) -> None:
        """The mode vocabulary is closed: paper | mock | not_configured."""
        response = client.get("/api/v1/status")

        assert response.json()["mode"] in {"paper", "mock", "not_configured"}

    def test_source_label_is_the_d4_banner_verbatim(self, client: TestClient) -> None:
        """The banner is rendered by ``source_banner``, never re-assembled here."""
        response = client.get("/api/v1/status")

        assert response.json()["source_label"] == source_banner(None)

    def test_source_label_does_not_claim_verification(self, client: TestClient) -> None:
        """No branch may produce a verified-looking label."""
        response = client.get("/api/v1/status")

        label = response.json()["source_label"]
        assert label.endswith("(unverified)")
        assert "verified" in label


class TestStatusMode:
    """The mode must reflect what is wired, not what was configured on disk."""

    def test_mock_when_credentials_never_connected(self, client: TestClient) -> None:
        """Credentials present but no connected adapter means the screen is mock data.

        This is the state the unit-test app is actually in: ``get_test_config()``
        carries paper credentials and the ``client`` fixture forces
        ``app.state.veda_service`` to None.
        """
        client.app.state.veda_service = None  # type: ignore[union-attr]

        response = client.get("/api/v1/status")

        assert response.json()["mode"] == "mock"

    def test_not_configured_without_any_credentials(self, client: TestClient) -> None:
        """No broker credentials and no adapter is not the same thing as mock."""
        settings = get_test_config().model_copy(update={"alpaca": AlpacaConfig()})
        client.app.state.settings = settings  # type: ignore[union-attr]
        client.app.state.veda_service = None  # type: ignore[union-attr]

        response = client.get("/api/v1/status")

        assert response.json()["mode"] == "not_configured"

    def test_paper_only_when_a_broker_adapter_is_connected(self, client: TestClient) -> None:
        """``paper`` requires a wired adapter; credentials alone do not earn it."""
        client.app.state.veda_service = object()  # type: ignore[union-attr]

        response = client.get("/api/v1/status")

        assert response.json()["mode"] == "paper"
