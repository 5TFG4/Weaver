"""
Fill Simulator

Simulates order fills with slippage and commission for backtesting.
"""

from __future__ import annotations

from decimal import Decimal

from src.greta.models import FillSimulationConfig, SimulatedFill
from src.veda.models import OrderIntent, OrderSide, OrderType
from src.walle.repositories.bar_repository import Bar


def fill_consumes_bar_range(intent: OrderIntent, config: FillSimulationConfig) -> bool:
    """D-12 / F-26 — does deciding this fill require information from inside the bar?

    This is the *visibility* question, asked here because this module is the one that owns
    what each branch reads:

    * ``MARKET`` at ``fill_at="open"`` — reads ``bar.open`` only.  The open is the price
      that exists at the tick, so the outcome is knowable now: **visible the same tick**.
    * ``MARKET`` at ``"close"`` / ``"vwap"`` / ``"worst"`` — reads ``close``, or
      ``(high+low+close)/3``, or the side's extreme.  None of those exists until the bar is
      final: **deferred one tick**.
    * ``LIMIT`` / ``STOP`` — the trigger test is ``bar.low <= limit`` / ``bar.high >= stop``
      (and, since F-36, a stop's base consults ``bar.open`` too), so the decision consumed
      the range: **deferred one tick**.

    The axis is *what the decision consumed*, never the order type: a market order priced
    off the close is exactly as much of a lookahead at the open as a limit is, and deferring
    a fill that needed no intra-bar knowledge would invent latency instead of removing
    lookahead.  ``P2-proposal-v5-deferral.md`` ruled this and v4's order-type split is what
    it replaced.

    Invariant to keep: this answers with the same knowledge ``_get_market_price`` uses.  If
    a branch stops reading a leg, this function must stop claiming it — otherwise a fill
    gets delayed for information it never used, which is the phantom-latency error above.
    """
    if intent.order_type == OrderType.MARKET:
        return config.fill_at != "open"
    # LIMIT and STOP trigger off high/low; STOP_LIMIT is unimplemented and treated the
    # conservative way: nothing about it is knowable at the open.
    return True


class DefaultFillSimulator:
    """
    Default fill simulator with slippage and fees.

    Fill Models:
    - MARKET orders: Fill at bar open/close + slippage
    - LIMIT BUY: Fill if low <= limit_price
    - LIMIT SELL: Fill if high >= limit_price
    - STOP BUY: Trigger when high >= stop_price
    - STOP SELL: Trigger when low <= stop_price

    Two rules sit on top of those triggers, both pinned in
    ``tests/unit/greta/test_fill_costs.py``:

    - a LIMIT fill is capped at its own bound (F-35) — MARKET and STOP keep the slip;
    - a STOP the bar gaps through takes the open as its reference (F-36).
    """

    def simulate_fill(
        self,
        intent: OrderIntent,
        current_bar: Bar,
        config: FillSimulationConfig,
        *,
        bar_index: int,
    ) -> SimulatedFill | None:
        """
        Simulate a fill given current bar.

        Args:
            intent: Order intent from strategy
            current_bar: Current OHLCV bar
            config: Fill simulation configuration
            bar_index: Index of ``current_bar`` in the simulated sequence.  Required,
                keyword-only: the caller owns it, and a default would let the caller
                forget it again (that is how every fill ended up claiming bar 0).

        Returns:
            SimulatedFill if order can be filled, None otherwise
        """
        # Determine base fill price based on order type
        base_price = self._get_base_price(intent, current_bar, config)

        if base_price is None:
            return None  # Order cannot fill

        # Apply slippage (always unfavorable to trader)
        slippage_amount = self._calculate_slippage(base_price, intent.side, config)

        if intent.side == OrderSide.BUY:
            fill_price = base_price + slippage_amount
        else:
            fill_price = base_price - slippage_amount

        # F-35 — a LIMIT order may never fill beyond its own bound.
        #
        # ``_get_base_price`` answers a LIMIT order with ``intent.limit_price`` itself, so
        # the slippage above moves the fill *past* the price the trader refused to pay: a
        # limit buy filled at limit + slip, a limit sell at limit - slip.  The bound is not
        # a reference price, it is the worst acceptable price, so the composed fill is
        # clamped back to it here.
        #
        # **This cap applies to LIMIT and to nothing else.**  A STOP is a trigger, not a
        # price promise: once it fires the trader has no claim on the stop price, and the
        # unfavourable slip is the honest outcome (see the stop branch below and
        # ``test_fill_costs.py::test_cap_does_not_soften_a_stop``).  MARKET has no bound to
        # cap.  Anyone widening this condition is making stops cheaper.
        #
        # The accepted pessimistic half, said plainly: because ``market_ref`` for a limit
        # *is* the limit, a bar that gaps through it yields no price improvement — a buy
        # limit at 100.00 on a bar that lows at 95.00 still pays 100.00.  Capping therefore
        # gets the direction of the error wrong in exactly one way, and that way is
        # conservative.  A claim of realism in both directions is not available with this
        # reference price and must not be made about it.
        fill_price = self._cap_to_limit_bound(fill_price, intent)

        # The cost the fill actually incurred.  When the cap above bites, the model's raw
        # slippage charge was not paid, so reporting it would bill ``stats.total_slippage``
        # for a cost that never happened; the derived form cannot drift from the price.
        incurred_slippage = abs(fill_price - base_price) * intent.qty

        # Calculate commission
        commission = self._calculate_commission(intent.qty, fill_price, config)

        return SimulatedFill(
            order_id=intent.client_order_id,
            client_order_id=intent.client_order_id,
            symbol=intent.symbol,
            side=intent.side,
            qty=intent.qty,
            fill_price=fill_price,
            commission=commission,
            slippage=incurred_slippage,
            timestamp=current_bar.timestamp,
            # D5: this used to be ``0,  # Set by caller`` with no caller ever setting
            # it, so every fill in every backtest claimed bar 0 and the
            # ``(timestamp, bar_index)`` sort in greta_service was decorative.  It is
            # a required argument now, so it cannot be forgotten again.
            bar_index=bar_index,
        )

    @staticmethod
    def _cap_to_limit_bound(fill_price: Decimal, intent: OrderIntent) -> Decimal:
        """Clamp a fill to the bound of a LIMIT order (F-35); a no-op for MARKET/STOP.

        ``fill_price`` is the price after unfavourable slippage, so ``min`` is the buy
        direction (never pay above the limit) and ``max`` the sell direction (never receive
        below it).
        """
        if intent.order_type != OrderType.LIMIT or intent.limit_price is None:
            return fill_price
        if intent.side == OrderSide.BUY:
            return min(fill_price, intent.limit_price)
        return max(fill_price, intent.limit_price)

    def _get_base_price(
        self,
        intent: OrderIntent,
        bar: Bar,
        config: FillSimulationConfig,
    ) -> Decimal | None:
        """
        Get base fill price based on order type.

        Returns None if order cannot fill.
        """
        if intent.order_type == OrderType.MARKET:
            return self._get_market_price(bar, config, intent.side)

        elif intent.order_type == OrderType.LIMIT:
            if not self._limit_can_fill(intent, bar):
                return None
            return intent.limit_price

        elif intent.order_type == OrderType.STOP:
            stop_price = intent.stop_price
            if stop_price is None or not self._stop_triggered(intent, bar):
                return None
            # F-36 — a stop the bar gaps through fills at the open, not at the stop.
            #
            # Returning ``intent.stop_price`` unconditionally booked a price that never
            # existed whenever the bar opened beyond its own trigger: a stop buy at 100.00
            # on a bar opening at 105.00 filled at 100.00 + slip, i.e. 5.00 per unit better
            # than any price on the bar — optimistic in precisely the case that costs money
            # (a breakout entry, or a short being stopped out).
            #
            # If the bar opened on the far side of the trigger, the stop was already through
            # at the open, so the open is the first price that was available.  If it opened
            # on the near side, the bar traded up/down to the trigger and the stop price
            # stands, which is what every non-gap stop test asserts.
            if intent.side == OrderSide.BUY:
                return max(stop_price, bar.open)
            return min(stop_price, bar.open)

        # STOP_LIMIT not implemented yet
        return None

    def _get_market_price(self, bar: Bar, config: FillSimulationConfig, side: OrderSide) -> Decimal:
        """Get fill price for market order based on config.

        ``side`` is a parameter because of F-37: ``"worst"`` is a *by-direction* price, and
        a branch that cannot see the side is the reason it used to return the open.
        """
        if config.fill_at == "close":
            return bar.close
        elif config.fill_at == "vwap":
            # VWAP approximation: (high + low + close) / 3
            # Labelled as the approximation it is — this is not a volume-weighted price,
            # and F-37's row exists partly so nobody reads it as one.
            return (bar.high + bar.low + bar.close) / 3
        elif config.fill_at == "worst":
            # F-37 — the worst price this bar offered *to this side*, computed rather than
            # skipped.  A buy could have paid as much as the high; a sell could have
            # received as little as the low.
            #
            # This is deliberately conservative (and double-so when slippage is added on
            # top): it is a stress convention for a backtest, not a price forecast.  The
            # alternative the review allowed was deleting the option, and the reason for
            # computing rather than deleting is that removing the branch would leave
            # ``fill_at="worst"`` falling through to the open — the same "stored and
            # silently ignored" defect this repo spent D0-D5 deleting.
            #
            # Consequence under D-12: this consumes ``high``/``low``, so a fill priced here
            # is not knowable until the bar is final and gets deferred.
            return bar.high if side == OrderSide.BUY else bar.low
        else:  # default: "open"
            return bar.open

    def _limit_can_fill(self, intent: OrderIntent, bar: Bar) -> bool:
        """Check if limit order can fill given bar's range."""
        if intent.limit_price is None:
            return False

        if intent.side == OrderSide.BUY:
            # Limit buy fills if price drops to or below limit
            return bar.low <= intent.limit_price
        else:  # SELL
            # Limit sell fills if price rises to or above limit
            return bar.high >= intent.limit_price

    def _stop_triggered(self, intent: OrderIntent, bar: Bar) -> bool:
        """Check if stop order is triggered."""
        if intent.stop_price is None:
            return False

        if intent.side == OrderSide.BUY:
            # Stop buy triggers when price rises to stop
            return bar.high >= intent.stop_price
        else:  # SELL
            # Stop sell triggers when price falls to stop
            return bar.low <= intent.stop_price

    def _calculate_slippage(
        self,
        price: Decimal,
        _side: OrderSide,
        config: FillSimulationConfig,
    ) -> Decimal:
        """
        Calculate slippage amount.

        Slippage is always unfavorable:
        - BUY: pay more (positive slippage)
        - SELL: receive less (positive slippage that's subtracted)
        """
        if config.slippage_model == "fixed":
            return price * (config.slippage_bps / Decimal("10000"))
        # Future: implement volume-based, volatility-based models
        return Decimal("0")

    def _calculate_commission(
        self,
        qty: Decimal,
        price: Decimal,
        config: FillSimulationConfig,
    ) -> Decimal:
        """Calculate commission for the trade."""
        notional = qty * price
        commission = notional * (config.commission_bps / Decimal("10000"))
        return max(commission, config.min_commission)
