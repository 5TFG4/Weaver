"""Canonical symbols, ingestible timeframes, and the three pre-insert asserts.

Single source of truth for D4 (``RELIABILITY_PLAN.md`` §2 D4):

* ``CANONICAL_SYMBOLS`` — the pairs this system can actually source.  It is what
  the strategy loader injects into ``config_schema`` (F-17), so it may not list
  anything the ingestion path cannot fill.
* ``TIMEFRAME_SECONDS`` — the whitelist.  An unknown timeframe **raises**.  The live
  path used to answer an unknown timeframe as 1m (``market_data_service.py:75-82``,
  pre-P2-0); P2-0 deleted that fallback, so the stored-bar reader raises too
  (``clock/utils.parse_timeframe``) and nothing silently narrows the granularity now.
* ``assert_bars_storeable`` — the three asserts that run before ``save_bars``.
  A bar that is tz-naive, misaligned to its timeframe, or still forming never
  reaches the table: greta looks bars up by exact key (``greta_service.py:229``),
  so a misaligned bar is invisible and the previous bar gets reused instead.
"""

from __future__ import annotations

from calendar import timegm
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from src.walle.repositories.bar_repository import Bar

__all__ = [
    "CANONICAL_SYMBOLS",
    "TIMEFRAME_SECONDS",
    "BarInvariantError",
    "CanonicalError",
    "UnknownSymbolError",
    "UnknownTimeframeError",
    "assert_bars_storeable",
    "canonical_symbol",
    "expected_bar_count",
    "floor_to_timeframe",
    "require_tz_aware",
    "timeframe_seconds",
]

# Coinbase product ids we can ingest (dash form is accepted as an alias below).
# Stocks are deliberately absent: no ingestion path can fill them (F-9), and this
# table is what run creation validates against.
CANONICAL_SYMBOLS: Final[tuple[str, ...]] = (
    "BTC/USD",
    "ETH/USD",
    "SOL/USD",
    "LTC/USD",
    "BCH/USD",
    "DOGE/USD",
    "XRP/USD",
    "ADA/USD",
)

# The granularities the only keyless source offers — note there is no 4h.
TIMEFRAME_SECONDS: Final[dict[str, int]] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "6h": 21600,
    "1d": 86400,
}


class CanonicalError(ValueError):
    """Base for anything the canonical layer refuses."""


class UnknownSymbolError(CanonicalError):
    """Symbol is not in the table, so it could never be sourced."""


class UnknownTimeframeError(CanonicalError):
    """Timeframe is not ingestible — raised instead of falling back to 1m."""


class BarInvariantError(CanonicalError):
    """A bar broke one of the three pre-insert rules."""


def canonical_symbol(symbol: str) -> str:
    """Map a symbol or source-native alias to its canonical form.

    ``BTC-USD`` (Coinbase product id) is an alias of ``BTC/USD``; anything else
    raises rather than being stored under a name nothing can fill.
    """
    candidate = symbol.strip().upper().replace("-", "/")
    if candidate not in CANONICAL_SYMBOLS:
        raise UnknownSymbolError(
            f"{symbol!r} is not a canonical symbol; known: {', '.join(CANONICAL_SYMBOLS)}"
        )
    return candidate


def canonical_timeframe(timeframe: str) -> str:
    """Return the canonical spelling of an ingestible timeframe, or raise.

    ``"1H"`` and ``" 1h "`` denote the same series, but ``bars`` is keyed by the exact
    string — unique ``(symbol, timeframe, timestamp)`` plus greta's exact-key fetch —
    so the spelling that reaches the database is the only one that matters.  Normalise
    once at the door and thread that value; otherwise a sloppy fetch silently creates a
    second series that nothing queries (F-4's family: fetch succeeds, lookup misses).
    """
    key = timeframe.strip().lower()
    if key not in TIMEFRAME_SECONDS:
        raise UnknownTimeframeError(
            f"{timeframe!r} is not an ingestible timeframe; known: {', '.join(TIMEFRAME_SECONDS)}"
        )
    return key


def timeframe_seconds(timeframe: str) -> int:
    """Return a timeframe's length in seconds, or raise for an unknown one."""
    return TIMEFRAME_SECONDS[canonical_timeframe(timeframe)]


def require_tz_aware(moment: datetime, what: str) -> None:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise BarInvariantError(f"{what} {moment.isoformat()} is not tz-aware")


def _epoch_us(moment: datetime) -> int:
    """Exact microseconds since the epoch, in UTC (no float round-tripping)."""
    utc = moment.astimezone(UTC)
    return timegm(utc.timetuple()) * 1_000_000 + utc.microsecond


def _floor(moment: datetime, micros: int) -> int:
    epoch_us = _epoch_us(moment)
    return epoch_us - (epoch_us % micros)


def floor_to_timeframe(moment: datetime, timeframe: str) -> datetime:
    """Round a timestamp down to the start of its timeframe bucket (UTC)."""
    seconds = timeframe_seconds(timeframe)
    require_tz_aware(moment, "timestamp")
    return datetime.fromtimestamp(_floor(moment, seconds * 1_000_000) // 1_000_000, UTC)


def assert_bars_storeable(bars: Sequence[Bar], *, now: datetime) -> None:
    """Run the three pre-insert asserts over ``bars``; raise on the first offender."""
    require_tz_aware(now, "now")
    for bar in bars:
        seconds = timeframe_seconds(bar.timeframe)
        require_tz_aware(bar.timestamp, "timestamp")
        if _epoch_us(bar.timestamp) % (seconds * 1_000_000):
            raise BarInvariantError(
                f"{bar.symbol} {bar.timeframe} bar at {bar.timestamp.isoformat()} is not aligned "
                f"to {bar.timeframe} ({seconds}s); greta would not find it by key"
            )
        closes_at = bar.timestamp + timedelta(seconds=seconds)
        if closes_at > now:
            raise BarInvariantError(
                f"{bar.symbol} {bar.timeframe} bar at {bar.timestamp.isoformat()} is not closed "
                f"as of {now.isoformat()}; it closes at {closes_at.isoformat()}"
            )


def expected_timestamps(start: datetime, end: datetime, timeframe: str) -> list[datetime]:
    """Every timestamp a fully-covered ``[start, end]`` grid should hold (end floored).

    A list, not a count: coverage has to be answered by comparing timestamp **sets**.
    Counting rows instead lets a stray misaligned row in the range stand in for a
    missing bar, which reports a complete series that greta still cannot find.
    """
    seconds = timeframe_seconds(timeframe)
    micros = seconds * 1_000_000
    require_tz_aware(start, "start")
    require_tz_aware(end, "end")
    start_us = _epoch_us(start)
    if start_us % micros:
        raise BarInvariantError(
            f"start {start.isoformat()} is not aligned to {timeframe} ({seconds}s)"
        )
    end_us = _floor(end, micros)
    if end_us < start_us:
        return []
    step = timedelta(seconds=seconds)
    return [start + step * i for i in range(int((end_us - start_us) // micros) + 1)]


def expected_bar_count(start: datetime, end: datetime, timeframe: str) -> int:
    """How many bars a fully-covered ``[start, end]`` grid holds (end floored)."""
    return len(expected_timestamps(start, end, timeframe))
