"""
GretaService - Backtest Execution Environment

Per-run instance that simulates trading for backtests.
Each backtest run gets its own GretaService instance.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from src.events.log import EventLog
from src.events.protocol import Envelope
from src.glados.task_utils import spawn_tracked_task
from src.greta.fill_simulator import DefaultFillSimulator, fill_consumes_bar_range
from src.greta.models import (
    BacktestResult,
    BacktestStats,
    FillSimulationConfig,
    SimulatedFill,
    SimulatedPosition,
)
from src.veda.models import OrderIntent, OrderSide, OrderStatus, OrderType, TimeInForce
from src.walle.repositories.bar_repository import Bar, BarRepository

logger = logging.getLogger(__name__)


@dataclass
class _DeferredFill:
    """A fill whose outcome is decided but not yet knowable to the strategy (D-12).

    ``reserved_cash`` is the spend committed at **decision** time, before anything is
    visible: without it, a market buy later in the same tick would be checked against cash
    that this fill has already spent, and "cash cannot go negative" would only look
    implemented (``P2-proposal-v5-deferral.md``).
    """

    order_id: str
    intent: OrderIntent
    fill: SimulatedFill
    reserved_cash: Decimal


class GretaService:
    """
    Backtest execution environment for a SINGLE run.

    IMPORTANT: This is a PER-RUN instance, NOT a singleton!

    Each backtest run gets its own GretaService instance because:
    - Simulated positions must be isolated between runs
    - Equity curves are per-run
    - Pending orders are per-run
    - Multiple backtests can run in parallel

    Lifecycle:
    1. RunManager creates GretaService for a new backtest run
    2. GretaService.initialize() sets up symbols and timeframe
    3. Clock drives GretaService.advance_to() on each tick
    4. When run completes, GretaService.get_result() returns stats
    5. RunManager disposes the GretaService instance
    """

    def __init__(
        self,
        run_id: str,
        bar_repository: BarRepository,
        event_log: EventLog,
        fill_config: FillSimulationConfig | None = None,
        initial_cash: Decimal = Decimal("100000"),
    ) -> None:
        """
        Initialize GretaService for a specific run.

        Args:
            run_id: Unique identifier for this backtest run
            bar_repository: Shared singleton for historical bar data
            event_log: Shared singleton for event emission
            fill_config: Optional fill simulation configuration
            initial_cash: Starting cash for backtest
        """
        self._run_id = run_id
        self._bar_repo = bar_repository
        self._event_log = event_log
        self._fill_config = fill_config or FillSimulationConfig()
        self._fill_simulator = DefaultFillSimulator()
        self._initial_cash = initial_cash

        # Per-run simulation state
        self._symbols: list[str] = []
        self._timeframe: str = ""
        self._start: datetime | None = None
        self._end: datetime | None = None

        # Preloaded bar data: symbol -> {timestamp -> Bar}
        self._bar_cache: dict[str, dict[datetime, Bar]] = {}

        # Current state
        self._positions: dict[str, SimulatedPosition] = {}
        self._pending_orders: dict[str, OrderIntent] = {}
        # D-12: orders whose fill has been decided but is not yet knowable to the strategy.
        # They are still *pending* as far as anything the strategy reads goes, which is why
        # they live here rather than inside ``_pending_orders``: an order in that dict is
        # re-decided every tick, and a decided fill must not be decided twice.
        self._decided_orders: dict[str, OrderIntent] = {}
        self._deferred_fills: list[_DeferredFill] = []
        # Cash committed by deferred fills that have not landed yet.  A spend limit reads
        # ``_cash - _reserved_cash``, so a deferral cannot be used to double-spend.
        self._reserved_cash: Decimal = Decimal("0")
        self._fills: list[SimulatedFill] = []
        self._equity_curve: list[tuple[datetime, Decimal]] = []
        self._current_bars: dict[str, Bar] = {}
        # Position of the tick being simulated in the sequence this run has advanced
        # through, so a fill can say which bar it happened on.  ``advance_to`` is one
        # call per ClockTick and ClockTick carries its own index; counting here keeps
        # the same meaning without reaching back into the clock.
        self._bar_index: int = -1
        self._cash: Decimal = initial_cash
        self._subscription_ids: list[str] = []
        self._task_set: set[asyncio.Task[Any]] | None = None

    # =========================================================================
    # Properties
    # =========================================================================

    @property
    def run_id(self) -> str:
        """Get the run ID this service is bound to."""
        return self._run_id

    @property
    def symbols(self) -> list[str]:
        """Get configured symbols."""
        return self._symbols.copy()

    @property
    def timeframe(self) -> str:
        """Get configured timeframe."""
        return self._timeframe

    @property
    def positions(self) -> dict[str, SimulatedPosition]:
        """Get current positions (read-only copy)."""
        return self._positions.copy()

    @property
    def pending_orders(self) -> dict[str, OrderIntent]:
        """Orders the strategy should still consider open, in the order they were queued.

        Under D-12 this is **not** just "orders nobody has looked at": an order whose fill
        was decided a tick ago and is waiting to become knowable is still pending from the
        strategy's point of view — no position, no equity effect, no ``orders.Filled``.
        Showing it as filled while hiding the position would be the half-appearance the rule
        forbids, and showing it as gone would drop an order the strategy can still see.
        """
        return {**self._pending_orders, **self._decided_orders}

    @property
    def fills(self) -> list[SimulatedFill]:
        """Get all fills (read-only copy)."""
        return self._fills.copy()

    @property
    def equity_curve(self) -> list[tuple[datetime, Decimal]]:
        """Get equity curve (read-only copy)."""
        return self._equity_curve.copy()

    @property
    def current_bars(self) -> dict[str, Bar]:
        """Get current bars for all symbols."""
        return self._current_bars.copy()

    # =========================================================================
    # Lifecycle Methods
    # =========================================================================

    async def initialize(
        self,
        symbols: list[str],
        timeframe: str,
        start: datetime,
        end: datetime,
        task_set: set[asyncio.Task[Any]] | None = None,
    ) -> None:
        """
        Initialize for a backtest run.

        Preloads historical data and resets state.

        Args:
            symbols: List of symbols to trade
            timeframe: Bar timeframe (e.g., "1m", "5m")
            start: Backtest start time
            end: Backtest end time
            task_set: Optional task set for tracking spawned tasks
        """
        self._task_set = task_set
        self._symbols = symbols
        self._timeframe = timeframe
        self._start = start
        self._end = end

        # Reset state
        self._positions = {}
        self._pending_orders = {}
        self._decided_orders = {}
        self._deferred_fills = []
        self._reserved_cash = Decimal("0")
        self._fills = []
        self._equity_curve = []
        self._current_bars = {}
        self._bar_index = -1
        self._cash = self._initial_cash
        self._bar_cache = {}

        # Preload bar data for all symbols
        for symbol in symbols:
            bars = await self._bar_repo.get_bars(symbol, timeframe, start, end)
            self._bar_cache[symbol] = {bar.timestamp: bar for bar in bars}

        # Subscribe to backtest.FetchWindow events for this run
        fetch_window_sub_id = await self._event_log.subscribe_filtered(
            event_types=["backtest.FetchWindow"],
            callback=self._on_fetch_window,
            filter_fn=lambda e: e.run_id == self._run_id,
        )

        # Subscribe to backtest.PlaceOrder events for this run
        place_order_sub_id = await self._event_log.subscribe_filtered(
            event_types=["backtest.PlaceOrder"],
            callback=self._on_place_order,
            filter_fn=lambda e: e.run_id == self._run_id,
        )
        self._subscription_ids = [fetch_window_sub_id, place_order_sub_id]

    async def cleanup(self) -> None:
        """Cleanup runtime subscriptions for this run.

        Safe to call multiple times.
        """
        if not self._subscription_ids:
            return

        for sub_id in self._subscription_ids:
            await self._event_log.unsubscribe_by_id(sub_id)
        self._subscription_ids = []

    async def advance_to(self, timestamp: datetime) -> None:
        """
        Advance simulation to a specific timestamp.

        Called by the clock on each tick. Processes:

        1. Update current bars
        2. Land the fills decided on the previous tick whose information is now knowable
        3. Decide pending orders (deferring whatever consumed the bar's range)
        4. Update position marks
        5. Record equity curve

        Step 2 before step 3, and both before the strategy's turn: ``run_manager.py``'s
        ``on_tick`` runs ``greta.advance_to(tick.ts)`` and only then ``runner.on_tick(tick)``,
        so whatever lands here is exactly what the strategy is allowed to act on at this
        tick — late by a bar when the fill needed the bar's range, never missing (D-12).

        Args:
            timestamp: The timestamp to advance to
        """
        # 0. One tick in, one bar index further.
        self._bar_index += 1

        # 1. Update current bars for this timestamp
        for symbol in self._symbols:
            if symbol in self._bar_cache:
                bar = self._bar_cache[symbol].get(timestamp)
                if bar:
                    self._current_bars[symbol] = bar

        # 2. D-12: a fill that needed this bar's range is knowable now that the bar behind
        #    it is final.  Land it before any new decision, so position and cash move in
        #    the order the market produced them.
        await self._land_deferred_fills()

        # 3. Decide pending orders (try to fill; some become deferred)
        await self._process_pending_orders(timestamp)

        # 4. Update position marks with current prices
        self._update_position_marks()

        # 5. Record equity curve point
        self._record_equity(timestamp)

    async def finalize(self) -> None:
        """Close the run: land anything still deferred, then re-mark the final equity.

        A fill decided on the last tick has no next ``advance_to`` to land in, and dropping
        it would silently remove a real trade from the run's final number — so the flush
        happens **before** :meth:`get_result` computes equity and stats, and
        :class:`~src.glados.services.run_manager.RunManager` calls it for exactly that
        reason.

        The closing equity *point* is re-marked rather than appended.  ``total_bars_processed``
        is ``len(equity_curve)`` and the return-based risk metrics walk consecutive points, so
        a fourth point on a three-tick run would add a return period that never existed; and
        a run's closing number must not depend on whether its last fill happened to need a
        bar's range.  Both would be silent, and the whole point of this file is that silent
        is the defect.
        """
        await self._land_deferred_fills()
        if not self._equity_curve:
            return
        self._update_position_marks()
        timestamp = self._equity_curve[-1][0]
        self._equity_curve[-1] = (timestamp, self._calculate_equity())

    def _on_fetch_window(self, envelope: Envelope) -> None:
        """
        Handle backtest.FetchWindow event (sync callback wrapper).

        Fetches bars from cache and emits data.WindowReady.
        Since EventLog callbacks are sync, we schedule the async work.
        """
        spawn_tracked_task(
            self._handle_fetch_window(envelope),
            logger=logger,
            context=f"greta.fetch_window run_id={self._run_id}",
            task_set=self._task_set,
        )

    async def _handle_fetch_window(self, envelope: Envelope) -> None:
        """
        Handle backtest.FetchWindow event.

        Fetches bars from cache and emits data.WindowReady.
        """
        from dateutil.parser import isoparse

        payload = envelope.payload
        symbol = payload.get("symbol")
        lookback = payload.get("lookback", 10)
        as_of_str = payload.get("as_of")

        if not symbol:
            return

        # Get bars from cache
        bars: list[Bar] = []
        if symbol in self._bar_cache:
            symbol_bars = self._bar_cache[symbol]

            # Sort by timestamp and get last N bars up to as_of
            if as_of_str:
                as_of = isoparse(as_of_str)
                # A bar's timestamp is its OPEN (ClockTick.ts, clock/base.py:29), so the
                # bar that starts at `as_of` is still forming on this tick: its high, low
                # and volume are not knowable yet.  Strictly-before is the whole
                # difference between an honest window and F-3's one-bar lookahead.
                available_bars = sorted(
                    [b for b in symbol_bars.values() if b.timestamp < as_of],
                    key=lambda b: b.timestamp,
                )
            else:
                # F-19 backstop: without as_of there is no honest cut to make, and the
                # whole cache hands the strategy bars from after the current tick.  The
                # real fix is at the source — StrategyRunner stamps the current tick's
                # ts onto every FetchWindow it emits, including the on_data path.  This
                # raise only stops a future caller from rediscovering F-19; F-24 keeps it
                # invisible to the run, so it must not be relied on as the fix.
                raise ValueError(
                    f"backtest.FetchWindow for run {self._run_id} has no 'as_of'; "
                    "refusing to answer with the whole bar cache (F-19)"
                )

            # Take last N bars
            bars = available_bars[-lookback:] if len(available_bars) >= lookback else available_bars

        # Emit data.WindowReady
        window_ready = Envelope(
            type="data.WindowReady",
            payload={
                "symbol": symbol,
                "bars": [
                    {
                        "timestamp": b.timestamp.isoformat(),
                        "open": str(b.open),
                        "high": str(b.high),
                        "low": str(b.low),
                        "close": str(b.close),
                        "volume": str(b.volume),
                    }
                    for b in bars
                ],
                "lookback": lookback,
            },
            run_id=self._run_id,
            producer="greta.service",
            corr_id=envelope.corr_id,
            causation_id=envelope.id,
        )
        await self._event_log.append(window_ready)

    def _on_place_order(self, envelope: Envelope) -> None:
        """
        Handle backtest.PlaceOrder event (sync callback wrapper).

        The queue write happens here, synchronously; only the orders.Placed emission is
        scheduled.  P2-1 review, 2026-11-29.

        Event-log callbacks are invoked inline and in append order (InMemoryEventLog.append
        awaits every subscriber before returning, and the subscriber is what re-emits the routed
        backtest.PlaceOrder), so writing the queue here is what makes _pending_orders insertion
        order equal "the order the platform received the orders in".  That equality is the whole
        content of the FIFO rule the cash reservation and the fill walk depend on
        (_process_pending_orders).

        The write used to live inside the spawned task, which made queue order a property of
        task scheduling rather than of the event log.  Not hypothetical: gdet_leg2's seam control
        awaits a random 0-4 ms at the top of the async handler and the run then refuses the
        *other* order — scratch/d0-baseline-20261128/p2b-gdet/control_leg2_seam_memory.log,
        "first difference: fills[0].qty: run_1='3' vs run_2='2'".

        Scope of that equality, stated narrowly because that is all that was proven (P2-1
        review round 3, 2026-11-29): it holds for orders appended **from one strategy
        callback**, which is exactly what leg 2 measures — one tick, one action list.  Two
        concurrently running ``on_data`` tasks (a multi-symbol strategy, where each
        ``data.WindowReady`` spawns its own task) still race to append, and a same-tick cash
        refusal under that shape would follow scheduling again; that path is **not** covered
        here and is numbered **F-38**, whose red-first check is a multi-symbol seam control.
        Delivery order over pooled Postgres is likewise unmeasured — both G-DET legs run the
        no-pool setup at ``app.py:88``.

        So: keep this method free of any await before _queue_intent.  Adding one reintroduces
        the failure mode, and the same-tick cash refusal would then depend on which task the
        loop happened to start first.  What may still interleave is the orders.Placed emission
        below — true before this change too, and it decides nothing about fills, cash or equity.
        """
        try:
            intent = self._intent_from_payload(envelope)
        except (KeyError, ValueError) as exc:
            # Pre-existing, and F-24's shape: an order used to vanish with no trace at all.
            # A log line is the minimum that keeps "the strategy placed an order and nothing
            # happened" debuggable.  A visible rejection event is still open (F-39/P2-4).
            logger.error(
                "run_id=%s: dropping a malformed PlaceOrder payload, no order was queued: %s",
                self._run_id,
                exc,
            )
            return

        order_id = self._queue_intent(intent)

        spawn_tracked_task(
            self._emit_placed(order_id, intent),
            logger=logger,
            context=f"greta.place_order run_id={self._run_id}",
            task_set=self._task_set,
        )

    def _intent_from_payload(self, envelope: Envelope) -> OrderIntent:
        """Convert a routed order payload into an OrderIntent.

        Raises:
            KeyError: payload is missing side / order_type / qty /
                client_order_id (S1 removed the invented fallback)
            ValueError: a field is not a known enum value or not a number
        """
        payload = envelope.payload
        side = OrderSide(payload["side"])
        order_type = OrderType(payload["order_type"])
        qty = Decimal(str(payload["qty"]))

        limit_price = payload.get("limit_price")
        stop_price = payload.get("stop_price")

        return OrderIntent(
            run_id=envelope.run_id or self._run_id,
            # No invented fallback: a producer that omits the key is dropped and
            # logged below, the same way the live door handles it.  The uuid4 here
            # is what kept F-1 invisible in the backtest.
            client_order_id=payload["client_order_id"],
            symbol=payload.get("symbol", ""),
            side=side,
            order_type=order_type,
            qty=qty,
            limit_price=Decimal(str(limit_price)) if limit_price is not None else None,
            stop_price=Decimal(str(stop_price)) if stop_price is not None else None,
            time_in_force=TimeInForce(payload.get("time_in_force", TimeInForce.DAY.value)),
        )

    def _queue_intent(self, intent: OrderIntent) -> str:
        """Append an intent to the pending queue.  Synchronous by contract, see _on_place_order.

        The uuid4 here is why the fill/projection id is not stable across runs (F-23); it is a
        fresh value per order, never a factor in which order sorts first.
        """
        order_id = str(uuid4())
        self._pending_orders[order_id] = intent
        return order_id

    async def _emit_placed(self, order_id: str, intent: OrderIntent) -> None:
        """Emit orders.Placed for a queued order."""
        await self._emit_event(
            "orders.Placed",
            {
                "order_id": order_id,
                "client_order_id": intent.client_order_id,
                "symbol": intent.symbol,
                "side": intent.side.value,
                "order_type": intent.order_type.value,
                "qty": str(intent.qty),
                "status": OrderStatus.ACCEPTED.value,
            },
        )

    def get_result(self) -> BacktestResult:
        """
        Get the backtest result after completion.

        Returns:
            BacktestResult with stats, fills, and equity curve
        """
        stats = self._calculate_stats()

        return BacktestResult(
            run_id=self._run_id,
            start_time=self._start or datetime.now(),
            end_time=self._end or datetime.now(),
            timeframe=self._timeframe,
            symbols=self._symbols,
            stats=stats,
            final_equity=self._calculate_equity(),
            equity_curve=self._equity_curve.copy(),
            fills=self._fills.copy(),
            total_bars_processed=len(self._equity_curve),
        )

    # =========================================================================
    # Order Management
    # =========================================================================

    async def place_order(self, intent: OrderIntent) -> None:
        """
        Submit an order for simulation.

        Orders are queued and filled on the next advance_to() call.

        Same two steps as the event path — _queue_intent then _emit_placed — kept as the direct
        entry point for tests and callers that hold an OrderIntent already.  Callers that go
        through the event log do NOT come here: the queue write must stay in the inline callback
        (_on_place_order), or queue order becomes task-scheduling order again.

        Args:
            intent: Order intent from strategy
        """
        order_id = self._queue_intent(intent)
        await self._emit_placed(order_id, intent)

    async def _process_pending_orders(self, _timestamp: datetime) -> None:
        """Decide every pending order against the current bar.

        **Processing order is queue order — FIFO.**  ``_pending_orders`` is a plain dict
        (declared at the top of this class, written by :meth:`place_order`, walked here) and
        dicts iterate in insertion order.  This file depends on that as a rule, not as an
        implementation detail, because cash is finite: when two orders compete for it, the
        order queued *first* is the one that fills and the later one is refused.  A test that
        wants to pin *which* order a run refuses therefore queues them in a known order and
        says so (``tests/unit/greta/test_fill_visibility.py::TestCashReservationAndFIFO``).
        Swapping this walk for a set, or rebuilding the dict in a different order, silently
        changes which order a run turns down.

        Each decided fill then takes one of three paths (D-12):

        * refused — a buy whose cost exceeds spendable cash;
        * deferred — the decision consumed ``high``/``low``/``close``, so nothing becomes
          visible until the next tick; its cash is reserved **now**;
        * immediate — the decision consumed only the bar's open, so the strategy sees it on
          this tick, as it always has.

        If a cancel path is ever added here: a cancel arriving for an order that already
        reached the deferred state must be **refused**, naming the decision it arrived after.
        Accepting it silently would drop a fill whose cash is already committed — the same
        defect family as a config key that is stored and ignored.
        """
        finished_order_ids: list[str] = []

        for order_id, intent in self._pending_orders.items():
            # Get current bar for the symbol
            bar = self._current_bars.get(intent.symbol)
            if not bar:
                continue

            # Try to simulate fill
            fill = self._fill_simulator.simulate_fill(
                intent, bar, self._fill_config, bar_index=self._bar_index
            )

            if fill is None:
                continue

            # Cash rule, checked at decision time against spendable cash: `_cash` minus what
            # deferred fills have already committed.  `_apply_fill` subtracts unconditionally,
            # so without this a run reports negative cash and an equity curve built on it.
            required = self._required_cash(fill)
            available = self._cash - self._reserved_cash
            if required > available:
                await self._reject_order(order_id, intent, fill, required, available)
                finished_order_ids.append(order_id)
                continue

            if fill_consumes_bar_range(intent, self._fill_config):
                # Decided, not knowable: the order stays visible as pending, and nothing
                # else appears until `_land_deferred_fills` runs.
                self._deferred_fills.append(
                    _DeferredFill(
                        order_id=order_id,
                        intent=intent,
                        fill=fill,
                        reserved_cash=required,
                    )
                )
                self._reserved_cash += required
                self._decided_orders[order_id] = intent
                finished_order_ids.append(order_id)
                continue

            # Record fill
            self._fills.append(fill)
            finished_order_ids.append(order_id)

            # Update position
            self._apply_fill(fill)

            # Emit orders.Filled event
            await self._emit_filled(fill, order_id)

        for order_id in finished_order_ids:
            del self._pending_orders[order_id]

    async def _land_deferred_fills(self) -> None:
        """Make every deferred fill visible at once: fills, position, cash, ``orders.Filled``.

        Runs at the top of :meth:`advance_to`, before any new decision, so the strategy's
        turn sees a state that is late by a bar for range-derived fills and never partial:
        there is no tick at which a deferred fill shows up in one of those four and not the
        others.

        The fill keeps the ``timestamp``/``bar_index`` of the bar that *produced* it: the
        trade happened on that bar, and the FIFO lot matching in :meth:`_compute_trade_stats`
        sorts on those fields, so re-stamping them to the announcement tick would reorder the
        round trips the equity curve is built from.
        """
        if not self._deferred_fills:
            return

        landing = self._deferred_fills
        self._deferred_fills = []

        for deferred in landing:
            # Release the reservation in the same step that spends it, so spendable cash is
            # never counted twice and `_reserved_cash` returns to zero between ticks.
            self._reserved_cash -= deferred.reserved_cash
            self._fills.append(deferred.fill)
            self._apply_fill(deferred.fill)
            self._decided_orders.pop(deferred.order_id, None)
            await self._emit_filled(deferred.fill, deferred.order_id)

    @staticmethod
    def _required_cash(fill: SimulatedFill) -> Decimal:
        """Cash a fill takes: notional plus commission for a buy, nothing for a sell.

        A sell *frees* cash, and nothing in this simulation is constrained by a position —
        there is no short-selling or buy-to-cover check to feed — so reserving a position
        delta for it would be a ledger entry nothing reads.  The day such a check is added,
        the sell's position delta has to be reserved here for the same reason a buy's cash is.
        """
        if fill.side != OrderSide.BUY:
            return Decimal("0")
        return fill.qty * fill.fill_price + fill.commission

    async def _reject_order(
        self,
        order_id: str,
        intent: OrderIntent,
        fill: SimulatedFill,
        required: Decimal,
        available: Decimal,
    ) -> None:
        """Refuse an order that cannot be paid for, and say why on the event log.

        The reason quotes the numbers rather than asserting "insufficient funds", because the
        point of refusing is to make the run's arithmetic inspectable: the reservation is
        what makes ``available`` smaller than ``_cash``, and a reader has to be able to see
        that it did.
        """
        reason = (
            f"insufficient cash: {fill.side.value} {fill.qty} {fill.symbol} at "
            f"{fill.fill_price} costs {required}, spendable is {available} "
            f"(cash {self._cash} minus {self._reserved_cash} reserved by fills already "
            "decided this tick)"
        )
        logger.warning("run %s refused order %s: %s", self._run_id, order_id, reason)
        await self._emit_event(
            "orders.Rejected",
            {
                "order_id": order_id,
                "client_order_id": intent.client_order_id,
                "symbol": intent.symbol,
                "side": intent.side.value,
                "qty": str(intent.qty),
                "status": OrderStatus.REJECTED.value,
                "reason": reason,
            },
        )

    async def _emit_filled(self, fill: SimulatedFill, order_id: str) -> None:
        """Emit the ``orders.Filled`` event for a fill that has become visible."""
        await self._emit_event(
            "orders.Filled",
            {
                "order_id": order_id,
                "client_order_id": fill.client_order_id,
                "symbol": fill.symbol,
                "side": fill.side.value,
                "qty": str(fill.qty),
                "fill_price": str(fill.fill_price),
                "commission": str(fill.commission),
            },
        )

    # =========================================================================
    # Position Helpers
    # =========================================================================

    @staticmethod
    def _is_adding_to_position(old_qty: Decimal, qty_change: Decimal) -> bool:
        """
        Check if a trade adds to an existing position (same direction).

        Both quantities have the same sign means we're adding:
        - Long position (old_qty > 0) + buy (qty_change > 0) = adding
        - Short position (old_qty < 0) + sell (qty_change < 0) = adding
        """
        return old_qty * qty_change > 0

    @staticmethod
    def _is_position_reversal(old_qty: Decimal, new_qty: Decimal) -> bool:
        """
        Check if a trade reverses the position direction.

        Signs differ means we crossed zero:
        - Long→Short: old_qty > 0, new_qty < 0
        - Short→Long: old_qty < 0, new_qty > 0

        Note:
            Caller must handle new_qty == 0 (position closed) before calling.
            When new_qty is zero, old_qty * new_qty == 0, returning False.
        """
        return old_qty * new_qty < 0

    def _apply_fill(self, fill: SimulatedFill) -> None:
        """Apply a fill to update positions and cash."""
        symbol = fill.symbol
        is_buy = fill.side == OrderSide.BUY
        qty_change = fill.qty if is_buy else -fill.qty
        notional = fill.qty * fill.fill_price

        # Update cash
        if is_buy:
            self._cash -= notional + fill.commission
        else:
            self._cash += notional - fill.commission

        # Update or create position
        if symbol in self._positions:
            pos = self._positions[symbol]
            old_qty = pos.qty
            new_qty = old_qty + qty_change

            if new_qty == Decimal("0"):
                # Position closed
                del self._positions[symbol]
            else:
                # Update position with appropriate entry price handling
                if self._is_adding_to_position(old_qty, qty_change):
                    # Adding to existing position - weighted average entry price
                    total_cost = pos.avg_entry_price * abs(old_qty) + fill.fill_price * fill.qty
                    pos.avg_entry_price = total_cost / abs(new_qty)
                elif self._is_position_reversal(old_qty, new_qty):
                    # Position reversed (long→short or short→long)
                    # The "excess" quantity forms new position at fill price
                    pos.avg_entry_price = fill.fill_price
                # else: Reducing position (partial close) - avg_entry_price unchanged

                pos.qty = new_qty
                pos.market_value = new_qty * fill.fill_price
        else:
            # New position
            self._positions[symbol] = SimulatedPosition(
                symbol=symbol,
                qty=qty_change,
                avg_entry_price=fill.fill_price,
                market_value=qty_change * fill.fill_price,
                unrealized_pnl=Decimal("0"),
                realized_pnl=Decimal("0"),
            )

    # =========================================================================
    # Position & Equity Tracking
    # =========================================================================

    def _update_position_marks(self) -> None:
        """Update all position market values with current prices.

        The mark is the current bar's **open**, not its close: a bar's timestamp is its
        open, so ``bar.open`` is the price that exists on the tick being simulated, while
        ``bar.close`` is a number that only exists one bar later.  Marking with the close
        put that phantom jump into the equity curve, drawdown and Sharpe, and it marked a
        position bought at this bar's open below its own fill price whenever the bar
        gapped down.  With the open, mark and fill share one price on the entry tick.
        """
        for symbol, pos in self._positions.items():
            bar = self._current_bars.get(symbol)
            if bar:
                pos.update_mark(bar.open)

    def _calculate_equity(self) -> Decimal:
        """Calculate total equity (cash + positions)."""
        position_value = sum(pos.market_value for pos in self._positions.values())
        return self._cash + position_value

    def _record_equity(self, timestamp: datetime) -> None:
        """Record current equity to equity curve."""
        equity = self._calculate_equity()
        self._equity_curve.append((timestamp, equity))

    def _calculate_stats(self) -> BacktestStats:
        """Calculate backtest statistics from fills and equity curve."""
        stats = BacktestStats()

        if not self._equity_curve:
            return stats

        # Basic stats
        stats.total_trades = len(self._fills)
        stats.total_bars = len(self._equity_curve)

        # Calculate return
        initial = self._initial_cash
        final = self._calculate_equity()
        stats.total_return = final - initial
        if initial > 0:
            stats.total_return_pct = (stats.total_return / initial) * 100

        # Calculate total costs
        stats.total_commission = sum((f.commission for f in self._fills), Decimal("0"))
        stats.total_slippage = sum((f.slippage for f in self._fills), Decimal("0"))

        # Win/loss analysis from round-trip trades
        self._compute_trade_stats(stats)

        # Risk metrics from equity curve
        self._compute_risk_metrics(stats)

        return stats

    def _compute_trade_stats(self, stats: BacktestStats) -> None:
        """Compute win/loss stats from fills using FIFO lot matching."""
        # Group by symbol and process fills chronologically with FIFO matching.
        # This handles same-side sequences and partial fills correctly.
        from collections import defaultdict, deque

        symbol_fills: dict[str, list[SimulatedFill]] = defaultdict(list)
        for fill in self._fills:
            symbol_fills[fill.symbol].append(fill)

        gross_profit = Decimal("0")
        gross_loss = Decimal("0")
        wins: list[Decimal] = []
        losses: list[Decimal] = []

        for fills in symbol_fills.values():
            ordered_fills = sorted(fills, key=lambda f: (f.timestamp, f.bar_index))

            # Each lot: (remaining_qty, entry_price, entry_commission_per_unit)
            # Use deque for O(1) FIFO pops from the left during lot matching.
            long_lots: deque[tuple[Decimal, Decimal, Decimal]] = deque()
            short_lots: deque[tuple[Decimal, Decimal, Decimal]] = deque()

            for fill in ordered_fills:
                if fill.qty <= Decimal("0"):
                    continue

                remaining = fill.qty
                fill_commission_per_unit = fill.commission / fill.qty

                if fill.side == OrderSide.BUY:
                    # Close open shorts first
                    while remaining > Decimal("0") and short_lots:
                        lot_qty, lot_price, lot_commission_per_unit = short_lots.popleft()
                        matched_qty = min(remaining, lot_qty)

                        # Short entry pnl: sell high, buy low
                        pnl = (lot_price - fill.fill_price) * matched_qty
                        pnl -= (lot_commission_per_unit + fill_commission_per_unit) * matched_qty

                        if pnl > Decimal("0"):
                            stats.winning_trades += 1
                            gross_profit += pnl
                            wins.append(pnl)
                        elif pnl < Decimal("0"):
                            stats.losing_trades += 1
                            gross_loss += abs(pnl)
                            losses.append(pnl)

                        remaining -= matched_qty
                        lot_qty -= matched_qty
                        if lot_qty > Decimal("0"):
                            short_lots.appendleft((lot_qty, lot_price, lot_commission_per_unit))

                    # Any unmatched buy opens/extends long
                    if remaining > Decimal("0"):
                        long_lots.append((remaining, fill.fill_price, fill_commission_per_unit))
                else:
                    # Close open longs first
                    while remaining > Decimal("0") and long_lots:
                        lot_qty, lot_price, lot_commission_per_unit = long_lots.popleft()
                        matched_qty = min(remaining, lot_qty)

                        # Long entry pnl: buy low, sell high
                        pnl = (fill.fill_price - lot_price) * matched_qty
                        pnl -= (lot_commission_per_unit + fill_commission_per_unit) * matched_qty

                        if pnl > Decimal("0"):
                            stats.winning_trades += 1
                            gross_profit += pnl
                            wins.append(pnl)
                        elif pnl < Decimal("0"):
                            stats.losing_trades += 1
                            gross_loss += abs(pnl)
                            losses.append(pnl)

                        remaining -= matched_qty
                        lot_qty -= matched_qty
                        if lot_qty > Decimal("0"):
                            long_lots.appendleft((lot_qty, lot_price, lot_commission_per_unit))

                    # Any unmatched sell opens/extends short
                    if remaining > Decimal("0"):
                        short_lots.append((remaining, fill.fill_price, fill_commission_per_unit))

        total_round_trips = stats.winning_trades + stats.losing_trades
        if total_round_trips > 0:
            stats.win_rate = (Decimal(stats.winning_trades) / Decimal(total_round_trips)) * 100

        if wins:
            stats.avg_win = gross_profit / Decimal(len(wins))
        if losses:
            stats.avg_loss = gross_loss / Decimal(len(losses))

        if gross_loss > Decimal("0"):
            stats.profit_factor = gross_profit / gross_loss

    def _compute_risk_metrics(self, stats: BacktestStats) -> None:
        """Compute non-annualized Sharpe/Sortino and max drawdown from equity curve.

        Sharpe and Sortino are intentionally computed on per-period returns from
        the in-sample equity curve. They are not annualized and should be
        interpreted only relative to runs with the same sampling cadence.
        """
        if len(self._equity_curve) < 2:
            return

        # Period returns from equity curve
        returns: list[Decimal] = []
        for i in range(1, len(self._equity_curve)):
            prev_equity = self._equity_curve[i - 1][1]
            curr_equity = self._equity_curve[i][1]
            if prev_equity != Decimal("0"):
                ret = (curr_equity - prev_equity) / abs(prev_equity)
                returns.append(ret)

        if not returns:
            return

        # Mean and std of returns
        n = Decimal(len(returns))
        mean_return = sum(returns) / n

        variance = sum((r - mean_return) ** 2 for r in returns) / n
        std_return = (
            variance.sqrt()
            if hasattr(variance, "sqrt")
            else Decimal(str(variance ** Decimal("0.5")))
        )

        # Sharpe ratio on per-period returns (risk-free rate assumed zero).
        # NOTE: This value is intentionally non-annualized.
        if std_return > Decimal("0"):
            stats.sharpe_ratio = mean_return / std_return

        # Sortino ratio on per-period returns (downside deviation only).
        # NOTE: This value is intentionally non-annualized.
        downside_returns = [r for r in returns if r < Decimal("0")]
        if downside_returns:
            downside_variance = sum(r**2 for r in downside_returns) / Decimal(len(downside_returns))
            downside_std = Decimal(str(downside_variance ** Decimal("0.5")))
            if downside_std > Decimal("0"):
                stats.sortino_ratio = mean_return / downside_std

        # Max drawdown from equity curve
        peak = self._equity_curve[0][1]
        max_dd = Decimal("0")

        for _, equity in self._equity_curve:
            if equity > peak:
                peak = equity
            dd = equity - peak  # negative when below peak
            if dd < max_dd:
                max_dd = dd

        stats.max_drawdown = max_dd
        if peak > Decimal("0"):
            stats.max_drawdown_pct = (max_dd / peak) * 100

    # =========================================================================
    # Event Emission
    # =========================================================================

    async def _emit_event(self, event_type: str, payload: dict) -> None:
        """Emit an event to the event log."""
        envelope = Envelope(
            type=event_type,
            producer="greta.service",
            payload=payload,
            run_id=self._run_id,
        )
        await self._event_log.append(envelope)
