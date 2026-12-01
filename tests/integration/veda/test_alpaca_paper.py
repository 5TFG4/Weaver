"""Integration tests for AlpacaAdapter against real Alpaca Paper API.

These tests validate that our adapter correctly communicates with
the real Alpaca API. They require paper trading credentials.

Safety constraints:
- Uses crypto (BTC/USD) only — trades 24/7, no market hours dependency
- Tiny quantities (0.001 BTC) to preserve paper account balance
- Cleanup runs in fixture teardown: one `close_all_positions` call, which also
  cancels open orders.  A cleanup failure fails the lane on purpose — the next run's tests
  assume the account is what the last run left, and a green lane over a dirty account is
  the F-1 anatomy this repo keeps paying for.

Prerequisites:
    ALPACA_PAPER_API_KEY and ALPACA_PAPER_API_SECRET env vars must be set.
    Tests are skipped when credentials are not available.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator
from decimal import ROUND_DOWN, Decimal

import pytest

from src.veda.adapters.alpaca_adapter import AlpacaAdapter
from src.veda.models import OrderIntent, OrderSide, OrderStatus, OrderType, TimeInForce
from tests.alpaca_helpers import has_real_alpaca_creds

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not has_real_alpaca_creds(),
        reason="Real ALPACA_PAPER_API_KEY and ALPACA_PAPER_API_SECRET required",
    ),
]

# Crypto symbol for 24/7 testing
SYMBOL = "BTC/USD"
# Tiny quantity to preserve paper balance
QTY = Decimal("0.001")


@pytest.fixture(scope="module")
def api_key() -> str:
    return os.environ["ALPACA_PAPER_API_KEY"]


@pytest.fixture(scope="module")
def api_secret() -> str:
    return os.environ["ALPACA_PAPER_API_SECRET"]


# The venue lane has been spending real paper orders since it exists, and no line of any log has ever said
# how many. Twice this week we read our own logs and stated the number wrong. The reviewer's ruling: no
# automatic cadence for a second spending door until this number prints itself.
_LANE_SPEND = {"orders": 0, "cleanup": 0}


def _counted(adapter: AlpacaAdapter, name: str, bucket: str) -> None:
    """Count one order-shaped venue call. The venue makes an order on each of these."""
    original = getattr(adapter, name)

    async def wrapper(*args, **kwargs):
        _LANE_SPEND[bucket] += 1
        return await original(*args, **kwargs)

    setattr(adapter, name, wrapper)


@pytest.fixture
async def adapter(api_key: str, api_secret: str) -> AsyncGenerator[AlpacaAdapter]:
    """Create a connected adapter with post-test cleanup."""
    a = AlpacaAdapter(api_key=api_key, api_secret=api_secret, paper=True)
    await a.connect()
    # submit_order and close_position are order-shaped at the venue; close_position IS the close order
    # (DELETE /positions/{symbol} with a qty), so counting only submit_order would understate the lane.
    # cancel_order is not counted: it removes an order, it does not make one.
    _counted(a, "submit_order", "orders")
    _counted(a, "close_position", "orders")
    yield a  # type: ignore[misc]
    # close_all_positions already passes cancel_orders=True: one call, and the venue
    # decides what was open.  The deleted cancel_all_orders made this two calls, and
    # the `except Exception: pass` below it turned that deletion into an AttributeError
    # that skipped the flatten in silence while the lane reported 6 passed.
    _LANE_SPEND["cleanup"] += 1
    await a.close_all_positions()
    await asyncio.sleep(1)
    await a.disconnect()
    # Printed per test, cumulative, so the last line in the lane is the total and nobody has to add
    # numbers up from a log. The scope is named in the line: this file's cases. The venue e2e file's cases
    # are skipped in CI today (they need DB_URL); when they run they will not be in this count, and that
    # has to stay visible as a gap rather than read as a zero.
    print(
        f"\n[lane-spend] 本次车道（本文件用例）累计：{_LANE_SPEND['orders']} 笔下单/平仓，"
        f"{_LANE_SPEND['cleanup']} 次收尾全账户清理（会撤销并平掉整个账户）",
        flush=True,
    )


class TestAlpacaConnection:
    """Tests for connection and account access."""

    async def test_connect_succeeds(self, api_key: str, api_secret: str) -> None:
        """connect() should establish connection and verify account is ACTIVE."""
        adapter = AlpacaAdapter(api_key=api_key, api_secret=api_secret, paper=True)
        await adapter.connect()

        assert adapter.is_connected is True
        assert adapter.paper is True

        await adapter.disconnect()
        assert adapter.is_connected is False

    async def test_get_account_returns_real_data(self, adapter: AlpacaAdapter) -> None:
        """get_account() should return real account with numeric fields."""
        account = await adapter.get_account()

        assert account.status == "ACTIVE"
        assert account.buying_power > 0
        assert account.portfolio_value > 0
        assert account.currency == "USD"
        assert account.account_id is not None


class TestAlpacaOrderLifecycle:
    """Tests for order submission, retrieval, and cancellation."""

    async def test_submit_and_get_order_roundtrip(self, adapter: AlpacaAdapter) -> None:
        """Submit a market order and retrieve it by ID."""
        client_order_id = f"weaver-test-{uuid.uuid4().hex[:12]}"
        intent = OrderIntent(
            run_id="integration-test",
            client_order_id=client_order_id,
            symbol=SYMBOL,
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            qty=QTY,
            limit_price=None,
            stop_price=None,
            time_in_force=TimeInForce.GTC,
        )

        result = await adapter.submit_order(intent)
        assert result.success is True
        assert result.exchange_order_id is not None

        # Retrieve the order
        order = await adapter.get_order(result.exchange_order_id)
        assert order is not None
        assert order.symbol == SYMBOL  # Alpaca preserves slash for crypto
        assert order.side == OrderSide.BUY
        assert order.qty == QTY

    async def test_cancel_pending_order(self, adapter: AlpacaAdapter) -> None:
        """Submit a limit order far from market, then cancel it."""
        client_order_id = f"weaver-cancel-{uuid.uuid4().hex[:12]}"
        intent = OrderIntent(
            run_id="integration-test",
            client_order_id=client_order_id,
            symbol=SYMBOL,
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            qty=QTY,
            limit_price=Decimal("15000.00"),  # Far below market — will never fill
            stop_price=None,
            time_in_force=TimeInForce.GTC,
        )

        result = await adapter.submit_order(intent)
        assert result.success is True
        assert result.exchange_order_id is not None

        # Cancel it
        cancelled = await adapter.cancel_order(result.exchange_order_id)
        assert cancelled is True

        # Verify cancellation (may take a moment to propagate)
        await asyncio.sleep(1)
        order = await adapter.get_order(result.exchange_order_id)
        assert order is not None
        assert order.status in (OrderStatus.CANCELLED, OrderStatus.ACCEPTED)

    async def test_list_orders_includes_submitted(self, adapter: AlpacaAdapter) -> None:
        """Submitted order should appear in list_orders()."""
        client_order_id = f"weaver-list-{uuid.uuid4().hex[:12]}"
        intent = OrderIntent(
            run_id="integration-test",
            client_order_id=client_order_id,
            symbol=SYMBOL,
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            qty=QTY,
            limit_price=Decimal("15000.00"),
            stop_price=None,
            time_in_force=TimeInForce.GTC,
        )

        result = await adapter.submit_order(intent)
        assert result.success is True

        orders = await adapter.list_orders()
        order_ids = [o.exchange_order_id for o in orders]
        assert result.exchange_order_id in order_ids


class TestAlpacaPositions:
    """Tests for position tracking after fills."""

    async def test_get_positions_after_fill(self, adapter: AlpacaAdapter) -> None:
        """After a market buy fills, get_positions() should show the position."""
        client_order_id = f"weaver-pos-{uuid.uuid4().hex[:12]}"
        intent = OrderIntent(
            run_id="integration-test",
            client_order_id=client_order_id,
            symbol=SYMBOL,
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            qty=QTY,
            limit_price=None,
            stop_price=None,
            time_in_force=TimeInForce.GTC,
        )

        result = await adapter.submit_order(intent)
        assert result.success is True

        # Wait for fill (crypto market orders fill quickly)
        await asyncio.sleep(3)

        positions = await adapter.get_positions()
        symbols = [p.symbol for p in positions]
        # BTC/USD may appear as BTCUSD in positions
        assert any("BTC" in s for s in symbols), f"Expected BTC position, got: {symbols}"

        # Verify position details
        btc_pos = next(p for p in positions if "BTC" in p.symbol)
        assert btc_pos.qty > 0
        assert btc_pos.avg_entry_price > 0

    async def test_close_position_by_qty_is_the_shape_the_venue_accepts(
        self, adapter: AlpacaAdapter
    ) -> None:
        """A **partial** close, executed against the venue: ``DELETE /positions/{symbol}`` with a qty.

        Everything about *which* positions a run may close is verified against the recording adapter
        (``tests/integration/glados/test_flatten_per_run.py``). What no fake can answer is whether our call
        **shape** is the one Alpaca accepts — and since D-21 made this the only way any run leaves a
        position, a wrong shape would fail silently at the moment of maximum need.

        It closes **half** what the account reports, not all of it, because a partial close is the case we
        actually rely on: a run's own net is smaller than the account's position whenever he holds more
        than that run does, or two runs hold the same side (which D-20 allows and the side check in
        ``flatten_run`` deliberately does not refuse). A test that closed everything would pass on a
        request the venue read as "ignore the quantity and liquidate" — the one behaviour D-21 forbids.
        Two orders, spent once per push that touches ``src/veda/**``; the fixture teardown flattens the
        remainder whatever this leaves.
        """
        client_order_id = f"weaver-qty-{uuid.uuid4().hex[:12]}"
        intent = OrderIntent(
            run_id="integration-test",
            client_order_id=client_order_id,
            symbol=SYMBOL,
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            qty=QTY,
            limit_price=None,
            stop_price=None,
            time_in_force=TimeInForce.GTC,
        )
        result = await adapter.submit_order(intent)
        assert result.success is True, f"could not open a position to close: {result}"

        await asyncio.sleep(
            3
        )  # crypto market orders fill quickly; the position has to exist to be closed
        positions = await adapter.get_positions()
        btc = next((pos for pos in positions if "BTC" in pos.symbol), None)
        assert btc is not None, f"no BTC position to close; the account reports {positions!r}"
        opened = btc.qty
        # Crypto sizes carry eight decimals, and a half that cannot be represented must round down: rounding
        # up would ask the venue to close more than the account holds, which is a full liquidation in disguise.
        half = (opened / 2).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
        assert half > 0, (
            f"cannot halve a position of {opened}: the case needs a size to be meaningful"
        )

        await adapter.close_position(btc.symbol, half)

        await asyncio.sleep(3)
        after = await adapter.get_position(btc.symbol)
        assert after is not None and after.qty > 0, (
            f"closing {half} of {opened} left {after!r}: the venue treated a sized close as a full "
            "liquidation, which is exactly the behaviour D-21 removed from the product"
        )
        assert after.qty < opened, (
            f"closing {half} of {opened} left {after.qty} unchanged: the quantity in the request did not "
            "reach the venue, so a run's own smaller net would have closed someone else's holding too"
        )
        assert after.qty >= opened * Decimal("0.25"), (
            f"closing half of {opened} left only {after.qty}: more than three quarters went out on a "
            "request that named half — the sized close cannot be trusted with a shared position"
        )
