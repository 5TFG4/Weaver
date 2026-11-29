"""Coinbase candle source: pure parsing + explicit SourceUnavailable classification.

Offline by construction: every request runs against ``httpx.MockTransport``, so CI
needs no network.  Fixtures are hand-written in Coinbase's documented bucket shape
``[time, low, high, open, close, volume]``
(https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest

from src.veda.exceptions import SourceUnavailable
from src.veda.ingest.canonical import UnknownTimeframeError
from src.veda.ingest.sources.coinbase import (
    MAX_CANDLES_PER_REQUEST,
    CoinbaseCandleSource,
    MalformedCandleError,
    parse_candles,
)
from src.walle.repositories.bar_repository import Bar

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
BASE = "https://exchange.test"


def epoch(moment: datetime) -> int:
    return int(moment.timestamp())


def cb_bucket(
    moment: datetime,
    *,
    low: Any = 100,
    high: Any = 130,
    open_: Any = 110,
    close: Any = 120,
    volume: Any = 5.5,
) -> list[Any]:
    """One bucket in Coinbase's order: [time, low, high, open, close, volume]."""
    return [epoch(moment), low, high, open_, close, volume]


def source_returning(
    *, status: int = 200, json_body: Any = None, text: str | None = None
) -> CoinbaseCandleSource:
    """A source whose every request answers with one canned response."""

    def handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        if text is not None:
            return httpx.Response(status, text=text)
        return httpx.Response(status, json=json_body)

    return CoinbaseCandleSource(
        base_url=BASE,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def parse(buckets: list[Any], *, timeframe: str = "1h", now: datetime = NOW) -> list[Bar]:
    return parse_candles(buckets, symbol="BTC/USD", timeframe=timeframe, now=now)


class TestFieldOrder:
    def test_coinbase_bucket_maps_to_ohlcv_exactly(self) -> None:
        """low/high/open/close must land where they belong — not one slot over."""
        bars = parse([cb_bucket(T0)])

        assert len(bars) == 1
        bar = bars[0]
        assert bar.open == Decimal("110")
        assert bar.high == Decimal("130")
        assert bar.low == Decimal("100")
        assert bar.close == Decimal("120")
        assert bar.volume == Decimal("5.5")
        assert bar.timestamp == T0
        assert bar.symbol == "BTC/USD"
        assert bar.timeframe == "1h"

    def test_decoding_the_bucket_as_ohlcv_is_rejected(self) -> None:
        """A mis-ordered array is rejected, not stored with low in open's place."""
        swapped = [[epoch(T0), 110, 130, 100, 120, 5.5]]  # OHLCV-shaped, not Coinbase-shaped
        with pytest.raises(MalformedCandleError, match="low"):
            parse(swapped)

    def test_high_below_low_rejected(self) -> None:
        with pytest.raises(MalformedCandleError, match="high"):
            parse([cb_bucket(T0, low=200, high=150)])

    def test_short_bucket_rejected(self) -> None:
        with pytest.raises(MalformedCandleError, match="6 fields"):
            parse([[epoch(T0), 100, 130, 110, 120]])

    def test_non_numeric_field_rejected(self) -> None:
        with pytest.raises(MalformedCandleError, match="not a number"):
            parse([cb_bucket(T0, close="n/a")])

    def test_response_ordering_does_not_leak_into_output(self) -> None:
        """Coinbase answers newest-first; output is always ascending."""
        ascending = [cb_bucket(T0 + timedelta(hours=i)) for i in range(3)]
        descending = list(reversed(ascending))

        assert [b.timestamp for b in parse(ascending)] == [b.timestamp for b in parse(descending)]
        assert [b.timestamp for b in parse(descending)] == [
            T0,
            T0 + timedelta(hours=1),
            T0 + timedelta(hours=2),
        ]

    def test_string_numbers_parse_to_decimal(self) -> None:
        bars = parse([cb_bucket(T0, low="1", high="2", open_="1.5", close="1.6", volume="10")])
        assert bars[0].open == Decimal("1.5")

    def test_parse_leaves_the_payload_alone(self) -> None:
        buckets = [cb_bucket(T0 + timedelta(hours=h)) for h in range(2)]
        before = json.dumps(buckets)
        parse(buckets)
        assert json.dumps(buckets) == before


class TestUnclosedCandle:
    def test_unconfirmed_last_candle_is_dropped(self) -> None:
        buckets = [cb_bucket(T0 + timedelta(hours=h)) for h in range(4)]
        now = T0 + timedelta(hours=3, minutes=30)  # the 4th bucket is still forming

        bars = parse(buckets, now=now)

        assert [b.timestamp for b in bars] == [T0 + timedelta(hours=h) for h in range(3)]

    def test_fully_closed_payload_keeps_everything(self) -> None:
        buckets = [cb_bucket(T0 + timedelta(hours=h)) for h in range(3)]
        assert len(parse(buckets, now=T0 + timedelta(hours=3))) == 3

    def test_empty_payload_is_not_an_error(self) -> None:
        """A 200 with no buckets means "no data", which is not a failure."""
        assert parse([], now=NOW) == []


class TestGranularity:
    async def test_4h_is_rejected_without_a_request(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=[])

        source = CoinbaseCandleSource(
            base_url=BASE,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with pytest.raises(UnknownTimeframeError, match="4h"):
            await source.fetch("BTC/USD", "4h", T0, T0 + timedelta(hours=2))
        assert seen == []

    async def test_granularity_sent_is_the_canonical_seconds(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=[])

        source = CoinbaseCandleSource(
            base_url=BASE,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        await source.fetch("BTC/USD", "1h", T0, T0 + timedelta(hours=2))

        params = dict(httpx.URL(seen[0].url).params)
        assert params["granularity"] == "3600"
        assert str(seen[0].url).startswith(f"{BASE}/products/BTC-USD/candles")
        assert params["start"] == "2026-11-27T10:00:00Z"

    def test_page_limit_is_the_documented_300(self) -> None:
        assert MAX_CANDLES_PER_REQUEST == 300
        assert source_returning(json_body=[]).max_candles_per_request == 300

    async def test_window_wider_than_the_page_limit_is_refused(self) -> None:
        """Coinbase rejects >300 points per request; do not send a doomed one."""
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=[])

        source = CoinbaseCandleSource(
            base_url=BASE,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with pytest.raises(ValueError, match="300"):
            await source.fetch("BTC/USD", "1h", T0, T0 + timedelta(hours=400))
        assert seen == []

    def test_source_name_is_stable(self) -> None:
        assert source_returning(json_body=[]).name == "coinbase"


class TestFailureClassification:
    """F-9's shape: a broken source must never look like "no data for the range"."""

    @pytest.mark.parametrize("status", [451, 400, 403, 429, 500, 503])
    async def test_http_error_is_source_unavailable(self, status: int) -> None:
        source = source_returning(status=status, json_body={"error": "no"})
        with pytest.raises(SourceUnavailable, match=str(status)):
            await source.fetch("BTC/USD", "1h", T0, T0 + timedelta(hours=2))

    async def test_451_never_returns_a_list(self) -> None:
        """The Binance case from the proposal: restricted-location is not an empty range."""
        source = source_returning(status=451, json_body={"error": "restricted location"})
        with pytest.raises(SourceUnavailable):
            await source.fetch("BTC/USD", "1h", T0, T0 + timedelta(hours=2))

    async def test_malformed_body_is_source_unavailable(self) -> None:
        source = source_returning(status=200, text="<html>rate limited</html>")
        with pytest.raises(SourceUnavailable, match="not JSON"):
            await source.fetch("BTC/USD", "1h", T0, T0 + timedelta(hours=2))

    async def test_body_that_is_not_a_list_is_source_unavailable(self) -> None:
        source = source_returning(status=200, json_body={"error": "INVALID_ARGUMENT"})
        with pytest.raises(SourceUnavailable, match="not a list"):
            await source.fetch("BTC/USD", "1h", T0, T0 + timedelta(hours=2))

    async def test_transport_error_is_source_unavailable(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route to host", request=request)

        source = CoinbaseCandleSource(
            base_url=BASE,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with pytest.raises(SourceUnavailable, match="no route"):
            await source.fetch("BTC/USD", "1h", T0, T0 + timedelta(hours=2))

    async def test_200_empty_body_is_not_an_error(self) -> None:
        source = source_returning(status=200, json_body=[])
        assert await source.fetch("BTC/USD", "1h", T0, T0 + timedelta(hours=2)) == []
