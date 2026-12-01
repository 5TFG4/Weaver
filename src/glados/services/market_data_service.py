"""
Market Data Service

Serves the bars that are already in the store.

Until P2-0 this module invented candles: an MVP mock drew an invented walk around 42000
and ``glados/app.py`` wired it into the live/paper path, so a paper run placed real
orders on numbers nothing had quoted (F-6).  The generator is gone, nothing here invents
a price and nothing here imports a number generator — the only source is the
``BarRepository`` the app already builds at startup.

Two rules carry the weight:

* the store is read again for every window, so a bar edited in the database changes the
  next window (a stale in-process copy is not possible because there is no copy); and
* freshness is checked on every window against ``as_of``: a newest bar that is missing,
  or more than twice the timeframe old, is an explicit failure naming the newest
  timestamp that was found.  Bars older than the bound are never handed to a strategy as if they were
  current, which is also what makes "the refresher stopped" visible instead of quiet.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from src.glados.clock.utils import parse_timeframe
from src.veda.exceptions import SourceUnavailable
from src.walle.repositories.bar_repository import Bar

logger = logging.getLogger(__name__)

#: A window must be no older than this many timeframes to be served as current.
FRESHNESS_TIMEFRAMES = 2

#: ``lookback`` default, kept from the pre-P2-0 contract on ``live.FetchWindow``.
DEFAULT_LOOKBACK = 10


class StoredBarsUnavailable(SourceUnavailable):
    """Stored bars cannot answer a window — which is not the same as "no data".

    ``newest`` carries the newest timestamp the store actually held, so the failure says
    what it saw.  That is the point of F-32's remaining distance: "nothing newer than
    09:58" must never be read as "the market was quiet".
    """

    def __init__(
        self,
        message: str,
        *,
        symbol: str,
        timeframe: str,
        as_of: datetime,
        newest: datetime | None,
    ) -> None:
        super().__init__(message)
        self.symbol = symbol
        self.timeframe = timeframe
        self.as_of = as_of
        self.newest = newest


def _utc_now() -> datetime:
    """Current UTC time — the freshness reference when a request carries no ``as_of``."""
    return datetime.now(UTC)


def resolve_as_of(value: object) -> datetime | None:
    """Normalise a ``live.FetchWindow`` ``as_of`` into a UTC datetime, or None if absent.

    ``strategy_runner.py:204-206`` attaches the current tick's ``ts`` to every window
    request, so production always sends one.  A value that is present but not a
    timestamp is refused rather than quietly read as "now" (F-19's shape).

    Raises:
        ValueError: ``value`` is present but neither an ISO-8601 string nor a datetime.
    """
    from dateutil.parser import isoparse

    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        return isoparse(value)
    raise ValueError(f"as_of must be an ISO-8601 string or datetime, got {type(value).__name__}")


async def load_latest_window(
    *,
    bar_repository: Any,
    symbol: str,
    timeframe: str,
    lookback: int = DEFAULT_LOOKBACK,
    as_of: datetime | None = None,
) -> list[Bar]:
    """The newest ``lookback`` stored bars that were already complete at ``as_of``.

    Args:
        bar_repository: The ``BarRepository`` to read; ``None`` means no source exists.
        symbol: Trading symbol, exactly as stored.
        timeframe: Bar timeframe (``1m``, ``1h``, …); an unsupported code raises.
        lookback: How many bars the strategy wants.
        as_of: The tick the window is asked for; wall-clock now when omitted.

    Returns:
        Stored ``Bar`` objects in ascending timestamp order, newest last.

    ``ts`` is a bar's open (D3), so the bar opening at ``as_of`` is still forming and is
    excluded from the window — the same cut ``greta_service.py:294`` makes in a backtest.

    Raises:
        ValueError: ``timeframe`` is not a supported code.  There is no 1m fallback any
            more; ``src/veda/ingest/canonical.py:9`` names that fallback as a defect.
        StoredBarsUnavailable: nothing is configured, nothing is stored, or the newest
            stored bar is more than ``2 × timeframe`` older than ``as_of``.  Every message
            names the newest timestamp that was found, when one was found.
    """
    delta = timedelta(seconds=parse_timeframe(timeframe).seconds)
    reference = as_of if as_of is not None else _utc_now()

    if bar_repository is None:
        raise StoredBarsUnavailable(
            f"No stored-bar source is configured: cannot serve {lookback} {timeframe} bar(s) "
            f"for {symbol} as of {reference.isoformat()}",
            symbol=symbol,
            timeframe=timeframe,
            as_of=reference,
            newest=None,
        )

    window_start = reference - delta * lookback
    rows = await bar_repository.get_bars(
        symbol=symbol,
        timeframe=timeframe,
        start=window_start,
        end=reference,
    )
    complete = [bar for bar in rows if bar.timestamp < reference]

    if complete:
        newest = complete[-1]
        age = reference - newest.timestamp
        # The bound is the last readable age, not the first refused one: a window is served while
        # its newest closed bar opened no earlier than two periods before ``as_of`` — age equal to
        # the bound included — and refused past it, naming the newest timestamp the store held.
        # Serving the equal case means accepting a bar one period older than the newest that could
        # exist; that is the contract, and it is not a promise of the just-closed bar, which cannot
        # be readable at the tick asking for it: a 1m bar opened at 00:34 closes at 00:35, and the
        # refresher (liveness.py:41) runs once a minute fetching only closed bars.
        #
        # The equal case used to be refused. A 45-minute paper press (run 46541962553) logged a
        # continuous stream of refusals at exactly this boundary in the strategy's own window path
        # (``app.py:79``, the responder that publishes ``data.WindowReady``), which is why the
        # boundary is decided here rather than left to chance. What the log shows is those
        # refusals; no wider claim is made from it.
        if age > FRESHNESS_TIMEFRAMES * delta:
            raise StoredBarsUnavailable(
                f"Stale bars for {symbol} {timeframe}: newest stored bar is "
                f"{newest.timestamp.isoformat()}, {int(age.total_seconds())}s before as_of "
                f"{reference.isoformat()}; the bound is "
                f"{int((FRESHNESS_TIMEFRAMES * delta).total_seconds())}s (2x{timeframe}). "
                "Refusing to hand a stale bar to a strategy as current.",
                symbol=symbol,
                timeframe=timeframe,
                as_of=reference,
                newest=newest.timestamp,
            )
        return complete[-lookback:] if lookback > 0 else []

    latest = await bar_repository.get_latest_bar(symbol=symbol, timeframe=timeframe)
    if latest is None:
        raise StoredBarsUnavailable(
            f"No stored {timeframe} bars for {symbol}: the store is empty for this symbol, "
            f"which is not the same as a quiet market (as_of {reference.isoformat()})",
            symbol=symbol,
            timeframe=timeframe,
            as_of=reference,
            newest=None,
        )

    raise StoredBarsUnavailable(
        f"No usable {timeframe} bar for {symbol} at or before as_of "
        f"{reference.isoformat()}: the newest stored bar is {latest.timestamp.isoformat()}",
        symbol=symbol,
        timeframe=timeframe,
        as_of=reference,
        newest=latest.timestamp,
    )
