"""Gate S2: the system feeds itself, and it says so out loud without being asked.

Three claims, in the order the plan (``scratch/.../S2-CP1.md``) rules them:

1. **A refusal is reported.** The S1b door refuses an uncredentialed ``stop`` today; nothing anywhere
   says it happened. The line must carry **refusals since the last line plus the last reason**, and the
   refusal must be produced by **production's middleware** — the claim under test is "the door refused
   and the next line said so", never "a counter was poked".
2. **Bars arrive with no human.** Measured on this checkout: bars enter the database only when a person
   runs ``scripts/ingest_bars.py:66``, which calls ``src/veda/ingest/__init__.py:100 ingest(...)``; the
   live/paper read path (P2-0's ``market_data_service.load_latest_window``) refuses staleness, so today
   a run trades on whatever somebody last fetched. The pair to fetch must come **from the run record**
   (``glados/schemas.py:220-221``: ``symbols``, ``timeframe``; read by ``marvin/strategy_runner.py:83``),
   which is why the seeded run declares a symbol no hard-coded list in this repo contains.
3. **The dead vocabulary is gone.** Fourteen event constants are declared in ``src/events/types.py`` and
   emitted nowhere in ``src/`` (measured by reading every call site, both as a literal and as
   ``EventClass.CONST``); their only "coverage" was ``tests/unit/events/test_types.py`` asserting the
   names exist. Deleting them is the cheapest step in this increment, and the surviving vocabulary is
   asserted after the trim so a deletion cannot take a live row with it.

What is production's own: the real ``create_app`` and ``lifespan``, the real ``RunManager`` and its run
rows, the real ``BarRepository`` and its upsert, the real read path, and the middleware reached through
the real ASGI stack — helpers imported from ``test_flatten.py`` rather than rebuilt, so a second harness
cannot disagree with the first.

Two seams, both named. *The venue's market data*: a fake ``BarSource`` replaces
``app.state.liveness.source`` before the pass runs, so nothing here touches the network; the ingest path,
the repository, and the read path stay production's. *The clock*: every case calls the pass coroutine
once instead of sleeping on the interval — the interval is a constant, and a test that waited on it would
be testing asyncio.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio

from src.events import types as event_types
from src.glados.schemas import RunCreate, RunMode
from src.glados.services.market_data_service import SourceUnavailable, load_latest_window
from tests.integration.glados.test_flatten import (
    CONFIGURED_TOKEN,
    TIMEFRAME,
    _pending_paper_run,
    _serving_app,
    _stop_from_peer,
)
from tests.integration.test_live_window_bars import _bars

# ``BTC/USD`` is what every other harness in this directory seeds; these two are in
# ``src/veda/ingest/canonical.py:46``'s table but appear in no fixed list anywhere, so if the refresh
# ever fetches a hard-coded pair the declared symbol stays empty and case 2 goes red for the right reason.
DECLARED = "ETH/USD"
OTHER = "LTC/USD"

_STEP = {TIMEFRAME: timedelta(minutes=1), "1h": timedelta(hours=1)}


class FakeBarSource:
    """A ``BarSource`` that answers from memory and records what it was asked for."""

    name = "fake-liveness-source"
    max_candles_per_request = 300

    def __init__(self, symbol: str) -> None:
        self._symbol = symbol
        self.asked: list[tuple[str, str]] = []

    async def fetch(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[Any]:
        self.asked.append((symbol, timeframe))
        return _bars(
            self._symbol,
            [Decimal("100")] * 6,
            timeframe=timeframe,
            # One step back: a bar opening at ``end`` is still forming, and
            # ``canonical.assert_bars_storeable`` rightly refuses to store one.
            newest=end - _STEP[timeframe],
            step=_STEP[timeframe],
        )


class NothingToFetch(FakeBarSource):
    """The seam every case gets by default: the pair is asked for, the page answers with nothing."""

    async def fetch(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[Any]:
        self.asked.append((symbol, timeframe))
        return []


def _field(text: str, field: str) -> str:
    match = re.search(rf"{field}=(\S+)", text)
    assert match, f"{field}=<value> missing from the liveness line: {text!r}"
    return match.group(1)


@pytest_asyncio.fixture
async def serving_app_with_token(clean_tables: None) -> Any:
    """The default deployment with a token configured, so a refusal is a refusal and not a 503.

    ``liveness.source`` is replaced before anything can pass: left alone, the fallback builds a real
    ``CoinbaseCandleSource`` and a case that only wanted a 401 would be making an HTTP request.
    """
    async with _serving_app(CONFIGURED_TOKEN) as app:
        app.state.liveness.source = NothingToFetch("unused")
        yield app


@pytest.mark.asyncio
async def test_a_refusal_after_a_line_moves_the_number_and_the_reason(
    serving_app_with_token: Any,
) -> None:
    """The door refuses, and the next line says how many and why."""
    liveness = getattr(serving_app_with_token.state, "liveness", None)
    assert liveness is not None, (
        "app.state exposes no liveness handle: nothing in src/ reports that a money route was refused — "
        "the middleware (src/glados/app.py) returns 401/503 and drops the fact on the floor"
    )

    first = await liveness.run_once()
    assert _field(first, "refusals") == "0", f"a fresh deployment has refused nothing: {first!r}"

    run = await _pending_paper_run(serving_app_with_token)
    response = await _stop_from_peer(serving_app_with_token, str(run.id))
    assert response.status_code == 401, (
        "the middleware must refuse this peer before the line can report it, "
        f"got {response.status_code}"
    )

    second = await liveness.run_once()
    assert _field(second, "refusals") == "1", (
        f"a refusal after the first line must be counted: {second!r}"
    )
    assert re.search(r"(?i)token|key|credential", second), (
        f"the line must carry the last reason, not only a number: {second!r}"
    )


@pytest.mark.asyncio
async def test_the_refresh_pulls_the_pair_the_run_declared(
    serving_app_with_token: Any,
) -> None:
    """No human fetched anything: the run record decided the pair, and the store now has it."""
    run = await serving_app_with_token.state.run_manager.create(
        RunCreate(
            strategy_id="s2-declared",
            mode=RunMode.PAPER,
            config={"symbols": [DECLARED], "timeframe": TIMEFRAME},
        )
    )

    liveness = serving_app_with_token.state.liveness
    source = FakeBarSource(DECLARED)
    liveness.source = source

    with pytest.raises(SourceUnavailable):
        await load_latest_window(
            bar_repository=serving_app_with_token.state.bar_repository,
            symbol=DECLARED,
            timeframe=TIMEFRAME,
        )

    await liveness.run_once()

    asked = [(symbol.upper(), timeframe) for symbol, timeframe in source.asked]
    assert (DECLARED, TIMEFRAME) in asked, (
        f"the refresh never asked for the pair this run record declares "
        f"(run {run.id} declares {DECLARED}/{TIMEFRAME}); it asked for: {source.asked}"
    )
    window = await load_latest_window(
        bar_repository=serving_app_with_token.state.bar_repository,
        symbol=DECLARED,
        timeframe=TIMEFRAME,
    )
    assert window, "the read path still refuses a pair the refresh was supposed to have stored"


@pytest.mark.asyncio
async def test_the_line_states_the_age_of_the_bars_a_run_traded_on(
    serving_app_with_token: Any,
) -> None:
    """The line answers "how stale is what that run trades?" without anyone querying a database."""
    # The line reports the series a run trades on, so the run has to declare it: this is not a
    # catalogue of everything in the database.
    await serving_app_with_token.state.run_manager.create(
        RunCreate(
            strategy_id="s2-stale",
            mode=RunMode.PAPER,
            config={"symbols": [OTHER], "timeframe": "1h"},
        )
    )
    six_hours_ago = datetime.now(UTC) - timedelta(hours=6)
    await serving_app_with_token.state.bar_repository.save_bars(
        _bars(
            OTHER,
            [Decimal("50")] * 6,
            timeframe="1h",
            newest=six_hours_ago,
            step=timedelta(hours=1),
        )
    )

    line = await serving_app_with_token.state.liveness.run_once()
    assert OTHER in line, f"the line must name the series that has bars: {line!r}"
    age = _field(line.split(OTHER, 1)[1], "bar_age_s")
    assert 5 * 3600 < float(age) < 12 * 3600, (
        f"a 6-hour-old series must report roughly that age: {line!r}"
    )


@pytest.mark.asyncio
async def test_the_dead_vocabulary_is_gone_and_the_live_one_survives() -> None:
    """A deletion row is filled from the code, not from a test that asserted the name existed."""
    gone = {
        "UiEvents": ("RUN_UPDATED", "ORDER_UPDATED", "POSITION_UPDATED", "ACCOUNT_UPDATED"),
        "MarketEvents": ("BAR", "QUOTE", "TRADE"),
        "DataEvents": ("WINDOW_CHUNK", "WINDOW_COMPLETE"),
        "OrderEvents": ("ACK", "PLACE_REQUEST"),
        "RunEvents": ("HEARTBEAT",),
        "StrategyEvents": ("DECISION_MADE",),
    }
    for cls_name, members in gone.items():
        cls = getattr(event_types, cls_name, None)
        for member in members:
            if cls is None:
                continue  # the whole namespace is gone, which is the same outcome
            assert not hasattr(cls, member), (
                f"{cls_name}.{member} is emitted nowhere in src/ and must go"
            )

    # The surviving vocabulary, asserted after the trim: a deletion that takes a live row with it fails
    # here instead of silently narrowing what the browser is fed through app.py:181's unfiltered bridge.
    survivors = {
        "RunEvents": ("CREATED", "STARTED", "STOP_REQUESTED", "STOPPED", "COMPLETED", "ERROR"),
        "OrderEvents": (
            "CREATED",
            "PLACED",
            "FILLED",
            "PARTIALLY_FILLED",
            "CANCELLED",
            "REJECTED",
        ),
        "StrategyEvents": ("FETCH_WINDOW", "PLACE_REQUEST"),
        "LiveEvents": ("FETCH_WINDOW", "PLACE_ORDER"),
        "BacktestEvents": ("FETCH_WINDOW", "PLACE_ORDER"),
        "DataEvents": ("WINDOW_READY",),
    }
    expected = {
        ("RunEvents", "CREATED"): "run.Created",
        ("RunEvents", "STARTED"): "run.Started",
        ("RunEvents", "STOP_REQUESTED"): "run.StopRequested",
        ("RunEvents", "STOPPED"): "run.Stopped",
        ("RunEvents", "COMPLETED"): "run.Completed",
        ("RunEvents", "ERROR"): "run.Error",
        ("OrderEvents", "CREATED"): "orders.Created",
        ("OrderEvents", "PLACED"): "orders.Placed",
        ("OrderEvents", "FILLED"): "orders.Filled",
        ("OrderEvents", "PARTIALLY_FILLED"): "orders.PartiallyFilled",
        ("OrderEvents", "CANCELLED"): "orders.Cancelled",
        ("OrderEvents", "REJECTED"): "orders.Rejected",
        ("StrategyEvents", "FETCH_WINDOW"): "strategy.FetchWindow",
        ("StrategyEvents", "PLACE_REQUEST"): "strategy.PlaceRequest",
        ("LiveEvents", "FETCH_WINDOW"): "live.FetchWindow",
        ("LiveEvents", "PLACE_ORDER"): "live.PlaceOrder",
        ("BacktestEvents", "FETCH_WINDOW"): "backtest.FetchWindow",
        ("BacktestEvents", "PLACE_ORDER"): "backtest.PlaceOrder",
        ("DataEvents", "WINDOW_READY"): "data.WindowReady",
    }
    for cls_name, members in survivors.items():
        cls = getattr(event_types, cls_name)
        for member in members:
            want = expected[(cls_name, member)]
            assert getattr(cls, member) == want, f"{cls_name}.{member} must still say {want!r}"


@pytest.mark.asyncio
async def test_the_line_says_what_the_venue_holds_and_says_so_when_it_cannot(
    serving_app_with_token: Any,
) -> None:
    """``positions=`` comes from the venue, and a missing answer is printed as missing (D-21).

    The account outlives every run, so once Stop stops flattening, "positions with no run managing them"
    becomes an ordinary state — and the one the rest of this line goes silent about, because the bar fields
    name series that a *running* run declares. This is the whole compensation for that: one number, read
    where his phone's account page reads it. Never a quiet ``0``: the local tracker that would have
    answered ``0`` to everything is deleted, not repaired.
    """
    liveness = serving_app_with_token.state.liveness

    # No credentials in this config, so there is no broker to ask: the line has to distinguish that from
    # an account it has looked at and found flat.
    assert liveness.veda_service is None, "this config unexpectedly carries a broker"
    assert _field(await liveness.run_once(), "positions") == "unavailable", (
        "with no broker configured the line may not report a count"
    )

    class _Venue:
        def __init__(self, answer: Any) -> None:
            self._answer = answer

        async def get_exchange_positions(self) -> Any:
            if isinstance(self._answer, Exception):
                raise self._answer
            return self._answer

    liveness.veda_service = _Venue([_one_position(), _one_position("ETH/USD")])
    assert _field(await liveness.run_once(), "positions") == "2", (
        "two positions at the venue must read as two"
    )

    liveness.veda_service = _Venue(TimeoutError("venue unreachable"))
    line = await liveness.run_once()
    assert _field(line, "positions") == "failed", (
        f"a venue that cannot be asked is reported as {line!r}: zero and silence are the two answers this "
        "field exists not to give"
    )


def _one_position(symbol: str = "BTC/USD") -> Any:
    """The smallest thing ``len()`` can count; only the venue's answer matters to the line."""

    class _Position:
        pass

    position = _Position()
    position.symbol = symbol
    return position
