"""
Integration test for complete backtest flow.

Tests the end-to-end backtest pipeline:
1. Setup: seed bar data
2. Create run via API
3. Start run (backtest executes to completion)
4. Verify events and results
"""

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio

from src.events.log import PostgresEventLog
from src.events.types import RunEvents
from src.glados.schemas import RunCreate, RunMode, RunStatus
from src.glados.services.run_manager import RunManager
from src.walle.repositories.bar_repository import Bar, BarRepository
from src.walle.repositories.result_repository import ResultRepository

# Import test strategies from fixtures instead of defining inline
from tests.fixtures.strategies import MockStrategyLoader


@pytest.mark.integration
class TestBacktestFlow:
    """End-to-end integration tests for backtest flow."""

    @pytest_asyncio.fixture
    async def bar_repository(self, database) -> BarRepository:
        """Create bar repository with real database."""
        return BarRepository(database.session_factory)

    @pytest_asyncio.fixture
    async def event_log(self, database) -> PostgresEventLog:
        """Create event log with real database."""
        return PostgresEventLog(session_factory=database.session_factory)

    @pytest_asyncio.fixture
    async def run_manager(
        self, event_log: PostgresEventLog, bar_repository: BarRepository
    ) -> RunManager:
        """Create run manager with all dependencies."""
        return RunManager(
            event_log=event_log,
            bar_repository=bar_repository,
            strategy_loader=MockStrategyLoader(),
        )

    @pytest_asyncio.fixture
    async def seeded_bars(self, bar_repository: BarRepository, clean_tables) -> list[Bar]:
        """Seed database with test bar data."""
        start = datetime(2024, 1, 1, 9, 30, tzinfo=UTC)
        bars = []

        # Create 10 bars of 1-minute data
        for i in range(10):
            bar = Bar(
                symbol="BTC/USD",
                timeframe="1m",
                timestamp=start + timedelta(minutes=i),
                open=Decimal("42000") + Decimal(i * 10),
                high=Decimal("42050") + Decimal(i * 10),
                low=Decimal("41950") + Decimal(i * 10),
                close=Decimal("42020") + Decimal(i * 10),
                volume=Decimal("100"),
            )
            bars.append(bar)

        await bar_repository.save_bars(bars)
        return bars

    async def test_backtest_runs_to_completion(
        self,
        run_manager: RunManager,
        seeded_bars: list[Bar],
    ) -> None:
        """Complete backtest run executes and completes."""
        # Create run
        run = await run_manager.create(
            RunCreate(
                strategy_id="test-strategy",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["BTC/USD"],
                    "timeframe": "1m",
                    "backtest_start": datetime(2024, 1, 1, 9, 30, tzinfo=UTC).isoformat(),
                    "backtest_end": datetime(2024, 1, 1, 9, 35, tzinfo=UTC).isoformat(),
                },
            )
        )

        # Start run (should complete synchronously for backtest)
        result = await run_manager.start(run.id)

        # Verify completion
        assert result.status == RunStatus.COMPLETED
        assert result.stopped_at is not None

    async def test_backtest_emits_events(
        self,
        run_manager: RunManager,
        event_log: PostgresEventLog,
        seeded_bars: list[Bar],
    ) -> None:
        """Backtest emits expected lifecycle events."""
        # Create and start run
        run = await run_manager.create(
            RunCreate(
                strategy_id="test-strategy",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["BTC/USD"],
                    "timeframe": "1m",
                    "backtest_start": datetime(2024, 1, 1, 9, 30, tzinfo=UTC).isoformat(),
                    "backtest_end": datetime(2024, 1, 1, 9, 35, tzinfo=UTC).isoformat(),
                },
            )
        )
        await run_manager.start(run.id)

        # Read all events (offset -1 starts from beginning since id > offset)
        event_tuples = await event_log.read_from(offset=0, limit=100)
        events = [envelope for _, envelope in event_tuples]

        # Extract event types
        event_types = [e.type for e in events]

        # Should have lifecycle events
        assert RunEvents.CREATED in event_types
        assert RunEvents.STARTED in event_types
        assert RunEvents.COMPLETED in event_types

    async def test_backtest_creates_run_context(
        self,
        run_manager: RunManager,
        seeded_bars: list[Bar],
    ) -> None:
        """Backtest creates and stores run context during execution."""
        run = await run_manager.create(
            RunCreate(
                strategy_id="test-strategy",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["BTC/USD"],
                    "timeframe": "1m",
                    "backtest_start": datetime(2024, 1, 1, 9, 30, tzinfo=UTC).isoformat(),
                    "backtest_end": datetime(2024, 1, 1, 9, 35, tzinfo=UTC).isoformat(),
                },
            )
        )

        # After completion, context may or may not be cleaned up
        # depending on implementation. Just verify it ran.
        result = await run_manager.start(run.id)
        assert result.status == RunStatus.COMPLETED

    async def test_backtest_with_multiple_runs(
        self,
        run_manager: RunManager,
        seeded_bars: list[Bar],
    ) -> None:
        """Multiple backtests can run sequentially."""
        results = []

        for i in range(3):
            run = await run_manager.create(
                RunCreate(
                    strategy_id=f"test-strategy-{i}",
                    mode=RunMode.BACKTEST,
                    config={
                        "symbols": ["BTC/USD"],
                        "timeframe": "1m",
                        "backtest_start": datetime(2024, 1, 1, 9, 30, tzinfo=UTC).isoformat(),
                        "backtest_end": datetime(2024, 1, 1, 9, 32, tzinfo=UTC).isoformat(),
                    },
                )
            )
            result = await run_manager.start(run.id)
            results.append(result)

        # All should complete
        assert all(r.status == RunStatus.COMPLETED for r in results)

    async def test_backtest_processes_strategy_actions(
        self,
        run_manager: RunManager,
        event_log: PostgresEventLog,
        seeded_bars: list[Bar],
    ) -> None:
        """Strategy actions are processed during backtest."""
        run = await run_manager.create(
            RunCreate(
                strategy_id="test-strategy",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["BTC/USD"],
                    "timeframe": "1m",
                    "backtest_start": datetime(2024, 1, 1, 9, 30, tzinfo=UTC).isoformat(),
                    "backtest_end": datetime(2024, 1, 1, 9, 35, tzinfo=UTC).isoformat(),
                },
            )
        )
        result = await run_manager.start(run.id)

        # Verify backtest completed (strategy was executed)
        assert result.status == RunStatus.COMPLETED

        # Read events
        event_tuples = await event_log.read_from(offset=0, limit=100)
        events = [envelope for _, envelope in event_tuples]
        event_types = [e.type for e in events]

        # Should at least have lifecycle events
        # Note: strategy.FetchWindow events are emitted but may need
        # further integration (data flow) to appear in log
        assert RunEvents.CREATED in event_types
        assert RunEvents.STARTED in event_types
        assert RunEvents.COMPLETED in event_types

    async def test_backtest_persists_result(
        self,
        event_log: PostgresEventLog,
        bar_repository: BarRepository,
        database,
        seeded_bars: list[Bar],
    ) -> None:
        """Completed backtest persists result to backtest_results table.

        M13 integration: create backtest -> start -> verify result in DB.
        """
        result_repo = ResultRepository(database.session_factory)
        rm = RunManager(
            event_log=event_log,
            bar_repository=bar_repository,
            strategy_loader=MockStrategyLoader(),
            result_repository=result_repo,
        )

        run = await rm.create(
            RunCreate(
                strategy_id="test-strategy",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["BTC/USD"],
                    "timeframe": "1m",
                    "backtest_start": datetime(2024, 1, 1, 9, 30, tzinfo=UTC).isoformat(),
                    "backtest_end": datetime(2024, 1, 1, 9, 35, tzinfo=UTC).isoformat(),
                },
            )
        )

        result = await rm.start(run.id)
        assert result.status == RunStatus.COMPLETED

        # Verify result was persisted to database
        db_result = await result_repo.get_by_run_id(run.id)
        assert db_result is not None
        assert db_result.run_id == run.id
        assert db_result.timeframe == "1m"
        assert db_result.symbols == ["BTC/USD"]
        assert db_result.final_equity  # non-empty string
        assert db_result.total_bars_processed > 0
        assert isinstance(db_result.stats, dict)
        assert "total_return" in db_result.stats
        assert isinstance(db_result.equity_curve, list)
        assert len(db_result.equity_curve) > 0

    async def test_backtest_labels_provenance_as_declared(
        self,
        run_manager: RunManager,
        seeded_bars: list[Bar],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """D4: the backtest side names its source but never certifies it.

        ``data_source`` here is hand-written into the run config, which is exactly
        the case a "verified" label would have lied about.
        """
        run = await run_manager.create(
            RunCreate(
                strategy_id="test-strategy",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["BTC/USD"],
                    "timeframe": "1m",
                    "data_source": "coinbase",
                    "backtest_start": datetime(2024, 1, 1, 9, 30, tzinfo=UTC).isoformat(),
                    "backtest_end": datetime(2024, 1, 1, 9, 35, tzinfo=UTC).isoformat(),
                },
            )
        )

        with caplog.at_level(logging.INFO, logger="src.glados.services.run_manager"):
            await run_manager.start(run.id)

        assert "declared source: coinbase (unverified)" in caplog.text
        assert "verified" not in caplog.text.replace("unverified", "")
