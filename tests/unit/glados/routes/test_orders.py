"""
Tests for Orders Endpoint

MVP-4: Order Queries
TDD: Write tests first, then implement.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.veda.models import (
    OrderSide,
    OrderState,
    OrderStatus,
    OrderType,
    TimeInForce,
)

# =============================================================================
# Helpers
# =============================================================================


@pytest.fixture(autouse=True)
def _trading_service_configured(client: TestClient):
    """Orders have exactly one path now (F-43): a configured trading service. Default the module's client to one, so
    tests about pagination, shaping and status filters stay what they say on the tin instead of silently becoming
    tests about the fabricated mock book that used to answer here. The two F-43 refusal tests opt out by putting
    None back on the app state.

    Answers are built from real OrderStates -- the same object the live path produces -- not from MockOrderService's
    invented order-123.
    """
    mock_veda = AsyncMock()
    book = [
        _make_order_state("order-1"),
        _make_order_state("order-2", run_id="run-2", status=OrderStatus.SUBMITTED),
    ]

    async def _list(run_id=None, status=None):
        """Honour the two filters the endpoint exposes, so a filter test filters something real."""
        out = [
            s
            for s in book
            if (run_id is None or s.run_id == run_id) and (status is None or s.status == status)
        ]
        return out

    async def _get(order_id: str):
        return next((s for s in book if s.client_order_id == order_id), None)

    mock_veda.list_orders.side_effect = _list
    mock_veda.get_order.side_effect = _get
    client.app.state.veda_service = mock_veda  # type: ignore[union-attr]
    yield
    client.app.state.veda_service = None  # type: ignore[union-attr]


def _make_order_state(
    client_order_id: str = "veda-order-1",
    run_id: str = "run-1",
    symbol: str = "AAPL",
    status: OrderStatus = OrderStatus.FILLED,
) -> OrderState:
    """Create a test OrderState for VedaService path tests."""
    return OrderState(
        id="internal-1",
        client_order_id=client_order_id,
        exchange_order_id="exch-1",
        run_id=run_id,
        symbol=symbol,
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        qty=Decimal("10"),
        limit_price=None,
        stop_price=None,
        time_in_force=TimeInForce.DAY,
        status=status,
        filled_qty=Decimal("10"),
        filled_avg_price=Decimal("150.50"),
        created_at=datetime.now(UTC),
        submitted_at=datetime.now(UTC),
        filled_at=datetime.now(UTC),
        cancelled_at=None,
        reject_reason=None,
        error_code=None,
    )


class TestListOrdersEndpoint:
    """Tests for GET /api/v1/orders."""

    def test_returns_200(self, client: TestClient) -> None:
        """GET /orders should return HTTP 200."""
        response = client.get("/api/v1/orders")

        assert response.status_code == 200

    def test_returns_items_list(self, client: TestClient) -> None:
        """Response should contain items list."""
        response = client.get("/api/v1/orders")
        data = response.json()

        assert "items" in data
        assert isinstance(data["items"], list)

    def test_returns_total_count(self, client: TestClient) -> None:
        """Response should contain total count."""
        response = client.get("/api/v1/orders")
        data = response.json()

        assert "total" in data
        assert isinstance(data["total"], int)

    def test_accepts_run_id_filter(self, client: TestClient) -> None:
        """GET /orders should accept run_id query param."""
        response = client.get("/api/v1/orders?run_id=test-run")

        assert response.status_code == 200


class TestGetOrderEndpoint:
    """Tests for GET /api/v1/orders/{id}."""

    def test_returns_order(self, client: TestClient) -> None:
        """GET /orders/{id} should return order details."""
        response = client.get("/api/v1/orders/order-1")

        assert response.status_code == 200
        # The identity a caller can act on is client_order_id -- the venue-facing one. The old assertion pinned
        # MockOrderService's invented primary key ("order-123"), which is exactly the fabricated book F-43 removes.
        assert response.json()["client_order_id"] == "order-1"

    def test_order_has_required_fields(self, client: TestClient) -> None:
        """Order response should have required fields."""
        response = client.get("/api/v1/orders/order-1")
        data = response.json()

        assert "id" in data
        assert "run_id" in data
        assert "symbol" in data
        assert "side" in data
        assert "order_type" in data
        assert "qty" in data
        assert "status" in data

    def test_not_found_returns_404(self, client: TestClient) -> None:
        """GET /orders/{id} with unknown ID returns 404."""
        response = client.get("/api/v1/orders/non-existent-order")

        assert response.status_code == 404


class TestListOrdersVedaPath:
    """C-04: GET /orders uses VedaService when available."""

    def test_list_returns_veda_orders_when_service_present(self, client: TestClient) -> None:
        """When VedaService is configured, list_orders reads from it."""
        mock_veda = AsyncMock()
        mock_veda.list_orders.return_value = [
            _make_order_state("veda-1", run_id="run-a"),
            _make_order_state("veda-2", run_id="run-a"),
        ]
        # Inject VedaService onto the app
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        response = client.get("/api/v1/orders")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        assert data["items"][0]["client_order_id"] == "veda-1"

        # Clean up
        client.app.state.veda_service = None  # type: ignore[union-attr]

    def test_list_passes_run_id_filter_to_veda(self, client: TestClient) -> None:
        """run_id query param is forwarded to VedaService.list_orders."""
        mock_veda = AsyncMock()
        mock_veda.list_orders.return_value = []
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        client.get("/api/v1/orders?run_id=run-x")

        mock_veda.list_orders.assert_called_once_with(run_id="run-x", status=None)

        client.app.state.veda_service = None  # type: ignore[union-attr]

    def test_list_refuses_when_veda_absent(self, client: TestClient) -> None:
        """No VedaService means no orders to report -- refuse, never answer with invented ones. F-43.

        Today this endpoint answers 200 with two fabricated orders (order-123 / run-123) whenever trading is not
        configured, which is indistinguishable to a reader from a real empty-ish book. The neighbour POST already
        refuses with 503 (src/glados/routes/orders.py:100-103); a read must not be less honest than a write, so the
        fallback goes away rather than gaining a demo-mode flag. RED today for exactly the reason in the old name:
        it "still returns" 200.
        """
        client.app.state.veda_service = None  # type: ignore[union-attr]  # the point of this test
        response = client.get("/api/v1/orders")
        assert response.status_code == 503
        assert "not configured" in response.json()["detail"].lower()

    def test_get_refuses_when_veda_absent(self, client: TestClient) -> None:
        """A single-order read must refuse too, not hand back the mock's order-123."""
        client.app.state.veda_service = None  # type: ignore[union-attr]  # the point of this test
        response = client.get("/api/v1/orders/order-1")
        assert response.status_code == 503


class TestGetOrderVedaPath:
    """C-04: GET /orders/{id} uses VedaService when available."""

    def test_get_returns_veda_order_when_service_present(self, client: TestClient) -> None:
        """When VedaService is configured, get_order reads from it."""
        mock_veda = AsyncMock()
        mock_veda.get_order.return_value = _make_order_state("veda-order-42")
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        response = client.get("/api/v1/orders/veda-order-42")

        assert response.status_code == 200
        assert response.json()["client_order_id"] == "veda-order-42"

        client.app.state.veda_service = None  # type: ignore[union-attr]

    def test_get_veda_not_found_returns_404(self, client: TestClient) -> None:
        """When VedaService returns None, return 404."""
        mock_veda = AsyncMock()
        mock_veda.get_order.return_value = None
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        response = client.get("/api/v1/orders/missing-order")

        assert response.status_code == 404

        client.app.state.veda_service = None  # type: ignore[union-attr]


class TestOrdersPagination:
    """N-10/M-02: Server-side pagination for orders."""

    def test_default_pagination_params(self, client: TestClient) -> None:
        """GET /orders returns page and page_size in response."""
        response = client.get("/api/v1/orders")
        data = response.json()

        assert data["page"] == 1
        assert data["page_size"] == 50

    def test_page_size_limits_results(self, client: TestClient) -> None:
        """GET /orders with page_size limits returned items."""
        response = client.get("/api/v1/orders?page_size=1")
        data = response.json()

        assert data["page_size"] == 1
        # MockOrderService has some preset orders, check pagination applies
        assert len(data["items"]) <= 1


class TestOrdersStatusFiltering:
    """M8-R3/R-08: status query param contract for order listing."""

    def test_filters_mock_orders_by_status(self, client: TestClient) -> None:
        """GET /orders?status=submitted returns only submitted mock orders."""
        response = client.get("/api/v1/orders?status=submitted")
        assert response.status_code == 200

        data = response.json()
        assert data["total"] == 1
        assert len(data["items"]) == 1
        assert data["items"][0]["status"] == "submitted"

    def test_passes_status_filter_to_veda(self, client: TestClient) -> None:
        """status query param is forwarded to VedaService.list_orders."""
        mock_veda = AsyncMock()
        mock_veda.list_orders.return_value = []
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        client.get("/api/v1/orders?status=filled")

        mock_veda.list_orders.assert_called_once_with(run_id=None, status=OrderStatus.FILLED)
        client.app.state.veda_service = None  # type: ignore[union-attr]


class TestSubmittingStatusRoundTrip:
    """Regression: SUBMITTING status must serialize through API without ValueError."""

    def test_submitting_status_serializes_in_response(self, client: TestClient) -> None:
        """OrderResponse with SUBMITTING status doesn't raise ValueError."""
        mock_veda = AsyncMock()
        mock_veda.get_order.return_value = _make_order_state(
            "submitting-order", status=OrderStatus.SUBMITTING
        )
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        response = client.get("/api/v1/orders/submitting-order")

        assert response.status_code == 200
        assert response.json()["status"] == "submitting"

        client.app.state.veda_service = None  # type: ignore[union-attr]

    def test_submitting_status_in_list_response(self, client: TestClient) -> None:
        """List endpoint handles SUBMITTING status correctly."""
        mock_veda = AsyncMock()
        mock_veda.list_orders.return_value = [
            _make_order_state("s1", status=OrderStatus.SUBMITTING),
            _make_order_state("s2", status=OrderStatus.FILLED),
        ]
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        response = client.get("/api/v1/orders")

        assert response.status_code == 200
        statuses = [o["status"] for o in response.json()["items"]]
        assert "submitting" in statuses

        client.app.state.veda_service = None  # type: ignore[union-attr]


class TestSyncOrderEndpoint:
    """Regression: POST /orders/{id}/sync refreshes status from exchange."""

    def test_sync_returns_updated_order(self, client: TestClient) -> None:
        """Sync endpoint returns refreshed order state."""
        mock_veda = AsyncMock()
        mock_veda.sync_order.return_value = _make_order_state("sync-me", status=OrderStatus.FILLED)
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        response = client.post("/api/v1/orders/sync-me/sync")

        assert response.status_code == 200
        assert response.json()["status"] == "filled"
        mock_veda.sync_order.assert_called_once_with("sync-me")

        client.app.state.veda_service = None  # type: ignore[union-attr]

    def test_sync_not_found_returns_404(self, client: TestClient) -> None:
        """Sync returns 404 when order doesn't exist."""
        mock_veda = AsyncMock()
        mock_veda.sync_order.return_value = None
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        response = client.post("/api/v1/orders/missing/sync")

        assert response.status_code == 404

        client.app.state.veda_service = None  # type: ignore[union-attr]

    def test_sync_requires_veda_service(self, client: TestClient) -> None:
        """Sync returns 503 when VedaService is not configured."""
        client.app.state.veda_service = None  # type: ignore[union-attr]

        response = client.post("/api/v1/orders/any-order/sync")

        assert response.status_code == 503


class TestOrderIdLength:
    """The HTTP door cannot accept an id the ledger column cannot hold.

    ``veda_orders.client_order_id`` is ``String(36)`` (src/walle/models.py:124) and a
    run id already consumes 36 characters, so an over-long id must be refused by the
    request schema (src/glados/schemas.py:290) — not discovered after the broker
    accepted the order, which is money moved with no row behind it.
    """

    def test_over_long_client_order_id_is_refused(self, client: TestClient) -> None:
        """A 37-character client_order_id is a 422, whatever the service would do."""
        # The 503 for a missing VedaService is raised by a dependency, which FastAPI
        # resolves before it validates the body — so reach the door with one wired.
        client.app.state.veda_service = AsyncMock()  # type: ignore[union-attr]
        response = client.post(
            "/api/v1/orders",
            json={
                "run_id": str(uuid4()),
                "client_order_id": "0" * 37,
                "symbol": "BTC/USD",
                "side": "buy",
                # Every other field valid: the 422 must be about the id's length and
                # nothing else, or this test passes for the wrong reason (it did).
                "order_type": "market",
                "qty": "0.001",
            },
        )

        assert response.status_code == 422, (
            f"the door answered {response.status_code} to a 37-character "
            "client_order_id; the only column for it holds 36 characters"
        )

        client.app.state.veda_service = None  # type: ignore[union-attr]


class TestCancelledAtExposure:
    """M14: order responses should expose cancelled_at."""

    def test_list_response_includes_cancelled_at(self, client: TestClient) -> None:
        """Veda-backed order list should serialize cancelled_at."""
        mock_veda = AsyncMock()
        cancelled_state = _make_order_state("cancelled-order", status=OrderStatus.CANCELLED)
        cancelled_state.cancelled_at = datetime(2026, 4, 7, 12, 0, 0, tzinfo=UTC)
        mock_veda.list_orders.return_value = [cancelled_state]
        client.app.state.veda_service = mock_veda  # type: ignore[union-attr]

        response = client.get("/api/v1/orders")

        assert response.status_code == 200
        assert response.json()["items"][0]["cancelled_at"] == "2026-04-07T12:00:00Z"

        client.app.state.veda_service = None  # type: ignore[union-attr]
