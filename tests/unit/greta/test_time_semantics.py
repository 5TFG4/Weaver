"""
Time Semantics (F-3 / F-19) — D3 permanent tests.

Convention under test, from ``docs/RELIABILITY_PLAN.md`` F-3 and the D3 proposal:
``ClockTick.ts`` is the **open** of the bar that is forming (``glados/clock/base.py:29``,
``glados/clock/realtime.py:68-80``).  At tick T a strategy may therefore only see bars
whose ``timestamp`` is strictly **before** T, a position is marked with the current bar's
**open** (the price that is knowable at T), and market orders keep their existing timing:
queued at T, filled at the next ``advance_to`` on bar T+1's **open**.

Every expected value below is hand-derived from the fixture, never recorded from an
earlier implementation.  Per **D-6** a fill is proven by counting ``greta.fills``, never
by a run reaching ``COMPLETED``.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.events.log import InMemoryEventLog
from src.events.protocol import Envelope
from src.events.types import BacktestEvents
from src.glados.clock.base import ClockTick
from src.greta.greta_service import GretaService
from src.greta.models import FillSimulationConfig
from src.marvin.base_strategy import ActionType, BaseStrategy, StrategyAction
from src.marvin.strategy_runner import StrategyRunner
from src.veda.models import OrderIntent, OrderSide, OrderType, TimeInForce
from src.walle.repositories.bar_repository import Bar

SYMBOL = "BTC/USD"
T0 = datetime(2024, 1, 1, 9, 30, tzinfo=UTC)
T1 = datetime(2024, 1, 1, 9, 31, tzinfo=UTC)
T2 = datetime(2024, 1, 1, 9, 32, tzinfo=UTC)


def make_bar(
    timestamp: datetime,
    open_: Decimal,
    high: Decimal,
    low: Decimal,
    close: Decimal,
) -> Bar:
    """Factory for test bars — every price leg is given explicitly, no defaults.

    Each bar in these fixtures has four mutually different prices, so a test that
    passes proves the specific leg it names and not an accidental coincidence.
    """
    return Bar(
        symbol=SYMBOL,
        timeframe="1m",
        timestamp=timestamp,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=Decimal("1000.00"),
    )


def make_order_intent(
    client_order_id: str,
    side: OrderSide = OrderSide.BUY,
    qty: Decimal = Decimal("10.0"),
) -> OrderIntent:
    """Factory for market-order intents (the only kind D3 leaves untouched)."""
    return OrderIntent(
        run_id="run-time",
        client_order_id=client_order_id,
        symbol=SYMBOL,
        side=side,
        order_type=OrderType.MARKET,
        qty=qty,
        limit_price=None,
        stop_price=None,
        time_in_force=TimeInForce.DAY,
    )


def make_greta(bars: list[Bar], initial_cash: Decimal = Decimal("100000")) -> GretaService:
    """GretaService over a fixed bar list, with **zero costs written out**.

    The costs are zero because this file is about *which price* a value is taken from, and a
    cost would blur that: 0 bps of any leg is 0.  They are spelled out rather than left to
    ``FillSimulationConfig()`` because P2-1 made the zeros overridable from ``run.config`` —
    a fixture whose costs are an invisible default cannot show that its arithmetic is the
    arithmetic of no costs.

    ``fill_at="open"`` is load-bearing too, and it is why this whole file is the guard
    against a blanket one-bar delay: a market order priced from the open consumes nothing
    that is not knowable at the tick, so under D-12 it still fills and still shows up on the
    *same* tick it fills on.  Every ``advance_to`` sequence below still reads exactly as it
    did before D-12 was implemented.

    What turns this file red: make ``fill_consumes_bar_range`` answer True for a MARKET order
    at ``fill_at="open"`` — the blanket one-bar delay the review ruled out — and every
    ``advance_to`` sequence here falls one tick behind.  Change a zero in the fixture above to
    non-zero and the hand-computed cash moves too.  Scope: the file is a guard on *which leg*
    each number comes from and on D-12's same-tick half; it is not a cost gate.
    """
    bar_repo = MagicMock()
    bar_repo.get_bars = AsyncMock(return_value=bars)
    greta = GretaService(
        run_id="run-time",
        bar_repository=bar_repo,
        event_log=InMemoryEventLog(),
        fill_config=FillSimulationConfig(
            slippage_bps=Decimal("0"), commission_bps=Decimal("0"), fill_at="open"
        ),
        initial_cash=initial_cash,
    )
    return greta


async def make_initialized_greta(
    bars: list[Bar], initial_cash: Decimal = Decimal("100000")
) -> GretaService:
    """GretaService initialized over a fixed bar list."""
    greta = make_greta(bars, initial_cash)
    await greta.initialize(
        symbols=[SYMBOL],
        timeframe="1m",
        start=T0,
        end=T2,
    )
    return greta


def three_bars(close_at_t2: Decimal = Decimal("121.00")) -> list[Bar]:
    """Three 1-minute bars, one gap up per bar, all four legs distinct.

    ``close_at_t2`` is the only leg the marking tests vary: it is the price that
    must not reach the equity curve at T2.
    """
    return [
        make_bar(T0, Decimal("100.00"), Decimal("105.00"), Decimal("99.50"), Decimal("101.00")),
        make_bar(T1, Decimal("110.00"), Decimal("115.00"), Decimal("109.00"), Decimal("111.00")),
        make_bar(T2, Decimal("120.00"), Decimal("125.00"), Decimal("119.00"), close_at_t2),
    ]


class TestEquityMarkingUsesOpen:
    """F-3, marking half: the equity point at T must not depend on bar T's close."""

    @pytest.mark.parametrize(
        "close_at_t2", [Decimal("121.00"), Decimal("122.50"), Decimal("999.00")]
    )
    async def test_equity_at_tick_ignores_current_bar_close(self, close_at_t2: Decimal) -> None:
        """Equity at each tick is cash + qty * that bar's *open*.

        Hand-derived on the fixture, default fill config (slippage 0, commission 0),
        ``initial_cash = 100000``:

        * ``advance_to(T0)`` — no position yet → ``100000``.
        * buy 10 queued before ``advance_to(T1)`` → filled at T1's open ``110.00``,
          cash ``100000 - 10 * 110.00 = 98900.00``, marked at T1's open → equity
          ``98900.00 + 10 * 110.00 = 100000.00``.
        * ``advance_to(T2)`` — no new fill, marked at T2's open ``120.00`` →
          ``98900.00 + 10 * 120.00 = 100100.00``.

        ``close_at_t2`` varies over three values (``121.00``, ``122.50``, ``999.00``)
        and none of them may appear in the numbers above: bar T2's close is not a
        price that exists at T2.

        P2-1 note, because these three numbers are the same as before it: the order here is
        a MARKET order at ``fill_at="open"``, the one fill D-12 leaves on its own tick, and
        the costs in ``make_greta`` are an explicit zero, so ``10 * 110.00`` is the whole
        spend.  A costed version of this same curve, digit by digit, is
        ``test_fill_costs.py::TestThreeFillEquityCurve``; this one stays uncosted because
        what it proves is which *leg* the mark uses, and that is easier to see with nothing
        else moving.
        """
        greta = await make_initialized_greta(three_bars(close_at_t2))

        await greta.advance_to(T0)
        await greta.place_order(make_order_intent("ord-1"))
        await greta.advance_to(T1)
        await greta.advance_to(T2)

        # The fill itself, so the fixture cannot drift silently.
        assert len(greta.fills) == 1
        assert greta.fills[0].fill_price == Decimal("110.00")

        assert [p[1] for p in greta.equity_curve] == [
            Decimal("100000"),
            Decimal("100000.00"),
            Decimal("100100.00"),
        ]
        # A position bought at T1's open is never marked below its own fill price.
        assert greta.positions[SYMBOL].unrealized_pnl == Decimal("100.00")

    async def test_fill_and_mark_share_one_price_at_entry_tick(self) -> None:
        """On the tick that fills, mark == fill price, so entry equity is unchanged.

        ``98900.00 + 10 * 110.00 = 100000.00`` — under close-marking the same tick
        books a phantom ``+10.00`` from a close that is not knowable yet.
        """
        greta = await make_initialized_greta(three_bars())

        await greta.advance_to(T0)
        await greta.place_order(make_order_intent("ord-1"))
        await greta.advance_to(T1)

        assert greta.fills[0].fill_price == greta.current_bars[SYMBOL].open
        assert greta.equity_curve[-1][1] == Decimal("100000.00")


class TestWindowExcludesFormingBar:
    """F-3, window half: no bar with ``timestamp >= tick.ts`` reaches the strategy."""

    async def test_fetch_window_at_tick_excludes_bar_at_and_after_tick(self) -> None:
        """``as_of = T1`` hands over the bars finalized before T1 and nothing else.

        Cache holds 09:29 / 09:30 / 09:31 / 09:32.  At tick T1 the 09:31 bar is still
        forming and 09:32 does not exist yet, so the only honest window is
        ``[09:29, 09:30]`` — two bars, both strictly before T1.
        """
        ts_929 = datetime(2024, 1, 1, 9, 29, tzinfo=UTC)
        bars = [
            make_bar(
                ts_929, Decimal("99.00"), Decimal("99.50"), Decimal("98.50"), Decimal("99.20")
            ),
            *three_bars(),
        ]
        greta = await make_initialized_greta(bars)
        event_log: InMemoryEventLog = greta._event_log  # type: ignore[assignment]

        await greta._handle_fetch_window(
            Envelope(
                type=BacktestEvents.FETCH_WINDOW,
                payload={"symbol": SYMBOL, "lookback": 10, "as_of": T1.isoformat()},
                run_id="run-time",
                producer="test",
            )
        )

        events = await event_log.read_from(-1)
        ready = [e for _, e in events if e.type == "data.WindowReady"]
        assert len(ready) == 1

        stamps = [datetime.fromisoformat(b["timestamp"]) for b in ready[0].payload["bars"]]
        assert stamps == [ts_929, T0]
        assert all(ts < T1 for ts in stamps)


class TestFetchWindowCarriesAsOf:
    """F-19: a ``FetchWindow`` emitted from the ``on_data`` path must carry ``as_of``.

    Depends on **D2's drain ordering** (``run_manager.py`` tick handler): the task
    spawned by ``on_data`` is drained before tick T+1 is emitted, so when the runner
    reaches ``on_data_ready`` the "current tick" is still T and the tick's ``ts`` is the
    right ``as_of``.  Anyone who moves that drain back after ``clock.wait()``, or drains
    only at the end of the run, breaks this test — the runner would then stamp a later
    tick's ``ts`` onto an earlier window request.
    """

    class DataActionStrategy(BaseStrategy):
        """Strategy that requests a window from ``on_data`` and nothing elsewhere."""

        def __init__(self, data_actions: list[StrategyAction]) -> None:
            super().__init__()
            self._data_actions = data_actions

        async def on_tick(self, tick: Any) -> list[StrategyAction]:
            return []

        async def on_data(self, data: dict[str, Any]) -> list[StrategyAction]:
            return list(self._data_actions)

    async def test_on_data_fetch_window_is_bound_to_current_tick(self) -> None:
        """The runner attaches the current tick's ``ts`` as ``as_of``.

        Tick T1 is the current tick; the ``strategy.FetchWindow`` that ``on_data``
        provokes must say ``as_of == T1``, otherwise Greta answers with the whole
        cache (F-19) and the strategy sees bars from after T1.
        """
        strategy = self.DataActionStrategy(
            [StrategyAction(type=ActionType.FETCH_WINDOW, symbol=SYMBOL, lookback=20)]
        )
        event_log = AsyncMock()
        event_log.append = AsyncMock()
        runner = StrategyRunner(strategy=strategy, event_log=event_log)
        await runner.initialize(run_id="run-time", config={"symbols": [SYMBOL]})

        tick = ClockTick(run_id="run-time", ts=T1, timeframe="1m", bar_index=1, is_backtest=True)
        await runner.on_tick(tick)
        await runner.on_data_ready(
            Envelope(
                type="data.WindowReady",
                payload={"symbol": SYMBOL, "bars": []},
                run_id="run-time",
                producer="test",
            )
        )

        emitted = event_log.append.call_args[0][0]
        assert emitted.type == "strategy.FetchWindow"
        assert emitted.payload["as_of"] == "2024-01-01T09:31:00+00:00"

    async def test_handler_refuses_to_answer_without_as_of(self) -> None:
        """Backstop: no ``as_of`` means no answer — the whole cache is never returned.

        A raise inside the spawned task is invisible to the run (F-24), which is why the
        runner attaching ``as_of`` is the real fix; this is the guard that keeps a future
        caller from silently rediscovering F-19.
        """
        greta = await make_initialized_greta(three_bars())
        event_log: InMemoryEventLog = greta._event_log  # type: ignore[assignment]

        with pytest.raises(ValueError):
            await greta._handle_fetch_window(
                Envelope(
                    type=BacktestEvents.FETCH_WINDOW,
                    payload={"symbol": SYMBOL, "lookback": 10},
                    run_id="run-time",
                    producer="test",
                )
            )

        events = await event_log.read_from(-1)
        assert [e for _, e in events if e.type == "data.WindowReady"] == []


class TestFillRulesInvariant:
    """Fill timing/prices are settled economics — no strategy and no window involved.

    These literals are the ones F-3 declares honest for market orders at the default
    ``fill_at="open"``: an order queued between tick T and tick T+1 fills at T+1's
    **open** on that next ``advance_to``.  D3 touches the window and the marks, so if any
    number here moves, D3 changed the fill economics.  Limit/stop bar-leg economics are
    F-26 (D4b) and are deliberately absent here.

    This is the one test in the file that was **green before D3, on purpose**: fills were
    already honest for market orders at ``open``, so it guards a regression rather than
    demonstrating the defect (the D3 proposal heading that called all four tests red-first was
    wrong about this one; ruling 2026-11-28: keep it as written).

    It is **still green after D-12, and that is its other job now.**  P2-1 defers a fill by a
    tick when the decision needed ``high``/``low``/``close``; this sequence consumes only
    opens, so ``ord-1`` must still be in ``greta.fills`` immediately after the very
    ``advance_to`` that fills it, at ``110.00``, with no extra tick anywhere in the sequence.
    If a blanket one-bar delay were ever implemented — the thing the review ruled out — this
    is where it shows up: every ``len(greta.fills)`` below would be one behind.  The cash
    arithmetic is ``100000 - 10*110.00 + 10*120.00 = 100100.00`` at zero costs, and the zeros
    are declared in ``make_greta`` rather than implied.

    What turns this red, specifically: a blanket deferral (see ``make_greta``), or
    ``_get_market_price`` answering ``fill_at="open"`` with a leg other than the open — then
    the ``110.00`` fill and the ``100100.00`` cash are both wrong.  It does **not** witness a
    cost rule, and is not counted as one.
    """

    async def test_market_orders_fill_at_next_bar_open_with_hand_computed_cash(self) -> None:
        """Two orders, two fills, both at the next bar's open; cash recomputed by hand."""
        greta = await make_initialized_greta(three_bars())

        await greta.advance_to(T0)
        assert greta.fills == []  # nothing queued yet

        await greta.place_order(make_order_intent("ord-1", side=OrderSide.BUY, qty=Decimal("10.0")))
        assert len(greta.fills) == 0  # queueing alone must not fill

        await greta.advance_to(T1)
        assert len(greta.fills) == 1
        assert greta.fills[0].client_order_id == "ord-1"
        assert greta.fills[0].timestamp == T1  # filled at the open of T+1
        assert greta.fills[0].fill_price == Decimal("110.00")

        await greta.place_order(
            make_order_intent("ord-2", side=OrderSide.SELL, qty=Decimal("10.0"))
        )
        await greta.advance_to(T2)

        assert len(greta.fills) == 2
        assert [f.fill_price for f in greta.fills] == [Decimal("110.00"), Decimal("120.00")]
        assert [f.timestamp for f in greta.fills] == [T1, T2]

        # 100000 - 10*110.00 = 98900.00;  98900.00 + 10*120.00 = 100100.00
        assert greta._cash == Decimal("100100.00")
        assert SYMBOL not in greta.positions
