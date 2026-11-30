"""
Tests for FillSimulator

Unit tests for fill simulation logic (slippage, commission, limit fills).
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

# These imports will fail until we implement
from src.greta.fill_simulator import DefaultFillSimulator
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
    time_in_force: TimeInForce = TimeInForce.DAY,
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
        time_in_force=time_in_force,
    )


class TestDefaultFillSimulator:
    """Tests for DefaultFillSimulator."""

    @pytest.fixture
    def simulator(self) -> DefaultFillSimulator:
        """Create simulator instance."""
        return DefaultFillSimulator()

    @pytest.fixture
    def default_config(self) -> FillSimulationConfig:
        """Zero costs, written out so a reader sees the zero instead of inferring it.

        P2-1 left these values alone on purpose (an unnamed cost must stay zero, which is
        what G-DET re-verifies) — but a fixture that says ``FillSimulationConfig()`` hides
        which of its assertions are arithmetic and which are the absence of arithmetic.
        The tests that need to prove a cost rule now carry their own non-zero config; the
        price-cap proof moved to ``test_fill_costs.py``, and the two limit tests below were
        converted to costed ones because at zero they could not tell a capped fill from an
        uncapped one.

        What turns the tests that use this fixture red: give ``FillSimulationConfig``'s
        ``slippage_bps``/``commission_bps`` non-zero defaults (models.py:25,29-30) — every
        ``== 42000.00`` / ``== Decimal("0")`` below moves.  That is the honest scope: these
        are locks on the *declared* zero, not members of the G-COST gate.  No cost rule is
        proved here, because at zero there is no cost to prove.
        """
        return FillSimulationConfig(
            slippage_bps=Decimal("0"),
            commission_bps=Decimal("0"),
            fill_at="open",
        )

    # =========================================================================
    # Market Order Tests
    # =========================================================================

    def test_market_buy_fills_at_open_by_default(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Market buy at ``fill_at="open"`` takes the open exactly: 42000.00 + 0 = 42000.00.

        The arithmetic is 0 bps of 42000.00 = 0.00, so the open survives untouched; that is
        the whole of what this zero-cost fixture can prove.  The case that carries a number
        is ``test_market_buy_with_slippage`` below (5 bps → 42021.00), and the case that
        proves a *limit* cannot be slipped past its bound is
        ``test_fill_costs.py::TestLimitBoundF35``.  Kept because the default leg must stay
        the open: a market order priced from the open is the one fill D-12 leaves visible on
        its own tick, so if this stopped being the open the no-deferral half of that rule
        would have nothing pinning it.

        What turns this red: make ``_get_market_price`` answer ``fill_at="open"`` with
        anything but ``bar.open`` (dropping through to the close branch is the realistic
        mistake), or let a 0 bps config produce a non-zero charge.  Either one takes
        ``fill_price`` off 42000.00 and ``fill_consumes_bar_range``'s market rule with it —
        that predicate is defined against this exact branch, not against an order type.
        """
        intent = make_order_intent(side=OrderSide.BUY, order_type=OrderType.MARKET)
        bar = make_bar(open_=Decimal("42000.00"))

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("42000.00")  # 42000.00 + 0 bps slip
        assert fill.commission == Decimal("0")  # 0 bps of 42000.00
        assert fill.side == "buy"

    def test_market_sell_fills_at_open_by_default(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Market sell at the open, same arithmetic mirrored: 42000.00 - 0 = 42000.00.

        Asserted on both sides because the side decides the sign of every charge in this
        simulator; a one-sided test would not notice the sign being applied to the wrong
        branch.  The signed case is ``test_market_sell_with_slippage`` below.

        What turns this red: apply the buy sign on the sell branch (a charge added instead of
        subtracted, or the cap using ``min`` on a sell), or make the sell price depend on the
        close.  With 0 bps the sign cannot show itself in the price, which is exactly why this
        test is a lock on the branch and not evidence about costs — see the fixture above.
        """
        intent = make_order_intent(side=OrderSide.SELL, order_type=OrderType.MARKET)
        bar = make_bar(open_=Decimal("42000.00"))

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("42000.00")  # 42000.00 - 0 bps slip
        assert fill.commission == Decimal("0")
        assert fill.side == "sell"

    def test_market_buy_with_slippage(self, simulator: DefaultFillSimulator) -> None:
        """Market buy includes unfavorable slippage (pays more)."""
        config = FillSimulationConfig(slippage_bps=Decimal("5"))  # 5 bps = 0.05%
        intent = make_order_intent(side=OrderSide.BUY, order_type=OrderType.MARKET)
        bar = make_bar(open_=Decimal("42000.00"))

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        # 5 bps of 42000 = 42000 * 0.0005 = 21
        expected_price = Decimal("42000.00") + Decimal("21.00")
        assert fill.fill_price == expected_price
        assert fill.slippage > Decimal("0")

    def test_market_sell_with_slippage(self, simulator: DefaultFillSimulator) -> None:
        """Market sell includes unfavorable slippage (receives less)."""
        config = FillSimulationConfig(slippage_bps=Decimal("5"))  # 5 bps
        intent = make_order_intent(side=OrderSide.SELL, order_type=OrderType.MARKET)
        bar = make_bar(open_=Decimal("42000.00"))

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        # Sell with slippage = price goes DOWN (unfavorable)
        expected_price = Decimal("42000.00") - Decimal("21.00")
        assert fill.fill_price == expected_price

    def test_market_order_with_commission(self, simulator: DefaultFillSimulator) -> None:
        """Commission is calculated correctly."""
        config = FillSimulationConfig(commission_bps=Decimal("10"))  # 10 bps = 0.1%
        intent = make_order_intent(
            side=OrderSide.BUY, order_type=OrderType.MARKET, qty=Decimal("1.0")
        )
        bar = make_bar(open_=Decimal("42000.00"))

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        # 10 bps of 42000 = 42000 * 0.001 = 42
        assert fill.commission == Decimal("42.00")

    def test_commission_minimum(self, simulator: DefaultFillSimulator) -> None:
        """Minimum commission is enforced."""
        config = FillSimulationConfig(
            commission_bps=Decimal("1"),  # 1 bp of small order = tiny commission
            min_commission=Decimal("1.00"),  # But minimum is $1
        )
        intent = make_order_intent(
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            qty=Decimal("0.01"),  # Small order
        )
        bar = make_bar(open_=Decimal("100.00"))  # Notional = $1

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        # 1 bp of $1 = 0.0001, but min is $1
        assert fill.commission == Decimal("1.00")

    # =========================================================================
    # Limit Order Tests
    # =========================================================================

    def test_limit_buy_fills_when_low_touches_limit(self, simulator: DefaultFillSimulator) -> None:
        """Limit buy fills if bar low <= limit price — and never above that limit (F-35).

        This test used to run on the zero-cost fixture, where "fills at limit" was true only
        because nothing moved the price: with the old code a costed limit buy filled at
        limit + slip, *above the price the trader refused to pay*, and this assertion could
        not see it.  Costs are therefore on here and the number is hand-computed::

            slippage_bps=5, commission_bps=10, qty=1.0, limit=41000.00
            base (``_get_base_price`` answers a LIMIT with its own limit) = 41000.00
            slippage charge = 41000.00 * 5/10000 = 20.50
            uncapped (pre-F-35) fill = 41000.00 + 20.50 = 41020.50   <- above the bound
            capped fill              = min(41020.50, 41000.00) = 41000.00
            commission = 1.0 * 41000.00 * 10/10000 = 41.00  (on the price actually paid)
            recorded slippage = |41000.00 - 41000.00| * 1.0 = 0

        The recorded slippage is part of the assertion: if it kept reporting the model's 20.50
        the run would bill ``stats.total_slippage`` for a cost the cap removed.

        What turns this red: make ``_cap_to_limit_bound`` a no-op (or delete the call at
        fill_simulator.py:122) and ``fill_price`` is 41020.50; move the slippage recompute
        (fill_simulator.py:127) back above the cap and ``slippage`` is 20.50, not 0; compute
        commission off the pre-cap price and it is 41.0205, not 41.00.  This one is a gate,
        not a lock — G-COST's "upper bound holds" number comes from here.
        """
        intent = make_order_intent(
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            limit_price=Decimal("41000.00"),
        )
        bar = make_bar(low=Decimal("40900.00"))  # Low below limit
        config = FillSimulationConfig(slippage_bps=Decimal("5"), commission_bps=Decimal("10"))

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("41000.00")  # capped, never 41020.50
        assert fill.commission == Decimal("41.00")
        assert fill.slippage == Decimal("0")

    def test_limit_buy_no_fill_when_price_too_high(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Limit buy does NOT fill if bar low > limit price."""
        intent = make_order_intent(
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            limit_price=Decimal("40000.00"),
        )
        bar = make_bar(low=Decimal("41000.00"))  # Low above limit

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is None  # Cannot fill

    def test_limit_sell_fills_when_high_touches_limit(
        self, simulator: DefaultFillSimulator
    ) -> None:
        """Limit sell fills if bar high >= limit price — and never below it (F-35, sell half).

        Same conversion as the buy, and the direction is the one that matters: the old code
        subtracted the slip, so a costed limit sell received *less* than the price it had
        refused to accept below::

            slippage_bps=5, commission_bps=10, qty=1.0, limit=43000.00
            base = 43000.00
            slippage charge = 43000.00 * 5/10000 = 21.50
            uncapped (pre-F-35) fill = 43000.00 - 21.50 = 42978.50   <- under the bound
            capped fill              = max(42978.50, 43000.00) = 43000.00
            commission = 1.0 * 43000.00 * 10/10000 = 43.00
            recorded slippage = |43000.00 - 43000.00| * 1.0 = 0

        ``min`` on the buy and ``max`` here: the bound is the worst acceptable price, so the
        clamp points the other way on the other side.

        What turns this red: use ``min`` on both sides in ``_cap_to_limit_bound`` and this
        reads 42978.50 — a sell that quietly accepts less than its own limit, which is the
        half of F-35 a buy-only test cannot see.  Gate, not lock.
        """
        intent = make_order_intent(
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            limit_price=Decimal("43000.00"),
        )
        bar = make_bar(high=Decimal("43100.00"))  # High above limit
        config = FillSimulationConfig(slippage_bps=Decimal("5"), commission_bps=Decimal("10"))

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("43000.00")  # capped, never 42978.50
        assert fill.commission == Decimal("43.00")
        assert fill.slippage == Decimal("0")

    def test_limit_sell_no_fill_when_price_too_low(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Limit sell does NOT fill if bar high < limit price."""
        intent = make_order_intent(
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            limit_price=Decimal("44000.00"),
        )
        bar = make_bar(high=Decimal("43000.00"))  # High below limit

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is None  # Cannot fill

    # =========================================================================
    # Stop Order Tests
    # =========================================================================

    def test_stop_buy_triggers_when_high_reaches_stop(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Stop buy triggers if bar high >= stop price."""
        intent = make_order_intent(
            side=OrderSide.BUY,
            order_type=OrderType.STOP,
            stop_price=Decimal("43000.00"),
        )
        bar = make_bar(high=Decimal("43100.00"))  # High above stop

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("43000.00")  # Fills at stop

    def test_stop_buy_no_fill_when_high_below_stop(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Stop buy does NOT trigger if bar high < stop price."""
        intent = make_order_intent(
            side=OrderSide.BUY,
            order_type=OrderType.STOP,
            stop_price=Decimal("44000.00"),
        )
        bar = make_bar(high=Decimal("43000.00"))  # High below stop

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is None  # Not triggered

    def test_stop_sell_triggers_when_low_reaches_stop(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Stop sell triggers if bar low <= stop price."""
        intent = make_order_intent(
            side=OrderSide.SELL,
            order_type=OrderType.STOP,
            stop_price=Decimal("41000.00"),
        )
        bar = make_bar(low=Decimal("40900.00"))  # Low below stop

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("41000.00")  # Fills at stop

    def test_stop_sell_no_fill_when_low_above_stop(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Stop sell does NOT trigger if bar low > stop price."""
        intent = make_order_intent(
            side=OrderSide.SELL,
            order_type=OrderType.STOP,
            stop_price=Decimal("40000.00"),
        )
        bar = make_bar(low=Decimal("41000.00"))  # Low above stop

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is None  # Not triggered

    # =========================================================================
    # Fill At Configuration Tests
    # =========================================================================

    def test_fill_at_close(self, simulator: DefaultFillSimulator) -> None:
        """Can configure to fill at bar close."""
        config = FillSimulationConfig(fill_at="close")
        intent = make_order_intent(side=OrderSide.BUY, order_type=OrderType.MARKET)
        bar = make_bar(open_=Decimal("42000.00"), close=Decimal("42100.00"))

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("42100.00")

    def test_fill_copies_order_info(
        self, simulator: DefaultFillSimulator, default_config: FillSimulationConfig
    ) -> None:
        """Fill includes order information."""
        intent = make_order_intent(
            client_order_id="my-order-123",
            symbol="ETH/USD",
            side=OrderSide.SELL,
            qty=Decimal("5.5"),
        )
        bar = make_bar(symbol="ETH/USD")

        fill = simulator.simulate_fill(intent, bar, default_config, bar_index=0)

        assert fill is not None
        assert fill.client_order_id == "my-order-123"
        assert fill.symbol == "ETH/USD"
        assert fill.side == "sell"
        assert fill.qty == Decimal("5.5")
