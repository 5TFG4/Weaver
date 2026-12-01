"""Gate G-DATA: the live/paper window path serves the bars that are in the database.

P2-0 (F-6, one square of F-32).  Red-first: every assertion here was written while
``handle_live_fetch_window`` was still served by ``MockMarketDataService``, which
invents a random walk (``market_data_service.py:85-93``).  The first test below is the
red pin for that: it stores known prices and asks the wiring what a strategy will see,
and until the wiring reads ``BarRepository`` it answers with numbers nobody stored.

The wiring under test is production's own: ``create_app`` + ``lifespan`` subscribes
``handle_live_fetch_window`` to ``live.FetchWindow``, so appending that event and
reading ``data.WindowReady`` back out of the same log exercises the consumer a paper
run actually uses — no test-only stand-in for the consumer chain.

Freshness is asserted against ``as_of`` (the tick the strategy is asking about, which is
what production always attaches — ``strategy_runner.py:204-206``); for a live run ``as_of``
is "now", which is how the gate is worded.  Subscriber exceptions are swallowed by the
event log and logged (``log.py:399-409``), so a failure is observed as "no ready window"
plus its logged reason.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import delete, text

from src.events.protocol import Envelope
from src.walle.models import BarRecord
from src.walle.repositories.bar_repository import Bar, BarRepository

TIMEFRAME = "1m"
T = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)  # newest stored bar ("T" in the gate)


def _bars(
    symbol: str,
    closes: Sequence[Decimal],
    *,
    timeframe: str = TIMEFRAME,
    newest: datetime = T,
    step: timedelta = timedelta(minutes=1),
) -> list[Bar]:
    """Bars on a ``step`` grid ending at ``newest``; one close each, nothing invented."""
    count = len(closes)
    return [
        Bar(
            symbol=symbol,
            timeframe=timeframe,
            timestamp=newest - step * (count - 1 - index),
            open=close,
            high=close,
            low=close,
            close=close,
            volume=Decimal("7"),
        )
        for index, close in enumerate(closes)
    ]


@pytest_asyncio.fixture
async def live_app(database_url: str) -> AsyncIterator[FastAPI]:
    """The real app through the real lifespan, so the subscription under test is production's.

    ``lifespan`` is the very context manager ``create_app`` installs, and it is the one
    that wires ``live.FetchWindow`` to ``handle_live_fetch_window``.

    Started credless on purpose: ``get_test_config()`` ships placeholder Alpaca keys,
    which makes the lifespan dial ``paper-api.alpaca.markets`` for real (F-31).  This
    gate is about stored bars and must not depend on, or reach, a broker.
    """
    from src.config import AlpacaConfig, get_test_config
    from src.glados.app import create_app, lifespan

    settings = get_test_config()
    settings.alpaca = AlpacaConfig()
    assert not settings.alpaca.has_paper_credentials and not settings.alpaca.has_live_credentials, (
        "precondition: this fixture must start credless"
    )

    app = create_app(settings=settings)
    async with lifespan(app):
        yield app


@pytest_asyncio.fixture
async def bars_of(live_app: FastAPI):
    """Seed helper scoped to one symbol, so tests never share bar rows."""

    async def seed(symbol: str, bars: list[Bar]) -> None:
        async with live_app.state.database.session_factory() as session:
            await session.execute(delete(BarRecord).where(BarRecord.symbol == symbol))
            await session.commit()
        if bars:
            saved = await live_app.state.bar_repository.save_bars(bars)
            assert saved == len(bars), f"seeding wrote {saved} of {len(bars)} bars"

    return seed


async def _fetch(
    app: FastAPI,
    *,
    symbol: str,
    lookback: int = 3,
    timeframe: str = TIMEFRAME,
    as_of: datetime | None = None,
) -> list[Envelope]:
    """Ask for a window over the production subscription; return what became ready."""
    event_log = app.state.event_log
    payload: dict[str, object] = {
        "symbol": symbol,
        "lookback": lookback,
        "timeframe": timeframe,
    }
    if as_of is not None:
        payload["as_of"] = as_of.isoformat()

    before = await event_log.get_latest_offset()
    await event_log.append(
        Envelope(
            type="live.FetchWindow",
            producer="test.gdata",
            run_id="run-gdata",
            payload=payload,
        )
    )
    recorded = await event_log.read_from(before)
    return [envelope for _offset, envelope in recorded if envelope.type == "data.WindowReady"]


def _stamps(envelope: Envelope) -> list[str]:
    return [bar["timestamp"] for bar in envelope.payload["bars"]]


class TestStoredBarsAreTheSource:
    """The consumer must receive the database's prices, not invented ones."""

    async def test_the_consumer_gets_the_prices_that_are_in_the_database(
        self, live_app: FastAPI, bars_of
    ) -> None:
        """Known closes go in; the strategy's window must carry exactly those closes."""
        symbol = "P2A/SERVED"
        await bars_of(
            symbol, _bars(symbol, [Decimal("111.11"), Decimal("222.22"), Decimal("333.33")])
        )

        windows = await _fetch(live_app, symbol=symbol, lookback=3, as_of=T + timedelta(minutes=1))

        assert windows, "the live.FetchWindow consumer produced no data.WindowReady"
        bars = windows[0].payload["bars"]
        assert [Decimal(bar["close"]) for bar in bars] == [
            Decimal("111.11"),
            Decimal("222.22"),
            Decimal("333.33"),
        ], f"the window is not the prices that are stored: {[b['close'] for b in bars]}"
        assert _stamps(windows[0]) == [
            (T - timedelta(minutes=2)).isoformat(),
            (T - timedelta(minutes=1)).isoformat(),
            T.isoformat(),
        ]

    async def test_the_served_window_equals_what_the_repository_reads_back(
        self, live_app: FastAPI, bars_of
    ) -> None:
        """The window and a direct read of the same rows agree field by field."""
        symbol = "P2A/AGREE"
        await bars_of(symbol, _bars(symbol, [Decimal("10.5"), Decimal("20.5"), Decimal("30.5")]))

        windows = await _fetch(live_app, symbol=symbol, lookback=3, as_of=T + timedelta(minutes=1))
        assert windows
        stored = await live_app.state.bar_repository.get_bars(
            symbol, TIMEFRAME, T - timedelta(minutes=5), T + timedelta(minutes=5)
        )
        assert stored, "precondition: the rows are in the database"
        served = windows[0].payload["bars"]
        assert [(b["open"], b["high"], b["low"], b["close"], b["volume"]) for b in served] == [
            (str(b.open), str(b.high), str(b.low), str(b.close), str(b.volume)) for b in stored
        ]

    async def test_a_price_changed_in_the_database_reaches_the_consumer(
        self, live_app: FastAPI, bars_of
    ) -> None:
        """Proof the replacement is discoverable: edit a stored close, the next window moves."""
        symbol = "P2A/MUTATED"
        await bars_of(
            symbol, _bars(symbol, [Decimal("111.11"), Decimal("222.22"), Decimal("333.33")])
        )
        as_of = T + timedelta(minutes=1)

        first = await _fetch(live_app, symbol=symbol, lookback=3, as_of=as_of)
        assert first
        before_close = first[0].payload["bars"][-1]["close"]

        async with live_app.state.database.session_factory() as session:
            await session.execute(
                text(
                    "UPDATE bars SET close = 999.25 "
                    "WHERE symbol = :symbol AND timeframe = :timeframe AND timestamp = :ts"
                ),
                {"symbol": symbol, "timeframe": TIMEFRAME, "ts": T},
            )
            await session.commit()

        second = await _fetch(live_app, symbol=symbol, lookback=3, as_of=as_of)
        assert second
        after_close = second[0].payload["bars"][-1]["close"]

        assert Decimal(before_close) == Decimal("333.33"), before_close
        assert Decimal(after_close) == Decimal("999.25"), (
            f"a stored edit did not reach the consumer: {before_close} -> {after_close}"
        )

    async def test_the_forming_bar_is_never_served(self, live_app: FastAPI, bars_of) -> None:
        """``ts`` is a bar's open, so the bar starting at ``as_of`` is still forming (D3)."""
        symbol = "P2A/FORMING"
        await bars_of(
            symbol, _bars(symbol, [Decimal("1"), Decimal("2"), Decimal("3"), Decimal("4")])
        )

        windows = await _fetch(live_app, symbol=symbol, lookback=4, as_of=T)

        assert windows
        stamps = _stamps(windows[0])
        assert T.isoformat() not in stamps, f"the bar opening at as_of was served: {stamps}"
        assert stamps == [
            (T - timedelta(minutes=3)).isoformat(),
            (T - timedelta(minutes=2)).isoformat(),
            (T - timedelta(minutes=1)).isoformat(),
        ]


class TestStalenessFailsLoudly:
    """Past the bound the door must fail and name the newest bar it found. The bound itself
    (a window whose newest closed bar opened exactly 2×timeframe before the tick) is the last
    readable age, not the first refused one — see the test below for why that is not a detail."""

    async def test_a_window_within_two_timeframes_is_served(
        self, live_app: FastAPI, bars_of
    ) -> None:
        """now < T + 2×tf → the run works (one second inside the bound)."""
        symbol = "P2A/INSIDE"
        await bars_of(symbol, _bars(symbol, [Decimal("1"), Decimal("2"), Decimal("3")]))

        windows = await _fetch(
            live_app,
            symbol=symbol,
            lookback=3,
            as_of=T + timedelta(minutes=2) - timedelta(seconds=1),
        )

        assert windows, "a window inside the freshness bound must be served"
        assert Decimal(windows[0].payload["bars"][-1]["close"]) == Decimal("3")

    async def test_the_bound_is_served_and_one_second_past_fails_and_names_the_newest_bar(
        self, live_app: FastAPI, bars_of, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Age equal to the bound is served; one second past it fails loudly and names T.

        Equal-to-bound used to be refused. A 45-minute paper press (run 46541962553) logged a
        continuous stream of refusals at exactly this boundary in the strategy's own window path,
        which is why the boundary is pinned here on both sides instead of left implicit. Past the
        bound F-6's teeth stay: nothing reaches the strategy and the log names the newest timestamp
        the store actually held.
        """
        symbol = "P2A/BOUND"
        await bars_of(symbol, _bars(symbol, [Decimal("1"), Decimal("2"), Decimal("3")]))

        at_bound = await _fetch(
            live_app,
            symbol=symbol,
            lookback=3,
            as_of=T + timedelta(minutes=2),
        )
        assert at_bound, "a window at the bound was refused; age equal to the bound is readable"
        assert Decimal(at_bound[0].payload["bars"][-1]["close"]) == Decimal("3")

        with caplog.at_level("ERROR"):
            windows = await _fetch(
                live_app,
                symbol=symbol,
                lookback=3,
                as_of=T + timedelta(minutes=2, seconds=1),
            )

        assert not windows, "a stale window was served as current: " + (
            str(_stamps(windows[0])) if windows else ""
        )
        assert T.isoformat() in caplog.text, (
            "the failure never named the newest timestamp it found; log was:\n" + caplog.text
        )

    async def test_the_bound_scales_with_the_timeframe(
        self, live_app: FastAPI, bars_of, caplog: pytest.LogCaptureFixture
    ) -> None:
        """2×tf is twice the *timeframe*: 1h bars are fine at 70 min, refused at 120."""
        symbol = "P2A/HOURLY"
        await bars_of(
            symbol,
            _bars(
                symbol,
                [Decimal("1"), Decimal("2"), Decimal("3")],
                timeframe="1h",
                step=timedelta(hours=1),
            ),
        )

        served = await _fetch(
            live_app,
            symbol=symbol,
            lookback=3,
            timeframe="1h",
            as_of=T + timedelta(minutes=70),
        )
        assert served, "1h bars 70 minutes old are inside 2×1h and must be served"

        with caplog.at_level("ERROR"):
            refused = await _fetch(
                live_app,
                symbol=symbol,
                lookback=3,
                timeframe="1h",
                # one second past 2×1h: on the bound it is the last readable age, past it is refused
                as_of=T + timedelta(minutes=120, seconds=1),
            )
        assert not refused, "1h bars 2h+1s old are past 2×1h and must be refused"
        assert T.isoformat() in caplog.text, caplog.text

    async def test_no_stored_bars_fails_and_says_what_it_found(
        self, live_app: FastAPI, bars_of, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An empty store is not "market is quiet": the consumer must refuse."""
        symbol = "P2A/EMPTY"
        await bars_of(symbol, [])

        with caplog.at_level("ERROR"):
            windows = await _fetch(live_app, symbol=symbol, lookback=3, as_of=T)

        assert not windows, "an empty store was served as a window"
        assert symbol in caplog.text
        assert "no stored" in caplog.text.lower(), caplog.text

    async def test_a_window_asked_without_as_of_uses_the_wall_clock(
        self, live_app: FastAPI, bars_of
    ) -> None:
        """No ``as_of`` means "now": bars around the current minute are servable."""
        symbol = "P2A/NOW"
        newest = datetime.now(UTC).replace(second=0, microsecond=0)
        await bars_of(
            symbol, _bars(symbol, [Decimal("1"), Decimal("2"), Decimal("3")], newest=newest)
        )

        windows = await _fetch(live_app, symbol=symbol, lookback=3)

        assert windows, "a window asked without as_of was not served from current bars"
        assert _stamps(windows[0])[-1] == (newest - timedelta(minutes=1)).isoformat() or (
            _stamps(windows[0])[-1] == newest.isoformat()
        )

    async def test_stale_bars_are_refused_against_the_wall_clock(
        self, live_app: FastAPI, bars_of, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The same bound applies when there is no ``as_of``: yesterday is not now."""
        symbol = "P2A/ANCIENT"
        await bars_of(symbol, _bars(symbol, [Decimal("1"), Decimal("2"), Decimal("3")]))

        with caplog.at_level("ERROR"):
            windows = await _fetch(live_app, symbol=symbol, lookback=3)

        assert not windows, "bars from 2026 were served as current"
        assert T.isoformat() in caplog.text, caplog.text


class TestNoProductionRandomSource:
    """The random generator must not be reachable from production wiring."""

    async def test_the_app_wires_a_bar_repository_and_no_market_data_service(
        self, live_app: FastAPI
    ) -> None:
        """``app.state`` carries the repository the window reads, and no mock source."""
        assert isinstance(live_app.state.bar_repository, BarRepository)
        assert not hasattr(live_app.state, "market_data_service"), (
            "app.state.market_data_service is still wired — the mock stays production-reachable"
        )
