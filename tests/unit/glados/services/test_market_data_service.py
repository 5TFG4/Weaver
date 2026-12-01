"""
Tests for Market Data Service

MVP-5 introduced a generator; P2-0 replaced it with a reader over the stored bars, and
the four MVP-5 tests below were converted into behaviour probes of that reader (each
names the test it replaced).  Nothing is invented here either: the store is a fake
object the test controls, because a unit test may build its own data — production may
not.

No database: ``load_latest_window`` takes the repository as an argument, so the
freshness rule is testable offline.  ``tests/integration/test_live_window_bars.py``
proves the same rules through the real store and the real consumer wiring.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from src.glados.services.market_data_service import StoredBarsUnavailable, load_latest_window
from src.veda.exceptions import SourceUnavailable
from src.walle.repositories.bar_repository import Bar

AS_OF = datetime(2024, 1, 15, 10, 0, tzinfo=UTC)


def _bar(timestamp: datetime, close: str, *, timeframe: str = "1m") -> Bar:
    value = Decimal(close)
    return Bar(
        symbol="BTC/USD",
        timeframe=timeframe,
        timestamp=timestamp,
        open=value,
        high=value,
        low=value,
        close=value,
        volume=Decimal("1"),
    )


class FakeBarRepository:
    """A ``BarRepository`` the test controls completely."""

    def __init__(self, bars: Sequence[Bar]) -> None:
        self._bars = sorted(bars, key=lambda bar: bar.timestamp)
        self.window_calls: list[dict[str, Any]] = []
        self.latest_calls: list[dict[str, str]] = []

    async def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[Bar]:
        self.window_calls.append(
            {"symbol": symbol, "timeframe": timeframe, "start": start, "end": end}
        )
        return [
            bar
            for bar in self._bars
            if bar.symbol == symbol and bar.timeframe == timeframe and start <= bar.timestamp <= end
        ]

    async def get_latest_bar(self, symbol: str, timeframe: str) -> Bar | None:
        self.latest_calls.append({"symbol": symbol, "timeframe": timeframe})
        matching = [b for b in self._bars if b.symbol == symbol and b.timeframe == timeframe]
        return matching[-1] if matching else None


class TestLoadLatestWindow:
    """``load_latest_window`` answers with the store's bars, or refuses."""

    async def test_returns_the_bars_that_are_in_the_store(self) -> None:
        """Replaces ``test_returns_candle_list``: the answer is the store's rows.

        The old assertion was ``len(candles) > 0`` against a generator, which no store
        state could ever falsify.
        """
        stored = [
            _bar(AS_OF - timedelta(minutes=3), "100"),
            _bar(AS_OF - timedelta(minutes=2), "101"),
            _bar(AS_OF - timedelta(minutes=1), "102"),
        ]
        repo = FakeBarRepository(stored)

        bars = await load_latest_window(
            bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=3, as_of=AS_OF
        )

        assert bars == stored
        assert repo.window_calls == [
            {
                "symbol": "BTC/USD",
                "timeframe": "1m",
                "start": AS_OF - timedelta(minutes=3),
                "end": AS_OF,
            }
        ]

    async def test_the_store_is_asked_again_on_every_window(self) -> None:
        """Replaces ``test_candle_has_ohlcv_fields``: no cached copy can go stale.

        Two windows are read, a bar is edited between them, and the second window shows
        the edit — which is the property a random generator can never satisfy.
        """
        repo = FakeBarRepository([_bar(AS_OF - timedelta(minutes=1), "102")])

        first = await load_latest_window(
            bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=2, as_of=AS_OF
        )
        assert [str(bar.close) for bar in first] == ["102"]

        repo._bars = [_bar(AS_OF - timedelta(minutes=1), "777.75")]
        second = await load_latest_window(
            bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=2, as_of=AS_OF
        )
        assert [str(bar.close) for bar in second] == ["777.75"]
        assert len(repo.window_calls) == 2, "the store was not read again for the second window"

    async def test_the_forming_bar_is_excluded(self) -> None:
        """Replaces ``test_candle_has_timestamp``: ``ts`` is a bar's open (D3).

        A bar opening exactly at ``as_of`` is still forming, so its high/low/close are
        not yet known and it must not appear in the window.
        """
        forming = _bar(AS_OF, "500")
        repo = FakeBarRepository([_bar(AS_OF - timedelta(minutes=1), "102"), forming])

        bars = await load_latest_window(
            bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=2, as_of=AS_OF
        )

        assert bars == [_bar(AS_OF - timedelta(minutes=1), "102")]
        assert forming not in bars

    async def test_lookback_keeps_the_newest_bars(self) -> None:
        """Replaces ``test_respects_limit``: lookback selects a concrete window."""
        bars_in_store = [_bar(AS_OF - timedelta(minutes=i), str(100 - i)) for i in range(1, 6)]
        repo = FakeBarRepository(bars_in_store)

        window = await load_latest_window(
            bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=2, as_of=AS_OF
        )

        assert [str(bar.close) for bar in window] == ["98", "99"]


class TestFreshnessRefusals:
    """A store that cannot answer "what is current?" says so, and says what it saw."""

    async def test_an_empty_store_is_a_failure_not_an_empty_window(self) -> None:
        repo = FakeBarRepository([])

        with pytest.raises(StoredBarsUnavailable) as raised:
            await load_latest_window(
                bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=3, as_of=AS_OF
            )

        assert "no stored" in str(raised.value).lower(), str(raised.value)
        assert raised.value.newest is None

    async def test_a_bar_older_than_two_timeframes_is_refused_and_named(self) -> None:
        """Past the bound the window is refused and the refusal names the newest bar held; for a 1m
        timeframe that bound is 2×1m, and this fixture sits one second past it, not on it."""
        # One second past the bound, not on it: age == 2×timeframe is the last readable age
        # (see test_the_bound_is_twice_the_timeframe_not_two_minutes), so a fixture sitting on
        # the boundary tests the wrong side of the contract.
        ancient = _bar(AS_OF - timedelta(minutes=2, seconds=1), "102")
        repo = FakeBarRepository([ancient])

        with pytest.raises(StoredBarsUnavailable) as raised:
            await load_latest_window(
                bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=3, as_of=AS_OF
            )

        assert raised.value.newest == ancient.timestamp
        assert ancient.timestamp.isoformat() in str(raised.value), str(raised.value)

    async def test_one_timeframe_old_is_still_current(self) -> None:
        """Inside the bound the newest bar is served — this is the normal live case."""
        recent = _bar(AS_OF - timedelta(minutes=1), "102")
        repo = FakeBarRepository([recent])

        bars = await load_latest_window(
            bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=3, as_of=AS_OF
        )

        assert bars == [recent]

    async def test_the_bound_is_twice_the_timeframe_not_two_minutes(self) -> None:
        """A 1h bar 90 minutes old is current; 2×24h is the bound for a 1d bar."""
        hourly = _bar(AS_OF - timedelta(minutes=90), "102", timeframe="1h")
        served = await load_latest_window(
            bar_repository=FakeBarRepository([hourly]),
            symbol="BTC/USD",
            timeframe="1h",
            lookback=3,
            as_of=AS_OF,
        )
        assert served == [hourly]

        # The bound itself is readable: a bar whose newest closed timestamp sits exactly two
        # periods before the tick. Refusing that case used to be the shipped behaviour, and a
        # 45-minute paper press (run 46541962553) logged a continuous stream of refusals at exactly
        # this boundary in the strategy's window path; the log is the evidence for the refusals, and
        # for nothing wider.
        boundary_hourly = _bar(AS_OF - timedelta(hours=2), "102", timeframe="1h")
        at_bound = await load_latest_window(
            bar_repository=FakeBarRepository([boundary_hourly]),
            symbol="BTC/USD",
            timeframe="1h",
            lookback=3,
            as_of=AS_OF,
        )
        assert at_bound == [boundary_hourly]

        # One period-minute past the bound the refusal keeps its teeth, and still names the newest
        # timestamp the store actually held.
        beyond_hourly = _bar(AS_OF - timedelta(hours=2, minutes=1), "102", timeframe="1h")
        with pytest.raises(StoredBarsUnavailable) as raised:
            await load_latest_window(
                bar_repository=FakeBarRepository([beyond_hourly]),
                symbol="BTC/USD",
                timeframe="1h",
                lookback=3,
                as_of=AS_OF,
            )
        assert raised.value.newest == beyond_hourly.timestamp

    async def test_bars_only_after_as_of_are_refused_with_the_newest_named(self) -> None:
        """Nothing usable at or before ``as_of`` still reports what the store holds."""
        future = _bar(AS_OF + timedelta(minutes=30), "102")
        repo = FakeBarRepository([future])

        with pytest.raises(StoredBarsUnavailable) as raised:
            await load_latest_window(
                bar_repository=repo, symbol="BTC/USD", timeframe="1m", lookback=3, as_of=AS_OF
            )

        assert raised.value.newest == future.timestamp
        assert future.timestamp.isoformat() in str(raised.value), str(raised.value)

    async def test_no_repository_is_a_failure(self) -> None:
        """A process with no stored-bar source cannot answer; it does not serve nothing."""
        with pytest.raises(StoredBarsUnavailable):
            await load_latest_window(
                bar_repository=None, symbol="BTC/USD", timeframe="1m", lookback=3, as_of=AS_OF
            )

    async def test_an_unsupported_timeframe_is_not_silently_read_as_1m(self) -> None:
        """``market_data_service.py:75-82`` used to default any unknown code to 1m."""
        with pytest.raises(ValueError, match="Unknown timeframe"):
            await load_latest_window(
                bar_repository=FakeBarRepository([]),
                symbol="BTC/USD",
                timeframe="7m",
                lookback=3,
                as_of=AS_OF,
            )

    async def test_a_refusal_is_a_source_failure(self) -> None:
        """It is a ``SourceUnavailable``, the class F-9 already maps to "unavailable"."""
        with pytest.raises(SourceUnavailable):
            await load_latest_window(
                bar_repository=FakeBarRepository([]),
                symbol="BTC/USD",
                timeframe="1m",
                lookback=3,
                as_of=AS_OF,
            )


class TestResolveAsOf:
    """``as_of`` is the tick the window is asked for; garbage is not read as "now"."""

    def test_an_iso_string_is_parsed(self) -> None:
        from src.glados.services.market_data_service import resolve_as_of

        assert resolve_as_of(AS_OF.isoformat()) == AS_OF

    def test_absent_means_no_reference(self) -> None:
        from src.glados.services.market_data_service import resolve_as_of

        assert resolve_as_of(None) is None

    def test_a_non_timestamp_is_refused(self) -> None:
        from src.glados.services.market_data_service import resolve_as_of

        with pytest.raises(ValueError, match="as_of"):
            resolve_as_of(1700000000)
