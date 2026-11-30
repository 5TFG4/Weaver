"""
Tests for Event Pipeline Wiring — M8-P1 Package B

TDD tests for:
- B.1: PostgresEventLog direct subscriber dispatch (D-1)
- B.2: DomainRouter wiring in app lifespan (D-4)
- B.3: InMemoryEventLog fallback in no-DB mode
- B.4: SSE subscriber integration (event → subscriber → broadcaster)
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.events.log import InMemoryEventLog
from src.events.protocol import Envelope
from src.glados.app import handle_live_fetch_window
from src.veda.exceptions import SourceUnavailable
from src.walle.repositories.bar_repository import Bar


def _appended(event_log: InMemoryEventLog) -> list[Envelope]:
    """Everything the log accepted, in append order.

    Reads the log's own storage: the closed loop is about what landed in the log, and
    there is no public reader on the in-memory implementation.
    """
    return list(event_log._events)


# =============================================================================
# B.1: PostgresEventLog Direct Subscriber Dispatch (D-1)
# =============================================================================


class TestPostgresEventLogDirectDispatch:
    """
    D-1: PostgresEventLog.append() must dispatch to in-process subscribers
    directly (same as InMemoryEventLog), in addition to pg_notify().
    """

    async def test_append_fires_legacy_subscriber_callbacks(self) -> None:
        """After DB write, legacy subscribers (via subscribe()) should fire."""
        from src.events.log import PostgresEventLog

        # Create PostgresEventLog with mocked session factory
        mock_session = AsyncMock()
        mock_event = MagicMock()
        mock_event.id = 42
        mock_session.add = MagicMock()
        mock_session.flush = AsyncMock()
        mock_session.execute = AsyncMock()
        mock_session.commit = AsyncMock()

        # Make the session context manager work
        mock_session_factory = MagicMock()
        mock_session_factory.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session_factory.return_value.__aexit__ = AsyncMock(return_value=False)

        event_log = PostgresEventLog(session_factory=mock_session_factory)

        # Subscribe a callback
        received = []

        async def on_event(envelope: Envelope) -> None:
            received.append(envelope)

        await event_log.subscribe(on_event)

        # Append an event
        envelope = Envelope(
            type="test.Event",
            producer="test",
            payload={"key": "value"},
        )

        with patch("src.walle.models.OutboxEvent", return_value=mock_event):
            await event_log.append(envelope)

        # Legacy subscriber MUST fire directly (D-1 requirement)
        assert len(received) == 1
        assert received[0].type == "test.Event"

    async def test_append_fires_filtered_subscriber_callbacks(self) -> None:
        """After DB write, filtered subscribers should fire for matching events."""
        from src.events.log import PostgresEventLog

        mock_session = AsyncMock()
        mock_event = MagicMock()
        mock_event.id = 42
        mock_session.add = MagicMock()
        mock_session.flush = AsyncMock()
        mock_session.execute = AsyncMock()
        mock_session.commit = AsyncMock()

        mock_session_factory = MagicMock()
        mock_session_factory.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session_factory.return_value.__aexit__ = AsyncMock(return_value=False)

        event_log = PostgresEventLog(session_factory=mock_session_factory)

        # Subscribe filtered
        received = []

        async def on_event(envelope: Envelope) -> None:
            received.append(envelope)

        await event_log.subscribe_filtered(
            event_types=["orders.Created"],
            callback=on_event,
        )

        # Append matching event
        matching = Envelope(type="orders.Created", producer="test", payload={})
        # Append non-matching event
        non_matching = Envelope(type="run.Started", producer="test", payload={})

        with patch("src.walle.models.OutboxEvent", return_value=mock_event):
            await event_log.append(matching)
            await event_log.append(non_matching)

        # Only matching event should be received
        assert len(received) == 1
        assert received[0].type == "orders.Created"

    async def test_subscriber_error_does_not_block_others(self) -> None:
        """One subscriber's error should not prevent others from receiving."""
        from src.events.log import PostgresEventLog

        mock_session = AsyncMock()
        mock_event = MagicMock()
        mock_event.id = 42
        mock_session.add = MagicMock()
        mock_session.flush = AsyncMock()
        mock_session.execute = AsyncMock()
        mock_session.commit = AsyncMock()

        mock_session_factory = MagicMock()
        mock_session_factory.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session_factory.return_value.__aexit__ = AsyncMock(return_value=False)

        event_log = PostgresEventLog(session_factory=mock_session_factory)

        received = []

        async def bad_subscriber(envelope: Envelope) -> None:
            raise RuntimeError("subscriber crash")

        async def good_subscriber(envelope: Envelope) -> None:
            received.append(envelope)

        await event_log.subscribe(bad_subscriber)
        await event_log.subscribe(good_subscriber)

        envelope = Envelope(type="test.Event", producer="test", payload={})

        with patch("src.walle.models.OutboxEvent", return_value=mock_event):
            await event_log.append(envelope)

        # Good subscriber should still receive despite bad subscriber error
        assert len(received) == 1

    async def test_behavioral_parity_with_in_memory(self) -> None:
        """
        N-07: PostgresEventLog and InMemoryEventLog must behave identically
        for in-process subscriber dispatch.
        """
        # Test InMemoryEventLog behavior as baseline
        in_memory = InMemoryEventLog()
        memory_received = []

        async def on_memory(e: Envelope) -> None:
            memory_received.append(e)

        await in_memory.subscribe(on_memory)

        envelope = Envelope(type="test.Event", producer="test", payload={"a": 1})
        await in_memory.append(envelope)

        assert len(memory_received) == 1
        assert memory_received[0].type == "test.Event"

        # PostgresEventLog should produce the same behavior
        from src.events.log import PostgresEventLog

        mock_session = AsyncMock()
        mock_event = MagicMock()
        mock_event.id = 1
        mock_session.add = MagicMock()
        mock_session.flush = AsyncMock()
        mock_session.execute = AsyncMock()
        mock_session.commit = AsyncMock()

        mock_sf = MagicMock()
        mock_sf.return_value.__aenter__ = AsyncMock(return_value=mock_session)
        mock_sf.return_value.__aexit__ = AsyncMock(return_value=False)

        postgres = PostgresEventLog(session_factory=mock_sf)
        pg_received = []

        async def on_pg(e: Envelope) -> None:
            pg_received.append(e)

        await postgres.subscribe(on_pg)

        with patch("src.walle.models.OutboxEvent", return_value=mock_event):
            await postgres.append(envelope)

        # Both should dispatch to subscribers
        assert len(pg_received) == len(memory_received)
        assert pg_received[0].type == memory_received[0].type


# =============================================================================
# B.2: DomainRouter Wiring in App Lifespan (D-4)
# =============================================================================


class TestDomainRouterWiring:
    """D-4: DomainRouter should be wired as standalone singleton in lifespan."""

    async def test_domain_router_routes_strategy_to_backtest(self) -> None:
        """strategy.FetchWindow should route to backtest.FetchWindow for backtest runs."""
        from tests.factories.runs import create_run_manager_with_deps

        from src.events.log import InMemoryEventLog
        from src.glados.schemas import RunCreate, RunMode
        from src.glados.services.domain_router import DomainRouter

        event_log = InMemoryEventLog()
        run_manager = create_run_manager_with_deps(event_log=event_log)

        # Create a backtest run
        run = await run_manager.create(
            RunCreate(
                strategy_id="sma_cross",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["AAPL"],
                    "timeframe": "1m",
                    "backtest_start": "2024-01-01T00:00:00Z",
                    "backtest_end": "2024-12-31T00:00:00Z",
                },
            )
        )

        router = DomainRouter(event_log=event_log, run_manager=run_manager)

        # Subscribe to capture routed events
        routed = []

        async def on_routed(e: Envelope) -> None:
            routed.append(e)

        await event_log.subscribe(on_routed)

        # Emit a strategy.FetchWindow event
        strategy_event = Envelope(
            type="strategy.FetchWindow",
            producer="marvin.runner",
            run_id=run.id,
            payload={"symbol": "AAPL", "timeframe": "1m"},
        )

        await router.route(strategy_event)

        # Should be routed to backtest.FetchWindow
        fetch_events = [e for e in routed if e.type == "backtest.FetchWindow"]
        assert len(fetch_events) == 1
        assert fetch_events[0].run_id == run.id
        assert fetch_events[0].payload["symbol"] == "AAPL"

    async def test_domain_router_routes_strategy_to_live(self) -> None:
        """strategy.PlaceRequest should route to live.PlaceOrder for live runs."""
        from tests.factories.runs import create_run_manager_with_deps

        from src.events.log import InMemoryEventLog
        from src.glados.schemas import RunCreate, RunMode
        from src.glados.services.domain_router import DomainRouter

        event_log = InMemoryEventLog()
        run_manager = create_run_manager_with_deps(event_log=event_log)

        run = await run_manager.create(
            RunCreate(
                strategy_id="sma_cross",
                mode=RunMode.LIVE,
                config={"symbols": ["AAPL"], "timeframe": "1m"},
            )
        )

        router = DomainRouter(event_log=event_log, run_manager=run_manager)

        routed = []

        async def on_routed(e: Envelope) -> None:
            routed.append(e)

        await event_log.subscribe(on_routed)

        strategy_event = Envelope(
            type="strategy.PlaceRequest",
            producer="marvin.runner",
            run_id=run.id,
            payload={"symbol": "AAPL", "side": "buy", "qty": "10"},
        )

        await router.route(strategy_event)

        # Should be routed to live.PlaceOrder
        place_events = [e for e in routed if e.type == "live.PlaceOrder"]
        assert len(place_events) == 1
        assert place_events[0].run_id == run.id

    async def test_domain_router_ignores_non_strategy_events(self) -> None:
        """DomainRouter should ignore events not starting with 'strategy.'."""
        from tests.factories.runs import create_run_manager_with_deps

        from src.events.log import InMemoryEventLog
        from src.glados.services.domain_router import DomainRouter

        event_log = InMemoryEventLog()
        run_manager = create_run_manager_with_deps(event_log=event_log)

        router = DomainRouter(event_log=event_log, run_manager=run_manager)

        initial_count = event_log.event_count

        non_strategy = Envelope(
            type="orders.Created",
            producer="veda",
            payload={"order_id": "123"},
        )
        await router.route(non_strategy)

        # No new events should have been appended
        assert event_log.event_count == initial_count


# =============================================================================
# B.3: InMemoryEventLog in No-DB Mode
# =============================================================================


class TestDbUrlRequired:
    """S8: App must require DB_URL to start (InMemoryEventLog fallback removed)."""

    async def test_app_raises_without_db_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """create_app without DB_URL should raise RuntimeError."""
        monkeypatch.delenv("DB_URL", raising=False)

        from src.config import get_test_config
        from src.glados.app import create_app, lifespan

        settings = get_test_config()
        app = create_app(settings=settings)

        with pytest.raises(RuntimeError, match="DB_URL"):
            async with lifespan(app):
                pass


# =============================================================================
# B.4: Event → Subscriber → SSEBroadcaster Integration
# =============================================================================


class TestEventToSSEIntegration:
    """B.4: Events appended to EventLog should reach SSEBroadcaster."""

    async def test_appended_event_reaches_broadcaster(self) -> None:
        """InMemoryEventLog → subscriber → SSEBroadcaster.publish()."""
        from src.glados.sse_broadcaster import SSEBroadcaster

        event_log = InMemoryEventLog()
        broadcaster = SSEBroadcaster()

        # Wire broadcaster as subscriber (same as app lifespan does)
        published = []

        async def on_event(envelope: Envelope) -> None:
            await broadcaster.publish(envelope.type, envelope.payload)
            published.append(envelope)

        await event_log.subscribe(on_event)

        # Append an event
        envelope = Envelope(
            type="run.Started",
            producer="glados.run_manager",
            payload={"run_id": "run-1", "status": "running"},
        )
        await event_log.append(envelope)

        # Event should have reached the broadcaster
        assert len(published) == 1
        assert published[0].type == "run.Started"

    async def test_domain_router_event_reaches_broadcaster(self) -> None:
        """DomainRouter routed event → EventLog → SSEBroadcaster chain."""
        from tests.factories.runs import create_run_manager_with_deps

        from src.glados.schemas import RunCreate, RunMode
        from src.glados.services.domain_router import DomainRouter
        from src.glados.sse_broadcaster import SSEBroadcaster

        event_log = InMemoryEventLog()
        broadcaster = SSEBroadcaster()
        run_manager = create_run_manager_with_deps(event_log=event_log)

        # Create a backtest run
        run = await run_manager.create(
            RunCreate(
                strategy_id="sma_cross",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["AAPL"],
                    "timeframe": "1m",
                    "backtest_start": "2024-01-01T00:00:00Z",
                    "backtest_end": "2024-12-31T00:00:00Z",
                },
            )
        )

        router = DomainRouter(event_log=event_log, run_manager=run_manager)

        # Wire broadcaster
        broadcasted = []

        async def on_event(envelope: Envelope) -> None:
            await broadcaster.publish(envelope.type, envelope.payload)
            broadcasted.append(envelope)

        await event_log.subscribe(on_event)

        # Route a strategy event
        strategy_event = Envelope(
            type="strategy.FetchWindow",
            producer="marvin.runner",
            run_id=run.id,
            payload={"symbol": "AAPL"},
        )
        await router.route(strategy_event)

        # The routed event should reach the broadcaster
        fetch_events = [e for e in broadcasted if e.type == "backtest.FetchWindow"]
        assert len(fetch_events) == 1


class TestRouteToHandlerClosedLoop:
    """F-01: strategy.PlaceRequest should reach backtest order handler via routing chain."""

    async def test_strategy_place_request_reaches_greta_handler(self) -> None:
        """strategy.PlaceRequest -> DomainRouter -> backtest.PlaceOrder -> GretaService.place_order."""
        from datetime import UTC, datetime
        from unittest.mock import AsyncMock

        from src.glados.schemas import RunMode, RunStatus
        from src.glados.services.domain_router import DomainRouter
        from src.glados.services.run_manager import Run
        from src.greta.greta_service import GretaService

        event_log = InMemoryEventLog()

        mock_bar_repo = AsyncMock()
        mock_bar_repo.get_bars = AsyncMock(return_value=[])
        greta = GretaService(
            run_id="run-123",
            bar_repository=mock_bar_repo,
            event_log=event_log,
        )
        await greta.initialize(
            symbols=["BTC/USD"],
            timeframe="1m",
            start=datetime(2024, 1, 1, tzinfo=UTC),
            end=datetime(2024, 1, 2, tzinfo=UTC),
        )

        run = Run(
            id="run-123",
            strategy_id="test-strategy",
            mode=RunMode.BACKTEST,
            status=RunStatus.RUNNING,
            config={"symbols": ["BTC/USD"], "timeframe": "1m"},
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
        )
        mock_run_manager = AsyncMock()
        mock_run_manager.get = AsyncMock(return_value=run)

        router = DomainRouter(event_log=event_log, run_manager=mock_run_manager)

        strategy_event = Envelope(
            type="strategy.PlaceRequest",
            producer="marvin.runner",
            run_id="run-123",
            payload={
                "symbol": "BTC/USD",
                # S1's contract change: the producer mints the idempotency key.  greta
                # no longer invents one (its `or f"backtest-{uuid4()}"` fallback is
                # deleted), so a payload without it is dropped and logged instead of
                # becoming a phantom order — src/veda/veda_service.py:418 is the mirror.
                "client_order_id": "3f2a6c1e-7b4d-5e9a-8c1b-2d0f4a6b8c10",
                "side": "buy",
                "qty": "1.0",
                "order_type": "market",
            },
        )
        await router.route(strategy_event)

        await asyncio.sleep(0)

        assert len(greta.pending_orders) == 1


class NoRealBrokerClient(BaseException):
    """Raised when a test constructs a real Alpaca trading client.

    ``BaseException`` so it cannot be swallowed by the ``except Exception`` handlers it
    is meant to escape.
    """


@pytest.fixture(autouse=True)
def no_real_trading_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test isolation: nothing in this module may reach a broker.

    A ``TradingClient`` here means the test is making a real HTTPS call, which is slow,
    nondeterministic and was the actual cause of this file's ``APIError: unauthorized``
    failure.  The guard covers *this module's* process only — it says nothing about
    runtime egress, which is a separate control (the ``api.alpaca.markets`` denylist at
    the adapter, P2's) and is not claimed as done anywhere here.
    """
    from src.veda.adapters import alpaca_adapter

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise NoRealBrokerClient(
            "a real TradingClient was constructed inside a unit test; inject a fake adapter instead"
        )

    monkeypatch.setattr(alpaca_adapter, "TradingClient", refuse)


class _FakeBarRepository:
    """A stored-bar source the test controls completely (P2-0: fakes belong in tests).

    Same two read methods ``BarRepository`` offers; the handler under test calls them
    with keywords, exactly as it does in production.
    """

    def __init__(self, *, bars: list[Any] | None = None, fails: bool = False) -> None:
        self._bars = bars if bars is not None else [_fake_bar(i) for i in range(3)]
        self._fails = fails
        self.calls: list[dict[str, Any]] = []

    async def get_bars(self, symbol: str, timeframe: str, start: Any, end: Any) -> list[Any]:
        self.calls.append({"symbol": symbol, "timeframe": timeframe, "start": start, "end": end})
        if self._fails:
            raise SourceUnavailable(f"{symbol}: source refused (test fault)")
        return [bar for bar in self._bars if start <= bar.timestamp <= end]

    async def get_latest_bar(self, symbol: str, timeframe: str) -> Any:
        self.calls.append({"latest": symbol})
        matching = [bar for bar in self._bars if bar.timestamp]
        return max(matching, key=lambda bar: bar.timestamp) if matching else None


def _fake_bar(index: int) -> Any:
    """A stored bar three, two and one minute before ``_FETCH_AS_OF``."""
    return Bar(
        symbol="BTC/USD",
        timeframe="1m",
        timestamp=_FETCH_AS_OF - timedelta(minutes=3 - index),
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100.5"),
        volume=Decimal("7"),
    )


#: The tick the window is asked for.  Production always attaches one
#: (``strategy_runner.py:204-206``), so the closed loop below sends one too.
_FETCH_AS_OF = datetime(2024, 1, 1, 10, 0, tzinfo=UTC)


class TestLiveFetchWindowClosedLoop:
    """Closed-loop proof for live.FetchWindow consumer wiring, with no network.

    The loop is the production one: ``handle_live_fetch_window`` is the function the
    app's lifespan subscribes, so appending a ``live.FetchWindow`` and reading the log
    back exercises the real consumer.  Only the stored-bar source is fake, and it is
    fake on purpose — the point is the wiring, not the database.  Since P2-0 that
    source is the ``BarRepository`` the app builds, so the fake answers with bars the
    test placed, never with generated ones.  The previous version of this test appended
    an envelope to a bare ``InMemoryEventLog`` with no consumer attached and asserted
    the envelope came back, which could not fail.
    """

    async def test_live_fetch_window_emits_data_window_ready(self) -> None:
        """A fetch request on the log must come back as a ready window."""
        event_log = InMemoryEventLog()
        source = _FakeBarRepository()
        await event_log.subscribe_filtered(
            event_types=["live.FetchWindow"],
            callback=lambda envelope: handle_live_fetch_window(
                envelope,
                event_log=event_log,
                bar_repository=source,
                run_manager=MagicMock(),
            ),
        )

        await event_log.append(
            Envelope(
                type="live.FetchWindow",
                producer="test",
                run_id="run-live-1",
                payload={
                    "symbol": "BTC/USD",
                    "lookback": 3,
                    "timeframe": "1m",
                    "as_of": _FETCH_AS_OF.isoformat(),
                },
            )
        )

        windows = [
            envelope for envelope in _appended(event_log) if envelope.type == "data.WindowReady"
        ]
        assert windows, "the consumer never produced a data.WindowReady"
        assert windows[0].payload["symbol"] == "BTC/USD"
        assert len(windows[0].payload["bars"]) == 3
        assert {bar["close"] for bar in windows[0].payload["bars"]} == {"100.5"}
        assert windows[0].causation_id is not None
        assert source.calls == [
            {
                "symbol": "BTC/USD",
                "timeframe": "1m",
                "start": _FETCH_AS_OF - timedelta(minutes=3),
                "end": _FETCH_AS_OF,
            }
        ]

    async def test_a_refusing_source_emits_no_ready_window(self) -> None:
        """Fault injection: a source that refuses must not produce a ready window.

        This is the live-path twin of F-9 on the candles route, kept deliberately
        separate — the two chains share no mechanism, and neither one vouches for the
        other.

        The source raises, and the log's subscriber dispatch swallows it (see
        ``InMemoryEventLog.append``), so what this proves is the negative that matters:
        nobody is told a window is ready.  What it deliberately does *not* claim is
        that the failure reaches a consumer on this path — it does not; it is logged.
        Making it visible on the live path is not D5's scope and is reported as
        uncovered.
        """
        event_log = InMemoryEventLog()
        source = _FakeBarRepository(fails=True)
        await event_log.subscribe_filtered(
            event_types=["live.FetchWindow"],
            callback=lambda envelope: handle_live_fetch_window(
                envelope,
                event_log=event_log,
                bar_repository=source,
                run_manager=MagicMock(),
            ),
        )

        await event_log.append(
            Envelope(
                type="live.FetchWindow",
                producer="test",
                run_id="run-live-1",
                payload={
                    "symbol": "BTC/USD",
                    "lookback": 3,
                    "timeframe": "1m",
                    "as_of": _FETCH_AS_OF.isoformat(),
                },
            )
        )

        assert source.calls, "precondition: the source was actually asked"
        types = [envelope.type for envelope in _appended(event_log)]
        assert "data.WindowReady" not in types, types

    async def test_the_guard_itself_fails_loudly(self) -> None:
        """The guard is a test, not decoration: constructing the client blows up."""
        from src.veda.adapters import alpaca_adapter

        with pytest.raises(NoRealBrokerClient):
            alpaca_adapter.TradingClient("key", "secret", paper=True)
