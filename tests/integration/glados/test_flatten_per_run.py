"""A flatten closes what **its own run** opened, at its own size, and nothing else (S3-b, D-21).

The contract, as the owner put it on 2026-11-30: the account outlives every run, so stopping must not
liquidate it and flattening has to be its own deliberate act — his words, rendered: *"does stopping have to mean flattening?
… this is a persistent account"*.
``Stop`` now cancels and closes nothing; this file is about the other half: ``POST /api/v1/runs/{id}/flatten``.

Three things these cases refuse to leave to a sentence:

* **Whose position it is.** Attribution is derived from rows that already exist — fills, joined to their
  order for the symbol — never from a holdings table or a tracker (D-21 deleted the tracker, which nothing
  ever fed).
* **What it will not do.** ``ClosePositionRequest`` carries a quantity and no long/short selector, so when
  the account's aggregated position is on the other side, "my share" cannot be expressed and the flatten
  refuses loudly instead of liquidating a run nobody asked about.
* **That a press means something.** Flattening changes no run status, so the response says what closed and
  what was refused; a second press meets the venue's "no such position" rather than closing twice.

No real broker is dialled: the ``weaver`` fixture installs ``RecordingAdapter``
(``tests/integration/glados/test_flatten.py``) over the whole app, and the strategies are silent or place a
single order into that fake.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import pytest

from src.glados.schemas import RunMode
from src.marvin.base_strategy import ActionType, BaseStrategy, StrategyAction
from src.veda.models import OrderSide, OrderStatus, Position, PositionSide
from src.veda.persistence import OrderRepository
from src.walle.models import FillRecord, VedaOrder
from tests.integration.glados.test_flatten import (
    BOUND_TIMEOUT_SECONDS,
    PEER_HOST,
    PEER_PORT,
    SilentStrategy,
    WeaverHarness,
)

SYMBOL_A = "BTC/USD"
SYMBOL_B = "ETH/USD"


def _position(symbol: str, qty: Decimal) -> Position:
    """A venue position, filled in only as far as the flatten logic reads (qty and side)."""
    return Position(
        symbol=symbol,
        qty=qty,
        side=PositionSide.LONG if qty > 0 else PositionSide.SHORT,
        avg_entry_price=Decimal("100"),
        market_value=Decimal("100") * qty,
        unrealized_pnl=Decimal(0),
        unrealized_pnl_percent=Decimal(0),
    )


class BuyOnceStrategy(BaseStrategy):
    """Places one market buy on the first tick, then goes quiet.

    The order has to exist in this process's own book for its cancellation to be real, so it is placed
    through the production path (``ActionType.PLACE_ORDER``) rather than written into the database.
    """

    def __init__(self) -> None:
        super().__init__()
        self.ticks_seen = 0

    async def on_tick(self, tick: Any) -> list[StrategyAction]:
        self.ticks_seen += 1
        if self.ticks_seen == 1:
            return [
                StrategyAction(
                    type=ActionType.PLACE_ORDER,
                    symbol=SYMBOL_A,
                    side=OrderSide.BUY,
                    qty=Decimal(1),
                )
            ]
        return []

    async def on_data(self, data: dict) -> list[StrategyAction]:
        return []


async def _seed_a_fill(
    weaver: WeaverHarness,
    run_id: str,
    symbol: str,
    side: str,
    qty: Decimal,
    *,
    symbol_on_fill: bool = True,
) -> None:
    """Write the rows a flatten derives from: one filled order this run placed, and its fill.

    Written directly because the question here is which rows a flatten **trusts**, not how they arrived.
    ``symbol_on_fill=False`` reproduces the nullable ``fills.symbol`` the code warns about
    (``src/veda/veda_service.py``'s own note): the order row has to carry the symbol, or the run's holding
    silently disappears from its own flatten.
    """
    session_factory: Any = weaver.app.state.database.session_factory  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    order_id = str(uuid4())
    async with session_factory() as session:
        session.add(
            VedaOrder(
                id=order_id,
                client_order_id=f"seed-{order_id[:27]}",
                exchange_order_id=f"seed-exchange-{order_id[:20]}",
                run_id=run_id,
                symbol=symbol,
                side=side,
                order_type="market",
                qty=qty,
                time_in_force="gtc",
                status="filled",
                filled_qty=qty,
                filled_avg_price=Decimal("100"),
                created_at=now,
                submitted_at=now,
                filled_at=now,
            )
        )
        session.add(
            FillRecord(
                id=str(uuid4()),
                order_id=order_id,
                symbol=symbol if symbol_on_fill else None,
                side=side,
                quantity=qty,
                price=Decimal("100"),
                commission=Decimal("0"),
                filled_at=now,
            )
        )
        await session.commit()


async def _post_over_http(
    weaver: WeaverHarness, path: str, *, with_key: bool = True
) -> httpx.Response:
    """A money-route POST over the real ASGI stack, with or without the credential this config carries.

    Auth is on in the test config, so a call without the header is refused for the right reason: the door,
    not the flatten. The header name comes from settings, the way ``test_flatten.py`` reads it.
    """
    security = weaver.app.state.settings.security  # type: ignore[attr-defined]
    headers = {security.api_key_header: security.api_token} if with_key else {}
    transport = httpx.ASGITransport(app=weaver.app, client=(PEER_HOST, PEER_PORT))
    async with httpx.AsyncClient(transport=transport, base_url="http://weaver.test") as client:
        return await client.post(path, headers=headers)


async def test_a_flatten_closes_this_run_and_leaves_the_other_run_alone(
    weaver: WeaverHarness,
) -> None:
    """The owner's ruling as one assertion: A's press closes A's symbol, B's position is still there.

    Asserted on the venue's own state and not only on the response, because the response is produced by the
    same code being tested.
    """
    holder = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    other = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(holder.id)
    await weaver.start(other.id)
    await _seed_a_fill(weaver, holder.id, SYMBOL_A, "buy", Decimal(3))
    await _seed_a_fill(weaver, other.id, SYMBOL_B, "buy", Decimal(2))
    weaver.adapter.positions = [_position(SYMBOL_A, Decimal(3)), _position(SYMBOL_B, Decimal(2))]

    response = await asyncio.wait_for(
        _post_over_http(weaver, f"/api/v1/runs/{holder.id}/flatten"),
        timeout=BOUND_TIMEOUT_SECONDS * 6,
    )

    assert response.status_code == 200, (
        f"the flatten returned {response.status_code}: {response.text}"
    )
    body = response.json()
    assert [(row["symbol"], Decimal(row["qty"])) for row in body["close_requests"]] == [
        (SYMBOL_A, Decimal(3))
    ], f"the flatten asked to close {body['close_requests']}; the run's own net was 3 of {SYMBOL_A}"
    assert weaver.adapter.closes == [(SYMBOL_A, Decimal(3))], (
        f"the venue was asked to close {weaver.adapter.closes}: one sized call for this run's symbol, "
        f"nothing else. {SYMBOL_B} belongs to another run in the same account"
    )
    assert [p.symbol for p in weaver.adapter.positions] == [SYMBOL_B], (
        f"the account now reports {[p.symbol for p in weaver.adapter.positions]}: the other run's position "
        "was touched by a flatten pressed on a different run — this is F-40, the defect D-21 exists to fix"
    )
    assert not any(call == "close_all_positions" for call in weaver.adapter.calls), (
        "an account-wide liquidation was reached: close_all_positions is off the adapter contract so no "
        "production path can ask for it (D-21)"
    )


async def test_a_flatten_refuses_when_the_account_holds_the_other_side(
    weaver: WeaverHarness,
) -> None:
    """Opposite sides of one symbol: the venue cannot express "my share", so nothing is closed.

    ``ClosePositionRequest`` carries a quantity and no long/short selector, so a sized close here would
    liquidate whoever else holds that symbol. The owner accepted duplicate-account selection as human error
    (D-20) — a loud refusal is the answer to his mistake, not a guess at his intent.
    """
    run = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(run.id)
    await _seed_a_fill(weaver, run.id, SYMBOL_A, "buy", Decimal(3))  # this run is long 3
    weaver.adapter.positions = [_position(SYMBOL_A, Decimal(-3))]  # the account is short 3

    response = await asyncio.wait_for(
        _post_over_http(weaver, f"/api/v1/runs/{run.id}/flatten"),
        timeout=BOUND_TIMEOUT_SECONDS * 6,
    )

    assert response.status_code == 200, f"{response.status_code}: {response.text}"
    refused = response.json()["refused"]
    assert refused and SYMBOL_A in refused[0], (
        f"the flatten answered {refused!r} while the run was long 3 and the account short 3; it must say "
        f"it refused {SYMBOL_A} rather than close someone else's position"
    )
    assert weaver.adapter.closes == [], (
        f"it closed anyway: {weaver.adapter.closes}. A sized close cannot select a side, so closing here "
        "liquidates the run that was not asked about"
    )
    assert weaver.adapter.positions, "the position the other party holds is gone"


async def test_a_second_flatten_press_closes_once(weaver: WeaverHarness) -> None:
    """Two presses are one close, because the first one is written down.

    This replaces the old "a repeated stop flattens once": a stop no longer flattens, so the idempotency
    that matters is on the button that does. The reason the second press is harmless is **not** the venue
    running out of position to report — it is the close request the first press recorded, which the next
    derivation subtracts. The case keeps one symbol and no second owner so it says exactly that much; the
    shared-symbol case beside it is the one that would hurt.
    """
    run = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(run.id)
    await _seed_a_fill(weaver, run.id, SYMBOL_A, "buy", Decimal(3))
    weaver.adapter.positions = [_position(SYMBOL_A, Decimal(3))]

    first = await _post_over_http(weaver, f"/api/v1/runs/{run.id}/flatten")
    second = await _post_over_http(weaver, f"/api/v1/runs/{run.id}/flatten")

    assert first.status_code == 200 and second.status_code == 200, (
        f"the two presses returned {first.status_code} and {second.status_code}"
    )
    assert len(weaver.adapter.closes) == 1, (
        f"the venue was asked to close {len(weaver.adapter.closes)} times: the first press's recorded "
        "close request has to be subtracted from the second, and if it is not, this run just asked twice"
    )
    assert second.json()["close_requests"] == [], (
        f"the second press asked to close again: {second.json()['close_requests']}"
    )
    assert second.json()["refused"], (
        "the second press said nothing, which is indistinguishable from a no-op"
    )


async def test_two_presses_on_one_run_do_not_close_another_runs_same_symbol_holding(
    weaver: WeaverHarness,
) -> None:
    """The case the fake's own dishonesty used to hide: two runs, **one symbol**, presses on A twice.

    ``RecordingAdapter`` used to delete the whole symbol on any close, whatever the quantity, so a flatten
    that re-asked for the same size met "no position" and looked idempotent. The venue does not work that
    way — it decrements. With A long 3 and B long 3 of the same symbol the account reports 6, and the
    flatten derives A's net from fills alone (``flatten_run``'s own comment says the derivation is fills),
    so nothing subtracts a close already requested: the second press asks for 3 again and the venue takes
    B's holding.

    Red by construction — the defect is in the derivation, not in the assertion. A press that closes what a
    previous press of the same run already closed is not "flatten my own"; it is F-40 walking back in
    through the door D-21 was built to close.
    """
    holder = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    other = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(holder.id)
    await weaver.start(other.id)
    await _seed_a_fill(weaver, holder.id, SYMBOL_A, "buy", Decimal(3))
    await _seed_a_fill(weaver, other.id, SYMBOL_A, "buy", Decimal(3))
    weaver.adapter.positions = [
        _position(SYMBOL_A, Decimal(6))
    ]  # one aggregated position, two owners

    first = await _post_over_http(weaver, f"/api/v1/runs/{holder.id}/flatten")
    second = await _post_over_http(weaver, f"/api/v1/runs/{holder.id}/flatten")

    assert first.status_code == 200 and second.status_code == 200, (
        f"the two presses returned {first.status_code} and {second.status_code}"
    )
    held = [pos.qty for pos in weaver.adapter.positions if pos.symbol == SYMBOL_A]
    assert held and held[0] == Decimal(3), (
        f"the account reports {held[0] if held else 'no position'} of {SYMBOL_A} after two presses on run "
        f"{holder.id}, which holds 3: the second press closed the other run's 3 — the run nobody asked "
        "about lost its position"
    )
    assert weaver.adapter.closes == [(SYMBOL_A, Decimal(3))], (
        f"the venue was asked to close {weaver.adapter.closes}: this run's own net is 3, so one sized call "
        "is the whole of what it may ask for"
    )


async def test_a_close_that_has_not_reported_a_fill_is_not_asked_for_again(
    weaver: WeaverHarness,
) -> None:
    """The window where the damage happens: the venue took the request, the position has not moved.

    A decrementing fake proves the after-the-fill case and nothing else. Here the account still reports all
    6 of the symbol — A's 3 and B's 3 — because no fill has come back, so a flatten that re-derived its size
    from fills would ask for 3 again and take B's holding. It does not, and the reason it can know that is a
    **row in the books**: the assertion therefore goes through ``OrderRepository`` and not to an in-memory
    object, because a close recorded only in memory would not survive the press that matters.
    """
    holder = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    other = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(holder.id)
    await weaver.start(other.id)
    await _seed_a_fill(weaver, holder.id, SYMBOL_A, "buy", Decimal(3))
    await _seed_a_fill(weaver, other.id, SYMBOL_A, "buy", Decimal(3))
    weaver.adapter.positions = [_position(SYMBOL_A, Decimal(6))]
    weaver.adapter.close_moves_position = False  # accepted, not yet filled

    first = await _post_over_http(weaver, f"/api/v1/runs/{holder.id}/flatten")
    second = await _post_over_http(weaver, f"/api/v1/runs/{holder.id}/flatten")

    assert first.status_code == 200 and second.status_code == 200, (
        f"the two presses returned {first.status_code} and {second.status_code}"
    )
    assert [(r["symbol"], Decimal(r["qty"])) for r in first.json()["close_requests"]] == [
        (SYMBOL_A, Decimal(3))
    ], f"the first press asked for {first.json()['close_requests']}"
    assert second.json()["close_requests"] == [], (
        f"with the position still reporting {weaver.adapter.positions[0].qty}, the second press asked to "
        f"close {second.json()['close_requests']} again — that quantity is the other run's"
    )
    assert len(weaver.adapter.closes) == 1, (
        f"the venue heard {len(weaver.adapter.closes)} close calls for a run that holds 3 of one symbol"
    )
    assert weaver.adapter.positions[0].qty == Decimal(6), (
        "the fake moved the position, so this case stopped modelling the unreported window"
    )

    # The book must carry it: this row, not a memory, is what tells the next press (or the next process,
    # once F-12 reconciles) that this run already asked.
    repository = OrderRepository(
        session_factory=weaver.app.state.database.session_factory  # type: ignore[attr-defined]
    )
    rows = await repository.list_by_run_id(holder.id)
    close_rows = [row for row in rows if row.client_order_id.startswith("fl-")]
    assert len(close_rows) == 1, (
        f"the books hold {len(close_rows)} close rows for this run; the close the venue accepted has to be "
        "written down or the next press cannot see it"
    )
    recorded = close_rows[0]
    assert (recorded.symbol, recorded.qty, recorded.side) == (
        SYMBOL_A,
        Decimal(3),
        OrderSide.SELL,
    ), f"the recorded close reads {(recorded.symbol, recorded.qty, recorded.side)}"
    assert recorded.status is OrderStatus.SUBMITTED and recorded.filled_qty == Decimal(0), (
        f"the row reads {recorded.status}/{recorded.filled_qty}: the venue accepted a request and has not "
        "reported a fill, so the books may not claim one (§6.1)"
    )
    assert recorded.exchange_order_id, "the venue's own identity for the close was thrown away"


async def test_a_stop_cancels_its_own_order_and_closes_nothing(
    weaver: WeaverHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop leaves the position and takes its own working order down — the half D-21 does not remove.

    The order is placed through ``ActionType.PLACE_ORDER`` on a real tick, so it exists where a cancellation
    can reach it. Leaving it working would let it fill later into a position no run manages, which is the
    one state a stop must not leave behind.
    """
    # A realtime clock fires on bar boundaries and 1m is the shortest timeframe it parses, so an
    # unpinned test would spend most of a minute waiting for the tick that places the order.
    monkeypatch.setattr(
        "src.glados.clock.realtime.calculate_next_bar_start",
        lambda now, _timeframe: now + timedelta(milliseconds=40),
    )
    run = await weaver.create_run(RunMode.PAPER, BuyOnceStrategy())
    await weaver.start(run.id)
    # Waiting on the adapter alone would race the persistence hop: a stop cancels the run's *persisted*
    # orders, so the row has to be there before the button is pressed.
    await asyncio.wait_for(_wait_for_order_row(weaver, run.id), timeout=BOUND_TIMEOUT_SECONDS)
    assert len(weaver.adapter.submitted) >= 1, (
        "the run placed nothing, so there was nothing to cancel"
    )
    weaver.adapter.positions = [_position(SYMBOL_A, Decimal(3))]
    closes_before, flattens_before = len(weaver.adapter.closes), len(weaver.adapter.flattens)

    await weaver.run_manager.stop(run.id)

    assert weaver.adapter.cancelled, (
        "the stop left the run's own working order at the venue: cancelling is not liquidating, and an "
        "order left alive can fill into a position nothing manages"
    )
    assert len(weaver.adapter.closes) == closes_before, (
        "the stop issued a per-symbol close: Stop does not touch the account (D-21)"
    )
    assert len(weaver.adapter.flattens) == flattens_before, "the stop liquidated the account"
    assert weaver.adapter.positions, "the position was closed by a stop"


async def test_flatten_is_refused_for_a_backtest_and_for_a_run_that_never_started(
    weaver: WeaverHarness,
) -> None:
    """Neither holds anything this run could have opened, so both are refused at the door (409)."""
    backtest = await weaver.create_run(
        RunMode.BACKTEST,
        SilentStrategy(),
        extra_config={
            "backtest_start": datetime(2026, 11, 27, 15, 0, tzinfo=UTC).isoformat(),
            "backtest_end": datetime(2026, 11, 27, 16, 0, tzinfo=UTC).isoformat(),
        },
    )
    pending = await weaver.create_run(RunMode.PAPER, SilentStrategy())

    first = await _post_over_http(weaver, f"/api/v1/runs/{backtest.id}/flatten")
    second = await _post_over_http(weaver, f"/api/v1/runs/{pending.id}/flatten")

    assert first.status_code == 409, (
        f"a backtest flatten returned {first.status_code}: {first.text}"
    )
    assert second.status_code == 409, (
        f"an unstarted run's flatten returned {second.status_code}: {second.text}"
    )
    assert "backtest" in first.text.lower() and "never started" in second.text, (
        f"the refusals read {first.text!r} / {second.text!r}; the UI shows this string on his phone, so it "
        "has to say why, not just that something went wrong"
    )
    assert weaver.adapter.closes == [] and weaver.adapter.flattens == [], (
        "a refused flatten still reached the venue"
    )


async def test_flatten_without_the_key_is_refused_by_the_door(weaver: WeaverHarness) -> None:
    """``/flatten`` is a money route: no credential, no close (the gate is what answers, not the flatten)."""
    run = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(run.id)
    await _seed_a_fill(weaver, run.id, SYMBOL_A, "buy", Decimal(3))
    weaver.adapter.positions = [_position(SYMBOL_A, Decimal(3))]

    response = await _post_over_http(weaver, f"/api/v1/runs/{run.id}/flatten", with_key=False)

    assert response.status_code in (401, 403), (
        f"an unauthenticated flatten returned {response.status_code}: closing real positions is a money "
        "route and needs the key whatever the environment says"
    )
    assert weaver.adapter.closes == [], (
        "the position was closed by a caller the door had not identified"
    )


async def _wait_for_order_row(
    weaver: WeaverHarness, run_id: str, *, interval: float = 0.02
) -> None:
    """Wait until this run's order is in the books, which is what a cancel reads.

    Bounded by the caller's ``wait_for``; no ceiling of its own, so the deadline stays in one place.
    """
    session_factory: Any = weaver.app.state.database.session_factory  # type: ignore[attr-defined]
    from sqlalchemy import text

    while True:
        async with session_factory() as session:
            found = (
                await session.execute(
                    text("SELECT 1 FROM veda_orders WHERE run_id = :run_id LIMIT 1"),
                    {"run_id": run_id},
                )
            ).first()
        if found is not None:
            return
        await asyncio.sleep(interval)


async def _wait_for(predicate: Any, *, timeout: float = 5.0, interval: float = 0.02) -> None:
    """Poll a condition with a ceiling, so a missing tick fails this case instead of hanging the run."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    raise AssertionError(f"condition still false after {timeout}s")
