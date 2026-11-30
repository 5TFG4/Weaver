"""The one periodic line that says the system is alive, fed, and refusing whom.

S2's rule is that the system **feeds itself and cannot hide**. Two facts made this file small:

* Bars enter the database today only when a person runs ``scripts/ingest_bars.py`` (:66), which calls
  ``src/veda/ingest.ingest`` with ``CoinbaseCandleSource``. Reusing that call is the whole refresher; a
  second ingest path would be a second thing to trust. The HTTP client is built the way the script builds
  it — ``timeout=30.0`` — because the source has no timeout of its own and a task-built client without
  one can hang the feed forever.
* Nothing in ``src/`` has ever said "I refused someone". The S1b door answers 401/503 and drops the fact.
  The count lives with the door that refuses (``Refusals``, created by the app, incremented by the
  middleware) and is only ever read here — a second refuser would mean a second counter, and that is where
  a metrics registry starts.

The body is ordered **read state, write the line, then refresh**: a slow Coinbase page delays the next
refresh report, never the heartbeat itself.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

from src.glados.schemas import RunMode, RunStatus
from src.veda.ingest import ingest
from src.veda.ingest.canonical import timeframe_seconds
from src.veda.ingest.sources.coinbase import CoinbaseCandleSource

if TYPE_CHECKING:
    from src.glados.services.run_manager import Run, RunManager
    from src.walle.repositories.bar_repository import BarRepository

logger = logging.getLogger(__name__)

# ``market_data_service`` refuses a window older than 2 × timeframe, so 60 seconds is a 120× margin at a
# 1-hour timeframe and half the allowance at a 1-minute one. A constant, not a config block.
LIVENESS_INTERVAL_SECONDS = 60
# How far back one pass re-reads: enough to cover a missed pass and a restart, one arithmetic step.
REFRESH_BARS = 60


@dataclass
class Refusals:
    """Gate refusals. Owned by the door that refuses, read by the line."""

    count: int = 0
    last_reason: str = ""

    def note(self, reason: str) -> None:
        self.count += 1
        self.last_reason = reason


@dataclass
class Liveness:
    """One pass: report what is running and how stale its bars are, then go make them less stale."""

    run_manager: RunManager
    bar_repository: BarRepository
    refusals: Refusals = field(default_factory=Refusals)
    source: Any = None  # a ``BarSource``; ``None`` builds the Coinbase one the script uses
    veda_service: Any = None  # for ``positions=`` on the line; None says so rather than saying 0

    async def run_once(self) -> str:
        """The whole body, callable once by a test and forever by the task."""
        runs = (
            await self._waiting()
        )  # reported and refreshed from one read, so they cannot disagree
        line = await self._report(runs)
        logger.info(line)
        await self._refresh(self._pairs(runs))
        return line

    async def _waiting(self) -> list[Run]:
        """Runs whose bars matter: live/paper, waiting to start or running. Backtest needs none."""
        runs: list[Run] = []
        for status in (RunStatus.PENDING, RunStatus.RUNNING):
            found, _total = await self.run_manager.list(status=status)
            runs.extend(run for run in found if run.mode is not RunMode.BACKTEST)
        return runs

    def _pairs(self, runs: list[Run]) -> list[tuple[str, str]]:
        """(symbol, timeframe) from the run records — ``schemas.py:220-221``, not a list in this file."""
        pairs: set[tuple[str, str]] = set()
        for run in runs:
            timeframe = (run.config or {}).get("timeframe")
            for symbol in (run.config or {}).get("symbols", []):
                if timeframe:
                    pairs.add((symbol, timeframe))
        return sorted(pairs)

    async def _report(self, runs: list[Run]) -> str:
        parts = [f"liveness runs={len(runs)}", f"refusals={self.refusals.count}"]
        parts.append(f"positions={await self._positions()}")
        if self.refusals.last_reason:
            parts.append(f"last_refusal={self.refusals.last_reason!r}")
        for symbol, timeframe in self._pairs(runs):
            latest = await self.bar_repository.get_latest_bar(symbol, timeframe)
            if latest is None:
                parts.append(f"{symbol}/{timeframe} bars=none")
                continue
            age = (datetime.now(UTC) - latest.timestamp).total_seconds()
            parts.append(f"{symbol}/{timeframe} bar_age_s={age:.0f}")
        return " ".join(parts)

    async def _positions(self) -> str:
        """How many positions the **venue** says are open, or why we cannot say (D-21).

        Ask the venue, never a local copy: the ``PositionTracker`` that used to answer this was never fed by
        the live path, so it answered "none" to everything and has been deleted. A run that has stopped, a
        process that restarted, and a position opened by hand all leave positions the runs here do not know
        about — which is exactly the state this field exists to make loud. A failure prints as a failure:
        silence and zero are the two answers this increment refuses to give.
        """
        if self.veda_service is None:
            return "unavailable"
        try:
            return str(len(await self.veda_service.get_exchange_positions()))
        except Exception as exc:
            logger.warning("liveness: positions could not be read: %s", exc)
            return "failed"

    async def _refresh(self, pairs: list[tuple[str, str]]) -> None:
        if not pairs:
            return
        end = datetime.now(UTC)
        source = self.source
        client = None if source is not None else httpx.AsyncClient(timeout=30.0)
        try:
            if client is not None:
                source = CoinbaseCandleSource(client=client)
            for symbol, timeframe in pairs:
                step = timeframe_seconds(timeframe)
                start = end - timedelta(seconds=step * REFRESH_BARS)
                try:
                    await ingest(
                        self.bar_repository,
                        source,
                        symbol=symbol,
                        timeframe=timeframe,
                        start=start,
                        end=end,
                    )
                except Exception as exc:
                    # Broad on purpose: one bad page must not end the feed, and the alternative to this
                    # line is the silence this increment exists to remove. The run is untouched.
                    logger.warning("liveness refresh failed for %s/%s: %s", symbol, timeframe, exc)
        finally:
            if client is not None:
                await client.aclose()
