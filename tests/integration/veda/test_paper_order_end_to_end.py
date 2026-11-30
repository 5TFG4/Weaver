"""Gate S1: a strategy's order decision must reach the broker adapter and the ledger.

Red-first, and red for one specific reason.  Measured on this checkout: the producer
``StrategyRunner._emit_place_request`` (``src/marvin/strategy_runner.py:226-238``) sends
``symbol/side/qty/order_type/limit_price/stop_price`` — no ``run_id``, no
``client_order_id`` — while the consumer ``VedaService.handle_place_order``
(``src/veda/veda_service.py:412-428``) reads ``payload["run_id"]`` and
``payload["client_order_id"]``.  That is a ``KeyError`` inside the subscriber, and the
event log swallows subscriber exceptions and only logs them
(``src/events/log.py:391-410``).  So a paper run's strategy order becomes neither a
broker request nor a ``veda_orders`` row, and nothing anywhere reports it.  Every
assertion below was written against that measured state: the first failing assertion in
each test is "zero ``submit_order`` calls, zero rows", never an import or fixture error.

What is production's own here: ``create_app`` + ``lifespan`` (the real subscriptions,
including the ``DomainRouter`` that turns ``strategy.PlaceRequest`` into
``live.PlaceOrder`` and the ``VedaService`` subscription that answers it), the real
``PostgresEventLog``, the real ``RunManager`` run row, the real ``StrategyRunner``, and
the real ``OrderRepository`` write.  The adapter is the only replaced part — a recording
fake installed by monkeypatching ``create_adapter_for_mode`` **before** entering the
lifespan, because ``VedaService`` exists only when credentials look present
(``src/glados/app.py:184-200``) and the un-replaced factory would build an
``AlpacaAdapter`` aimed at ``paper-api.alpaca.markets``.  No test here may reach the
network; ``RecordingAdapter`` refuses every call except ``submit_order`` for exactly
that reason.

Stated deviation — the one piece of the chain not driven through its production
entrance: the run row is created by ``RunManager.create`` (a real ``runs`` row plus the
in-memory registry ``DomainRouter`` reads, in ``PAPER`` mode), but ``RunManager.start``
is not called.  ``_start_live`` (``src/glados/services/run_manager.py:505-565``) loads
the strategy through ``PluginStrategyLoader`` from the plugin directory and drives it
from ``RealtimeClock``, which fires at wall-clock bar boundaries — a strategy defined in
this file is not loadable there, and a gate that hands the *same* tick to the runner
twice (``test_the_same_decision_twice_sends_one_order``) cannot run on a clock nobody
controls.  So the tests construct a real ``StrategyRunner`` for that real ``run_id`` and
hand it a fixed ``ClockTick`` / ``data.WindowReady`` event, which is exactly what the
clock's ``on_tick`` callback does in production.  Everything from the runner outward is
untouched.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select

from src.config import AlpacaConfig, get_test_config
from src.events.protocol import Envelope
from src.glados.app import create_app, lifespan
from src.glados.clock.base import ClockTick
from src.glados.schemas import RunCreate, RunMode
from src.glados.task_utils import drain_pending_tasks
from src.marvin.base_strategy import (
    ActionType,
    BaseStrategy,
    StrategyAction,
    StrategyOrderSide,
    StrategyOrderType,
)
from src.marvin.strategy_runner import StrategyRunner
from src.veda.interfaces import ExchangeAdapter, ExchangeOrder, OrderSubmitResult, TradeActivity
from src.veda.models import (
    AccountInfo,
    OrderIntent,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    Quote,
    TimeInForce,
    Trade,
)
from src.veda.models import (
    Bar as ExchangeBar,
)
from src.walle.models import VedaOrder

SYMBOL = "BTC/USD"
OTHER_SYMBOL = "ETH/USD"
QTY = Decimal("0.001")
TIMEFRAME = "1m"
TICK_TS = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)

pytestmark = [pytest.mark.integration]


# =============================================================================
# The only replaced part: a broker that records instead of dialing
# =============================================================================


class RecordingAdapter(ExchangeAdapter):
    """A broker that records submissions and never opens a socket.

    Production hands this to ``VedaService`` because ``create_adapter_for_mode`` is
    patched before the lifespan runs.  ``submit_order`` answers "accepted" with a real
    ``exchange_order_id`` — nothing else is called on the paper order path, and every
    other method raises so that a call that *would* have hit the network fails here
    loudly instead of quietly reaching Alpaca.
    """

    def __init__(self) -> None:
        self.submitted: list[OrderIntent] = []
        self.flatten_calls = 0
        self.close_calls: list[tuple[str, Decimal]] = []
        self.accepted_ids: list[str] = []
        self._connected = False

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def submit_order(self, intent: OrderIntent) -> OrderSubmitResult:
        """Record the intent the way the paper lane receives it, and accept it."""
        self.submitted.append(intent)
        exchange_order_id = f"fake-exchange-{len(self.submitted):04d}"
        self.accepted_ids.append(exchange_order_id)
        return OrderSubmitResult(
            success=True,
            exchange_order_id=exchange_order_id,
            status=OrderStatus.ACCEPTED,
        )

    def _not_on_this_path(self, method: str) -> None:
        raise AssertionError(
            f"RecordingAdapter.{method} was called. The paper order path needs "
            "submit_order only; anything else means either the fake adapter was "
            "installed too late (a real AlpacaAdapter would have dialed here) or this "
            "gate grew a dependency it should not have."
        )

    async def close_position(self, symbol: str, qty: Decimal) -> None:
        """Recorded, never simulated: no case in this file closes a position (D-21)."""
        self.close_calls.append((symbol, qty))

    async def close_all_positions(self) -> None:
        """Recorded, not simulated: the S1 gate is about the order path, and a flatten
        that appeared here would be a different increment's business."""
        self.flatten_calls += 1

    async def cancel_order(self, exchange_order_id: str) -> bool:
        self._not_on_this_path("cancel_order")
        return False

    async def get_order(self, exchange_order_id: str) -> ExchangeOrder | None:
        self._not_on_this_path("get_order")
        return None

    async def list_orders(
        self,
        status: OrderStatus | None = None,
        symbols: list[str] | None = None,
        limit: int = 100,
    ) -> list[ExchangeOrder]:
        self._not_on_this_path("list_orders")
        return []

    async def list_trade_activities(
        self,
        *,
        after: datetime,
        until: datetime | None = None,
        page_size: int = 100,
    ) -> list[TradeActivity]:
        self._not_on_this_path("list_trade_activities")
        return []

    async def get_account(self) -> AccountInfo:
        self._not_on_this_path("get_account")
        raise AssertionError("unreachable")

    async def get_positions(self) -> list[Position]:
        self._not_on_this_path("get_positions")
        return []

    async def get_position(self, symbol: str) -> Position | None:
        self._not_on_this_path("get_position")
        return None

    async def get_bars(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime | None = None,
        limit: int | None = None,
    ) -> list[ExchangeBar]:
        self._not_on_this_path("get_bars")
        return []

    async def get_latest_bar(self, symbol: str) -> ExchangeBar | None:
        self._not_on_this_path("get_latest_bar")
        return None

    async def get_latest_quote(self, symbol: str) -> Quote | None:
        self._not_on_this_path("get_latest_quote")
        return None

    async def get_latest_trade(self, symbol: str) -> Trade | None:
        self._not_on_this_path("get_latest_trade")
        return None

    async def stream_bars(self, symbols: list[str]) -> AsyncIterator[ExchangeBar]:
        self._not_on_this_path("stream_bars")

    async def stream_quotes(self, symbols: list[str]) -> AsyncIterator[Quote]:
        self._not_on_this_path("stream_quotes")


# =============================================================================
# The smallest thing that decides to trade
# =============================================================================


def _buy(symbol: str = SYMBOL) -> StrategyAction:
    """One MARKET BUY of ``QTY`` — a decision, not a strategy."""
    return StrategyAction(
        type=ActionType.PLACE_ORDER,
        symbol=symbol,
        side=StrategyOrderSide.BUY,
        qty=QTY,
        order_type=StrategyOrderType.MARKET,
    )


class StubStrategy(BaseStrategy):
    """Returns a fixed list of actions from whichever callback the platform invokes."""

    def __init__(self, actions: list[StrategyAction]) -> None:
        super().__init__()
        self._actions = actions

    async def on_tick(self, tick: Any) -> list[StrategyAction]:
        return list(self._actions)

    async def on_data(self, data: dict) -> list[StrategyAction]:
        return list(self._actions)


# =============================================================================
# Production wiring, with the adapter swapped
# =============================================================================


@pytest_asyncio.fixture
async def paper_app(
    clean_tables: None,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[FastAPI, RecordingAdapter]]:
    """The real app through the real lifespan, with paper credentials that look real.

    The opposite of ``tests/integration/test_live_window_bars.py:65-89``, which asserts
    it starts *credless*: this gate needs ``app.state.veda_service`` to exist, and
    ``src/glados/app.py:186-193`` only builds one when credentials are present.  Dummy
    paper values make ``has_paper_credentials`` true (so the mode is ``paper``, never
    ``live``) and ``create_adapter_for_mode`` is patched before the lifespan to return
    the recording fake, so the dummy key is never sent anywhere.
    """
    settings = get_test_config()
    settings.alpaca = AlpacaConfig(
        paper_api_key="s1-dummy-paper-key",
        paper_api_secret="s1-dummy-paper-secret",
    )
    assert settings.alpaca.has_paper_credentials, (
        "precondition: the lifespan only builds a VedaService when credentials look present"
    )
    assert not settings.alpaca.has_live_credentials, (
        "precondition: paper credentials must win, so no live mode is reachable"
    )

    adapter = RecordingAdapter()

    def _factory_that_never_dials(
        credentials: Any = None, use_mock: bool = False
    ) -> ExchangeAdapter:
        return adapter

    monkeypatch.setattr(
        "src.veda.adapters.factory.create_adapter_for_mode",
        _factory_that_never_dials,
    )

    app = create_app(settings=settings)
    async with lifespan(app):
        assert app.state.veda_service is not None, (
            "no VedaService was wired, so live.PlaceOrder has no consumer and every "
            "test here would be red for the wrong reason. Either the fake adapter was "
            "not installed before the lifespan (a real adapter was built and its "
            "connect failed — see the warning logged at src/glados/app.py:205-211) or "
            "the credentials precondition above stopped holding."
        )
        assert app.state.veda_service._adapter is adapter, (
            "VedaService is holding an adapter this fixture did not install — a real "
            "broker call is possible"
        )
        yield app, adapter


@dataclass
class PaperRun:
    """A real PAPER run row plus the production pieces a test drives.

    See the module docstring for why ``RunManager.start`` is not the entrance used here.
    """

    app: FastAPI
    adapter: RecordingAdapter
    run_id: str
    tick: ClockTick
    runners: list[StrategyRunner] = field(default_factory=list)
    tasks: set[asyncio.Task[Any]] = field(default_factory=set)

    @property
    def event_log(self) -> Any:
        return self.app.state.event_log

    async def open_runner(self, strategy: BaseStrategy) -> StrategyRunner:
        """A real ``StrategyRunner`` bound to the real ``run_id`` of this run row."""
        runner = StrategyRunner(strategy=strategy, event_log=self.event_log)
        await runner.initialize(
            run_id=self.run_id,
            config={"symbols": [SYMBOL, OTHER_SYMBOL], "timeframe": TIMEFRAME},
            task_set=self.tasks,
        )
        self.runners.append(runner)
        return runner

    async def deliver_tick(
        self,
        runner: StrategyRunner,
        tick: ClockTick | None = None,
    ) -> None:
        """Hand the runner one clock tick — the ``RealtimeClock.on_tick`` callback's job.

        The whole order chain completes inside this await: ``PostgresEventLog.append``
        dispatches to in-process subscribers and awaits them
        (``src/events/log.py:355-356, 381-409``), ``DomainRouter.route`` re-appends
        ``live.PlaceOrder`` on the same path, and ``VedaService.handle_place_order``
        submits and persists before the runner's own append returns.
        """
        await runner.on_tick(tick if tick is not None else self.tick)

    def window_event(self, symbol: str) -> Envelope:
        """A ``data.WindowReady`` for this run, shaped like the live window path's."""
        opened = TICK_TS - timedelta(minutes=1)
        return Envelope(
            type="data.WindowReady",
            producer="glados.live_window",
            run_id=self.run_id,
            payload={
                "symbol": symbol,
                "timeframe": TIMEFRAME,
                "bars": [
                    {
                        "timestamp": opened.isoformat(),
                        "open": "100.0",
                        "high": "101.0",
                        "low": "99.0",
                        "close": "100.5",
                        "volume": "7",
                    }
                ],
            },
        )

    async def deliver_window(self, runner: StrategyRunner, envelope: Envelope) -> None:
        """Append one ``data.WindowReady`` and drain what the runner spawns for it.

        ``StrategyRunner._on_window_ready`` only schedules its handler, so the order
        chain runs in a tracked task; ``drain_pending_tasks`` is the same production
        helper ``RunManager`` uses between ticks.
        """
        await self.event_log.append(envelope)
        await drain_pending_tasks(self.tasks)


@pytest_asyncio.fixture
async def paper_run(paper_app: tuple[FastAPI, RecordingAdapter]) -> AsyncIterator[PaperRun]:
    """One paper run per test: a real ``runs`` row in ``PAPER`` mode."""
    app, adapter = paper_app
    run = await app.state.run_manager.create(
        RunCreate(
            strategy_id="s1-paper-order",
            mode=RunMode.PAPER,
            config={"symbols": [SYMBOL, OTHER_SYMBOL], "timeframe": TIMEFRAME},
        )
    )
    harness = PaperRun(
        app=app,
        adapter=adapter,
        run_id=run.id,
        tick=ClockTick(run_id=run.id, ts=TICK_TS, timeframe=TIMEFRAME, bar_index=1),
    )
    yield harness
    for runner in harness.runners:
        await runner.cleanup()


# =============================================================================
# Reading the ledger back
# =============================================================================


async def _rows_for(app: FastAPI, run_id: str) -> list[VedaOrder]:
    """``veda_orders`` rows for this run, read through the app's own session factory."""
    async with app.state.database.session_factory() as session:
        result = await session.execute(
            select(VedaOrder).where(VedaOrder.run_id == run_id).order_by(VedaOrder.client_order_id)
        )
        return list(result.scalars().all())


def _is_key(candidate: Any) -> bool:
    """A client_order_id the ledger can hold: a UUID rendered in exactly 36 characters.

    ``veda_orders.client_order_id`` is ``String(36) UNIQUE``
    (``src/walle/models.py:124-126``) — a longer key cannot be stored at all, and a
    non-UUID one is not a key anything downstream can reason about.
    """
    if not isinstance(candidate, str) or len(candidate) != 36:
        return False
    try:
        uuid.UUID(candidate)
    except ValueError:
        return False
    return True


# =============================================================================
# The gate
# =============================================================================


async def test_a_strategy_order_reaches_the_broker_and_the_books(
    paper_run: PaperRun,
) -> None:
    """One BUY decided by a strategy on one tick must be one broker call and one row."""
    runner = await paper_run.open_runner(StubStrategy([_buy()]))
    await paper_run.deliver_tick(runner)

    submits = paper_run.adapter.submitted
    assert len(submits) == 1, (
        f"submit_order was awaited {len(submits)} times, not once: the strategy's "
        "order never reached the broker adapter. The producer "
        "(src/marvin/strategy_runner.py:226-238) sends no run_id and no "
        "client_order_id, the consumer (src/veda/veda_service.py:412-428) reads both "
        "by key, and the event log swallows the resulting KeyError and only logs it "
        "(src/events/log.py:391-410)."
    )
    intent = submits[0]
    assert intent.symbol == SYMBOL, intent.symbol
    assert intent.side is OrderSide.BUY, intent.side
    assert intent.qty == QTY, intent.qty
    assert intent.order_type is OrderType.MARKET, intent.order_type
    assert intent.run_id == paper_run.run_id, (
        f"the order reached the broker under run_id {intent.run_id!r}, not the real "
        f"paper run row {paper_run.run_id!r}"
    )
    assert intent.time_in_force is TimeInForce.GTC, (
        f"crypto got time_in_force {intent.time_in_force!r}. GTC is what the paper lane "
        "proves works for crypto "
        "(tests/integration/veda/test_alpaca_paper.py:113,139,168,194), while the "
        "consumer's default is 'day' (src/veda/veda_service.py:426) and the producer "
        "sends no time_in_force at all."
    )
    assert _is_key(intent.client_order_id), (
        f"client_order_id {intent.client_order_id!r} is not a valid UUID of exactly 36 "
        "characters, so it is not an idempotency key the ledger can store"
    )

    rows = await _rows_for(paper_run.app, paper_run.run_id)
    assert len(rows) == 1, (
        f"expected exactly one veda_orders row for run {paper_run.run_id}, found "
        f"{len(rows)}: an order the strategy placed is not in the books"
    )
    row = rows[0]
    assert row.client_order_id == intent.client_order_id, (
        f"the row carries {row.client_order_id!r} while the broker got "
        f"{intent.client_order_id!r}: the ledger and the broker disagree on which "
        "order was placed"
    )
    assert row.symbol == SYMBOL
    assert row.side == OrderSide.BUY.value
    assert row.qty == QTY
    assert row.time_in_force == TimeInForce.GTC.value
    assert row.exchange_order_id == paper_run.adapter.accepted_ids[0], (
        "the row does not carry the exchange_order_id the broker returned"
    )


async def test_the_same_decision_twice_sends_one_order(paper_run: PaperRun) -> None:
    """One decision delivered twice on the same tick is one order, not two.

    What this pins is the **shared key**: dispatch fires once per append today
    (``src/events/log.py:331,356``) and nothing replays (``F-10`` is deferred), so the
    duplicate here is the test re-entering the door, not a broker re-delivery.  The
    shared ``client_order_id`` is what keeps a future replay path from doubling orders at
    the venue (``src/veda/order_manager.py:63-65``).  A key that varies per emit — a
    counter, a fresh uuid4 — passes
    ``test_a_strategy_order_reaches_the_broker_and_the_books`` and fails here.
    """
    runner = await paper_run.open_runner(StubStrategy([_buy()]))
    await paper_run.deliver_tick(runner)
    await paper_run.deliver_tick(runner)

    submits = paper_run.adapter.submitted
    assert len(submits) == 1, (
        f"submit_order was awaited {len(submits)} times for one decision delivered "
        "twice on one tick — the two deliveries did not share a client_order_id, so "
        "the idempotency check in src/veda/order_manager.py:63-65 cannot fire"
    )
    assert _is_key(submits[0].client_order_id)

    rows = await _rows_for(paper_run.app, paper_run.run_id)
    assert len(rows) == 1, f"one decision on one tick produced {len(rows)} ledger rows"
    assert rows[0].client_order_id == submits[0].client_order_id


async def test_two_symbols_on_one_tick_send_two_orders(paper_run: PaperRun) -> None:
    """Two symbols decided in one callback are two orders with two distinct ids.

    This is the other half of the key: a per-callback index (`run_id`+tick+index)
    collides across symbols and the second order is swallowed silently by the same
    idempotency check the test above depends on.
    """
    runner = await paper_run.open_runner(StubStrategy([_buy(SYMBOL), _buy(OTHER_SYMBOL)]))
    await paper_run.deliver_tick(runner)

    submits = paper_run.adapter.submitted
    assert len(submits) == 2, (
        f"submit_order was awaited {len(submits)} times for two symbols decided in one "
        "callback. One swallowed order is what a key without the symbol in it does: "
        "the second intent reuses the first's client_order_id and "
        "src/veda/order_manager.py:63-65 returns the existing order instead of sending."
    )
    keys = {intent.client_order_id for intent in submits}
    assert len(keys) == 2, f"two symbols shared one client_order_id: {keys}"
    assert all(_is_key(key) for key in keys), keys
    assert {intent.symbol for intent in submits} == {SYMBOL, OTHER_SYMBOL}

    rows = await _rows_for(paper_run.app, paper_run.run_id)
    assert len(rows) == 2, f"two orders produced {len(rows)} ledger rows"
    assert {row.client_order_id for row in rows} == keys


async def test_no_keyable_timestamp_still_mints_one_deterministic_order(
    paper_run: PaperRun,
) -> None:
    """The data path has no tick of its own, and still sends exactly one keyed order.

    ``on_data_ready`` borrows the runner's current timestamp
    (``src/marvin/strategy_runner.py:126-135, 167-170``).  Ruled at CP1: the order is
    **sent**, keyed by the literal ``no-tick`` segment rather than by a timestamp —
    refusing instead was rejected because production cannot reach the unticked state
    (``data.WindowReady`` has two emitters, ``greta_service.py:385`` and
    ``glados/app.py:86``, both downstream of a ``FetchWindow`` that only exists because a
    strategy asked on a tick, and that tick set ``_current_tick_ts`` at ``:130`` first),
    and refusing would have had to rewrite the meaning of an existing passing test.

    No disjunction here, and no ``caplog`` half: a gate that is green while the order
    path is broken is not a red pin.  Delivered twice, one window is one order.
    """
    runner = await paper_run.open_runner(StubStrategy([_buy()]))
    window = paper_run.window_event(SYMBOL)

    # One decision delivered twice, not two decisions.
    await paper_run.deliver_window(runner, window)
    await paper_run.deliver_window(runner, window)

    submits = paper_run.adapter.submitted
    rows = await _rows_for(paper_run.app, paper_run.run_id)
    assert len(submits) == 1, (
        f"one window delivered twice produced {len(submits)} orders: the id minted "
        "without a tick timestamp is not deterministic, so a duplicate delivery "
        "duplicates the order"
    )
    assert _is_key(submits[0].client_order_id), (
        f"the order sent without a keyable tick timestamp carries "
        f"{submits[0].client_order_id!r}, which is not a 36-character UUID"
    )
    assert len(rows) == 1, (
        f"{len(submits)} broker submission and {len(rows)} ledger rows — half an order"
    )
    assert rows[0].client_order_id == submits[0].client_order_id
