"""Gate S1b: a stop must flatten the account it traded, and a stranger must not be able to stop it.

Two ruled requirements, one file, because they are the same door: the stop of a run.

**Flatten.** Stopping a *paper/live* run liquidates the account — exactly one
``close_all_positions``, and no *new* order placed while doing it. Stopping a *backtest*
sends nothing at all, because there is no account (that half is the trap pin in
``test_a_backtest_stop_sends_no_broker_call``). Measured today, on this checkout:
``close_all_positions`` exists only on ``AlpacaAdapter``
(``src/veda/adapters/alpaca_adapter.py:622``, which already passes ``cancel_orders=True``),
``cancel_all_orders`` (``:617``) has no caller anywhere in ``src/``, and
``src/veda/interfaces.py`` declares **neither** name — while ``VedaService._adapter`` is
typed as that ABC. So nothing on any stop path can flatten anything, and cases 1 and 3
are red for exactly that reason.

**Perimeter.** ``POST /api/v1/runs/{id}/stop`` is token-only, always on, independent of
``environment``, and fail-closed when no token exists to check against. The ruled reason
loopback is *not* the credential: every serving shape puts a proxy in front of this
backend — ``haro/src/api/client.ts:10`` calls same-origin ``/api/v1``,
``haro/vite.config.ts:27-30`` proxies it in dev, ``docker/frontend/nginx.conf:18-22``
proxies it in prod and already sets ``X-Real-IP``/``X-Forwarded-For``, which nothing in
``src/glados/app.py`` reads (verified by grep: no reader). So "the peer is loopback"
describes their own proxy, never the caller — and no test here trusts a loopback peer.
Measured today: the middleware (``src/glados/app.py:391-429``) is complete but is only
consulted when ``SecurityConfig.is_auth_required(environment)``
(``src/config.py:205-209`` → true only for ``production``), and ``environment`` defaults to
``development`` (``src/config.py:229``) — so an uncredentialed peer gets a 200 and the run
stops. ``DELETE /api/v1/orders/{id}`` is deliberately not tested here: its service is
still ``MockOrderService`` (out of scope by ruling).

What is production's own: ``create_app`` + the real ``lifespan`` (the same subscriptions
S1 pinned), the real ``PostgresEventLog``, the real ``RunManager`` with real ``RunContext``
cleanup (``src/glados/services/run_manager.py:296``), the real ``RealtimeClock`` /
``BacktestClock`` and their tick callbacks, the real ``StrategyRunner``, and the real auth
middleware reached through the real ASGI stack.

Two seams, both named, both monkeypatched before the machinery runs and never inside it:

1. *The broker.* ``create_adapter_for_mode`` is patched before the lifespan (the shape the
   reviewer approved for S1) so ``VedaService._adapter`` is the recording fake; the test
   asserts ``app.state.veda_service._adapter is adapter``, so a red can never be a fixture
   accident. No test here may reach the network: the fake answers ``submit_order``,
   ``connect``, ``disconnect``, ``close_all_positions`` and ``cancel_all_orders`` by
   recording, and refuses every other method by name.
2. *Which strategy object the loader hands back* (``RegistryStrategyLoader``) and, for
   case 3 only, *when a bar boundary falls* (``calculate_next_bar_start`` → 40 ms out,
   because the shortest timeframe the clock understands is ``1m``). Everything that then
   drives those strategies — clock task, callbacks, runner, cleanup, middleware — is
   production's.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from src.config import AlpacaConfig, SecurityConfig, WeaverConfig, get_test_config
from src.events.protocol import Envelope
from src.events.types import RunEvents
from src.glados.app import create_app, lifespan
from src.glados.clock.base import ClockTick
from src.glados.schemas import RunCreate, RunMode, RunStatus
from src.glados.services.run_manager import Run, RunManager
from src.marvin.base_strategy import ActionType, BaseStrategy, StrategyAction
from src.marvin.exceptions import StrategyNotFoundError
from src.marvin.strategy_loader import StrategyLoader
from src.veda.interfaces import ExchangeAdapter, ExchangeOrder, OrderSubmitResult, TradeActivity
from src.veda.models import (
    AccountInfo,
    OrderIntent,
    OrderStatus,
    Position,
    PositionSide,
    Quote,
    Trade,
)
from src.veda.models import (
    Bar as ExchangeBar,
)


def _position(symbol: str, qty: Decimal) -> Position:
    """A venue position, filled in only as far as the flatten logic reads.

    Per-symbol exit reads ``qty`` and ``side``; the price fields are carried so the type is honest, and a
    flatten that starts sizing off ``market_value`` would be sizing off a number this file invented.
    """
    return Position(
        symbol=symbol,
        qty=qty,
        side=PositionSide.LONG if qty > 0 else PositionSide.SHORT,
        avg_entry_price=Decimal("100"),
        market_value=Decimal("100") * qty,
        unrealized_pnl=Decimal(0),
        unrealized_pnl_percent=Decimal(0),
    )


SYMBOL = "BTC/USD"
TIMEFRAME = "1m"

#: Every bounded await in this file. Long enough that a correct implementation cannot
#: miss it (the work it waits for is milliseconds of in-process calls), short enough that
#: a missing consumer — or a consumer that deadlocks — reports as this gate being red.
BOUND_TIMEOUT_SECONDS = 5.0

#: A peer address from TEST-NET-3 (RFC 5737): routable-looking, never loopback.
PEER_HOST = "203.0.113.7"
PEER_PORT = 54321

CONFIGURED_TOKEN = "s1b-configured-token"

BACKTEST_START = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
BACKTEST_BARS = 60

pytestmark = [pytest.mark.integration]


# =============================================================================
# The only replaced broker: records instead of dialing
# =============================================================================


class RecordingAdapter(ExchangeAdapter):
    """A broker that records calls and never opens a socket.

    Installed as ``VedaService._adapter`` by the fixture, before the lifespan runs.  The
    flatten method lives here first: ``close_all_positions`` is not on the ABC yet
    (module docstring), so today this is an extra method nothing calls, and after S1b it
    is the override under test.  A flatten that instead reaches for a read or a cancel is
    *recorded* — so the assertion, with its message, is what fails rather than the fake.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.submitted: list[OrderIntent] = []
        self.flattens: list[str] = []
        self.closes: list[tuple[str, Decimal]] = []
        # What the venue is pretending to hold. A flatten test sets this; a stop test proves it is untouched.
        self.positions: list[Position] = []
        # Whether a close also moves the position. Left True it behaves like a settled venue; a
        # case sets it False to model the window where the request is accepted and the fill has
        # not been reported, which is when a second press does its damage.
        self.close_moves_position = True
        self.accepted_ids: list[str] = []
        self.cancelled: list[str] = []
        self._connected = False

    async def connect(self) -> None:
        self.calls.append("connect")
        self._connected = True

    async def disconnect(self) -> None:
        self.calls.append("disconnect")
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def submit_order(self, intent: OrderIntent) -> OrderSubmitResult:
        """Record the intent the way the paper lane receives it, and accept it."""
        self.calls.append("submit_order")
        self.submitted.append(intent)
        exchange_order_id = f"fake-exchange-{len(self.submitted):04d}"
        self.accepted_ids.append(exchange_order_id)
        return OrderSubmitResult(
            success=True,
            exchange_order_id=exchange_order_id,
            status=OrderStatus.ACCEPTED,
        )

    async def close_position(self, symbol: str, qty: Decimal) -> None:
        """The per-run exit door (D-21): recorded with its size, never dialed."""
        self.calls.append("close_position")
        self.closes.append((symbol, qty))
        if not self.close_moves_position:
            return f"fake-venue-close-{len(self.closes)}"
        # Sized, not wholesale: the venue decrements a position by the quantity it was given and keeps the
        # symbol alive while any of it remains. Deleting the whole symbol here is what let a flatten that
        # re-asked for the same size look idempotent — the second press met "no position" instead of
        # taking the next run's holding.
        remaining: list[Position] = []
        for held in self.positions:
            if held.symbol != symbol:
                remaining.append(held)
                continue
            left = held.qty - qty
            if left == 0:
                continue
            remaining.append(_position(symbol, left))
        self.positions = remaining
        return f"fake-venue-close-{len(self.closes)}"

    async def close_all_positions(self) -> None:
        """Account-wide liquidation: recorded so a test can prove nothing reaches for it.

        Off the contract since D-21, so production cannot call it; a fake that refused it would hide a
        regression where a leftover account-wide call is what does the damage.
        """
        self.calls.append("close_all_positions")
        self.flattens.append("close_all_positions")
        self.positions = []

    async def cancel_all_orders(self) -> None:
        """Recorded too: cancelling is not flattening, and the assertion says so."""
        self.calls.append("cancel_all_orders")

    def _not_on_this_path(self, method: str) -> None:
        raise AssertionError(
            f"RecordingAdapter.{method} was called. A run stop needs close_all_positions "
            "(and, on the order path, submit_order) only; anything else means either the "
            "fake adapter was installed too late (a real AlpacaAdapter would have dialed "
            "here) or this gate grew a dependency it should not have."
        )

    async def cancel_order(self, exchange_order_id: str) -> bool:
        """Recorded: a stop that leaves its own orders working is the bug this now catches."""
        self.calls.append("cancel_order")
        self.cancelled.append(exchange_order_id)
        return True

    async def get_order(self, exchange_order_id: str) -> ExchangeOrder | None:
        self._not_on_this_path("get_order")
        return None

    async def list_orders(
        self,
        status: OrderStatus | None = None,
        symbols: list[str] | None = None,
        limit: int = 100,
    ) -> list[ExchangeOrder]:
        self._not_on_this_path("list_orders")
        return []

    async def list_trade_activities(
        self,
        *,
        after: datetime,
        until: datetime | None = None,
        page_size: int = 100,
    ) -> list[TradeActivity]:
        self._not_on_this_path("list_trade_activities")
        return []

    async def get_account(self) -> AccountInfo:
        self._not_on_this_path("get_account")
        raise AssertionError("unreachable")

    async def get_positions(self) -> list[Position]:
        """The venue's answer, which is the only source for "what is open" (D-21)."""
        self.calls.append("get_positions")
        return list(self.positions)

    async def get_position(self, symbol: str) -> Position | None:
        self.calls.append("get_position")
        return next((p for p in self.positions if p.symbol == symbol), None)

    async def get_bars(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime | None = None,
        limit: int | None = None,
    ) -> list[ExchangeBar]:
        self._not_on_this_path("get_bars")
        return []

    async def get_latest_bar(self, symbol: str) -> ExchangeBar | None:
        self._not_on_this_path("get_latest_bar")
        return None

    async def get_latest_quote(self, symbol: str) -> Quote | None:
        self._not_on_this_path("get_latest_quote")
        return None

    async def get_latest_trade(self, symbol: str) -> Trade | None:
        self._not_on_this_path("get_latest_trade")
        return None

    async def stream_bars(self, symbols: list[str]) -> AsyncIterator[ExchangeBar]:
        self._not_on_this_path("stream_bars")

    async def stream_quotes(self, symbols: list[str]) -> AsyncIterator[Quote]:
        self._not_on_this_path("stream_quotes")


# =============================================================================
# The smallest things that decide
# =============================================================================


class SilentStrategy(BaseStrategy):
    """Decides nothing. The run exists to be stopped, not to trade."""

    async def on_tick(self, tick: ClockTick) -> list[StrategyAction]:
        return []

    async def on_data(self, data: dict) -> list[StrategyAction]:
        return []


class StopOnceStrategy(BaseStrategy):
    """Asks for a stop on the first tick, then decides nothing.

    ``ActionType.STOP_RUN`` is the only production route to ``run.StopRequested``
    (``src/marvin/strategy_runner.py:259-268``), so the event arrives from inside the
    clock's own task and not from a test appending an envelope.
    """

    def __init__(self) -> None:
        super().__init__()
        self.ticks_seen = 0

    async def on_tick(self, tick: ClockTick) -> list[StrategyAction]:
        self.ticks_seen += 1
        if self.ticks_seen == 1:
            return [StrategyAction(type=ActionType.STOP_RUN)]
        return []

    async def on_data(self, data: dict) -> list[StrategyAction]:
        return []


class ParkedStrategy(BaseStrategy):
    """Holds the first tick open, so the run is verifiably *mid-flight* when it is stopped.

    ``in_tick`` is set from inside the tick callback, which means the ``RunContext``
    exists, the clock task is inside ``_emit_tick``, and ``stop()`` therefore has a live
    context to clean up. Without this, a backtest would be ``COMPLETED`` and its context
    popped before any test could stop it.
    """

    def __init__(self) -> None:
        super().__init__()
        self.in_tick = asyncio.Event()
        self.release = asyncio.Event()

    async def on_tick(self, tick: ClockTick) -> list[StrategyAction]:
        self.in_tick.set()
        await self.release.wait()
        return []

    async def on_data(self, data: dict) -> list[StrategyAction]:
        return []


class RegistryStrategyLoader(StrategyLoader):
    """Returns the strategy a test registered for that ``strategy_id``.

    ``_start_live``/``_start_backtest`` load through the loader and the lifespan installs
    ``PluginStrategyLoader``, which scans ``src/marvin/strategies/`` — a gate's throwaway
    strategy is not a file on that path, and S1's stated deviation was to skip
    ``RunManager.start`` entirely. This seam keeps ``start`` production's own: one
    ``BaseStrategy`` object comes back, and everything that drives it is real.
    """

    def __init__(self) -> None:
        self.strategies: dict[str, BaseStrategy] = {}

    def load(self, strategy_id: str) -> BaseStrategy:
        try:
            return self.strategies[strategy_id]
        except KeyError as exc:
            raise StrategyNotFoundError(strategy_id) from exc


# =============================================================================
# Production wiring, with the adapter and the loader swapped
# =============================================================================


@dataclass
class WeaverHarness:
    """The running app plus the pieces a test drives, and a bounded teardown."""

    app: FastAPI
    adapter: RecordingAdapter
    loader: RegistryStrategyLoader
    started: list[str] = field(default_factory=list)

    @property
    def run_manager(self) -> RunManager:
        return self.app.state.run_manager  # type: ignore[no-any-return]

    @property
    def event_log(self) -> Any:
        return self.app.state.event_log

    async def create_run(
        self,
        mode: RunMode,
        strategy: BaseStrategy,
        *,
        extra_config: dict[str, Any] | None = None,
    ) -> Run:
        """A real ``runs`` row whose ``strategy_id`` resolves to this strategy object."""
        strategy_id = f"s1b-{uuid4().hex[:12]}"
        self.loader.strategies[strategy_id] = strategy
        config: dict[str, Any] = {"symbols": [SYMBOL], "timeframe": TIMEFRAME}
        config.update(extra_config or {})
        return await self.run_manager.create(
            RunCreate(strategy_id=strategy_id, mode=mode, config=config)
        )

    async def start(self, run_id: str) -> Run:
        self.started.append(run_id)
        return await self.run_manager.start(run_id)

    def start_in_background(self, run_id: str) -> asyncio.Task[Run]:
        """``RunManager.start`` as a task — a backtest runs to completion inside it."""
        self.started.append(run_id)
        return asyncio.create_task(self.run_manager.start(run_id))

    async def reap(self) -> None:
        """Stop whatever is still running, bounded — teardown may never outrun the gate."""
        for run_id in self.started:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    self.run_manager.stop(run_id),
                    timeout=BOUND_TIMEOUT_SECONDS,
                )


@pytest_asyncio.fixture
async def weaver(
    clean_tables: None,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[WeaverHarness]:
    """The real app through the real lifespan, with paper credentials that look real.

    Same shape as ``tests/integration/veda/test_paper_order_end_to_end.py``: dummy paper
    values make ``has_paper_credentials`` true (so the lifespan builds a ``VedaService``
    and the mode can never be ``live``) and the factory is patched before the lifespan, so
    the dummy key is never sent anywhere.
    """
    settings = get_test_config()
    settings.alpaca = AlpacaConfig(
        paper_api_key="s1b-dummy-paper-key",
        paper_api_secret="s1b-dummy-paper-secret",
    )
    assert settings.alpaca.has_paper_credentials, (
        "precondition: the lifespan only builds a VedaService when credentials look present"
    )
    assert not settings.alpaca.has_live_credentials, (
        "precondition: paper credentials must win, so no live mode is reachable"
    )

    adapter = RecordingAdapter()
    loader = RegistryStrategyLoader()

    def _factory_that_never_dials(
        credentials: Any = None, use_mock: bool = False
    ) -> ExchangeAdapter:
        return adapter

    monkeypatch.setattr(
        "src.veda.adapters.factory.create_adapter_for_mode",
        _factory_that_never_dials,
    )
    # The target holds only because app.py:227 imports PluginStrategyLoader *inside*
    # lifespan — a function-local import resolves the attribute at call time.  Move that
    # import to module level someday and this stops injecting silently, which is why the
    # adapter seam above asserts rather than hopes.
    monkeypatch.setattr("src.marvin.strategy_loader.PluginStrategyLoader", lambda: loader)

    app = create_app(settings=settings)
    async with lifespan(app):
        assert app.state.veda_service is not None, (
            "no VedaService was wired, so the flatten has nothing to be sent through and "
            "every case here would be red for the wrong reason. Either the fake adapter "
            "was not installed before the lifespan (a real adapter was built and its "
            "connect failed — see the warning at src/glados/app.py:205-211) or the "
            "credentials precondition above stopped holding."
        )
        assert app.state.veda_service._adapter is adapter, (
            "VedaService is holding an adapter this fixture did not install — a real "
            "broker call is possible"
        )
        harness = WeaverHarness(app=app, adapter=adapter, loader=loader)
        yield harness
        await harness.reap()


# =============================================================================
# HTTP from a peer that is not this machine
# =============================================================================


def _serving_settings(api_token: str) -> WeaverConfig:
    """Config as a default, non-production deployment has it: environment unset, key set.

    ``get_test_config()`` deliberately ships ``auth_required=True`` (see the guardrail in
    ``tests/unit/glados/test_auth_middleware.py::test_test_config_auth_enabled_by_default``)
    — using it as-is would hide the finding these cases carry, because the middleware
    would already be on. So ``environment`` goes back to the shipped default and
    ``auth_required`` is left at the unset default that resolves from it.
    """
    settings = get_test_config().model_copy(
        update={
            "environment": "development",
            "security": SecurityConfig(api_token=api_token),
        }
    )
    # No adapter at all: the perimeter is decided before any handler runs, so these three
    # cases need no broker and must not be able to reach one (mirrors
    # tests/integration/test_live_window_bars.py:65-89).
    settings.alpaca = AlpacaConfig()
    assert settings.environment == "development"
    assert settings.security.auth_required is None
    assert settings.security.api_token == api_token
    assert not settings.alpaca.has_paper_credentials, "precondition: start credless"
    assert not settings.alpaca.has_live_credentials, "precondition: start credless"
    return settings


@asynccontextmanager
async def _serving_app(api_token: str) -> AsyncIterator[FastAPI]:
    """The real app through the real lifespan, configured as the default deployment is."""
    settings = _serving_settings(api_token)
    assert not settings.security.is_auth_required(settings.environment), (
        "precondition this gate rests on: with environment=development the auth middleware "
        "is skipped (src/config.py:205-209, src/glados/app.py:401), which is why an "
        "uncredentialed peer is served today"
    )
    app = create_app(settings=settings)
    async with lifespan(app):
        yield app


@pytest_asyncio.fixture
async def serving_app_with_token(clean_tables: None) -> AsyncIterator[FastAPI]:
    """The default deployment, with a shared token configured (the phone has it)."""
    async with _serving_app(CONFIGURED_TOKEN) as app:
        yield app


@pytest_asyncio.fixture
async def serving_app_without_token(clean_tables: None) -> AsyncIterator[FastAPI]:
    """The default deployment with **no** token: nothing can supply a credential."""
    async with _serving_app("") as app:
        yield app


async def _pending_paper_run(app: FastAPI) -> Run:
    """A real run row, not started. The auth decision happens before the handler runs."""
    return await app.state.run_manager.create(  # type: ignore[no-any-return]
        RunCreate(
            strategy_id="s1b-perimeter",
            mode=RunMode.PAPER,
            config={"symbols": [SYMBOL], "timeframe": TIMEFRAME},
        )
    )


async def _stop_from_peer(
    app: FastAPI,
    run_id: str,
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """POST the stop over the real ASGI stack, from a peer that is not loopback.

    The peer is passed explicitly because ``httpx.ASGITransport``'s own default is
    ``("127.0.0.1", 123)`` — loopback, which the ruling says describes the proxy in front
    of the backend and never the caller. Trusting it would pass these cases for the wrong
    reason.
    """
    transport = httpx.ASGITransport(app=app, client=(PEER_HOST, PEER_PORT))
    async with httpx.AsyncClient(transport=transport, base_url="http://weaver.test") as client:
        return await client.post(f"/api/v1/runs/{run_id}/stop", headers=headers or {})


async def _status_of(app: FastAPI, run_id: str) -> RunStatus | None:
    run = await app.state.run_manager.get(run_id)
    return None if run is None else run.status


async def _reap(*tasks: asyncio.Task[Any]) -> None:
    """Drive leftover tasks to completion, bounded."""
    if not tasks:
        return
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True),
            timeout=BOUND_TIMEOUT_SECONDS,
        )


# =============================================================================
# The flatten half
# =============================================================================


async def test_stopping_a_paper_run_sends_no_broker_call_at_all(weaver: WeaverHarness) -> None:
    """A stop closes nothing. It was never allowed to place an order, and since D-21 it may not close one.

    The entrance is ``RunManager.stop`` — the very call ``POST /api/v1/runs/{id}/stop`` makes. Going through
    the route would weld this to the auth ruling rather than the money ruling under test.

    This is D-21's assertion, and it is stronger than the one it replaces: the old case demanded exactly one
    account-wide flatten per stop; this one demands no position-touching call of any kind. The press is twice
    over, because a double-click on a phone is the shape that used to liquidate twice.
    """
    run = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    started = await weaver.start(run.id)
    assert started.status is RunStatus.RUNNING, (
        f"the paper run is {started.status}, not RUNNING: there was no running run to stop, and the "
        "call counts below would be measuring a run that never started"
    )
    weaver.adapter.positions = [_position(SYMBOL, Decimal(3))]

    submits_before = len(weaver.adapter.submitted)
    closes_before = len(weaver.adapter.closes)
    flattens_before = len(weaver.adapter.flattens)

    await weaver.run_manager.stop(run.id)
    await weaver.run_manager.stop(run.id)

    submits = len(weaver.adapter.submitted) - submits_before
    closes = len(weaver.adapter.closes) - closes_before
    flattens = len(weaver.adapter.flattens) - flattens_before
    assert submits == 0, f"the stop placed {submits} new order(s): stopping is not trading"
    assert closes == 0, (
        f"the stop issued {closes} per-symbol close(s): Stop does not touch the account (D-21), "
        "flattening is its own deliberate act, reachable at POST /runs/{id}/flatten"
    )
    assert flattens == 0, (
        f"the stop issued {flattens} account-wide liquidation(s): close_all_positions is off the adapter "
        "contract precisely so that no production path can reach it (D-21, F-40)"
    )
    assert weaver.adapter.positions, (
        "the run's position is gone from the venue after a Stop: what the owner presses when he"
        " says 'stop' must not be a liquidation he has to re-explain to himself afterwards"
    )
    assert run.status is RunStatus.STOPPED, (
        "the run did not stop either, so this guard stopped nothing"
    )


async def test_stopping_a_run_that_never_started_sends_no_broker_call(
    weaver: WeaverHarness,
) -> None:
    """A PENDING run placed nothing, so stopping it must not liquidate anything.

    This is the case the perimeter fixtures cannot see: they zero the credentials on
    purpose (`_serving_settings`), so there is no `VedaService` and no flatten to reach
    — a flatten guard written there would pass vacuously.  It runs on `weaver`, where a
    real `VedaService` holds the recording adapter.

    Why it is money and not tidiness: two runs share one account, and the shipped UI's
    Stop button reaches a PENDING run (`haro/src/api/runs.ts:51`).  Run A, never started,
    would otherwise liquidate run B's positions on one click.
    """
    run = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    assert run.status is RunStatus.PENDING and run.started_at is None, (
        "the fixture handed back a run that already started; this case would then be "
        "measuring the started path, which the case above covers"
    )

    await weaver.run_manager.stop(run.id)

    assert weaver.adapter.flattens == [] and weaver.adapter.closes == [], (
        f"stopping a run that never started touched the account: {len(weaver.adapter.flattens)} "
        f"account-wide and {len(weaver.adapter.closes)} per-symbol close(s). A PENDING run opened nothing, "
        "so its Stop button may not close anything belonging to another run in the same account"
    )
    assert run.status is RunStatus.STOPPED, (
        "the run is not STOPPED either, so the refusal was not a guard — the stop just "
        "did not happen at all"
    )


async def test_a_backtest_stop_sends_no_broker_call(weaver: WeaverHarness) -> None:
    """TRAP PIN — a backtest stop sends nothing to the broker. This test may not be
    "fixed" by deletion.

    ``RunManager.stop()`` (``src/glados/services/run_manager.py:757-791``) calls the
    *shared* ``_cleanup_run_context`` (``:296``) for **every** mode (``:781``). The moment
    anyone puts a flatten in that shared cleanup, this test moves or breaks — that is its
    whole purpose, and it is why it is green today and must stay green: a backtest has no
    account, and answering "is it flat?" with a broker call would be answering a money
    question about a thing that holds no money.

    The backtest is stopped *mid-flight* on purpose: the strategy parks the first tick, so
    the ``RunContext`` is alive and ``stop()`` really is the thing that tears it down. Its
    terminal status is deliberately not asserted — a stopped and a completing backtest
    race on that field (``run_manager.py:740-742`` even guards for it), and who wins is a
    different question from who gets called.
    """
    strategy = ParkedStrategy()
    run = await weaver.create_run(
        RunMode.BACKTEST,
        strategy,
        extra_config={
            "backtest_start": BACKTEST_START.isoformat(),
            "backtest_end": (BACKTEST_START + timedelta(minutes=BACKTEST_BARS)).isoformat(),
        },
    )

    calls_before = list(weaver.adapter.calls)
    start_task = weaver.start_in_background(run.id)
    try:
        try:
            await asyncio.wait_for(strategy.in_tick.wait(), timeout=BOUND_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            raise AssertionError(
                "the backtest never reached its first tick, so the stop below would have "
                "had no RunContext to clean and this case would prove nothing. Fixture "
                "problem, not the finding."
            ) from exc
        await weaver.run_manager.stop(run.id)
    finally:
        strategy.release.set()
        await _reap(start_task)

    assert weaver.adapter.calls == calls_before, (
        f"a backtest stop reached the broker: {weaver.adapter.calls[len(calls_before) :]}. "
        "Backtest mode owns no account, so no broker call is correct — which is exactly "
        "why the flatten may not live in the shared _cleanup_run_context "
        "(src/glados/services/run_manager.py:296, reached from stop() at :781 for every "
        "mode)."
    )


async def test_stop_requested_from_a_tick_stops_the_run(
    weaver: WeaverHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``run.StopRequested`` must stop the run, inside a deadline — and the deadline is the guard.

    Driven the way the tick path drives it, not by appending an envelope from the test:
    the run is started for real, and its strategy returns ``ActionType.STOP_RUN`` on its
    first tick, which is the only production producer of ``run.StopRequested``
    (``StrategyRunner._emit_stop_run``, ``src/marvin/strategy_runner.py:259-268``). The
    event therefore arrives *inside the clock's own task*, from the callback that task
    awaits (``src/glados/clock/base.py:155-161``). That is what makes this case the
    re-entrancy guard: an implementation that calls ``RunManager.stop()`` straight from
    the tick callback cannot get out — ``BaseClock.stop()`` cancels and awaits the very
    task it is running on (``:94-105``), and ``_cleanup_run_context`` cancels and gathers
    ``ctx.background_tasks`` as well (``src/glados/services/run_manager.py:315-321``). So
    the assertion is one bounded ``asyncio.wait_for`` and no poll loop: a missing consumer
    and a deadlock both fail the same deadline, and neither hangs the suite.

    The only seam is *when a bar boundary falls*. ``RealtimeClock`` fires on wall-clock bar
    boundaries (``src/glados/clock/realtime.py:76-90``) and the shortest timeframe the
    clock parses is ``1m`` (``src/glados/clock/utils.py:20-28``), so an untouched gate
    would spend most of a minute waiting for one tick. ``calculate_next_bar_start`` is
    patched to put the next boundary 40 ms out; ``_tick_loop``, ``_sleep_until``,
    ``_emit_tick``, the task ``start()`` creates, and ``BaseClock.stop()`` are production.
    """
    monkeypatch.setattr(
        "src.glados.clock.realtime.calculate_next_bar_start",
        lambda now, _timeframe: now + timedelta(milliseconds=40),
    )
    strategy = StopOnceStrategy()
    run = await weaver.create_run(RunMode.PAPER, strategy)

    saw_stop_requested = asyncio.Event()
    saw_stopped = asyncio.Event()

    async def watch(envelope: Envelope) -> None:
        """An ordinary in-process subscriber — the SSE broadcaster's own entrance."""
        if envelope.run_id != run.id:
            return
        if envelope.type == RunEvents.STOP_REQUESTED:
            saw_stop_requested.set()
        elif envelope.type == RunEvents.STOPPED:
            saw_stopped.set()

    # Subscribed before the start, so nothing in the run's own lifecycle is missed.
    unsubscribe: Callable[[], None] = await weaver.event_log.subscribe(watch)
    try:
        await weaver.start(run.id)

        try:
            await asyncio.wait_for(saw_stop_requested.wait(), timeout=BOUND_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            raise AssertionError(
                f"no run.StopRequested reached the event log within "
                f"{BOUND_TIMEOUT_SECONDS}s ({strategy.ticks_seen} tick(s) reached the "
                "strategy). That is this gate failing to reach the machinery, not the "
                "finding: the producer has to run before the missing consumer can be "
                "blamed for anything."
            ) from exc

        try:
            await asyncio.wait_for(saw_stopped.wait(), timeout=BOUND_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            raise AssertionError(
                f"run {run.id} never reached STOPPED within {BOUND_TIMEOUT_SECONDS}s of "
                "its own run.StopRequested, and the strategy's tick did fire. Nothing "
                "consumes run.StopRequested in src/ (measured: the constant is "
                "src/events/types.py:131, the only producer is "
                "src/marvin/strategy_runner.py:262), so a strategy asking to stop is "
                "ignored and the run keeps trading. If this deadline fails while a "
                "consumer exists, look for a stop() called from inside the tick callback: "
                "it cannot await its own clock task (src/glados/clock/base.py:94-105)."
            ) from exc

        assert run.status is RunStatus.STOPPED, run.status
    finally:
        unsubscribe()


# =============================================================================
# The perimeter half
# =============================================================================


async def test_a_lan_peer_without_a_token_cannot_stop_a_run(
    serving_app_with_token: FastAPI,
) -> None:
    """A peer off this machine, with no credential, must be refused with 401.

    401, exactly: a missing credential is an authentication failure, and the middleware
    already answers that way when it runs at all (``src/glados/app.py:424-429``). 403
    would claim the caller was identified and not permitted, which is not what is being
    ruled here; 503 is reserved for the server having no secret to check against — see
    ``test_no_key_configured_refuses``.
    """
    run = await _pending_paper_run(serving_app_with_token)

    response = await _stop_from_peer(serving_app_with_token, run.id)

    assert response.status_code == 401, (
        f"a peer at {PEER_HOST} with no credential got {response.status_code} instead of "
        "401 — a device on the LAN can stop a run today, and after S1b that means it can "
        "flatten an account. The middleware is complete "
        "(src/glados/app.py:391-429); it is simply never consulted, because it is gated "
        "on SecurityConfig.is_auth_required(environment) (src/config.py:205-209 → true "
        "only for production) and environment defaults to development "
        "(src/config.py:229). The ruling is token-only and always on, independent of "
        "environment: every serving shape puts a proxy in front of this backend "
        "(haro/src/api/client.ts:10, haro/vite.config.ts:27-30, "
        "docker/frontend/nginx.conf:18-22), so peer-address is not a credential."
    )
    assert await _status_of(serving_app_with_token, run.id) is RunStatus.PENDING, (
        "the request was refused but the run stopped anyway: the decision was made in the "
        "handler, after the door it should have been stopped at"
    )


async def test_a_lan_peer_carrying_the_key(serving_app_with_token: FastAPI) -> None:
    """The owner's phone: same non-loopback peer, holding the configured token → 200.

    Green today (dev auth is off) and it must stay green after the change — the point of
    the ruling is to close the door to strangers, not to lock the owner out of their own
    system. The header name is read from settings rather than hard-coded, because it is
    the header the middleware already compares (``src/glados/app.py:415-422``, which also
    accepts ``Authorization: Bearer``).
    """
    header = serving_app_with_token.state.settings.security.api_key_header
    run = await _pending_paper_run(serving_app_with_token)

    response = await _stop_from_peer(
        serving_app_with_token,
        run.id,
        headers={header: CONFIGURED_TOKEN},
    )

    assert response.status_code == 200, (
        f"the owner's token got {response.status_code} from a non-loopback peer: the "
        f"perimeter must be about the credential, not the address ({PEER_HOST} is as "
        "valid a place to hold the key as this machine is)"
    )
    assert await _status_of(serving_app_with_token, run.id) is RunStatus.STOPPED


async def test_no_key_configured_refuses(serving_app_without_token: FastAPI) -> None:
    """No token configured, so nobody can supply one: the stop route refuses with 503.

    Fail-closed. A money-affecting action is never left open *because a secret is
    missing* — "no secret" is a server misconfiguration, which is what 503 says, and the
    existing middleware's 500 for that state (``src/glados/app.py:404-413``) is the same
    instinct on the wrong side of the ruling: it only fires when auth is already on, so
    today this route answers 200.
    """
    run = await _pending_paper_run(serving_app_without_token)

    response = await _stop_from_peer(serving_app_without_token, run.id)

    assert response.status_code == 503, (
        f"a stop request got {response.status_code} with no token configured anywhere: a "
        "money-affecting route is open precisely because its secret is absent. The ruled "
        "answer is 503 (fail closed, and say why)."
    )
    assert await _status_of(serving_app_without_token, run.id) is RunStatus.PENDING, (
        "the request was refused but the run stopped anyway"
    )
