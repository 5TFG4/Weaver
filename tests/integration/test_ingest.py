"""Ingest orchestration: paging, the five counters, and the occupancy probe.

Needs PostgreSQL (``DB_URL``) because the counters are read back from ``bars``;
needs no network — the source is a recording fake.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from src.veda.exceptions import SourceUnavailable
from src.veda.ingest import IngestReport, ingest
from src.veda.ingest.canonical import BarInvariantError, UnknownSymbolError
from src.walle.database import Database
from src.walle.repositories.bar_repository import Bar, BarRepository

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
START = NOW - timedelta(hours=5)


def hourly_bar(
    timestamp: datetime,
    *,
    symbol: str = "BTC/USD",
    timeframe: str = "1h",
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


def hourly_bars(count: int, *, start: datetime = START, skip: set[int] = frozenset()) -> list[Bar]:
    return [hourly_bar(start + timedelta(hours=i)) for i in range(count) if i not in set(skip)]


class RecordingSource:
    """A BarSource that serves a fixed set of bars, one window per request."""

    name = "fakesource"
    max_candles_per_request = 300

    def __init__(self, bars: list[Bar]) -> None:
        self.bars = bars
        self.windows: list[tuple[datetime, datetime]] = []
        self.asked: set[tuple[str, str]] = set()

    async def fetch(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        self.windows.append((start, end))
        self.asked.add((symbol, timeframe))
        return [b for b in self.bars if start <= b.timestamp <= end]


class ExplodingSource:
    """A source that fails the way a blocked API fails."""

    name = "fakesource"
    max_candles_per_request = 300

    def __init__(self) -> None:
        self.calls = 0

    async def fetch(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        self.calls += 1
        raise SourceUnavailable("HTTP 451: restricted location")


class SpillingSource:
    """Answers every window with the same wide set, overlapping into still-forming bars.

    Coinbase documents that a response "may contain as many as 300 candles and some
    of those candles may precede your declared start value"; ingest must keep the
    stored set and the counters inside the range it reports.
    """

    name = "spilling"
    max_candles_per_request = 300

    def __init__(self, *, start: datetime, count: int) -> None:
        self.bars = hourly_bars(count, start=start)

    async def fetch(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        return list(self.bars)


@pytest.fixture
def repo(database: Database) -> BarRepository:
    return BarRepository(database.session_factory)


async def row_count(database: Database, symbol: str = "BTC/USD", timeframe: str = "1h") -> int:
    async with database.session() as sess:
        result = await sess.execute(
            text("SELECT count(*) FROM bars WHERE symbol = :s AND timeframe = :t"),
            {"s": symbol, "t": timeframe},
        )
        return int(result.scalar_one())


async def insert_raw_bar(database: Database, bar: Bar) -> None:
    """Seed a row behind ingest's back — how old or foreign data ends up in ``bars``."""
    async with database.session() as sess:
        await sess.execute(
            text(
                "INSERT INTO bars (symbol, timeframe, timestamp, open, high, low, close, volume)"
                " VALUES (:s, :t, :ts, 1, 1, 1, 1, 1)"
            ),
            {"s": bar.symbol, "t": bar.timeframe, "ts": bar.timestamp},
        )
        await sess.commit()


@pytest.mark.integration
class TestIngestCounters:
    async def test_first_ingest_reports_what_it_stored(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        source = RecordingSource(hourly_bars(5))

        report = await ingest(
            repo,
            source,
            symbol="BTC/USD",
            timeframe="1h",
            start=START,
            end=START + timedelta(hours=4),
            now=NOW,
        )

        assert isinstance(report, IngestReport)
        assert (report.requested, report.inserted, report.existing) == (5, 5, 0)
        assert report.pre_existing_unknown == 0
        assert report.missing_intervals == 0
        assert report.source == "fakesource"

    async def test_reingest_reports_zero_inserted_and_all_existing(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        bars = hourly_bars(5)
        window = {
            "symbol": "BTC/USD",
            "timeframe": "1h",
            "start": START,
            "end": START + timedelta(hours=4),
            "now": NOW,
        }

        first = await ingest(repo, RecordingSource(bars), **window)
        second = await ingest(repo, RecordingSource(bars), **window)

        assert first.inserted == 5
        assert second.inserted == 0
        assert second.requested == 5
        assert second.existing == 5
        assert second.pre_existing_unknown == 5
        assert second.missing_intervals == 0

    async def test_gap_in_the_payload_surfaces_as_missing_intervals(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        source = RecordingSource(hourly_bars(5, skip={2}))

        report = await ingest(
            repo,
            source,
            symbol="BTC/USD",
            timeframe="1h",
            start=START,
            end=START + timedelta(hours=4),
            now=NOW,
        )

        assert report.requested == 4
        assert report.inserted == 4
        assert report.missing_intervals == 1

    async def test_pre_existing_rows_are_reported_as_unknown_provenance(
        self, repo: BarRepository, database: Database, clean_tables: None
    ) -> None:
        """ON CONFLICT DO NOTHING keeps foreign rows, so "success" must not certify them."""
        await insert_raw_bar(database, hourly_bar(START + timedelta(hours=2)))

        report = await ingest(
            repo,
            RecordingSource(hourly_bars(5)),
            symbol="BTC/USD",
            timeframe="1h",
            start=START,
            end=START + timedelta(hours=4),
            now=NOW,
        )

        assert report.pre_existing_unknown == 1
        assert report.inserted == 4
        assert report.existing == 1
        assert report.missing_intervals == 0

    async def test_a_misaligned_row_in_the_range_does_not_shrink_the_gap(
        self, repo: BarRepository, database: Database, clean_tables: None
    ) -> None:
        """A stale misaligned row must not pay for a genuinely missing bar.

        Red before the fix: the gap was a row-count subtraction, so this extra row
        cancelled a missing hour and the report called the series complete while
        greta's exact-key lookup kept falling through — a false-green gate.
        """
        await insert_raw_bar(database, hourly_bar(START + timedelta(minutes=17)))

        report = await ingest(
            repo,
            RecordingSource(hourly_bars(4, skip={2})),
            symbol="BTC/USD",
            timeframe="1h",
            start=START,
            end=START + timedelta(hours=3),
            now=NOW,
        )

        assert report.pre_existing_unknown == 1
        assert (report.requested, report.inserted) == (3, 3)
        assert report.missing_intervals == 1

    async def test_report_carries_source_and_fetch_time(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        report = await ingest(
            repo,
            RecordingSource(hourly_bars(2)),
            symbol="BTC/USD",
            timeframe="1h",
            start=START,
            end=START + timedelta(hours=1),
            now=NOW,
        )

        assert report.fetched_at == NOW
        assert (report.start, report.end) == (START, START + timedelta(hours=1))


@pytest.mark.integration
class TestPaging:
    async def test_windows_never_exceed_the_page_limit(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        start = NOW - timedelta(hours=705)  # every bar in range is already closed
        source = RecordingSource(hourly_bars(700, start=start))
        end = start + timedelta(hours=699)

        report = await ingest(
            repo, source, symbol="BTC/USD", timeframe="1h", start=start, end=end, now=NOW
        )

        assert report.inserted == 700
        assert report.missing_intervals == 0
        assert len(source.windows) == 3
        for window_start, window_end in source.windows:
            span = (window_end - window_start).total_seconds() / 3600 + 1
            assert span <= 300
        assert source.windows[0][0] == start
        assert source.windows[-1][1] == end

    async def test_a_range_bigger_than_one_save_batch_is_stored_in_full(
        self, repo: BarRepository, clean_tables: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A year of 1h bars is one query's worth of bind parameters too many.

        Found by the real fetch, not by the fixtures: asyncpg refuses more than
        32767 bind parameters, so the single 8953-row insert died with
        ``InterfaceError`` while every offline test stayed green.
        """
        monkeypatch.setattr("src.veda.ingest._SAVE_BATCH_ROWS", 100)
        start = NOW - timedelta(hours=705)
        source = RecordingSource(hourly_bars(700, start=start))

        report = await ingest(
            repo,
            source,
            symbol="BTC/USD",
            timeframe="1h",
            start=start,
            end=start + timedelta(hours=699),
            now=NOW,
        )

        assert report.inserted == 700
        assert report.missing_intervals == 0

    async def test_unaligned_window_is_floored_to_the_grid(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        ragged_start = START + timedelta(minutes=17)

        report = await ingest(
            repo,
            RecordingSource(hourly_bars(5)),
            symbol="BTC/USD",
            timeframe="1h",
            start=ragged_start,
            end=START + timedelta(hours=4, minutes=30),
            now=NOW,
        )

        assert report.start == START
        assert report.end == START + timedelta(hours=4)
        assert report.inserted == 5


@pytest.mark.integration
class TestIngestRejectsBadBars:
    async def test_misaligned_bar_is_rejected_and_nothing_stored(
        self, repo: BarRepository, database: Database, clean_tables: None
    ) -> None:
        bad = [hourly_bar(START), hourly_bar(START + timedelta(hours=1, minutes=13))]

        with pytest.raises(BarInvariantError, match="aligned"):
            await ingest(
                repo,
                RecordingSource(bad),
                symbol="BTC/USD",
                timeframe="1h",
                start=START,
                end=START + timedelta(hours=4),
                now=NOW,
            )
        assert await row_count(database) == 0

    async def test_unclosed_bar_from_a_source_is_rejected(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        forming = [hourly_bar(START), hourly_bar(NOW)]  # aligned, but its hour has not elapsed

        with pytest.raises(BarInvariantError, match="closed"):
            await ingest(
                repo,
                RecordingSource(forming),
                symbol="BTC/USD",
                timeframe="1h",
                start=START,
                end=NOW,
                now=NOW,
            )

    async def test_unknown_symbol_is_rejected_before_any_request(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        source = RecordingSource(hourly_bars(2))

        with pytest.raises(UnknownSymbolError, match="NVDA"):
            await ingest(
                repo,
                source,
                symbol="NVDA",
                timeframe="1h",
                start=START,
                end=START + timedelta(hours=1),
                now=NOW,
            )
        assert source.windows == []

    async def test_spill_outside_the_window_is_neither_stored_nor_counted(
        self, repo: BarRepository, database: Database, clean_tables: None
    ) -> None:
        """Every page answers wide; ingest keeps only what it reports.

        Red before the clip, and for the sharpest reason: the spill reaches the bar
        forming at ``now``, so the whole ingest aborted on the closed-candle assert.
        """
        source = SpillingSource(start=START - timedelta(hours=2), count=12)

        report = await ingest(
            repo,
            source,
            symbol="BTC/USD",
            timeframe="1h",
            start=START,
            end=START + timedelta(hours=4),
            now=NOW,
        )

        assert (report.requested, report.inserted) == (5, 5)
        assert report.missing_intervals == 0
        assert await row_count(database) == 5
        stored = await repo.get_bars(
            "BTC/USD", "1h", START - timedelta(hours=5), NOW + timedelta(hours=5)
        )
        assert [bar.timestamp for bar in stored] == [START + timedelta(hours=i) for i in range(5)]

    async def test_source_failure_propagates_instead_of_reporting_success(
        self, repo: BarRepository, database: Database, clean_tables: None
    ) -> None:
        source = ExplodingSource()

        with pytest.raises(SourceUnavailable, match="451"):
            await ingest(
                repo,
                source,
                symbol="BTC/USD",
                timeframe="1h",
                start=START,
                end=START + timedelta(hours=1),
                now=NOW,
            )
        assert source.calls == 1
        assert await row_count(database) == 0


@pytest.mark.integration
class TestCanonicalValuesThreadThrough:
    """One canonical symbol and timeframe must reach the fetch, the rows and the report.

    ``timeframe_seconds`` already forgave ``"1H"`` at lookup time, so ingest happily
    fetched it and stored it under ``"1H"`` — and a backtest asking for ``1h`` got an
    empty series.  Same family as F-4: the fetch succeeds, the lookup misses.
    """

    async def test_a_sloppy_timeframe_reaches_the_database_as_the_canonical_one(
        self, repo: BarRepository, database: Database, clean_tables: None
    ) -> None:
        report = await ingest(
            repo,
            RecordingSource(hourly_bars(3)),
            symbol="BTC-USD",
            timeframe="1H",
            start=START,
            end=START + timedelta(hours=2),
            now=NOW,
        )

        assert (report.symbol, report.timeframe) == ("BTC/USD", "1h")
        found = await repo.get_bars("BTC/USD", "1h", START - timedelta(hours=1), NOW)
        assert [bar.timestamp for bar in found] == [START + timedelta(hours=i) for i in range(3)]
        assert {bar.timeframe for bar in found} == {"1h"}
        assert await row_count(database, timeframe="1H") == 0

    async def test_the_source_is_asked_for_the_canonical_pair(
        self, repo: BarRepository, clean_tables: None
    ) -> None:
        source = RecordingSource(hourly_bars(2))

        await ingest(
            repo,
            source,
            symbol="btc-usd",
            timeframe=" 1h ",
            start=START,
            end=START + timedelta(hours=1),
            now=NOW,
        )

        assert source.asked == {("BTC/USD", "1h")}
