"""
F-9 — an unavailable candle source must fail as a failure.

The chain under test is the real one a consumer uses:

    GET /api/v1/candles  →  ``routes/candles.py``  →  ``VedaService.get_bars``
                        →  ``AlpacaAdapter.get_bars``  →  the data client

Before D5 the adapter answered a blocked or malformed response with
``response.get(symbol, [])`` — an empty list — and the route turned that into
``200 OK`` with ``items: []``.  A caller could not tell "this source is down" from
"this symbol never traded", which is how crypto history looked legitimately empty.

Acceptance lives here, at the HTTP layer, and not around one function: a fault at
the data client has to arrive at the consumer as a distinguishable failure.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.config import get_test_config
from src.events.log import InMemoryEventLog
from src.veda.adapters.alpaca_adapter import AlpacaAdapter
from src.veda.exceptions import SourceUnavailable
from src.veda.veda_service import VedaService

SYMBOL = "BTC/USD"
START = datetime(2024, 1, 1, tzinfo=UTC)
END = datetime(2024, 1, 2, tzinfo=UTC)


class _BlockedDataClient:
    """A data client that cannot answer, in the shapes Alpaca actually returns.

    Every one of these is a source that did not answer, and none of them is "no
    data": the F-9 defect was treating all of them as an empty series.
    """

    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error

    def get_stock_bars(self, **_kwargs: Any) -> Any:
        if self._error is not None:
            raise self._error
        return self._response


def _sdk_bar() -> Any:
    """One bar in the shape ``_map_alpaca_bar`` reads off the SDK's objects."""

    class _SdkBar:
        timestamp = START
        open = "100"
        high = "110"
        low = "90"
        close = "105"
        volume = "12"
        trade_count = 3
        vwap = "101"

    return _SdkBar()


def _adapter_with(client: Any) -> AlpacaAdapter:
    """A real adapter with a fault injected at its HTTP boundary, offline.

    The adapter itself is real, so the mapping from a bad response to a failure is
    the production code path, not a stub's return value.
    """
    adapter = AlpacaAdapter(api_key="test-key", api_secret="test-secret", paper=True)
    adapter._stock_data_client = client
    return adapter


def _service_with(adapter: AlpacaAdapter) -> VedaService:
    """A real VedaService over that adapter — ``get_bars`` is not mocked.

    Only the adapter matters on this path (``VedaService.get_bars`` delegates to it),
    so the rest is the cheapest real object that satisfies the constructor.
    """
    return VedaService(
        adapter=adapter,
        event_log=InMemoryEventLog(),
        repository=MagicMock(),
        config=get_test_config(),
    )


def _install(client: TestClient, data_client: Any) -> None:
    adapter = _adapter_with(data_client)
    service = _service_with(adapter)
    client.app.state.veda_service = service  # type: ignore[union-attr]


class TestCandlesSourceUnavailableAtHttpLayer:
    """A source that cannot answer must not arrive as 200 with an empty list."""

    RESPONSE_SHAPES: list[tuple[str, Any]] = [
        ("empty payload", {}),
        ("symbol key missing", {"OTHER/SYMBOL": []}),
        ("payload is none", None),
        ("response object without the symbol", object()),
    ]

    @pytest.mark.parametrize(
        ("shape", "payload"),
        RESPONSE_SHAPES,
        ids=[name for name, _ in RESPONSE_SHAPES],
    )
    def test_unanswered_request_is_not_a_200_empty_list(
        self, client: TestClient, shape: str, payload: Any
    ) -> None:
        """The consumer must be able to distinguish "down" from "empty"."""
        _install(client, _BlockedDataClient(response=payload))

        response = client.get(
            "/api/v1/candles",
            params={"symbol": SYMBOL, "timeframe": "1h", "start": START, "end": END},
        )

        assert response.status_code != 200, (
            f"{shape}: got 200 with {response.json()!r} — an unusable source posed as an empty series"
        )

    def test_transport_error_is_not_a_200_empty_list(self, client: TestClient) -> None:
        """A raised transport error must surface as a failure, not an empty body."""
        _install(client, _BlockedDataClient(error=ConnectionError("connection reset by peer")))

        response = client.get(
            "/api/v1/candles",
            params={"symbol": SYMBOL, "timeframe": "1h", "start": START, "end": END},
        )

        assert response.status_code != 200

    def test_failure_carries_a_reason(self, client: TestClient) -> None:
        """A distinguishable failure names its cause; a bare 500 is not enough."""
        _install(client, _BlockedDataClient(response={}))

        response = client.get(
            "/api/v1/candles",
            params={"symbol": SYMBOL, "timeframe": "1h", "start": START, "end": END},
        )

        detail = response.json().get("detail")
        assert detail, response.text
        assert "source" in str(detail).lower()

    def test_source_unavailable_maps_to_service_unavailable(self, client: TestClient) -> None:
        """The status code says *unavailable*, which is what a caller retries on."""
        _install(client, _BlockedDataClient(response={}))

        response = client.get(
            "/api/v1/candles",
            params={"symbol": SYMBOL, "timeframe": "1h", "start": START, "end": END},
        )

        assert response.status_code == 503


class TestCandlesStillAnswersWhenTheSourceAnswers:
    """The fix must not turn a working source into a failure."""

    def test_real_bars_still_return_200(self, client: TestClient) -> None:
        """One well-formed bar still comes back as one candle."""
        bar = _sdk_bar()
        _install(client, _BlockedDataClient(response={SYMBOL: [bar]}))

        response = client.get(
            "/api/v1/candles",
            params={"symbol": SYMBOL, "timeframe": "1h", "start": START, "end": END},
        )

        assert response.status_code == 200
        assert len(response.json()["items"]) == 1

    def test_source_answering_with_no_bars_is_still_a_200(self, client: TestClient) -> None:
        """A source that answers "nothing in this window" is healthy, not down.

        This is the distinction F-9 destroyed, so both sides get pinned.
        """
        _install(client, _BlockedDataClient(response={SYMBOL: []}))

        response = client.get(
            "/api/v1/candles",
            params={"symbol": SYMBOL, "timeframe": "1h", "start": START, "end": END},
        )

        assert response.status_code == 200
        assert response.json()["items"] == []


class TestF9DoesNotReachTheBacktestChain:
    """F-9 and F-24 are two chains; this one must not borrow the other's mechanism."""

    def test_route_raises_the_domain_error_it_is_told_to(self, client: TestClient) -> None:
        """The route turns ``SourceUnavailable`` into 503 and nothing else."""
        _install(client, _BlockedDataClient(error=SourceUnavailable("source refused")))

        response = client.get(
            "/api/v1/candles",
            params={"symbol": SYMBOL, "timeframe": "1h", "start": START, "end": END},
        )

        assert response.status_code == 503
        assert "source refused" in str(response.json().get("detail"))
