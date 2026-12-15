"""
E2E Tests: Orders Lifecycle

Tests order data integrity across the system.

Architecture note: In backtest mode, Greta processes orders in-memory
and emits events to the EventLog (outbox table). Orders are NOT persisted
to the veda_orders table. The /orders API falls back to MockOrderService
when VedaService is absent (no Alpaca credentials in E2E).

Therefore these tests verify:
1. Backtest order events are correctly recorded in the outbox
2. The orders API returns well-structured data
3. The orders page renders correctly
"""

from __future__ import annotations

import psycopg2
import pytest

from tests.e2e.conftest import DB_URL
from tests.e2e.helpers import E2EApiClient


def _get_order_events(run_id: str) -> list[dict]:
    """Query outbox for order events from a specific run."""
    conn = psycopg2.connect(DB_URL)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT type, payload FROM outbox "
                "WHERE type LIKE 'orders.%%' AND payload->>'run_id' = %s "
                "ORDER BY id",
                (run_id,),
            )
            return [{"type": row[0], "payload": row[1]} for row in cur.fetchall()]
    finally:
        conn.close()


@pytest.mark.e2e
@pytest.mark.usefixtures("_clean_runs")
class TestBacktestOrderEvents:
    """Verify backtest produces correct order events in the event log."""

    def test_backtest_generates_order_events(
        self, api_client: E2EApiClient, seed_bars: None
    ) -> None:
        """Completed backtest should produce Placed and Filled events in the outbox."""
        run = api_client.create_run(
            strategy_id="sample",
            mode="backtest",
            symbols=["BTC/USD"],
            timeframe="1m",
            start_time="2024-01-15T09:30:00Z",
            end_time="2024-01-15T09:50:00Z",
        )
        result = api_client.start_run(run["id"])
        assert result["status"] == "completed"

        events = _get_order_events(run["id"])
        event_types = [e["type"] for e in events]

        # Strategy should produce at least one Placed and one Filled event
        assert "orders.Placed" in event_types, (
            f"No orders.Placed event found. Events: {event_types}"
        )
        assert "orders.Filled" in event_types, (
            f"No orders.Filled event found. Events: {event_types}"
        )

    def test_order_event_payloads_have_required_fields(
        self, api_client: E2EApiClient, seed_bars: None
    ) -> None:
        """Order event payloads should contain correct structure."""
        run = api_client.create_run(
            strategy_id="sample",
            mode="backtest",
            symbols=["BTC/USD"],
            timeframe="1m",
            start_time="2024-01-15T09:30:00Z",
            end_time="2024-01-15T09:50:00Z",
        )
        api_client.start_run(run["id"])

        events = _get_order_events(run["id"])

        # Verify Placed event payload
        placed = [e for e in events if e["type"] == "orders.Placed"]
        assert len(placed) > 0
        placed_payload = placed[0]["payload"]["payload"]
        assert "order_id" in placed_payload
        assert "symbol" in placed_payload
        assert "side" in placed_payload
        assert placed_payload["side"] in ("buy", "sell")
        assert "qty" in placed_payload

        # Verify Filled event payload
        filled = [e for e in events if e["type"] == "orders.Filled"]
        assert len(filled) > 0
        filled_payload = filled[0]["payload"]["payload"]
        assert "order_id" in filled_payload
        assert "fill_price" in filled_payload
        assert float(filled_payload["fill_price"]) > 0

    def test_backtest_strategy_signals_match_seed_data(
        self, api_client: E2EApiClient, seed_bars: None
    ) -> None:
        """
        Sample strategy (mean-reversion) should produce:
        - BUY when bar 11 drops >1% below moving average
        - SELL when bar 13 rises >1% above moving average
        """
        run = api_client.create_run(
            strategy_id="sample",
            mode="backtest",
            symbols=["BTC/USD"],
            timeframe="1m",
            start_time="2024-01-15T09:30:00Z",
            end_time="2024-01-15T09:50:00Z",
        )
        api_client.start_run(run["id"])

        events = _get_order_events(run["id"])
        placed = [e for e in events if e["type"] == "orders.Placed"]

        # Should have at least a BUY signal
        sides = [e["payload"]["payload"]["side"] for e in placed]
        assert "buy" in sides, f"Expected BUY signal from bar 11 drop. Got: {sides}"


@pytest.mark.e2e
class TestOrdersApi:
    """Verify orders API returns well-structured data."""

    def test_list_orders_refuses_when_no_trading_service_is_configured(
        self, api_client: E2EApiClient
    ) -> None:
        """The contract F-43 chose, checked end to end: refuse, do not invent.

        These three checks used to read the fabricated book (a 200 with two made-up orders) and assert its shape.
        The shape is covered where it belongs -- unit tests over real OrderStates -- so what an end-to-end run should
        prove is the decision itself: an unconfigured deployment answers 503 with a reason. The request is made with
        the raw session on purpose: no helper in this file may swallow a non-2xx and turn the refusal back into data.
        """
        r = api_client.session.get(f"{api_client.base_url}/orders", timeout=5)
        assert r.status_code == 503
        assert "not configured" in r.json()["detail"].lower()

    def test_get_order_refuses_when_no_trading_service_is_configured(
        self, api_client: E2EApiClient
    ) -> None:
        """A read of one order follows the same rule as the list -- no invented stand-in."""
        r = api_client.session.get(f"{api_client.base_url}/orders/does-not-matter", timeout=5)
        assert r.status_code == 503
        assert "not configured" in r.json()["detail"].lower()

    def test_no_fabricated_book_is_served_anywhere(self, api_client: E2EApiClient) -> None:
        """The old mock book had a stable primary key; nothing should be able to fetch it now."""
        r = api_client.session.get(f"{api_client.base_url}/orders/order-123", timeout=5)
        assert r.status_code == 503


@pytest.mark.e2e
class TestOrdersPage:
    """Verify orders page rendering with Playwright."""

    # (deleted) test_orders_table_columns -- its premise was the fabricated order book, which F-43 removed. An unconfigured
    # deployment now answers 503, and what the orders page renders in that state has not been observed
    # (no artifacts on the failed lane run; no local compose run this round), so no assertion is invented
    # here. Recorded as a named gap: the orders page in an unconfigured deployment has no automated check.

    # (deleted) test_order_detail_modal_shows_all_fields -- its premise was the fabricated order book, which F-43 removed. An unconfigured
    # deployment now answers 503, and what the orders page renders in that state has not been observed
    # (no artifacts on the failed lane run; no local compose run this round), so no assertion is invented
    # here. Recorded as a named gap: the orders page in an unconfigured deployment has no automated check.
