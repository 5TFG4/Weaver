"""Real fill economics: F-35 (limit bound), F-36 (gap through a stop), F-37 (``worst``).

Every expected number below is computed by hand from the bar and the config named in the
test, and the arithmetic is written out in the comment.  No number here was copied out of
an implementation — the point of the file is that the implementation was wrong about all
three of these rules (F-35/F-36/F-37 in ``docs/RELIABILITY_PLAN.md`` §1).

Costs are **non-zero in every test that asserts a price**, so a broken rule cannot hide
behind a zero slippage or a zero commission — that is what made the old limit-price
assertions unable to tell the capped and the uncapped answer apart (F-35's red half).

Shared fixture for the price tests::

    bar: open=100.00  high=101.00  low=99.00  close=100.50
    config: slippage_bps=5 (0.05%), commission_bps=10 (0.10%), qty=2

    slippage per unit  = base * 5/10000
    commission         = qty * fill_price * 10/10000
"""

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.events.log import InMemoryEventLog
from src.greta.fill_simulator import DefaultFillSimulator
from src.greta.greta_service import GretaService
from src.greta.models import FillSimulationConfig
from src.veda.models import OrderIntent, OrderSide, OrderType, TimeInForce
from src.walle.repositories.bar_repository import Bar

T0 = datetime(2024, 1, 1, 9, 30, tzinfo=UTC)
T1 = datetime(2024, 1, 1, 9, 31, tzinfo=UTC)
T2 = datetime(2024, 1, 1, 9, 32, tzinfo=UTC)
T3 = datetime(2024, 1, 1, 9, 33, tzinfo=UTC)

# Costs are never zero in this file: every assertion below is about a price.
SLIPPAGE_BPS = Decimal("5")
COMMISSION_BPS = Decimal("10")
QTY = Decimal("2")


def make_bar(
    open_: Decimal,
    high: Decimal,
    low: Decimal,
    close: Decimal,
    timestamp: datetime = T0,
) -> Bar:
    """Bar with four distinct legs, so a test names the leg it actually used."""
    return Bar(
        symbol="BTC/USD",
        timeframe="1m",
        timestamp=timestamp,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=Decimal("1000.00"),
    )


# The reference bar for the F-35/F-36 price tests.
FLAT_BAR = make_bar(Decimal("100.00"), Decimal("101.00"), Decimal("99.00"), Decimal("100.50"))


def make_intent(
    order_type: OrderType,
    side: OrderSide,
    limit_price: Decimal | None = None,
    stop_price: Decimal | None = None,
    qty: Decimal = QTY,
    client_order_id: str | None = None,
) -> OrderIntent:
    return OrderIntent(
        run_id="run-costs",
        client_order_id=client_order_id or f"{order_type.value}-{side.value}",
        symbol="BTC/USD",
        side=side,
        order_type=order_type,
        qty=qty,
        limit_price=limit_price,
        stop_price=stop_price,
        time_in_force=TimeInForce.DAY,
    )


def costed_config(fill_at: str = "open") -> FillSimulationConfig:
    """Non-zero slippage and commission, so no price assertion is vacuous."""
    return FillSimulationConfig(
        slippage_bps=SLIPPAGE_BPS,
        commission_bps=COMMISSION_BPS,
        fill_at=fill_at,
    )


@pytest.fixture
def simulator() -> DefaultFillSimulator:
    return DefaultFillSimulator()


class TestLimitBoundF35:
    """F-35 — a limit order may never fill beyond its own bound."""

    def test_limit_buy_never_fills_above_its_limit(self, simulator: DefaultFillSimulator) -> None:
        """Buy limit 100.00 fills AT 100.00, not at 100.05.

        ``_get_base_price`` returns the limit itself as the market reference, then
        ``simulate_fill`` adds unfavourable slippage on top:

            base      = 100.00
            slippage  = 100.00 * 5/10000 = 0.05
            uncapped  = 100.00 + 0.05   = 100.05   <- what main returns
            capped    = min(100.05, 100.00) = 100.00

        It is **not** 100.05 because the limit is the worst price the trader agreed to
        pay; a slippage charge that pushes past it is a price the order explicitly
        refused.  Same reasoning, mirrored, for the sell test below.
        """
        intent = make_intent(OrderType.LIMIT, OrderSide.BUY, limit_price=Decimal("100.00"))

        fill = simulator.simulate_fill(intent, FLAT_BAR, costed_config(), bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("100.00")
        assert fill.fill_price <= intent.limit_price
        # Costs are real even though the cap ate the slippage:
        #   commission = 2 * 100.00 * 10/10000 = 0.2
        assert fill.commission == Decimal("0.2")
        # The recorded slippage is the price impact actually incurred, not the model's
        # raw charge — otherwise stats.total_slippage bills for a cost the cap removed.
        assert fill.slippage == Decimal("0")

    def test_limit_sell_never_fills_below_its_limit(self, simulator: DefaultFillSimulator) -> None:
        """Sell limit 105.00 fills AT 105.00, not at 104.9475.

        bar high  = 106.00 >= 105.00           -> the limit is reachable
        base      = 105.00
        slippage  = 105.00 * 5/10000 = 0.0525
        uncapped  = 105.00 - 0.0525 = 104.9475  <- main returns this (below the bound)
        capped    = max(104.9475, 105.00) = 105.00
        commission= 2 * 105.00 * 10/10000 = 0.21
        """
        bar = make_bar(Decimal("104.00"), Decimal("106.00"), Decimal("103.50"), Decimal("105.50"))
        intent = make_intent(OrderType.LIMIT, OrderSide.SELL, limit_price=Decimal("105.00"))

        fill = simulator.simulate_fill(intent, bar, costed_config(), bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("105.00")
        assert fill.fill_price >= intent.limit_price
        assert fill.commission == Decimal("0.21")

    def test_cap_does_not_soften_a_stop(self, simulator: DefaultFillSimulator) -> None:
        """A stop KEEPS its unfavourable slippage: stop buy 100.00 fills at 100.05.

        The cap is specific to LIMIT.  A stop is a *trigger*, not a price limit: once
        it fires the trader has no claim on the stop price, so paying 5 bps more is the
        honest outcome.

            base      = max(stop 100.00, open 100.00) = 100.00   (no gap, F-36 inert)
            slippage  = 100.00 * 5/10000 = 0.05
            fill      = 100.05
            commission= 2 * 100.05 * 10/10000 = 0.2001
            slippage recorded = 0.05 * 2 = 0.10

        If this one ever reads 100.00, the cap leaked from LIMIT into STOP and stops got
        quietly made cheaper.
        """
        intent = make_intent(OrderType.STOP, OrderSide.BUY, stop_price=Decimal("100.00"))

        fill = simulator.simulate_fill(intent, FLAT_BAR, costed_config(), bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("100.05")
        assert fill.commission == Decimal("0.2001")
        assert fill.slippage == Decimal("0.10")

    def test_gap_through_a_limit_gets_no_price_improvement(
        self, simulator: DefaultFillSimulator
    ) -> None:
        """The accepted pessimistic half of F-35, pinned so it cannot be mistaken for realism.

        Bar opens at 95.00 and lows at 90.00; a buy limit at 100.00 could in a real book
        have filled at 95.00 (or better).  It does not: for a limit the market reference
        *is* the limit (``fill_simulator.py:98-101``), so capping at the bound also caps
        the improvement at nothing.  The fill pays 100.00 — 10.00 per unit worse than the
        bar offered.  That direction is pessimistic, which is the acceptable way to be
        wrong about a fill; a claim of realism in *both* directions is not available here
        and must not be made in a report.
        """
        bar = make_bar(Decimal("95.00"), Decimal("96.00"), Decimal("90.00"), Decimal("94.00"))
        intent = make_intent(OrderType.LIMIT, OrderSide.BUY, limit_price=Decimal("100.00"))

        fill = simulator.simulate_fill(intent, bar, costed_config(), bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("100.00")
        assert fill.fill_price != bar.open  # no improvement is taken from the gap
        assert fill.fill_price != bar.low


class TestGapThroughStopF36:
    """F-36 — a stop that a bar gaps through fills at the open, not at the stop."""

    def test_gap_up_stop_buy_fills_at_the_open_plus_slippage(
        self, simulator: DefaultFillSimulator
    ) -> None:
        """Stop buy 100.00 on a bar that opens at 105.00 fills at 105.0525, not 100.05.

            open = 105.00 (already above the 100.00 stop when the bar opens)
            base = max(stop 100.00, open 105.00) = 105.00
            slippage = 105.00 * 5/10000 = 0.0525
            fill = 105.00 + 0.0525 = 105.0525
            commission = 2 * 105.0525 * 10/10000 = 0.210105

        main returns 100.05: it books a price 5.00 per unit better than any price that
        existed on the bar.  This is the optimistic direction, in the exact case that
        costs money (a breakout stop-entry, or a short stop-out on the sell side).
        """
        bar = make_bar(Decimal("105.00"), Decimal("106.00"), Decimal("104.50"), Decimal("105.50"))
        intent = make_intent(OrderType.STOP, OrderSide.BUY, stop_price=Decimal("100.00"))

        fill = simulator.simulate_fill(intent, bar, costed_config(), bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("105.0525")
        assert fill.commission == Decimal("0.210105")
        # The trigger is unchanged: the order still fires on this bar.
        assert fill.qty == QTY

    def test_gap_down_stop_sell_fills_at_the_open_minus_slippage(
        self, simulator: DefaultFillSimulator
    ) -> None:
        """Stop sell 100.00 on a bar opening at 95.00 fills at 94.9525.

            base = min(stop 100.00, open 95.00) = 95.00
            slippage = 95.00 * 5/10000 = 0.0475
            fill = 95.00 - 0.0475 = 94.9525

        Mirrored direction: a sell's worse price is the lower one, so a gap *down*
        through the stop is the one that costs the trader here.
        """
        bar = make_bar(Decimal("95.00"), Decimal("96.00"), Decimal("94.00"), Decimal("94.50"))
        intent = make_intent(OrderType.STOP, OrderSide.SELL, stop_price=Decimal("100.00"))

        fill = simulator.simulate_fill(intent, bar, costed_config(), bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("94.9525")

    def test_stop_inside_the_bar_still_fills_at_the_stop(
        self, simulator: DefaultFillSimulator
    ) -> None:
        """No gap: open 99.00, high 101.00, stop 100.00 -> base stays the stop at 100.05.

            base = max(100.00, 99.00) = 100.00  ->  100.00 + 0.05 = 100.05

        F-36 must only change the gapped case; a stop the bar traded up to keeps the
        behaviour every existing stop test asserts.
        """
        bar = make_bar(Decimal("99.00"), Decimal("101.00"), Decimal("98.50"), Decimal("100.50"))
        intent = make_intent(OrderType.STOP, OrderSide.BUY, stop_price=Decimal("100.00"))

        fill = simulator.simulate_fill(intent, bar, costed_config(), bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("100.05")


class TestThreeFillEquityCurve:
    """G-COST's end-to-end number: three fills, equity curve matching a hand computation.

    This is the arithmetic a backtest report is made of, checked digit by digit against a
    hand calculation rather than against another run.  Costs are non-zero throughout, and
    every fill is a MARKET order at ``fill_at="open"``, which D-12 keeps visible on the tick
    it fills — so this curve is the *no-deferral* case and a deferral bug cannot be blamed
    for a mismatch here.

    Setup: cash 100000.00, slippage 10 bps, commission 10 bps, four bars whose opens are
    100 / 110 / 120 / 130.  Orders are queued on one tick and fill on the next, at that
    next bar's open.

    ============  ==========================================  ==================  ==============  ==============
    tick          fill                                        commission          cash            equity
    ============  ==========================================  ==================  ==============  ==============
    T0            none                                        —                   100000.0000     100000.0000
    T1            BUY 10 @ 110.00 + 110.00*10/10000 = 110.11  10*110.11*10/10⁴    98897.7989      99997.7989
    T2            SELL  5 @ 120.00 - 120.00*10/10000 = 119.88 5*119.88*10/10⁴     99496.5995      100096.5995
    T3            SELL  5 @ 130.00 - 130.00*10/10000 = 129.87 5*129.87*10/10⁴     100145.30015    100145.30015
    ============  ==========================================  ==================  ==============  ==============

    Line by line:

    * T1: commission 1.1011, spend = 10*110.11 + 1.1011 = 1102.2011, cash = 98897.7989;
      the 10 units are marked at T1's open 110.00 = 1100.00 → equity 99997.7989.
    * T2: commission 0.5994, proceeds = 5*119.88 - 0.5994 = 598.8006, cash = 99496.5995;
      remaining 5 units marked at T2's open 120.00 = 600.00 → equity 100096.5995.
    * T3: commission 0.64935, proceeds = 5*129.87 - 0.64935 = 648.70065, cash =
      100145.30015; the position is closed, so equity is exactly that cash.

    Nothing in this chain is rounded: every product is exact in decimal, so an equality
    against the last digit is a real test and not a tolerance.
    """

    @pytest.fixture
    def costed_greta(self) -> GretaService:
        bar_repo = MagicMock()
        bar_repo.get_bars = AsyncMock(
            return_value=[
                make_bar(
                    Decimal("100.00"), Decimal("101.00"), Decimal("99.00"), Decimal("100.50"), T0
                ),
                make_bar(
                    Decimal("110.00"), Decimal("111.00"), Decimal("109.00"), Decimal("110.50"), T1
                ),
                make_bar(
                    Decimal("120.00"), Decimal("121.00"), Decimal("119.00"), Decimal("120.50"), T2
                ),
                make_bar(
                    Decimal("130.00"), Decimal("131.00"), Decimal("129.00"), Decimal("130.50"), T3
                ),
            ]
        )
        return GretaService(
            run_id="run-curve",
            bar_repository=bar_repo,
            event_log=InMemoryEventLog(),
            fill_config=FillSimulationConfig(
                slippage_bps=Decimal("10"), commission_bps=Decimal("10")
            ),
            initial_cash=Decimal("100000.00"),
        )

    async def test_three_fill_equity_curve_matches_the_hand_computation(
        self, costed_greta: GretaService
    ) -> None:
        """Four points, three fills, each equal to the number derived in the class docstring."""
        greta = costed_greta
        await greta.initialize(symbols=["BTC/USD"], timeframe="1m", start=T0, end=T3)
        await greta.advance_to(T0)
        await greta.place_order(
            make_intent(
                OrderType.MARKET, OrderSide.BUY, qty=Decimal("10"), client_order_id="buy-10"
            )
        )
        await greta.advance_to(T1)
        await greta.place_order(
            make_intent(
                OrderType.MARKET, OrderSide.SELL, qty=Decimal("5"), client_order_id="sell-5a"
            )
        )
        await greta.advance_to(T2)
        await greta.place_order(
            make_intent(
                OrderType.MARKET, OrderSide.SELL, qty=Decimal("5"), client_order_id="sell-5b"
            )
        )
        await greta.advance_to(T3)

        # Decimal equality, not string equality: these Decimals carry the trailing zeros
        # their own arithmetic produced (110.00 * 10/10000 = 0.11000, so the fill prints as
        # 110.11000).  The *values* below are the hand-derived ones to the last significant
        # digit, and no rounding happened anywhere in the chain, which is what "matches"
        # has to mean for a Decimal.
        assert [f.fill_price for f in greta.fills] == [
            Decimal("110.11"),
            Decimal("119.88"),
            Decimal("129.87"),
        ]
        assert [f.commission for f in greta.fills] == [
            Decimal("1.1011"),
            Decimal("0.5994"),
            Decimal("0.64935"),
        ]
        assert [point[1] for point in greta.equity_curve] == [
            Decimal("100000.00"),
            Decimal("99997.7989"),
            Decimal("100096.5995"),
            Decimal("100145.30015"),
        ]
        # The ledger's own view of the money, and the run's closing number, agree with the curve.
        assert greta._cash == Decimal("100145.30015")
        result = greta.get_result()
        assert result.final_equity == Decimal("100145.30015")
        assert result.stats.total_commission == Decimal("2.34985")  # 1.1011 + 0.5994 + 0.64935
        assert result.stats.total_slippage == Decimal("2.35")  # 1.1 + 0.6 + 0.65


class TestFillAtWorstF37:
    """F-37 — ``fill_at="worst"`` must compute a worst-case price or not exist."""

    def test_worst_buy_pays_the_high(self, simulator: DefaultFillSimulator) -> None:
        """Worst price a buy could have paid inside the bar is its high: 102.00.

        Zero costs here so the leg itself is what is asserted::

            fill_at="worst", MARKET BUY, bar open=100.00 high=102.00 low=98.00 close=101.00
            fill = high = 102.00

        main returns ``bar.open`` (100.00) under the comment "skip for now" — a config
        option whose name promises a worst case and delivers the most favourable leg is
        worse than no option, because a backtest run under it reads as conservative.
        """
        bar = make_bar(Decimal("100.00"), Decimal("102.00"), Decimal("98.00"), Decimal("101.00"))
        config = FillSimulationConfig(fill_at="worst")
        intent = make_intent(OrderType.MARKET, OrderSide.BUY)

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("102.00")

    def test_worst_sell_receives_the_low(self, simulator: DefaultFillSimulator) -> None:
        """Same bar, MARKET SELL -> 98.00 (the low).  Side-dependent, unlike ``open``."""
        bar = make_bar(Decimal("100.00"), Decimal("102.00"), Decimal("98.00"), Decimal("101.00"))
        config = FillSimulationConfig(fill_at="worst")
        intent = make_intent(OrderType.MARKET, OrderSide.SELL)

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("98.00")

    def test_worst_still_charges_slippage_on_top(self, simulator: DefaultFillSimulator) -> None:
        """Worst-case base 102.00 + 5 bps of itself: 102.00 * 5/10000 = 0.051 -> 102.051.

        Double-pessimistic on purpose: ``worst`` is a stress convention, not a price
        forecast.  It is also the reason D-12 defers this fill — the high of a bar is not
        knowable until that bar is final (see ``test_fill_visibility.py``).
        """
        bar = make_bar(Decimal("100.00"), Decimal("102.00"), Decimal("98.00"), Decimal("101.00"))
        config = FillSimulationConfig(
            slippage_bps=SLIPPAGE_BPS, commission_bps=COMMISSION_BPS, fill_at="worst"
        )
        intent = make_intent(OrderType.MARKET, OrderSide.BUY, qty=Decimal("1"))

        fill = simulator.simulate_fill(intent, bar, config, bar_index=0)

        assert fill is not None
        assert fill.fill_price == Decimal("102.051")

    def test_worst_is_not_the_open_for_either_side(self, simulator: DefaultFillSimulator) -> None:
        """Both sides move off the open; a branch that ignores side fails this."""
        bar = make_bar(Decimal("100.00"), Decimal("102.00"), Decimal("98.00"), Decimal("101.00"))
        config = FillSimulationConfig(fill_at="worst")

        buy = simulator.simulate_fill(
            make_intent(OrderType.MARKET, OrderSide.BUY), bar, config, bar_index=0
        )
        sell = simulator.simulate_fill(
            make_intent(OrderType.MARKET, OrderSide.SELL), bar, config, bar_index=0
        )

        assert buy is not None and sell is not None
        assert buy.fill_price != bar.open
        assert sell.fill_price != bar.open
        assert buy.fill_price > sell.fill_price  # buy worst > sell worst, always
