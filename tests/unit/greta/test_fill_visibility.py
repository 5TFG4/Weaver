"""D-12 — fill visibility, cash reservation, and FIFO within a tick.

The convention (``docs/RELIABILITY_PLAN.md`` §0, D-12, ruled in the P2 review): a
simulated fill becomes visible to a strategy — position, marks, equity curve,
``orders.Filled`` — when the **information used to compute it** is knowable.

* same tick: a fill priced from the bar's **open** alone (``MARKET`` at ``fill_at="open"``);
* one tick later: any fill whose price or trigger consumed ``high``, ``low`` or
  ``close`` — LIMIT and STOP by their nature, and MARKET under ``fill_at`` of
  ``close`` / ``vwap`` / ``worst``.

The axis is *what the decision consumed*, never the order type: a market order priced off
the close is as much a lookahead at the open as a limit is, and a blanket "defer
everything one bar" would invent latency on fills that need no intra-bar knowledge.  So
this file pins **both** halves — the same-tick market case must stay green
(``test_time_semantics.py``'s market tests are the other copy of that guard).

Fixture used throughout — three 1-minute bars, every leg distinct::

    T0  open=100.00  high=105.00  low= 95.00  close=101.00
    T1  open=110.00  high=115.00  low=105.00  close=111.00
    T2  open=120.00  high=125.00  low=115.00  close=121.00
"""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest_asyncio

from src.events.log import InMemoryEventLog
from src.events.protocol import Envelope
from src.greta.greta_service import GretaService
from src.greta.models import FillSimulationConfig
from src.veda.models import OrderIntent, OrderSide, OrderType, TimeInForce
from src.walle.repositories.bar_repository import Bar

SYMBOL = "BTC/USD"
RUN_ID = "run-visibility"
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


def three_bars() -> list[Bar]:
    return [
        make_bar(T0, Decimal("100.00"), Decimal("105.00"), Decimal("95.00"), Decimal("101.00")),
        make_bar(T1, Decimal("110.00"), Decimal("115.00"), Decimal("105.00"), Decimal("111.00")),
        make_bar(T2, Decimal("120.00"), Decimal("125.00"), Decimal("115.00"), Decimal("121.00")),
    ]


def make_intent(
    client_order_id: str,
    side: OrderSide = OrderSide.BUY,
    qty: Decimal = Decimal("1"),
    order_type: OrderType = OrderType.MARKET,
    limit_price: Decimal | None = None,
) -> OrderIntent:
    return OrderIntent(
        run_id=RUN_ID,
        client_order_id=client_order_id,
        symbol=SYMBOL,
        side=side,
        order_type=order_type,
        qty=qty,
        limit_price=limit_price,
        stop_price=None,
        time_in_force=TimeInForce.DAY,
    )


async def make_greta(
    fill_at: str = "open",
    initial_cash: Decimal = Decimal("100000.00"),
) -> GretaService:
    """GretaService over ``three_bars()``, zero costs unless a test says otherwise.

    Zero cost is this file's choice, not a default the code fell into: these tests are
    about *when* a fill shows up, and a cost would only add digits to the arithmetic.
    Price arithmetic is pinned in ``test_fill_costs.py``.
    """
    bar_repo = MagicMock()
    bar_repo.get_bars = AsyncMock(return_value=three_bars())
    greta = GretaService(
        run_id=RUN_ID,
        bar_repository=bar_repo,
        event_log=InMemoryEventLog(),
        fill_config=FillSimulationConfig(
            slippage_bps=Decimal("0"), commission_bps=Decimal("0"), fill_at=fill_at
        ),
        initial_cash=initial_cash,
    )
    await greta.initialize(symbols=[SYMBOL], timeframe="1m", start=T0, end=T2)
    return greta


async def emitted(greta: GretaService, event_type: str) -> list[dict]:
    """Payloads of one event type that the service appended, in order."""
    event_log: InMemoryEventLog = greta._event_log  # type: ignore[assignment]
    return [e.payload for _, e in await event_log.read_from(-1) if e.type == event_type]


class TestSameTickVisibility:
    """The half that must NOT change: a fill from the open alone is visible now."""

    async def test_market_order_at_open_is_visible_on_the_tick_it_fills(self) -> None:
        """Buy 1 at T1's open 110.00: position, cash and equity all move at T1.

            cash  = 100000.00 - 1 * 110.00 = 99890.00
            equity= 99890.00 + 1 * 110.00 (marked at T1's open) = 100000.00

        A blanket one-bar deferral would report nothing here, which is why this test is
        in the same file as the deferral tests and is expected to be green before and
        after: D-12 is a rule about intra-bar knowledge, not a latency switch.
        """
        greta = await make_greta()
        await greta.advance_to(T0)
        await greta.place_order(make_intent("mkt-1"))

        await greta.advance_to(T1)

        assert [f.client_order_id for f in greta.fills] == ["mkt-1"]
        assert greta.fills[0].fill_price == Decimal("110.00")
        assert greta.positions[SYMBOL].qty == Decimal("1")
        assert greta._cash == Decimal("99890.00")
        assert greta.equity_curve[-1][1] == Decimal("100000.00")
        assert [p["client_order_id"] for p in await emitted(greta, "orders.Filled")] == ["mkt-1"]

    async def test_deferral_does_not_reorder_the_equity_curve(self) -> None:
        """Point per tick, in tick order: T0 100000.00, T1 100000.00, T2 100010.00.

        T0: no position                         -> 100000.00
        T1: buy 1 filled at 110.00, marked 110  -> 99890.00 + 110.00 = 100000.00
        T2: no new fill, marked at 120.00       -> 99890.00 + 120.00 = 100010.00
        """
        greta = await make_greta()
        await greta.advance_to(T0)
        await greta.place_order(make_intent("mkt-1"))
        await greta.advance_to(T1)
        await greta.advance_to(T2)

        assert [p[0] for p in greta.equity_curve] == [T0, T1, T2]
        assert [p[1] for p in greta.equity_curve] == [
            Decimal("100000.00"),
            Decimal("100000.00"),
            Decimal("100010.00"),
        ]


class TestDeferredVisibilityF26:
    """A fill that needed the bar's range is knowable at that bar's close, so it lands a tick later."""

    async def test_limit_fill_is_invisible_on_the_tick_it_was_decided(self) -> None:
        """Limit buy 108.00 decided from bar T1 (low 105.00) must not be visible at T1.

        Bar T1's low is not knowable at T1's open, yet ``advance_to`` runs before
        ``runner.on_tick`` (``run_manager.py:558-562``), so a fill applied there is
        something the strategy learns at the open of the bar whose range produced it —
        its own future.  Nothing may show at T1:

            fills            = 0        (the fill exists, but not as far as the strategy knows)
            positions        = {}       (no half-appearances)
            equity at T1     = 100000.00
            orders.Filled    = none
            pending_orders   = {the limit order}   <- pending means pending

        At T2 all of it changes: fill price 108.00 (the bound), cash 99892.00, equity
        99892.00 + 1 * 120.00 (marked at T2's open) = 100012.00.
        """
        greta = await make_greta()
        await greta.advance_to(T0)
        await greta.place_order(
            make_intent("lim-1", order_type=OrderType.LIMIT, limit_price=Decimal("108.00"))
        )

        await greta.advance_to(T1)

        assert greta.fills == [], "a limit fill was visible on the tick that decided it"
        assert greta.positions == {}
        assert greta.equity_curve[-1][1] == Decimal("100000.00")
        assert await emitted(greta, "orders.Filled") == []
        assert [i.client_order_id for i in greta.pending_orders.values()] == ["lim-1"]

        await greta.advance_to(T2)

        assert [f.client_order_id for f in greta.fills] == ["lim-1"]
        assert greta.fills[0].fill_price == Decimal("108.00")
        # The fill still belongs to the bar that produced it, not to the tick that announced it.
        assert greta.fills[0].timestamp == T1
        assert greta._cash == Decimal("99892.00")
        assert greta.equity_curve[-1][1] == Decimal("100012.00")
        assert [p["client_order_id"] for p in await emitted(greta, "orders.Filled")] == ["lim-1"]
        assert greta.pending_orders == {}

    async def test_market_order_at_close_is_deferred_too(self) -> None:
        """``fill_at="close"`` on a MARKET order: nothing at T1, everything at T2.

        The case a rule keyed on order type would let through.  The price is bar T1's
        close 111.00, which is a number that exists one bar after T1.

            T1: fills 0, position none, equity 100000.00
            T2: fill 111.00 (timestamp T1), cash 100000.00 - 111.00 = 99889.00,
                equity 99889.00 + 1 * 120.00 = 100009.00
        """
        greta = await make_greta(fill_at="close")
        await greta.advance_to(T0)
        await greta.place_order(make_intent("mkt-close-1"))

        await greta.advance_to(T1)

        assert greta.fills == []
        assert greta.positions == {}
        assert greta.equity_curve[-1][1] == Decimal("100000.00")

        await greta.advance_to(T2)

        assert [f.fill_price for f in greta.fills] == [Decimal("111.00")]
        assert greta.fills[0].timestamp == T1
        assert greta._cash == Decimal("99889.00")
        assert greta.equity_curve[-1][1] == Decimal("100009.00")

    async def test_market_order_at_vwap_is_deferred(self) -> None:
        """``vwap`` is ``(high+low+close)/3`` = (115+105+111)/3 = 110.33… — consumed the range.

        Deferred for the same reason as ``close``.  Asserted as visible-at-T2 with the
        average of bar T1's three legs, so nobody reads the value as a volume-weighted
        price (F-37's note).
        """
        greta = await make_greta(fill_at="vwap")
        await greta.advance_to(T0)
        await greta.place_order(make_intent("mkt-vwap-1"))

        await greta.advance_to(T1)
        assert greta.fills == []

        await greta.advance_to(T2)
        assert len(greta.fills) == 1
        expected = (Decimal("115.00") + Decimal("105.00") + Decimal("111.00")) / Decimal("3")
        assert greta.fills[0].fill_price == expected

    async def test_worst_fill_is_deferred_once_it_uses_the_range(self) -> None:
        """F-37's fix has a D-12 consequence, stated so it is not read as a contradiction.

        ``docs/RELIABILITY_PLAN``-adjacent note of 2026-11-29 said *do not* defer
        ``worst`` — true while the branch returned ``bar.open``.  F-37 required making it
        compute a real worst case, which for a buy is the **high**, so the premise is
        gone and the rule about consumed information decides: deferred.

            T1: nothing visible
            T2: fill at T1's high 115.00, cash 99885.00,
                equity 99885.00 + 1 * 120.00 = 100005.00
        """
        greta = await make_greta(fill_at="worst")
        await greta.advance_to(T0)
        await greta.place_order(make_intent("mkt-worst-1"))

        await greta.advance_to(T1)
        assert greta.fills == []
        assert greta.equity_curve[-1][1] == Decimal("100000.00")

        await greta.advance_to(T2)
        assert [f.fill_price for f in greta.fills] == [Decimal("115.00")]
        assert greta._cash == Decimal("99885.00")
        assert greta.equity_curve[-1][1] == Decimal("100005.00")


class TestCashReservationAndFIFO:
    """The deferral window has defined state, or the cash rule only looks implemented."""

    async def test_reserved_cash_stops_a_later_order_in_the_same_tick(self) -> None:
        """A limit decided at T1 that spends cash must be seen by the market order after it.

        Cash ``1000.00``, zero costs.  Two orders queued **in this order** at T0:

        1. ``lim-1``  LIMIT BUY 1 @ 108.00 — bar T1's low 105.00 reaches it, so it is
           *decided* at T1 and deferred; its cost ``1 * 108.00 = 108.00`` is reserved at
           that moment even though nothing is visible yet.
        2. ``mkt-2``  MARKET BUY 9 — decided in the same tick at T1's open 110.00, cost
           ``9 * 110.00 = 990.00``.  Spendable is ``1000.00 - 108.00 = 892.00``, so it is
           refused.

        The refusal follows from **FIFO**, not from whichever iteration happened to win:
        ``_pending_orders`` is a plain dict (``greta_service.py:90``) and
        ``_process_pending_orders`` walks it in insertion order, so queueing ``lim-1``
        first is what makes ``mkt-2`` the one that fails.  Queue them the other way round
        and the outcomes swap — the point of the pairing, not an accident of a dict.

        Without the reservation both would pass and cash would end at
        ``1000.00 - 990.00 - 108.00 = -98.00``: negative, while the guard reads as
        implemented.
        """
        greta = await make_greta(initial_cash=Decimal("1000.00"))
        await greta.advance_to(T0)
        await greta.place_order(
            make_intent("lim-1", order_type=OrderType.LIMIT, limit_price=Decimal("108.00"))
        )
        await greta.place_order(make_intent("mkt-2", qty=Decimal("9")))

        await greta.advance_to(T1)

        rejected = await emitted(greta, "orders.Rejected")
        assert [p["client_order_id"] for p in rejected] == ["mkt-2"], (
            "FIFO decides the refusal: lim-1 was queued first and is the one that keeps its cash"
        )
        assert "cash" in rejected[0]["reason"].lower()
        assert await emitted(greta, "orders.Filled") == []
        assert greta.positions == {}
        assert greta._cash == Decimal("1000.00")  # untouched: the committed spend is a reservation
        assert [i.client_order_id for i in greta.pending_orders.values()] == ["lim-1"]

        await greta.advance_to(T2)

        assert [f.client_order_id for f in greta.fills] == ["lim-1"]
        assert greta._cash == Decimal("892.00")  # 1000.00 - 108.00, never negative
        assert greta._cash >= Decimal("0")

    async def test_market_buy_that_cash_cannot_cover_is_rejected(self) -> None:
        """Cash may never go negative: 10 * 110.00 = 1100.00 against 1000.00 is refused.

        ``_apply_fill`` subtracts unconditionally (``greta_service.py:508-519``), so
        without a check the run would simply report ``-100.00`` of cash and an equity
        curve built on it.  The refusal is an ``orders.Rejected`` with the reason, and the
        order leaves the pending set rather than retrying forever.
        """
        greta = await make_greta(initial_cash=Decimal("1000.00"))
        await greta.advance_to(T0)
        await greta.place_order(make_intent("mkt-big", qty=Decimal("10")))

        await greta.advance_to(T1)

        assert greta.fills == []
        assert greta.positions == {}
        assert greta.pending_orders == {}
        assert greta._cash == Decimal("1000.00")
        assert greta._cash >= Decimal("0")
        rejected = await emitted(greta, "orders.Rejected")
        assert [p["client_order_id"] for p in rejected] == ["mkt-big"]
        assert "1100" in rejected[0]["reason"]
        placed = await emitted(greta, "orders.Placed")
        assert rejected[0]["order_id"] == placed[0]["order_id"], (
            "the refusal names the order it refused"
        )

    async def test_a_refused_order_does_not_refuse_the_next_one(self) -> None:
        """Refusal is per order: 10 @ 110.00 refused at T1, then 1 @ 120.00 fills at T2.

        cash stays 1000.00 at T1; at T2 cash = 1000.00 - 120.00 = 880.00.
        """
        greta = await make_greta(initial_cash=Decimal("1000.00"))
        await greta.advance_to(T0)
        await greta.place_order(make_intent("mkt-big", qty=Decimal("10")))
        await greta.advance_to(T1)
        await greta.place_order(make_intent("mkt-small", qty=Decimal("1")))
        await greta.advance_to(T2)

        assert [f.client_order_id for f in greta.fills] == ["mkt-small"]
        assert greta._cash == Decimal("880.00")


class TestNoLookaheadAcrossTheWindow:
    """The window and the deferred fill must not conspire into a two-bar head start."""

    async def test_deferred_fill_lands_before_the_strategy_acts(self) -> None:
        """The landing happens inside ``advance_to``, before ``runner.on_tick``.

        Order within a tick is: land deferred fills → decide new fills → mark → record
        equity → *then* the strategy speaks.  So at T2 the strategy sees the position the
        T1 decision produced; the fill is late, never missing.
        """
        greta = await make_greta()
        await greta.advance_to(T0)
        await greta.place_order(
            make_intent("lim-1", order_type=OrderType.LIMIT, limit_price=Decimal("108.00"))
        )
        await greta.advance_to(T1)
        assert greta.positions == {}

        await greta.advance_to(T2)
        # Nothing else runs between advance_to returning and the strategy's turn, so
        # whatever advance_to produced is what the strategy would act on.
        assert greta.positions[SYMBOL].qty == Decimal("1")
        assert greta.equity_curve[-1] == (T2, Decimal("100012.00"))


@pytest_asyncio.fixture
async def greta_with_pending_limit() -> GretaService:
    """A limit decided at T1, still inside its deferral window at T2's end."""
    greta = await make_greta()
    await greta.advance_to(T0)
    await greta.place_order(
        make_intent("lim-1", order_type=OrderType.LIMIT, limit_price=Decimal("108.00"))
    )
    await greta.advance_to(T1)
    return greta


class TestPendingMeansPending:
    """Nothing half-appears during the deferral window."""

    async def test_no_fill_no_event_no_position_during_the_window(
        self, greta_with_pending_limit: GretaService
    ) -> None:
        """One tick after the decision: zero fills, zero events, order still pending."""
        greta = greta_with_pending_limit
        assert greta.fills == []
        assert await emitted(greta, "orders.Filled") == []
        assert greta.positions == {}
        assert len(greta.pending_orders) == 1
        assert list(greta.pending_orders.values())[0].limit_price == Decimal("108.00")


def place_event(client_order_id: str, qty: str, limit_price: str) -> Envelope:
    """A routed ``backtest.PlaceOrder``, shaped as DomainRouter emits it (domain_router.py)."""
    return Envelope(
        type="backtest.PlaceOrder",
        producer="glados.router",
        run_id=RUN_ID,
        payload={
            "symbol": SYMBOL,
            "side": "buy",
            "order_type": "limit",
            "qty": qty,
            "limit_price": limit_price,
            "stop_price": None,
            "client_order_id": client_order_id,
        },
    )


class TestArrivalOrderIsEventOrder:
    """FIFO only means something if queue order is *event* order.

    Reviewer MUST-FIX, 2026-11-29.  The rest of this file decides cash conflicts by queue
    order, and the queue is filled by ``_on_place_order`` — a sync callback the event log
    invokes inline, in append order — which then spawns a task.  While the queue write sat
    inside that task, queue order was the order the event loop happened to start tasks in.
    ``scratch/d0-baseline-20261128/p2b-gdet/control_leg2_seam_memory.log`` shows what that
    cost: awaiting a random 0-4 ms at the top of the async handler made a run refuse the
    other order (``fills[0].qty: run_1='3' vs run_2='2'``) — same config, different trade.
    """

    async def test_queue_write_happens_in_the_callback_not_in_a_task(self) -> None:
        """The write must be done by the time the callback returns.

        RED before the fix (observed against 25f22e1 in a detached worktree, same failure
        shape as ``assert [] == ['inline-1']``): ``pending_orders`` was still empty here,
        because the intent was created and inserted inside a coroutine the loop had not
        started yet — there is no await between the call below and this assertion.

        GREEN after the fix, and that is the point: this assertion is the reason the queue
        order cannot drift.  Anyone who moves the write back into a scheduled task, or puts
        an await in front of it, gets this test red with no timing sensitivity involved.
        """
        greta = await make_greta()

        greta._on_place_order(place_event("inline-1", "1", "108.00"))

        assert [i.client_order_id for i in greta.pending_orders.values()] == ["inline-1"]

    async def test_a_slow_announcement_cannot_demote_an_earlier_order(self) -> None:
        """Order A queues first and announces last; A must still win the cash.

        Hand arithmetic, zero costs (this file's convention — see ``make_greta``):
        ``initial_cash`` 1000.00, A = LIMIT BUY 8 @ 108.00 -> 864.00, B = LIMIT BUY 2 @
        108.00 -> 216.00.  Each fits alone, both together cost 1080.00 > 1000.00, so exactly
        one is refused and which one is the whole question.  FIFO: A reserves 864.00, leaving
        1000.00 - 864.00 = 136.00 spendable < 216.00, so B is refused.  If queue order ever
        followed announcement order, B would reserve 216.00 first and A — needing 864.00 of
        784.00 — would be the one refused, and the fill below would be 2 units, not 8.

        After A lands at T1: cash 1000.00 - 864.00 = 136.00, and equity is
        136.00 + 8 * 110.00 (T1 open) = 1016.00.
        """
        greta = await make_greta(initial_cash=Decimal("1000.00"))
        announce = greta._emit_placed

        async def announce_a_last(order_id: str, intent: OrderIntent) -> None:
            # A is the first into the queue and the last to reach the event log.  The
            # announcement is the only part of this path still scheduled, deliberately: it
            # decides no money.
            if intent.client_order_id == "a-first":
                await asyncio.sleep(0.02)
            await announce(order_id, intent)

        greta._emit_placed = announce_a_last  # type: ignore[method-assign]

        greta._on_place_order(place_event("a-first", "8", "108.00"))
        greta._on_place_order(place_event("b-second", "2", "108.00"))

        assert [i.client_order_id for i in greta.pending_orders.values()] == [
            "a-first",
            "b-second",
        ]

        # T0's low is 95.00, so both limits are reached on the first tick: both are decided
        # there, and D-12 defers the winner's landing to T1.
        await greta.advance_to(T0)
        assert greta.fills == []
        await greta.advance_to(T1)

        assert [f.qty for f in greta.fills] == [Decimal("8")]
        assert [p["client_order_id"] for p in await emitted(greta, "orders.Rejected")] == [
            "b-second"
        ]
        assert greta._cash == Decimal("136.00")
        assert greta.equity_curve[-1] == (T1, Decimal("1016.00"))

        await asyncio.sleep(0.05)  # let the slow announcement finish
        assert len(await emitted(greta, "orders.Placed")) == 2
