"""
Tests for GretaService

Unit tests for the backtest execution service.
"""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest_asyncio

# These imports will fail until we implement GretaService
from src.events.log import InMemoryEventLog
from src.events.protocol import Envelope
from src.greta.greta_service import GretaService
from src.greta.models import FillSimulationConfig
from src.veda.models import OrderIntent, OrderSide, OrderType, TimeInForce
from src.walle.repositories.bar_repository import Bar


def make_bar(
    symbol: str = "BTC/USD",
    timeframe: str = "1m",
    timestamp: datetime | None = None,
    open_: Decimal = Decimal("42000.00"),
    high: Decimal = Decimal("42100.00"),
    low: Decimal = Decimal("41900.00"),
    close: Decimal = Decimal("42050.00"),
    volume: Decimal = Decimal("100.00"),
) -> Bar:
    """Factory for test bars."""
    return Bar(
        symbol=symbol,
        timeframe=timeframe,
        timestamp=timestamp or datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )


def make_order_intent(
    run_id: str = "run-123",
    client_order_id: str = "order-456",
    symbol: str = "BTC/USD",
    side: OrderSide = OrderSide.BUY,
    order_type: OrderType = OrderType.MARKET,
    qty: Decimal = Decimal("1.0"),
    limit_price: Decimal | None = None,
    stop_price: Decimal | None = None,
) -> OrderIntent:
    """Factory for test order intents."""
    return OrderIntent(
        run_id=run_id,
        client_order_id=client_order_id,
        symbol=symbol,
        side=side,
        order_type=order_type,
        qty=qty,
        limit_price=limit_price,
        stop_price=stop_price,
        time_in_force=TimeInForce.DAY,
    )


class TestGretaServiceInit:
    """Tests for GretaService initialization."""

    def test_requires_run_id(self) -> None:
        """GretaService requires run_id at construction."""
        mock_bar_repo = MagicMock()
        mock_event_log = MagicMock()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )

        assert service.run_id == "run-123"

    def test_accepts_custom_fill_config(self) -> None:
        """Can customize fill simulation config."""
        mock_bar_repo = MagicMock()
        mock_event_log = MagicMock()
        config = FillSimulationConfig(slippage_bps=Decimal("10"))

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
            fill_config=config,
        )

        assert service._fill_config.slippage_bps == Decimal("10")

    def test_starts_with_no_positions(self) -> None:
        """Service starts with empty positions."""
        mock_bar_repo = MagicMock()
        mock_event_log = MagicMock()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )

        assert service.positions == {}
        assert service.pending_orders == {}


class TestGretaServiceInitialize:
    """Tests for GretaService.initialize()."""

    @pytest_asyncio.fixture
    async def service(self) -> GretaService:
        """Create service with mocked dependencies."""
        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=[])
        mock_event_log = AsyncMock()

        return GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )

    async def test_initialize_sets_symbols(self, service: GretaService) -> None:
        """Initialize sets up symbols for backtest."""
        await service.initialize(
            symbols=["BTC/USD", "ETH/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
        )

        assert service.symbols == ["BTC/USD", "ETH/USD"]
        assert service.timeframe == "1m"

    async def test_initialize_preloads_bars(self, service: GretaService) -> None:
        """Initialize calls bar repository to preload data."""
        start = datetime(2024, 1, 1, tzinfo=UTC)
        end = datetime(2024, 1, 2, tzinfo=UTC)

        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=start,
            end=end,
        )

        # Should have called get_bars to preload
        cast(AsyncMock, service._bar_repo).get_bars.assert_called()

    async def test_initialize_resets_state(self, service: GretaService) -> None:
        """Initialize clears any previous state."""
        # Set some state
        service._positions["BTC/USD"] = MagicMock()
        service._fills.append(MagicMock())

        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
        )

        assert service.positions == {}
        assert service.fills == []

    async def test_initialize_subscribes_fetch_and_place_order(self, service: GretaService) -> None:
        """Initialize subscribes to both backtest.FetchWindow and backtest.PlaceOrder."""
        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
        )

        assert cast(AsyncMock, service._event_log).subscribe_filtered.await_count == 2
        event_type_calls = [
            c.kwargs["event_types"]
            for c in cast(AsyncMock, service._event_log).subscribe_filtered.await_args_list
        ]
        assert ["backtest.FetchWindow"] in event_type_calls
        assert ["backtest.PlaceOrder"] in event_type_calls


class TestGretaServiceCleanup:
    """Tests for GretaService.cleanup()."""

    @pytest_asyncio.fixture
    async def initialized_service(self) -> GretaService:
        """Create service with subscription initialized."""
        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=[])
        mock_event_log = AsyncMock()
        mock_event_log.subscribe_filtered = AsyncMock(side_effect=["sub-fetch", "sub-place"])
        mock_event_log.unsubscribe_by_id = AsyncMock()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )

        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
        )
        return service

    async def test_cleanup_unsubscribes_event_subscription(
        self, initialized_service: GretaService
    ) -> None:
        """cleanup() unsubscribes from all run-scoped subscriptions."""
        await initialized_service.cleanup()

        unsubscribe_mock = cast(AsyncMock, initialized_service._event_log).unsubscribe_by_id
        assert unsubscribe_mock.await_count == 2
        unsubscribed_ids = [c.args[0] for c in unsubscribe_mock.await_args_list]
        assert "sub-fetch" in unsubscribed_ids
        assert "sub-place" in unsubscribed_ids

    async def test_cleanup_is_idempotent(self, initialized_service: GretaService) -> None:
        """cleanup() can be called more than once without duplicate unsubscribe."""
        await initialized_service.cleanup()
        await initialized_service.cleanup()

        # First cleanup unsubscribes two IDs; second call does nothing.
        assert cast(AsyncMock, initialized_service._event_log).unsubscribe_by_id.await_count == 2


class TestGretaServiceBacktestPlaceOrderSubscription:
    """Closed-loop tests for backtest.PlaceOrder event handling."""

    @pytest_asyncio.fixture
    async def service(self) -> GretaService:
        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=[])
        event_log = InMemoryEventLog()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=event_log,
        )
        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
        )
        return service

    async def test_backtest_place_order_event_queues_order(self, service: GretaService) -> None:
        """backtest.PlaceOrder event is consumed and queued as pending order."""
        envelope = Envelope(
            type="backtest.PlaceOrder",
            producer="glados.router",
            run_id="run-123",
            payload={
                "symbol": "BTC/USD",
                # S1: the producer mints the idempotency key and greta no longer
                # invents one, so a hand-built payload must carry it too.
                "client_order_id": "9b8c7d6e-5f44-3a21-0fed-cba987654321",
                "side": "buy",
                "qty": "1.0",
                "order_type": "market",
            },
        )

        await cast(InMemoryEventLog, service._event_log).append(envelope)
        await asyncio.sleep(0)

        assert len(service.pending_orders) == 1


class TestGretaServicePlaceOrder:
    """Tests for GretaService.place_order()."""

    @pytest_asyncio.fixture
    async def initialized_service(self) -> GretaService:
        """Create and initialize service."""
        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=[])
        mock_event_log = AsyncMock()
        mock_event_log.append = AsyncMock()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )

        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
        )

        return service

    async def test_place_order_queues_for_fill(self, initialized_service: GretaService) -> None:
        """Place order adds to pending orders."""
        intent = make_order_intent()

        await initialized_service.place_order(intent)

        assert len(initialized_service.pending_orders) == 1

    async def test_place_order_emits_event(self, initialized_service: GretaService) -> None:
        """Place order emits orders.Placed event."""
        intent = make_order_intent()

        await initialized_service.place_order(intent)

        cast(AsyncMock, initialized_service._event_log).append.assert_called()


class TestGretaServiceAdvanceTo:
    """Tests for GretaService.advance_to() - tick processing."""

    @pytest_asyncio.fixture
    async def service_with_bars(self) -> GretaService:
        """Create service with preloaded bar data with rising prices."""
        bars = [
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
                open_=Decimal("42000.00"),
                close=Decimal("42050.00"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 31, tzinfo=UTC),
                open_=Decimal("42100.00"),
                close=Decimal("42150.00"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 32, tzinfo=UTC),
                open_=Decimal("42200.00"),
                close=Decimal("42300.00"),
            ),
        ]

        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=bars)
        mock_event_log = AsyncMock()
        mock_event_log.append = AsyncMock()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )

        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
            end=datetime(2024, 1, 1, 9, 32, tzinfo=UTC),
        )

        return service

    async def test_advance_to_updates_current_bar(self, service_with_bars: GretaService) -> None:
        """advance_to() updates current bar for symbols."""
        ts = datetime(2024, 1, 1, 9, 30, tzinfo=UTC)

        await service_with_bars.advance_to(ts)

        assert "BTC/USD" in service_with_bars.current_bars
        assert service_with_bars.current_bars["BTC/USD"].timestamp == ts

    async def test_advance_to_fills_market_order(self, service_with_bars: GretaService) -> None:
        """advance_to() fills pending market orders."""
        intent = make_order_intent(order_type=OrderType.MARKET)
        await service_with_bars.place_order(intent)

        # Advance to next tick
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        # Order should be filled
        assert len(service_with_bars.fills) == 1
        assert len(service_with_bars.pending_orders) == 0

    async def test_advance_to_creates_position_on_fill(
        self, service_with_bars: GretaService
    ) -> None:
        """Fill creates or updates position."""
        intent = make_order_intent(
            symbol="BTC/USD",
            side=OrderSide.BUY,
            qty=Decimal("1.0"),
        )
        await service_with_bars.place_order(intent)
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        assert "BTC/USD" in service_with_bars.positions
        assert service_with_bars.positions["BTC/USD"].qty == Decimal("1.0")

    async def test_advance_to_records_equity(self, service_with_bars: GretaService) -> None:
        """advance_to() records equity curve point."""
        ts = datetime(2024, 1, 1, 9, 30, tzinfo=UTC)

        await service_with_bars.advance_to(ts)

        assert len(service_with_bars.equity_curve) == 1

    async def test_fill_carries_the_bar_index_it_actually_filled_on(
        self, service_with_bars: GretaService
    ) -> None:
        """``bar_index`` is assigned by its caller, not left at a placeholder 0.

        One tick passes with nothing pending, the order is placed, and it fills on the
        *next* tick — so an honest index is 1.  ``DefaultFillSimulator`` used to
        hardcode ``bar_index=0,  # Set by caller`` and no caller ever set it, which
        made every fill in every backtest claim bar 0 and turned the
        ``(timestamp, bar_index)`` sort in ``greta_service`` into a no-op.
        """
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 30, tzinfo=UTC))

        intent = make_order_intent(order_type=OrderType.MARKET)
        await service_with_bars.place_order(intent)

        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        assert len(service_with_bars.fills) == 1
        assert service_with_bars.fills[0].bar_index == 1

    async def test_two_fills_on_different_bars_get_different_indices(
        self, service_with_bars: GretaService
    ) -> None:
        """Two fills on two bars must be distinguishable by index, not both 0."""
        first = make_order_intent(order_type=OrderType.MARKET)
        await service_with_bars.place_order(first)
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        second = make_order_intent(order_type=OrderType.MARKET)
        await service_with_bars.place_order(second)
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 32, tzinfo=UTC))

        indices = [fill.bar_index for fill in service_with_bars.fills]

        assert len(indices) == 2, indices
        assert len(set(indices)) == 2, indices

    async def test_limit_order_fills_when_price_reached(self) -> None:
        """A limit that the bar reaches fills **one tick later than it is decided**, at its bound.

        Converted twice over, and both conversions are hand-computed rather than recorded.

        **D-12 (this is the one test on the existing suite the change turned red —**
        ``assert 0 == 1``, ``len([])`` at the old line 467 **).**  ``bar.low`` is not knowable
        at the open of the bar it belongs to, so a fill decided from it cannot be visible on
        that tick; it lands at the start of the next ``advance_to``, before the strategy acts.

        **F-35 (the zero-cost lock).**  With the costs at zero the old assertion — fill price
        == the limit — could not tell the capped price from the uncapped one, so it proved
        nothing about the rule it appeared to guard.  This service carries real costs::

            slippage_bps=5, commission_bps=10, qty=1.0, limit=41900.00
            bar 9:31 = open 42100.00 / high 42100.00 / low 41900.00 / close 42150.00
            base (the limit, by ``_get_base_price``) = 41900.00
            slippage charge = 41900.00 * 5/10000 = 20.95
            uncapped fill   = 41900.00 + 20.95   = 41920.95   <- F-35: above the bound
            capped fill     = min(41920.95, 41900.00) = 41900.00
            commission      = 1.0 * 41900.00 * 10/10000 = 41.90
            recorded slippage = |41900.00 - 41900.00| * 1.0 = 0   (the cap ate the charge)
            cash            = 100000.00 - (41900.00 + 41.90) = 58058.10

        If the cap is ever dropped this reads 41920.95 and the commission changes with it;
        if the deferral is ever dropped the first assertion fires.
        """
        bars = [
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
                open_=Decimal("42000.00"),
                close=Decimal("42050.00"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 31, tzinfo=UTC),
                open_=Decimal("42100.00"),
                close=Decimal("42150.00"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 32, tzinfo=UTC),
                open_=Decimal("42200.00"),
                close=Decimal("42300.00"),
            ),
        ]
        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=bars)
        mock_event_log = AsyncMock()
        mock_event_log.append = AsyncMock()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
            fill_config=FillSimulationConfig(
                slippage_bps=Decimal("5"), commission_bps=Decimal("10")
            ),
        )
        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
            end=datetime(2024, 1, 1, 9, 32, tzinfo=UTC),
        )

        intent = make_order_intent(
            order_type=OrderType.LIMIT,
            side=OrderSide.BUY,
            limit_price=Decimal("41900.00"),  # Equal to bar 9:31's low, so it is reached
        )
        await service.place_order(intent)

        # Tick 9:31 decides the fill from this bar's low — and keeps it to itself (D-12).
        await service.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))
        assert service.fills == []
        assert list(service.pending_orders.values())[0].client_order_id == "order-456"

        # Tick 9:32: the bar the decision used is final, so everything becomes visible.
        await service.advance_to(datetime(2024, 1, 1, 9, 32, tzinfo=UTC))

        assert len(service.fills) == 1
        fill = service.fills[0]
        assert fill.fill_price == Decimal("41900.00")  # capped, never 41920.95
        assert fill.commission == Decimal("41.90")
        assert fill.slippage == Decimal("0")
        assert service._cash == Decimal("58058.10")
        assert service.pending_orders == {}

    async def test_limit_order_stays_pending_when_not_reached(
        self, service_with_bars: GretaService
    ) -> None:
        """Limit order stays pending when price not reached."""
        # Place limit buy way below market
        intent = make_order_intent(
            order_type=OrderType.LIMIT,
            side=OrderSide.BUY,
            limit_price=Decimal("40000.00"),  # Far below bar low
        )
        await service_with_bars.place_order(intent)

        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        # Order should still be pending
        assert len(service_with_bars.fills) == 0
        assert len(service_with_bars.pending_orders) == 1


class TestGretaServicePositionTracking:
    """Tests for position tracking logic."""

    @pytest_asyncio.fixture
    async def service_with_bars(self) -> GretaService:
        """Create service with bar data with rising prices."""
        bars = [
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
                open_=Decimal("42000"),
                close=Decimal("42050"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 31, tzinfo=UTC),
                open_=Decimal("42100"),
                close=Decimal("42200"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 32, tzinfo=UTC),
                open_=Decimal("42200"),
                close=Decimal("42350"),
            ),
        ]

        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=bars)
        mock_event_log = AsyncMock()
        mock_event_log.append = AsyncMock()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )

        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
            end=datetime(2024, 1, 1, 9, 32, tzinfo=UTC),
        )

        return service

    async def test_buy_increases_position(self, service_with_bars: GretaService) -> None:
        """Buying increases position qty."""
        # First buy
        await service_with_bars.place_order(
            make_order_intent(side=OrderSide.BUY, qty=Decimal("1.0"))
        )
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        # Second buy
        await service_with_bars.place_order(
            make_order_intent(client_order_id="order-789", side=OrderSide.BUY, qty=Decimal("0.5"))
        )
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 32, tzinfo=UTC))

        assert service_with_bars.positions["BTC/USD"].qty == Decimal("1.5")

    async def test_sell_decreases_position(self, service_with_bars: GretaService) -> None:
        """Selling decreases position qty."""
        # Buy first
        await service_with_bars.place_order(
            make_order_intent(side=OrderSide.BUY, qty=Decimal("2.0"))
        )
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        # Sell some
        await service_with_bars.place_order(
            make_order_intent(client_order_id="order-789", side=OrderSide.SELL, qty=Decimal("1.0"))
        )
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 32, tzinfo=UTC))

        assert service_with_bars.positions["BTC/USD"].qty == Decimal("1.0")

    async def test_position_unrealized_pnl_updates(self, service_with_bars: GretaService) -> None:
        """Position unrealized P&L updates with price."""
        # Buy at 42100 (bar open at 9:31) + slippage
        await service_with_bars.place_order(
            make_order_intent(side=OrderSide.BUY, qty=Decimal("1.0"))
        )
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        # Price moved up at 9:32
        await service_with_bars.advance_to(datetime(2024, 1, 1, 9, 32, tzinfo=UTC))

        pos = service_with_bars.positions["BTC/USD"]
        # D3 (F-3): the mark is the 9:32 bar's **open** (42200), not its close (42350) — the
        # close is a number that only exists one bar later, and marking with it inflated P&L
        # by the bar's own range.  Derived from the PositionTracking fixture's bars, not from
        # output: fill = 9:31 open 42100 (no slippage or commission configured here), mark =
        # 9:32 open 42200, qty 1.0 → 42200 - 42100 = 100.  The old range (150, 300] encoded
        # the close-marked value 42350 - 42100 = 250.
        assert pos.unrealized_pnl == Decimal("100.0"), pos.unrealized_pnl


class TestGretaServiceGetResult:
    """Tests for GretaService.get_result()."""

    @pytest_asyncio.fixture
    async def completed_service(self) -> GretaService:
        """Create service that has completed a backtest."""
        bars = [
            make_bar(timestamp=datetime(2024, 1, 1, 9, 30, tzinfo=UTC)),
            make_bar(timestamp=datetime(2024, 1, 1, 9, 31, tzinfo=UTC)),
        ]

        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=bars)
        mock_event_log = AsyncMock()
        mock_event_log.append = AsyncMock()

        service = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
            initial_cash=Decimal("100000"),
        )

        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
            end=datetime(2024, 1, 1, 9, 31, tzinfo=UTC),
        )

        # Run through ticks
        await service.advance_to(datetime(2024, 1, 1, 9, 30, tzinfo=UTC))
        await service.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        return service

    async def test_get_result_returns_backtest_result(
        self, completed_service: GretaService
    ) -> None:
        """get_result() returns BacktestResult."""
        from src.greta.models import BacktestResult

        result = completed_service.get_result()

        assert isinstance(result, BacktestResult)
        assert result.run_id == "run-123"

    async def test_get_result_includes_equity_curve(self, completed_service: GretaService) -> None:
        """Result includes equity curve."""
        result = completed_service.get_result()

        assert len(result.equity_curve) > 0

    async def test_get_result_includes_fills(self, completed_service: GretaService) -> None:
        """Result includes all fills."""
        # Place an order first
        await completed_service.place_order(make_order_intent())
        await completed_service.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        result = completed_service.get_result()

        assert result.fills == completed_service.fills


class TestGretaServiceStatsComputation:
    """N-08: Tests for backtest statistics computation (Sharpe, drawdown, win_rate)."""

    @pytest_asyncio.fixture
    async def service_with_trades(self) -> GretaService:
        """
        Create a service with multiple trades for stats testing.

        Scenario: 3 round-trip trades (buy+sell) across 6 bars, each qty 1, each side
        charged: ``slippage_bps=10``, ``commission_bps=10``.

        P2-1 put the costs on this fixture.  It previously ran on the zero-cost default,
        which is what "locks zero cost" means concretely: with no charges the round trips
        were the clean ``+10 / -10 / +6`` of the raw opens, so the win/loss classification
        could never be shown to survive the money a real trade pays, and ``total_commission``
        / ``total_slippage`` — fields a report prints — were asserted nowhere at all.

        Hand-derived.  Every fill is a MARKET order at ``fill_at="open"`` on the tick it is
        decided, so the base is that tick's open; ``slip = open * 10/10000``, added on a buy
        and subtracted on a sell (unfavourable both ways), and
        ``commission = 1 * fill_price * 10/10000``:

        ======  ======  ======  =========  ===========  ==========
        order   tick    open    slip       fill price   commission
        ======  ======  ======  =========  ===========  ==========
        buy-1   9:30    100     + 0.10     100.100      0.10010
        sell-1  9:31    110     - 0.11     109.890      0.10989
        buy-2   9:32    105     + 0.105    105.105      0.105105
        sell-2  9:33    95      - 0.095     94.905      0.094905
        buy-3   9:34    102     + 0.102    102.102      0.102102
        sell-3  9:35    108     - 0.108    107.892      0.107892
        ======  ======  ======  =========  ===========  ==========

        ``_compute_trade_stats`` matches FIFO and charges **both** legs per unit, so
        ``pnl = (sell - buy) * 1 - (buy_comm + sell_comm)``:

        * trade 1: 109.890 - 100.100 = 9.790;   comms 0.10010 + 0.10989 = 0.20999 → **+9.58001**
        * trade 2:  94.905 - 105.105 = -10.200;  comms 0.105105 + 0.094905 = 0.20001 → **-10.40001**
        * trade 3: 107.892 - 102.102 = 5.790;    comms 0.102102 + 0.107892 = 0.209994 → **+5.580006**

        Still 2 winners and 1 loser, which is the point: costs of this size shift every
        number without flipping a verdict, so ``winning_trades == 2`` is now a claim that
        survived being charged for it.  Sums for the tests to pin:
        gross profit 15.160016, gross loss 10.40001, commissions 0.619994, slippage 0.62.

        (Commissions add up slowly on purpose, and it is worth writing the running total out
        because mine was wrong the first time and the *code* was not: 0.10010 + 0.10989 =
        0.20999; + 0.105105 = 0.315095; + 0.094905 = 0.410000; + 0.102102 = 0.512102;
        + 0.107892 = 0.619994.)

        What turns this fixture's tests red: drop the ``FillSimulationConfig`` from the service
        below (back to the zero-cost default) and every exact number after this point changes —
        ``total_commission`` 0.619994 → 0, ``avg_win`` 7.580008 → 7.5, profit factor 1.4577 →
        1.5; charge only one leg in ``_compute_trade_stats`` and the three pnls become
        +9.68, -10.30, +5.68.  These are the G-COST "money ledger works" numbers, not a lock.
        """
        bar_repo = AsyncMock()
        event_log = AsyncMock()
        event_log.append = AsyncMock()
        event_log.subscribe_filtered = AsyncMock(return_value="sub-1")

        bars = [
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
                open_=Decimal("100"),
                high=Decimal("112"),
                low=Decimal("98"),
                close=Decimal("110"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 31, tzinfo=UTC),
                open_=Decimal("110"),
                high=Decimal("115"),
                low=Decimal("108"),
                close=Decimal("112"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 32, tzinfo=UTC),
                open_=Decimal("105"),
                high=Decimal("107"),
                low=Decimal("93"),
                close=Decimal("95"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 33, tzinfo=UTC),
                open_=Decimal("95"),
                high=Decimal("100"),
                low=Decimal("90"),
                close=Decimal("98"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 34, tzinfo=UTC),
                open_=Decimal("102"),
                high=Decimal("110"),
                low=Decimal("100"),
                close=Decimal("108"),
            ),
            make_bar(
                timestamp=datetime(2024, 1, 1, 9, 35, tzinfo=UTC),
                open_=Decimal("108"),
                high=Decimal("112"),
                low=Decimal("106"),
                close=Decimal("109"),
            ),
        ]
        bar_repo.get_bars = AsyncMock(return_value=bars)

        service = GretaService(
            run_id="run-stats",
            bar_repository=bar_repo,
            event_log=event_log,
            fill_config=FillSimulationConfig(
                slippage_bps=Decimal("10"), commission_bps=Decimal("10")
            ),
            initial_cash=Decimal("10000"),
        )
        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, 9, 30, tzinfo=UTC),
            end=datetime(2024, 1, 1, 9, 35, tzinfo=UTC),
        )

        # Trade 1: Buy at open=100, Sell at open=110 → profit $10
        await service.place_order(
            make_order_intent(
                client_order_id="buy-1",
                side=OrderSide.BUY,
                qty=Decimal("1"),
            )
        )
        await service.advance_to(datetime(2024, 1, 1, 9, 30, tzinfo=UTC))

        await service.place_order(
            make_order_intent(
                client_order_id="sell-1",
                side=OrderSide.SELL,
                qty=Decimal("1"),
            )
        )
        await service.advance_to(datetime(2024, 1, 1, 9, 31, tzinfo=UTC))

        # Trade 2: Buy at open=105, Sell at open=95 → loss $10
        await service.place_order(
            make_order_intent(
                client_order_id="buy-2",
                side=OrderSide.BUY,
                qty=Decimal("1"),
            )
        )
        await service.advance_to(datetime(2024, 1, 1, 9, 32, tzinfo=UTC))

        await service.place_order(
            make_order_intent(
                client_order_id="sell-2",
                side=OrderSide.SELL,
                qty=Decimal("1"),
            )
        )
        await service.advance_to(datetime(2024, 1, 1, 9, 33, tzinfo=UTC))

        # Trade 3: Buy at open=102, Sell at open=108 → profit $6
        await service.place_order(
            make_order_intent(
                client_order_id="buy-3",
                side=OrderSide.BUY,
                qty=Decimal("1"),
            )
        )
        await service.advance_to(datetime(2024, 1, 1, 9, 34, tzinfo=UTC))

        await service.place_order(
            make_order_intent(
                client_order_id="sell-3",
                side=OrderSide.SELL,
                qty=Decimal("1"),
            )
        )
        await service.advance_to(datetime(2024, 1, 1, 9, 35, tzinfo=UTC))

        return service

    async def test_sharpe_ratio_computed(self, service_with_trades: GretaService) -> None:
        """Sharpe ratio is computed from equity curve returns."""
        result = service_with_trades.get_result()
        assert result.stats.sharpe_ratio is not None
        # With mixed positive/negative returns, Sharpe should be a finite number
        assert result.stats.sharpe_ratio != Decimal("0")

    async def test_max_drawdown_computed(self, service_with_trades: GretaService) -> None:
        """Max drawdown is computed from equity curve."""
        result = service_with_trades.get_result()
        # Drawdown should be negative (loss from peak)
        assert result.stats.max_drawdown < Decimal("0")
        assert result.stats.max_drawdown_pct < Decimal("0")

    async def test_win_rate_computed(self, service_with_trades: GretaService) -> None:
        """Win rate and the per-trade money, hand-derived with costs on (see the fixture).

        The four loose assertions are the originals, kept; the exact ones below are the
        conversion.  They were not writable while the fixture traded for free — with zero
        charges ``avg_win`` was 7.5 and the commission total was identically zero, which
        cannot distinguish a working money ledger from a missing one.

        What turns this red: see the fixture's note — a zero-cost fixture, or a
        ``_compute_trade_stats`` that stops charging both legs.
        """
        result = service_with_trades.get_result()
        stats = result.stats
        # 2 winners out of 3 trades (buy-sell pairs)
        assert stats.winning_trades == 2
        assert stats.losing_trades == 1
        assert stats.win_rate > Decimal("0")
        assert stats.win_rate <= Decimal("100")

        # Round trips from the fixture's table: +9.58001, -10.40001, +5.580006.
        assert stats.avg_win == Decimal("15.160016") / 2  # = 7.580008
        assert stats.avg_loss == Decimal("10.40001")  # gross loss / 1 loser, stored positive
        # The ledger's own cost totals — reported, and until now asserted nowhere.
        assert stats.total_commission == Decimal("0.619994")
        assert stats.total_slippage == Decimal("0.62")
        # 2/3 of three round trips, as a percentage.
        assert stats.win_rate.quantize(Decimal("0.0001")) == Decimal("66.6667")

    async def test_profit_factor_computed(self, service_with_trades: GretaService) -> None:
        """Profit factor = gross profit / gross loss = 15.160016 / 10.40001 = 1.4577.

        What turns this red: a factor built from raw opens (15/10 = 1.5) instead of charged
        pnls, or the fixture trading for free — both give a number this test refuses.
        """
        result = service_with_trades.get_result()
        stats = result.stats
        assert stats.profit_factor is not None
        assert stats.profit_factor > Decimal("0")
        # Both legs of every trade are charged, so a factor computed on raw opens (15/10 = 1.5)
        # is not this number; the hand-derived quotient is 1.457692..., which is what quantize
        # must return for the fixture's arithmetic to be the test's arithmetic.
        assert stats.profit_factor.quantize(Decimal("0.0001")) == Decimal("1.4577")


# =============================================================================
# M11-1: task_set wiring tests
# =============================================================================


class TestGretaServiceTaskSetWiring:
    """Tests for task_set parameter plumbing in GretaService (M11-1)."""

    @pytest_asyncio.fixture
    async def service(self) -> GretaService:
        """Create service with mocked dependencies."""
        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=[])
        mock_event_log = AsyncMock()
        return GretaService(
            run_id="run-ts",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )

    async def test_task_set_none_by_default(self, service: GretaService) -> None:
        """_task_set is None before initialize."""
        assert service._task_set is None

    async def test_initialize_stores_task_set(self, service: GretaService) -> None:
        """initialize(task_set=...) stores the set."""
        ts: set[asyncio.Task[Any]] = set()
        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
            task_set=ts,
        )
        assert service._task_set is ts

    async def test_initialize_without_task_set_stays_none(self, service: GretaService) -> None:
        """initialize() without task_set keeps _task_set as None."""
        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
        )
        assert service._task_set is None

    async def test_on_fetch_window_adds_task_to_set(self) -> None:
        """_on_fetch_window spawns a task registered in _task_set."""
        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=[])
        mock_event_log = AsyncMock()
        mock_event_log.append = AsyncMock()

        service = GretaService(
            run_id="run-ts",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )
        ts: set[asyncio.Task[Any]] = set()
        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
            task_set=ts,
        )

        envelope = MagicMock()
        # as_of is a required input on FetchWindow (F-19); this test is about task-set
        # wiring, so it supplies the input rather than asserting on the window.
        envelope.payload = {
            "symbol": "BTC/USD",
            "lookback": 5,
            "as_of": datetime(2024, 1, 1, 9, 31, tzinfo=UTC).isoformat(),
        }
        envelope.corr_id = None
        envelope.id = "evt-1"
        envelope.run_id = "run-ts"

        service._on_fetch_window(envelope)
        # Task should be in the set immediately
        assert len(ts) == 1

        # Wait for task completion
        task = next(iter(ts))
        await task
        # Done callback should remove it
        assert len(ts) == 0

    async def test_on_place_order_adds_task_to_set(self) -> None:
        """_on_place_order spawns a task registered in _task_set."""
        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=[])
        mock_event_log = AsyncMock()
        mock_event_log.append = AsyncMock()

        service = GretaService(
            run_id="run-ts",
            bar_repository=mock_bar_repo,
            event_log=mock_event_log,
        )
        ts: set[asyncio.Task[Any]] = set()
        await service.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
            task_set=ts,
        )

        envelope = MagicMock()
        envelope.payload = {
            "symbol": "BTC/USD",
            # S1: the producer mints the key; greta no longer invents one.
            "client_order_id": "6c1f0a2b-3d4e-5f60-7182-93a4b5c6d7e8",
            "side": "buy",
            "qty": "1.0",
            "order_type": "market",
        }
        envelope.run_id = "run-ts"

        service._on_place_order(envelope)
        assert len(ts) == 1

        task = next(iter(ts))
        await task
        assert len(ts) == 0
