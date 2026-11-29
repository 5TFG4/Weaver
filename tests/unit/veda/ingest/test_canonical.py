"""Canonical symbol table, timeframe whitelist, and the three pre-insert asserts.

Offline: no network, no database.  D4-proposal v3 step 1 — these are the
properties a bar-ingestion path must hold before anything reaches ``bars``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.veda.ingest.canonical import (
    CANONICAL_SYMBOLS,
    TIMEFRAME_SECONDS,
    BarInvariantError,
    UnknownSymbolError,
    UnknownTimeframeError,
    assert_bars_storeable,
    canonical_symbol,
    canonical_timeframe,
    expected_bar_count,
    expected_timestamps,
    timeframe_seconds,
)
from src.walle.repositories.bar_repository import Bar

NOW = datetime(2026, 11, 28, 12, 0, 0, tzinfo=UTC)


def make_bar(
    timestamp: datetime,
    timeframe: str = "1h",
    symbol: str = "BTC/USD",
) -> Bar:
    return Bar(
        symbol=symbol,
        timeframe=timeframe,
        timestamp=timestamp,
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100.5"),
        volume=Decimal("10"),
    )


class TestCanonicalSymbolTable:
    def test_table_is_crypto_only(self) -> None:
        """The table cannot claim stock support: nothing we cannot ingest."""
        assert "SPY" not in CANONICAL_SYMBOLS
        assert "AAPL" not in CANONICAL_SYMBOLS
        assert len(CANONICAL_SYMBOLS) >= 3
        for symbol in CANONICAL_SYMBOLS:
            assert "/" in symbol, f"{symbol} is not a canonical pair"

    def test_canonical_form_round_trips(self) -> None:
        assert canonical_symbol("BTC/USD") == "BTC/USD"

    def test_source_alias_resolves_to_canonical(self) -> None:
        """Coinbase product ids (BTC-USD) are aliases, not new symbols."""
        assert canonical_symbol("BTC-USD") == "BTC/USD"

    def test_unknown_symbol_raises(self) -> None:
        with pytest.raises(UnknownSymbolError, match="NVDA"):
            canonical_symbol("NVDA")


class TestTimeframeWhitelist:
    def test_coinbase_granularities_are_the_whitelist(self) -> None:
        assert TIMEFRAME_SECONDS == {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "1h": 3600,
            "6h": 21600,
            "1d": 86400,
        }

    def test_4h_is_not_supported(self) -> None:
        """Coinbase has no 4h granularity; claiming it would ingest nothing."""
        assert "4h" not in TIMEFRAME_SECONDS
        with pytest.raises(UnknownTimeframeError, match="4h"):
            timeframe_seconds("4h")

    def test_unknown_timeframe_raises_rather_than_falling_back(self) -> None:
        """No silent 1m fallback (market_data_service.py:75-82's live-path shape)."""
        with pytest.raises(UnknownTimeframeError):
            timeframe_seconds("weekly")

    def test_seconds_lookup(self) -> None:
        assert timeframe_seconds("1h") == 3600

    def test_spelling_is_normalised_but_the_interval_is_not_invented(self) -> None:
        """Case and padding are spelling; an interval the table lacks is a different series.

        ``bars`` is keyed by the exact string, so this is the value that must reach the
        database — the reason ingest normalises once at the door.
        """
        assert canonical_timeframe("1H") == "1h"
        assert canonical_timeframe(" 1h ") == "1h"
        assert canonical_timeframe("1D") == "1d"
        with pytest.raises(UnknownTimeframeError, match="4h"):
            canonical_timeframe("4h")


class TestPreInsertAsserts:
    """The three asserts: tz-aware, aligned to tf, closed (ts <= now - tf)."""

    def test_tz_aware_aligned_closed_bar_passes(self) -> None:
        bar = make_bar(NOW - timedelta(hours=1))
        assert_bars_storeable([bar], now=NOW)

    def test_tz_naive_timestamp_rejected(self) -> None:
        naive = datetime(2026, 11, 28, 11, 0, 0)
        with pytest.raises(BarInvariantError, match="tz-aware"):
            assert_bars_storeable([make_bar(naive)], now=NOW)

    def test_misaligned_timestamp_rejected(self) -> None:
        """greta_service.py:229 fetches by exact key: a misaligned bar is invisible."""
        misaligned = NOW - timedelta(hours=1, minutes=17)
        with pytest.raises(BarInvariantError, match="aligned"):
            assert_bars_storeable([make_bar(misaligned)], now=NOW)

    def test_unclosed_bar_rejected_by_the_assert(self) -> None:
        forming = NOW  # still forming: its interval has not elapsed
        with pytest.raises(BarInvariantError, match="closed"):
            assert_bars_storeable([make_bar(forming)], now=NOW)

    def test_last_closed_bar_passes(self) -> None:
        just_closed = NOW - timedelta(hours=1)
        assert_bars_storeable([make_bar(just_closed)], now=NOW)

    def test_error_names_the_offending_timestamp(self) -> None:
        misaligned = NOW - timedelta(minutes=17)
        with pytest.raises(BarInvariantError) as excinfo:
            assert_bars_storeable([make_bar(misaligned)], now=NOW)
        assert str(misaligned.isoformat()) in str(excinfo.value)


class TestExpectedBarCount:
    def test_full_grid_inclusive(self) -> None:
        start = NOW - timedelta(hours=3)
        assert expected_bar_count(start, NOW - timedelta(hours=1), "1h") == 3

    def test_single_bar_range(self) -> None:
        assert expected_bar_count(NOW, NOW, "1h") == 1

    def test_unaligned_end_floors_to_the_grid(self) -> None:
        start = NOW - timedelta(hours=2)
        ragged_end = NOW - timedelta(minutes=30)
        assert expected_bar_count(start, ragged_end, "1h") == 2

    def test_rejects_unaligned_start(self) -> None:
        with pytest.raises(BarInvariantError, match="aligned"):
            expected_bar_count(NOW - timedelta(minutes=17), NOW, "1h")


class TestExpectedTimestamps:
    """Coverage is a set difference, so the grid has to exist as timestamps."""

    def test_grid_lists_every_slot_including_the_floored_end(self) -> None:
        start = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)

        grid = expected_timestamps(start, start + timedelta(minutes=180), "1h")

        assert grid == [start + timedelta(hours=i) for i in range(4)]

    def test_a_partial_payload_leaves_the_skipped_slot_in_the_difference(self) -> None:
        start = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
        grid = expected_timestamps(start, start + timedelta(hours=3), "1h")
        present = {start, start + timedelta(hours=1), start + timedelta(minutes=47)}

        assert set(grid) - present == {start + timedelta(hours=2), start + timedelta(hours=3)}
