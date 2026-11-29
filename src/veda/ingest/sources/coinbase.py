"""Coinbase public candles — the only keyless historical source available here.

Two rules shape this module (D4-proposal v3):

1. **Parsing is a pure function.**  ``parse_candles`` takes a payload and returns
   bars; nothing else in the module is needed to test it, and CI never touches
   the network.  Coinbase buckets are ``[time, low, high, open, close, volume]``
   — decoding them as OHLCV would put ``low`` in ``open``'s place, so the shape
   is checked against OHLC bounds instead of trusted.
2. **A source that cannot answer is ``SourceUnavailable``, never an empty list.**
   HTTP 451 (Binance's restricted-location answer from this host), other 4xx/5xx,
   transport errors, and unparseable bodies all raise.  Only a 200 with no
   buckets means "no data for this range".
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final

import httpx

from src.veda.exceptions import SourceUnavailable
from src.veda.ingest.canonical import (
    UnknownTimeframeError,
    canonical_symbol,
    require_tz_aware,
    timeframe_seconds,
)
from src.walle.repositories.bar_repository import Bar

__all__ = [
    "COINBASE_GRANULARITIES",
    "DEFAULT_BASE_URL",
    "MAX_CANDLES_PER_REQUEST",
    "SOURCE_NAME",
    "CoinbaseCandleSource",
    "MalformedCandleError",
    "parse_candles",
]

SOURCE_NAME: Final = "coinbase"
DEFAULT_BASE_URL: Final = "https://api.exchange.coinbase.com"

#: Coinbase answers at most 300 buckets per request and rejects a wider window.
MAX_CANDLES_PER_REQUEST: Final = 300

#: Granularities Coinbase itself accepts, in seconds.  There is no 4h.
COINBASE_GRANULARITIES: Final[frozenset[int]] = frozenset({60, 300, 900, 3600, 21600, 86400})


class MalformedCandleError(ValueError):
    """A bucket is not shaped like ``[time, low, high, open, close, volume]``."""


def parse_candles(
    buckets: Sequence[Sequence[Any]],
    *,
    symbol: str,
    timeframe: str,
    now: datetime,
) -> list[Bar]:
    """Decode Coinbase buckets into bars, ascending, with the forming candle dropped.

    ``now`` is a parameter rather than a clock read so the unclosed-candle rule is
    testable; the last bucket of a live range is still forming and must not be
    stored as if it were final.
    """
    canonical = canonical_symbol(symbol)
    seconds = _granularity(timeframe)
    require_tz_aware(now, "now")

    parsed = [_parse_bucket(bucket, symbol=canonical, timeframe=timeframe) for bucket in buckets]
    closed = [bar for bar in parsed if bar.timestamp <= now - timedelta(seconds=seconds)]
    return sorted(closed, key=lambda bar: bar.timestamp)


class CoinbaseCandleSource:
    """One HTTP request per ``fetch``; paging is the caller's job (see ``ingest``)."""

    name: Final[str] = SOURCE_NAME
    max_candles_per_request: Final[int] = MAX_CANDLES_PER_REQUEST

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")

    async def fetch(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        """Return the closed candles for ``[start, end]``, or raise SourceUnavailable."""
        canonical = canonical_symbol(symbol)
        seconds = _granularity(timeframe)
        require_tz_aware(start, "start")
        require_tz_aware(end, "end")

        span = int((end - start).total_seconds() // seconds) + 1
        if span > self.max_candles_per_request:
            raise ValueError(
                f"{span} candles in one window; coinbase answers at most "
                f"{self.max_candles_per_request} per request — page it (see ingest())"
            )

        url = f"{self._base_url}/products/{canonical.replace('/', '-')}/candles"
        params: dict[str, str] = {
            "granularity": str(seconds),
            "start": _iso_utc(start),
            "end": _iso_utc(end),
        }
        try:
            response = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise SourceUnavailable(
                f"coinbase request for {canonical} {timeframe} failed: {exc}"
            ) from exc

        if response.status_code != 200:
            raise SourceUnavailable(
                f"coinbase returned HTTP {response.status_code} for {canonical} {timeframe}: "
                f"{response.text[:200]}"
            )

        try:
            payload: Any = response.json()
        except ValueError as exc:
            raise SourceUnavailable(
                f"coinbase response for {canonical} {timeframe} is not JSON: {response.text[:200]}"
            ) from exc

        if not isinstance(payload, list):
            raise SourceUnavailable(
                f"coinbase response for {canonical} {timeframe} is not a list of buckets: "
                f"{str(payload)[:200]}"
            )

        return parse_candles(payload, symbol=canonical, timeframe=timeframe, now=datetime.now(UTC))


def _granularity(timeframe: str) -> int:
    """Canonical timeframe → Coinbase granularity, refusing one it does not offer."""
    seconds = timeframe_seconds(timeframe)
    if seconds not in COINBASE_GRANULARITIES:
        raise UnknownTimeframeError(
            f"coinbase has no {timeframe} granularity; it offers "
            f"{', '.join(str(g) for g in sorted(COINBASE_GRANULARITIES))} seconds"
        )
    return seconds


def _iso_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_bucket(bucket: Sequence[Any], *, symbol: str, timeframe: str) -> Bar:
    if len(bucket) != 6:
        raise MalformedCandleError(
            f"candle bucket must have 6 fields [time, low, high, open, close, volume], "
            f"got {len(bucket)}: {bucket!r}"
        )
    raw_time, raw_low, raw_high, raw_open, raw_close, raw_volume = bucket

    timestamp = _to_datetime(raw_time)
    low = _decimal("low", raw_low)
    high = _decimal("high", raw_high)
    open_ = _decimal("open", raw_open)
    close = _decimal("close", raw_close)
    volume = _decimal("volume", raw_volume)

    if not (low <= open_ and low <= close and high >= open_ and high >= close and high >= low):
        raise MalformedCandleError(
            f"bucket at {raw_time!r} breaks OHLC bounds (low={low} high={high} "
            f"open={open_} close={close}): fields are not in coinbase order "
            f"[time, low, high, open, close, volume]"
        )

    return Bar(
        symbol=symbol,
        timeframe=timeframe,
        timestamp=timestamp,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )


def _to_datetime(raw_time: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(raw_time), UTC)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise MalformedCandleError(f"bucket time {raw_time!r} is not a unix timestamp") from exc


def _decimal(field: str, value: Any) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise MalformedCandleError(f"{field}={value!r} is not a number") from exc
    if not parsed.is_finite():
        raise MalformedCandleError(f"{field}={value!r} is not a finite number")
    return parsed
