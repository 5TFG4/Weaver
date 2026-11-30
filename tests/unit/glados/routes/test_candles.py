"""
Tests for Candles Endpoint

MVP-5: Candle Queries.  P2-0 (F-6): the four tests that used to lock the mock
generator's output as the contract are now behaviour probes — they assert what a
serviceable source must return, and what happens when there is no source at all.
Nothing was deleted; each probe below names the test it replaced.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from src.veda.exceptions import SourceUnavailable
from src.walle.repositories.bar_repository import Bar as StoredBar


def _stored_bar(timestamp: datetime, close: str) -> StoredBar:
    """A stored bar with hand-picked, recognisable prices."""
    value = Decimal(close)
    return StoredBar(
        symbol="BTC/USD",
        timeframe="1m",
        timestamp=timestamp,
        open=value - Decimal("1"),
        high=value + Decimal("2"),
        low=value - Decimal("2"),
        close=value,
        volume=Decimal("12.5"),
    )


class FakeBarRepository:
    """The stored-bar source a test controls completely (P2-0: fakes live in tests)."""

    def __init__(self, bars: list[StoredBar]) -> None:
        self._bars = bars
        self.calls: list[dict[str, Any]] = []

    async def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[StoredBar]:
        self.calls.append({"symbol": symbol, "timeframe": timeframe, "start": start, "end": end})
        return [
            bar
            for bar in self._bars
            if bar.symbol == symbol and bar.timeframe == timeframe and start <= bar.timestamp <= end
        ]


def _ohlcvs(items: list[dict[str, Any]]) -> list[tuple[str, str, str, str, str]]:
    return [(i["open"], i["high"], i["low"], i["close"], i["volume"]) for i in items]


class TestCandlesEndpoint:
    """Tests for GET /api/v1/candles."""

    def test_no_serviceable_source_returns_503_with_a_reason(self, client: TestClient) -> None:
        """Replaces ``test_returns_200``: nothing to serve is a 503, not a 200.

        D5's F-9 made an *unavailable* source refuse rather than answer with an empty
        series; this is the last door of that shape — a request with no serviceable
        source at all must not be answered with invented candles.
        """
        client.app.state.bar_repository = None

        response = client.get("/api/v1/candles?symbol=BTC/USD&timeframe=1m")

        assert response.status_code == 503
        detail = response.json()["detail"]
        assert "BTC/USD" in detail, detail
        assert "stored-bar repository" in detail, detail

    def test_requires_symbol_param(self, client: TestClient) -> None:
        """GET /candles without symbol should return 422."""
        response = client.get("/api/v1/candles?timeframe=1m")

        assert response.status_code == 422

    def test_requires_timeframe_param(self, client: TestClient) -> None:
        """GET /candles without timeframe should return 422."""
        response = client.get("/api/v1/candles?symbol=BTC/USD")

        assert response.status_code == 422

    def test_serves_the_stored_bars_and_nothing_else(self, client: TestClient) -> None:
        """Replaces ``test_returns_items_with_ohlcv``: the rows in the store are the answer."""
        first = _stored_bar(datetime(2024, 1, 15, 14, 30, tzinfo=UTC), "111.11")
        second = _stored_bar(datetime(2024, 1, 15, 14, 31, tzinfo=UTC), "222.22")
        client.app.state.bar_repository = FakeBarRepository([first, second])  # type: ignore[assignment]

        response = client.get(
            "/api/v1/candles?symbol=BTC/USD&timeframe=1m"
            "&start=2024-01-15T14:29:00Z&end=2024-01-15T14:32:00Z&limit=10"
        )

        assert response.status_code == 200
        data = response.json()
        assert [item["timestamp"] for item in data["items"]] == [
            "2024-01-15T14:30:00Z",
            "2024-01-15T14:31:00Z",
        ]
        assert _ohlcvs(data["items"]) == [
            ("110.11", "113.11", "109.11", "111.11", "12.5"),
            ("221.22", "224.22", "220.22", "222.22", "12.5"),
        ]

    def test_response_dates_the_newest_bar_it_returned(self, client: TestClient) -> None:
        """A range query may answer with history, so it must say how old the answer is.

        Without this field a caller cannot tell a stale range from a current one; the live
        window path refuses stale bars (F-6/P2-0) and this path instead states its age.
        """
        older = _stored_bar(datetime(2024, 1, 15, 14, 30, tzinfo=UTC), "111.11")
        newest = _stored_bar(datetime(2024, 1, 15, 14, 31, tzinfo=UTC), "222.22")
        client.app.state.bar_repository = FakeBarRepository([older, newest])  # type: ignore[assignment]

        response = client.get(
            "/api/v1/candles?symbol=BTC/USD&timeframe=1m"
            "&start=2024-01-15T14:29:00Z&end=2024-01-15T14:32:00Z&limit=10"
        )
        assert response.status_code == 200
        data = response.json()
        # A literal, not ``items[-1]``: comparing the field to another derived value would
        # still pass if both were pointed at the wrong bar.
        assert data["newest_timestamp"] == "2024-01-15T14:31:00Z"

    def test_returns_symbol_and_timeframe(self, client: TestClient) -> None:
        """Response should echo symbol and timeframe."""
        response = client.get("/api/v1/candles?symbol=BTC/USD&timeframe=1m")
        data = response.json()

        assert data["symbol"] == "BTC/USD"
        assert data["timeframe"] == "1m"

    def test_limit_selects_the_window_asked_of_the_store(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Replaces ``test_accepts_limit_param``: limit picks the window, and the store answers it.

        The old assertion (``len(items) <= 5``) was satisfied by any number of invented
        candles, including zero.  A limit must instead select a concrete window and the
        bars inside it are the ones the store holds.
        """
        from src.glados.routes import candles as candles_route

        fixed_now = datetime(2024, 1, 15, 14, 34, 27, tzinfo=UTC)
        monkeypatch.setattr(candles_route, "_utc_now", lambda: fixed_now)

        inside = _stored_bar(datetime(2024, 1, 15, 14, 32, tzinfo=UTC), "111.11")
        outside = _stored_bar(datetime(2024, 1, 15, 14, 20, tzinfo=UTC), "999.99")
        fake = FakeBarRepository([outside, inside])
        client.app.state.bar_repository = fake  # type: ignore[assignment]

        response = client.get("/api/v1/candles?symbol=BTC/USD&timeframe=1m&limit=5")

        assert response.status_code == 200
        assert fake.calls == [
            {
                "symbol": "BTC/USD",
                "timeframe": "1m",
                "start": datetime(2024, 1, 15, 14, 30, tzinfo=UTC),
                "end": datetime(2024, 1, 15, 14, 34, tzinfo=UTC),
            }
        ], fake.calls
        data = response.json()
        assert [item["close"] for item in data["items"]] == ["111.11"]


class TestCandlesStorePath:
    """The door answers from the store, and from nothing else (F-41/D-14)."""

    def test_newest_timestamp_is_the_newest_bar_not_the_last_row(self, client: TestClient) -> None:
        """The age a response states must not depend on the order the store handed rows back.

        M14 pinned this through the broker call; the broker path is gone, so the same
        claim is made of the store, which is the only source left.  The rows below are
        deliberately descending, so ``items[-1]`` would name the *older* bar.
        """
        older = _stored_bar(datetime(2024, 1, 15, 14, 30, tzinfo=UTC), "111.11")
        newest = _stored_bar(datetime(2024, 1, 15, 14, 31, tzinfo=UTC), "222.22")
        client.app.state.bar_repository = FakeBarRepository([newest, older])  # type: ignore[assignment]

        response = client.get(
            "/api/v1/candles?symbol=BTC/USD&timeframe=1m"
            "&start=2024-01-15T14:29:00Z&end=2024-01-15T14:32:00Z&limit=10"
        )

        assert response.status_code == 200
        data = response.json()
        assert [item["timestamp"] for item in data["items"]] == [
            "2024-01-15T14:31:00Z",
            "2024-01-15T14:30:00Z",
        ], data
        assert data["newest_timestamp"] == "2024-01-15T14:31:00Z"

    def test_reads_the_store_even_with_a_broker_configured(self, client: TestClient) -> None:
        """F-41 red-first: the door must not refuse while the bars sit in the table.

        With a broker wired, this route asked *only* the live source and 503'd when it could not
        answer (``routes/candles.py:136`` gated on ``veda_service is not None``). And the Alpaca bar
        call cannot answer — F-41, three layers deep — so the store branch below it was unreachable
        in exactly the deployment that has a broker configured. The door reported failure while the
        candles were in the table it refused to look at.

        Deleting that preference is the whole increment, and this test is the thing that has to go
        green. The refusal below is the venue's own wording, quoted from a real press
        (run 46521040357), not a stand-in.
        """
        stored = _stored_bar(datetime(2024, 1, 15, 14, 31, tzinfo=UTC), "111.11")
        client.app.state.bar_repository = FakeBarRepository([stored])  # type: ignore[assignment]

        broker = AsyncMock()
        broker.get_bars.side_effect = SourceUnavailable(
            "Alpaca stock bar request for 'BTC/USD' failed: TypeError: get_stock_bars() got an "
            "unexpected keyword argument 'symbol_or_symbols'"
        )
        client.app.state.veda_service = broker  # type: ignore[assignment]

        response = client.get(
            "/api/v1/candles?symbol=BTC/USD&timeframe=1m"
            "&start=2024-01-15T14:30:00Z&end=2024-01-15T14:32:00Z&limit=10"
        )

        assert response.status_code == 200, response.text
        data = response.json()
        assert [item["close"] for item in data["items"]] == ["111.11"], data
        # `awaited` is not an attribute AsyncMock has — reading it builds a truthy child mock, so
        # the assertion below would pass for a door that did call the broker. `assert_not_awaited` is
        # the API that actually consults `await_count`.
        broker.get_bars.assert_not_awaited()

    def test_derives_deterministic_window_when_start_omitted(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """No-start requests derive a stable window, and that window is what the store is asked.

        M14 asserted the derived window on the broker call; the broker path is gone
        (F-41/D-14), so the derivation is asserted where the window now lands — the
        request handed to the stored-bar source.
        """
        from src.glados.routes import candles as candles_route

        fixed_now = datetime(2024, 1, 15, 14, 34, 27, tzinfo=UTC)
        monkeypatch.setattr(candles_route, "_utc_now", lambda: fixed_now)

        fake = FakeBarRepository([])
        client.app.state.bar_repository = fake  # type: ignore[assignment]

        response = client.get("/api/v1/candles?symbol=BTC/USD&timeframe=1m&limit=5")

        assert response.status_code == 200
        assert fake.calls == [
            {
                "symbol": "BTC/USD",
                "timeframe": "1m",
                "start": datetime(2024, 1, 15, 14, 30, tzinfo=UTC),
                "end": datetime(2024, 1, 15, 14, 34, tzinfo=UTC),
            }
        ], fake.calls

    def test_stored_bars_answer_when_no_live_source_is_configured(self, client: TestClient) -> None:
        """Replaces ``test_falls_back_to_mock_when_veda_is_absent``.

        There is still a path with no VedaService — and it now ends at the store, so a
        candle response is always somebody's real rows.  The fake repository is the
        source here; a mock generator answering would produce different numbers.
        """
        base = datetime(2024, 1, 15, 14, 30, tzinfo=UTC)
        stored = [_stored_bar(base + timedelta(minutes=i), str(100 + i)) for i in range(3)]
        fake = FakeBarRepository(stored)
        client.app.state.bar_repository = fake  # type: ignore[assignment]

        response = client.get(
            "/api/v1/candles?symbol=BTC/USD&timeframe=1m"
            "&start=2024-01-15T14:30:00Z&end=2024-01-15T14:32:00Z&limit=3"
        )

        assert response.status_code == 200
        assert fake.calls, "nothing asked the stored-bar source, so the answer came from elsewhere"
        assert [item["close"] for item in response.json()["items"]] == ["100", "101", "102"]
