"""Bar ingestion: source payload → canonical ``Bar`` → ``save_bars`` → honest report.

The report is the provenance record.  ``bars`` has no ``source`` or
``ingested_at`` column and D4 adds none, and ``save_bars`` uses
``ON CONFLICT DO NOTHING`` (``bar_repository.py:96-98``), so a re-fetch over rows
somebody else put there still "succeeds".  Two consequences, both deliberate:

* ``pre_existing_unknown`` counts rows already in the range before this fetch — a
  report signal, with no certification duty;
* :func:`source_banner` renders **``declared source: <source> (unverified)``** for
  every source, so no code path can claim a bar's origin was verified.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from src.veda.exceptions import SourceUnavailable
from src.veda.ingest.canonical import (
    BarInvariantError,
    assert_bars_storeable,
    canonical_symbol,
    canonical_timeframe,
    expected_timestamps,
    floor_to_timeframe,
    require_tz_aware,
    timeframe_seconds,
)
from src.walle.repositories.bar_repository import Bar, BarRepository

#: asyncpg refuses more than 32767 bind parameters per query (measured: the first real
#: year of 1h bars died here at 8953 bars x 8 columns), so a save is chunked.
_SAVE_BATCH_ROWS = 2000

__all__ = [
    "BarSource",
    "IngestReport",
    "SourceUnavailable",
    "ingest",
    "source_banner",
]


def source_banner(data_source: str | None) -> str:
    """The one banner label for provenance.  There is no verified branch to take."""
    return f"declared source: {data_source or 'unknown'} (unverified)"


@dataclass(frozen=True)
class IngestReport:
    """What one fetch over one range did — see the module docstring for its limits."""

    source: str
    symbol: str
    timeframe: str
    start: datetime
    end: datetime
    requested: int
    inserted: int
    existing: int
    pre_existing_unknown: int
    missing_intervals: int
    fetched_at: datetime

    @property
    def source_label(self) -> str:
        return source_banner(self.source)

    def as_dict(self) -> dict[str, object]:
        """JSON-ready form for ``scripts/ingest_bars.py`` and the run notes."""
        return {
            "source": self.source,
            "source_label": self.source_label,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "requested": self.requested,
            "inserted": self.inserted,
            "existing": self.existing,
            "pre_existing_unknown": self.pre_existing_unknown,
            "missing_intervals": self.missing_intervals,
            "fetched_at": self.fetched_at.isoformat(),
        }


class BarSource(Protocol):
    """A historical candle source: one window per request, paging left to the caller."""

    name: str
    max_candles_per_request: int

    async def fetch(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        """Return closed candles in ``[start, end]``, or raise SourceUnavailable."""
        ...


async def ingest(
    store: BarRepository,
    source: BarSource,
    *,
    symbol: str,
    timeframe: str,
    start: datetime,
    end: datetime,
    now: datetime | None = None,
) -> IngestReport:
    """Fetch ``[start, end]`` page by page and store what the source answered.

    Both ends are floored to the timeframe grid, so ``missing_intervals`` describes
    the coverage that was actually asked for.  Duplicate timestamps across pages
    collapse to one bar; a bar that breaks a pre-insert assert aborts the whole
    ingest before anything is written.
    """
    # One canonical pair, decided at the door and threaded through the fetch, the rows
    # and the report: the database is keyed by exact string, so a caller's "1H" must
    # not become a second series nothing queries.
    canonical = canonical_symbol(symbol)
    timeframe = canonical_timeframe(timeframe)
    seconds = timeframe_seconds(timeframe)
    moment = now if now is not None else datetime.now(UTC)
    require_tz_aware(moment, "now")
    window_start = floor_to_timeframe(start, timeframe)
    window_end = floor_to_timeframe(end, timeframe)
    if window_end < window_start:
        raise BarInvariantError(
            f"empty window: start {window_start.isoformat()} is after end {window_end.isoformat()}"
        )

    step = timedelta(seconds=seconds * source.max_candles_per_request)
    one_bar = timedelta(seconds=seconds)
    collected: dict[datetime, Bar] = {}
    cursor = window_start
    while cursor <= window_end:
        page_end = min(window_end, cursor + step - one_bar)
        for bar in await source.fetch(canonical, timeframe, cursor, page_end):
            # A page may answer outside the window it was given (Coinbase says so
            # explicitly); only the reported range is stored, or the counters and
            # the forming-candle assert would both be wrong.
            if window_start <= bar.timestamp <= window_end:
                collected[bar.timestamp] = bar
        cursor = page_end + one_bar

    bars = [collected[ts] for ts in sorted(collected)]
    assert_bars_storeable(bars, now=moment)

    # Occupancy probe, before the insert: every one of these rows is of unknown
    # provenance (no source column exists), which is why it stays a report number.
    pre_existing_unknown = await store.get_bar_count(canonical, timeframe, window_start, window_end)
    inserted = 0
    for offset in range(0, len(bars), _SAVE_BATCH_ROWS):
        inserted += await store.save_bars(bars[offset : offset + _SAVE_BATCH_ROWS])
    present = await store.get_bars(canonical, timeframe, window_start, window_end)

    return IngestReport(
        source=source.name,
        symbol=canonical,
        timeframe=timeframe,
        start=window_start,
        end=window_end,
        requested=len(bars),
        inserted=inserted,
        existing=len(bars) - inserted,
        pre_existing_unknown=pre_existing_unknown,
        missing_intervals=len(
            set(expected_timestamps(window_start, window_end, timeframe))
            - {bar.timestamp for bar in present}
        ),
        fetched_at=moment,
    )
