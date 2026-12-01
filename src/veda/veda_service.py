"""
VedaService - Live Trading Service

Main entry point for Veda module. Orchestrates:
- OrderManager for order lifecycle
- OrderRepository for persistence
- Per-run exit: cancel this run's orders, close this run's positions (D-21)
- EventLog for event emission
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config import WeaverConfig
from src.events.log import EventLog
from src.events.protocol import Envelope
from src.events.types import OrderEvents
from src.veda.interfaces import ExchangeAdapter
from src.veda.models import (
    AccountInfo,
    Fill,
    OrderIntent,
    OrderSide,
    OrderState,
    OrderStatus,
    OrderType,
    Position,
    PositionCloseRequest,
    RunFlatten,
    TimeInForce,
)
from src.veda.order_manager import OrderManager
from src.veda.persistence import OrderRepository
from src.walle.models import FillRecord
from src.walle.repositories.fill_repository import FillRepository

# A venue close this run asked for is marked in ``client_order_id``, not by an invented order type:
# ``veda_order_to_order_state`` runs every stored row through ``OrderType(...)`` on read, and ``OrderType``
# has four values. ``fl-`` plus a uuid4 hex is 35 characters, inside the ``String(36)`` column — a longer
# prefix would be the kind of truncation that turns a marker into a guess.
_CLOSE_PREFIX = "fl-"
# Close requests that did not happen, and so do not reduce what the run may still ask to close.
_CLOSE_DID_NOT_HAPPEN = frozenset(
    {OrderStatus.REJECTED, OrderStatus.CANCELLED, OrderStatus.EXPIRED}
)

logger = logging.getLogger(__name__)

# An order the venue can still fill.  A stop that leaves one of these alive leaves a run able to open a
# position nobody manages, so a stopped run's own working orders come down even though nothing is closed.
_WORKING_ORDER_STATUSES = frozenset(
    {
        OrderStatus.PENDING,
        OrderStatus.SUBMITTING,
        OrderStatus.SUBMITTED,
        OrderStatus.ACCEPTED,
        OrderStatus.PARTIALLY_FILLED,
    }
)


class VedaService:
    """
    Main Veda service - entry point for live trading.

    Orchestrates:
    - OrderManager for order lifecycle
    - OrderRepository for persistence
    - per-run exit: this run's own cancels and closes (D-21)
    - EventLog for event emission

    Usage:
        adapter = create_alpaca_adapter(config.alpaca.get_credentials("paper"))
        repository = OrderRepository(session_factory)
        service = VedaService(adapter, event_log, repository, config)

        # Place order (persists + emits event)
        state = await service.place_order(intent)
    """

    def __init__(
        self,
        adapter: ExchangeAdapter,
        event_log: EventLog,
        repository: OrderRepository,
        config: WeaverConfig,
        fill_repository: FillRepository | None = None,
    ) -> None:
        """
        Initialize VedaService.

        Args:
            adapter: Exchange adapter (AlpacaAdapter or MockExchangeAdapter)
            event_log: EventLog for emitting order events
            repository: OrderRepository for persistence
            config: Application configuration
            fill_repository: Optional FillRepository for fill audit trail (N-03)
        """
        self._adapter = adapter
        self._event_log = event_log
        self._repository = repository
        self._config = config
        self._fill_repository = fill_repository

        # Internal components
        self._order_manager = OrderManager(adapter)

    # =========================================================================
    # Connection Management
    # =========================================================================

    async def connect(self) -> None:
        """
        Connect to the exchange.

        Delegates to the adapter's connect() method.
        """
        await self._adapter.connect()

    async def disconnect(self) -> None:
        """
        Disconnect from the exchange.

        Delegates to the adapter's disconnect() method.
        """
        await self._adapter.disconnect()

    @property
    def is_connected(self) -> bool:
        """Check if connected to the exchange."""
        return self._adapter.is_connected

    # =========================================================================
    # Order Operations
    # =========================================================================

    async def place_order(self, intent: OrderIntent) -> OrderState:
        """
        Place an order with full persistence and event emission.

        This is the main entry point for order placement:
        1. Submit via OrderManager (includes idempotency check)
        2. Persist to database via OrderRepository (only for new orders)
        3. Emit orders.Created or orders.Rejected event (only for new orders)

        Args:
            intent: The order intent

        Returns:
            OrderState tracking the order
        """
        # Check if order already exists (idempotency)
        # This is an O(1) in-memory lookup, not a DB call.
        # OrderManager also has its own idempotency check, but checking here
        # allows us to skip persistence and event emission for duplicates.
        existing = self._order_manager.get_order(intent.client_order_id)
        if existing is not None:
            return existing

        # 1. Submit order to exchange
        state = await self._order_manager.submit_order(intent)

        # 2. Persist to database
        await self._repository.save(state)

        # 3. Emit event
        event_type = "orders.Rejected" if state.status == OrderStatus.REJECTED else "orders.Created"
        await self._emit_order_event(event_type, state)

        return state

    async def cancel_order(self, client_order_id: str) -> bool:
        """
        Cancel an order.

        Args:
            client_order_id: The client order ID

        Returns:
            True if cancelled successfully
        """
        # Get current state
        state = self._order_manager.get_order(client_order_id)
        if state is None:
            return False

        # Cancel via OrderManager
        success = await self._order_manager.cancel_order(client_order_id)

        if success:
            # Update persisted state
            updated_state = self._order_manager.get_order(client_order_id)
            if updated_state:
                await self._repository.save(updated_state)
                await self._emit_order_event("orders.Cancelled", updated_state)

        return success

    async def get_order(self, client_order_id: str) -> OrderState | None:
        """
        Get order by client order ID.

        Checks local state first, falls back to repository.

        Args:
            client_order_id: The client order ID

        Returns:
            OrderState if found
        """
        # Check local state first (faster)
        state = self._order_manager.get_order(client_order_id)
        if state is not None:
            return await self._hydrate_fills(state)

        # Fall back to repository
        state = await self._repository.get_by_client_order_id(client_order_id)
        if state is None:
            return None
        return await self._hydrate_fills(state)

    async def sync_order(self, client_order_id: str) -> OrderState | None:
        """
        Sync order status from exchange.

        Fetches current status from the exchange adapter, updates
        local state and persists changes.

        Args:
            client_order_id: The client order ID

        Returns:
            Updated OrderState if found, None otherwise
        """
        state = await self.get_order(client_order_id)
        if state is None or state.exchange_order_id is None:
            return state

        exchange_order = await self._adapter.get_order(state.exchange_order_id)
        if exchange_order is None:
            return state

        updated = replace(
            state,
            status=exchange_order.status,
            filled_qty=exchange_order.filled_qty,
            filled_avg_price=exchange_order.filled_avg_price,
            filled_at=exchange_order.updated_at
            if exchange_order.status == OrderStatus.FILLED
            else state.filled_at,
        )

        # Update in-memory state
        self._order_manager.update_order(client_order_id, updated)

        # Persist
        await self._repository.save(updated)

        return updated

    async def list_orders(
        self,
        run_id: str | None = None,
        status: OrderStatus | None = None,
    ) -> list[OrderState]:
        """
        List orders, optionally filtered by run_id.

        Args:
            run_id: Optional run ID filter
            status: Optional status filter

        Returns:
            List of OrderState with persisted fills hydrated when fill_repository
            is configured.
        """
        if run_id:
            states = await self._repository.list_by_run_id(run_id, status=status)
        else:
            states = self._order_manager.list_orders()
            if status is not None:
                states = [state for state in states if state.status == status]

        hydrated: list[OrderState] = []
        for state in states:
            hydrated.append(await self._hydrate_fills(state))
        return hydrated

    # =========================================================================
    # Fill Operations (N-03)
    # =========================================================================

    async def record_fill(self, fill: FillRecord) -> None:
        """
        Persist a fill record for audit trail.

        No-op when fill_repository is not configured.

        Args:
            fill: FillRecord to persist
        """
        if self._fill_repository is not None:
            await self._fill_repository.save(fill)

    async def get_fills(self, order_id: str) -> list[FillRecord]:
        """
        Get fills for an order.

        Returns empty list when fill_repository is not configured.

        Args:
            order_id: The order identifier

        Returns:
            List of FillRecord
        """
        if self._fill_repository is not None:
            return await self._fill_repository.list_by_order(order_id)
        return []

    # =========================================================================
    # Position Operations
    # =========================================================================

    # =========================================================================
    # Account Operations
    # =========================================================================

    async def get_account(self) -> AccountInfo:
        """Get account information from exchange."""
        return await self._adapter.get_account()

    async def _record_close_request(
        self,
        run_id: str,
        symbol: str,
        side: OrderSide,
        qty: Decimal,
        venue_order_id: str,
    ) -> None:
        """Write the close down as the order it is, before anything else can ask for it again.

        Status stays ``SUBMITTED`` with nothing filled: the venue accepted a request, it has not reported a
        fill, and answering that with ``FILLED`` would be §6.1's forbidden shape — a money question settled
        with a number nobody gave. Finding out the truth is F-12's job.
        """
        now = datetime.now(UTC)
        await self._repository.save(
            OrderState(
                id=str(uuid4()),
                client_order_id=f"{_CLOSE_PREFIX}{uuid4().hex}",
                exchange_order_id=venue_order_id,
                run_id=run_id,
                symbol=symbol,
                side=side,
                # MARKET because a venue close executes at market; there is no close member of OrderType and
                # inventing one would fail the enum conversion on the row's first read.
                order_type=OrderType.MARKET,
                qty=qty,
                limit_price=None,
                stop_price=None,
                time_in_force=TimeInForce.GTC,
                status=OrderStatus.SUBMITTED,
                filled_qty=Decimal(0),
                filled_avg_price=None,
                created_at=now,
                submitted_at=now,
                filled_at=None,
                cancelled_at=None,
                reject_reason=None,
                error_code=None,
            )
        )

    async def get_exchange_positions(self) -> list[Position]:
        """Get the current open positions directly from the exchange.

        The venue is the only source of "what is open" (§6.1): the local ``PositionTracker`` this used to
        sit beside was never fed by the live path, and it is deleted rather than repaired (D-21).
        """
        return await self._adapter.get_positions()

    # ==================================================================
    # Per-run exit (S3-b, D-21)
    # ==================================================================

    async def cancel_run_orders(self, run_id: str) -> int:
        """Cancel **this run's own** working orders.  Cancelling is not liquidating.

        Read from the persisted rows, not the in-memory book: an order this process no longer remembers still
        has to come down, and when it cannot be cancelled the log names it — a stopped run with a live
        limit order at the venue is the state this method exists to prevent.
        """
        cancelled = 0
        for state in await self._repository.list_by_run_id(run_id):
            if state.status not in _WORKING_ORDER_STATUSES:
                continue
            if await self.cancel_order(state.client_order_id):
                cancelled += 1
            else:
                logger.warning(
                    "run_id=%s: order %s (%s) is %s and was NOT cancelled — this process cannot reach it, "
                    "so it may still fill into a position nothing manages",
                    run_id,
                    state.client_order_id,
                    state.symbol,
                    state.status.value,
                )
        return cancelled

    async def flatten_run(self, run_id: str) -> RunFlatten:
        """Close what this run opened, at this run's own size, and touch nothing else (§6.1, D-21).

        Attribution is a derivation from rows that already exist — fills, joined to their order for the
        symbol because ``fills.symbol`` is nullable by this file's own note — not a holdings table, a
        ledger, or a tracker.  The venue closes it in one sized call.  Where the venue's position disagrees
        with this run's net in **side**, this refuses: ``ClosePositionRequest`` carries a quantity and no
        long/short selector, so "my share of an opposite-positioned symbol" cannot be expressed, and guessing
        would liquidate the other run.  That case is the owner's chosen human error (D-20), met with a loud
        refusal rather than a silent wrong number.
        """
        rows = await self._repository.list_by_run_id(run_id)
        symbols_by_order = {state.id: state.symbol for state in rows}
        close_rows = [s for s in rows if s.client_order_id.startswith(_CLOSE_PREFIX)]
        close_order_ids = {s.id for s in close_rows}

        net: dict[str, Decimal] = {}
        if self._fill_repository is not None:
            for record in await self._fill_repository.list_by_run_id(run_id):
                # A fill belonging to one of this run's own close requests is that request's consequence,
                # counted in the subtraction below and never twice: it must not both open and close.
                if record.order_id in close_order_ids:
                    continue
                symbol = record.symbol or symbols_by_order.get(record.order_id)
                if symbol is None:
                    logger.warning(
                        "run_id=%s: fill %s carries no symbol on itself or on its order; skipping it "
                        "rather than guessing which symbol it belongs to",
                        run_id,
                        record.id,
                    )
                    continue
                signed = -record.quantity if record.side == OrderSide.SELL else record.quantity
                net[symbol] = net.get(symbol, Decimal(0)) + signed
        else:
            logger.warning(
                "run_id=%s: no fill repository configured — nothing to close, only cancellations",
                run_id,
            )

        # What this run already asked the venue to close is subtracted next. Working counts, not only
        # filled: the venue accepting a request and reporting a fill are two different moments, and a second
        # press inside that window must not take the next run's holding. That is the defect this subtraction
        # exists for — fills alone were never enough, because fills do not change when a close is requested.
        for state in close_rows:
            if state.status in _CLOSE_DID_NOT_HAPPEN:
                continue
            sign = Decimal(-1) if state.side is OrderSide.SELL else Decimal(1)
            net[state.symbol] = net.get(state.symbol, Decimal(0)) + sign * state.qty

        requested: list[PositionCloseRequest] = []
        refused: list[str] = []
        for symbol, qty in sorted(net.items()):
            if qty == 0:
                # A symbol this run traded can net to zero — it bought and sold, or it already asked to
                # close. Saying nothing would make the button look broken, and the honest sentence is that
                # there is nothing to ask, not a silence the caller has to interpret.
                message = (
                    f"{symbol}: this run's recorded exposure is 0, so nothing was asked of the venue — "
                    "a previous request or the run's own sells already account for it"
                )
                logger.info("run_id=%s: flatten found nothing to close — %s", run_id, message)
                refused.append(message)
                continue
            try:
                position = await self._adapter.get_position(symbol)
            except Exception as exc:  # noqa: BLE001 - the ask failed; report that, not the venue's answer
                # No explanation of why, because none was observed: the venue was asked and did not answer.
                # Before this, every failed ask arrived here as ``None`` and was rendered below as a
                # statement about what the venue holds.
                message = (
                    f"{symbol}: the venue could not be asked whether it holds a position "
                    f"({type(exc).__name__}) — nothing was closed"
                )
                logger.warning("run_id=%s: flatten could not ask the venue — %s", run_id, message)
                refused.append(message)
                continue
            if position is None:
                message = (
                    f"{symbol}: this run is holding {qty} but the venue reports no position in it — "
                    "nothing to close, and nothing was closed"
                )
                logger.warning("run_id=%s: flatten refused — %s", run_id, message)
                refused.append(message)
                continue
            if (qty > 0) != (position.qty > 0):
                message = (
                    f"{symbol}: this run is holding {qty} while the account's position is "
                    f"{position.qty} — the venue cannot close a quantity and a direction together, so "
                    "closing here would liquidate a run that was not asked about"
                )
                logger.warning("run_id=%s: flatten refused — %s", run_id, message)
                refused.append(message)
                continue
            size = abs(qty)
            side = OrderSide.SELL if qty > 0 else OrderSide.BUY
            venue_order_id = await self._adapter.close_position(symbol, size)
            # Written before anything else can ask: a close that lives only in the venue's memory is a close
            # that the next press cannot see.
            await self._record_close_request(run_id, symbol, side, size, venue_order_id)
            requested.append(PositionCloseRequest(symbol=symbol, qty=size))
            logger.info(
                "run_id=%s: close requested for %s %s at the venue (venue order %s); fill not yet reported",
                run_id,
                size,
                symbol,
                venue_order_id,
            )

        cancelled = await self.cancel_run_orders(run_id)
        if cancelled:
            logger.info("run_id=%s: %d working order(s) cancelled", run_id, cancelled)
        return RunFlatten(run_id=run_id, close_requests=requested, refused=refused)

    async def reconcile_run_fills_once(self, run_id: str, after: datetime) -> datetime:
        """Persist new broker fills for a run and emit corresponding order events."""
        if self._fill_repository is None:
            return after

        orders = await self._repository.list_by_run_id(run_id)
        orders_by_exchange_id = {
            state.exchange_order_id: state
            for state in orders
            if state.exchange_order_id is not None
        }
        if not orders_by_exchange_id:
            return after

        overlap_after = after - timedelta(seconds=2)
        activities = await self._adapter.list_trade_activities(after=overlap_after)
        next_after = after
        existing_fill_ids_by_order: dict[str, set[str]] = {}

        for activity in activities:
            next_after = max(next_after, activity.transaction_time)
            state = orders_by_exchange_id.get(activity.order_id)
            if state is None:
                continue

            existing_ids = existing_fill_ids_by_order.get(state.id)
            if existing_ids is None:
                persisted_fills = await self._fill_repository.list_by_order(state.id)
                existing_ids = {record.exchange_fill_id or record.id for record in persisted_fills}
                existing_fill_ids_by_order[state.id] = existing_ids

            if activity.activity_id in existing_ids:
                continue

            fill_record = FillRecord(
                id=activity.activity_id,
                order_id=state.id,
                price=activity.price,
                quantity=activity.qty,
                side=activity.side.value,
                filled_at=activity.transaction_time,
                exchange_fill_id=activity.activity_id,
                commission=None,
                symbol=activity.symbol,
            )
            await self._fill_repository.save(fill_record)
            existing_ids.add(activity.activity_id)

            synced_state = await self.sync_order(state.client_order_id)
            event_state = synced_state or state
            event_type = (
                OrderEvents.PARTIALLY_FILLED
                if activity.activity_type == "partial_fill"
                else OrderEvents.FILLED
            )
            await self._emit_order_event(event_type, event_state)

        return next_after

    # =========================================================================
    # Event Handling (for GLaDOS routing)
    # =========================================================================

    async def handle_place_order(self, envelope: Envelope) -> None:
        """
        Handle live.PlaceOrder event.

        Extracts OrderIntent from payload and delegates to place_order.
        """
        payload = envelope.payload
        run_id = envelope.run_id
        client_order_id = payload.get("client_order_id")
        if not run_id or not client_order_id:
            # A producer that forgets either key must be loud, not swallowed: the
            # event log eats whatever raises from here (src/events/log.py:391-410).
            logger.error(
                "run_id=%s: dropping a PlaceRequest missing run_id or "
                "client_order_id; no order was queued",
                run_id,
            )
            return
        intent = OrderIntent(
            # run_id comes off the envelope, which already carries it and preserves it
            # across the routing hop (src/glados/services/domain_router.py:92).  A copy
            # in the payload is a second place for that fact to drift.
            run_id=run_id,
            client_order_id=client_order_id,
            symbol=payload["symbol"],
            side=OrderSide(payload["side"]),
            order_type=OrderType(payload["order_type"]),
            qty=Decimal(str(payload["qty"])),
            limit_price=Decimal(str(payload["limit_price"]))
            if payload.get("limit_price")
            else None,
            stop_price=Decimal(str(payload["stop_price"])) if payload.get("stop_price") else None,
            time_in_force=TimeInForce(payload.get("time_in_force", "gtc")),
            # Crypto is what a run may trade (D-14) and GTC is what the paper lane
            # proves works for it (tests/integration/veda/test_alpaca_paper.py:113,139,
            # 168,194); "day" was never measured against a crypto symbol here.
        )
        await self.place_order(intent)

    async def handle_cancel_order(self, envelope: Envelope) -> None:
        """Handle live.CancelOrder event."""
        client_order_id = envelope.payload["client_order_id"]
        await self.cancel_order(client_order_id)

    # =========================================================================
    # Internal Helpers
    # =========================================================================

    async def _emit_order_event(self, event_type: str, state: OrderState) -> None:
        """Emit an order event to the event log."""
        envelope = Envelope(
            type=event_type,
            producer="veda",
            run_id=state.run_id,
            payload={
                "order_id": state.id,
                "client_order_id": state.client_order_id,
                "exchange_order_id": state.exchange_order_id,
                "symbol": state.symbol,
                "side": state.side.value,
                "order_type": state.order_type.value,
                "qty": str(state.qty),
                "status": state.status.value,
                "filled_qty": str(state.filled_qty),
                "filled_avg_price": str(state.filled_avg_price) if state.filled_avg_price else None,
                "reject_reason": state.reject_reason,
            },
        )
        await self._event_log.append(envelope)

    async def _hydrate_fills(self, state: OrderState) -> OrderState:
        """
        Attach persisted fill history to an OrderState.

        N-03: Ensures repository round-trip includes order fills.

        Canonical lookup key is Veda internal order ID (state.id), not
        client_order_id.

        Note: Historical fills may have NULL commission/symbol until M14 data
        is backfilled via reconciliation.
        """
        if self._fill_repository is None:
            return state

        fill_records = await self._fill_repository.list_by_order(state.id)
        fills = [
            Fill(
                id=record.id,
                order_id=record.order_id,
                qty=record.quantity,
                price=record.price,
                commission=record.commission if record.commission is not None else Decimal("0"),
                timestamp=record.filled_at,
                symbol=record.symbol,
            )
            for record in fill_records
        ]
        return replace(state, fills=fills)


# =============================================================================
# Factory Functions
# =============================================================================


def create_veda_service(
    adapter: ExchangeAdapter,
    event_log: EventLog,
    session_factory: async_sessionmaker[AsyncSession],
    config: WeaverConfig,
) -> VedaService:
    """
    Factory function to create VedaService with all dependencies.

    Args:
        adapter: Exchange adapter
        event_log: EventLog instance
        session_factory: Database session factory
        config: Application configuration

    Returns:
        Configured VedaService instance
    """
    repository = OrderRepository(session_factory)
    fill_repository = FillRepository(session_factory)
    return VedaService(
        adapter=adapter,
        event_log=event_log,
        repository=repository,
        config=config,
        fill_repository=fill_repository,
    )
