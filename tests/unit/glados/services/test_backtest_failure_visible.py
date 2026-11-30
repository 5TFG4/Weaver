"""
F-24 — a backtest must finish ``ERROR`` with the reason visible to its caller.

Two claims, in this order, because the second is worthless without the first:

1. **No loss before the drain.**  ``spawn_tracked_task`` removes a finished task from
   ``RunContext.pending_tasks`` in its own done-callback, and ``drain_pending_tasks``
   can only collect what is still in the set.  A task that fails *faster than the
   drain looks at it* therefore had its exception logged and dropped — the window the
   ``task_utils`` docstring itself described as narrowed but never closed.
2. **The caller sees it.**  ``RunManager._start_backtest`` already turns a non-empty
   error list into ``RunStatus.ERROR`` plus ``run.error``.  So the fix is not a new
   error channel; it is stopping the loss in (1), after which the existing terminal
   decision does the rest.

This is the backtest chain only.  F-9 (candles) is a different chain, proven in
``tests/unit/glados/routes/test_candles_source_unavailable.py`` until that file was deleted with
the broker-sourced candle path (F-41/D-14); nothing here is wired into it and nothing there
into this.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.glados import task_utils
from src.glados.schemas import RunCreate, RunMode, RunStatus
from src.glados.services.run_manager import RunManager
from src.glados.task_utils import drain_pending_tasks, spawn_tracked_task

logger = logging.getLogger(__name__)


class TestFastFailureIsNotLostBeforeTheDrain:
    """Claim 1: a task that fails before any drain runs still reaches the drain."""

    async def test_already_failed_task_is_still_collected_by_the_drain(self) -> None:
        """The done-callback must not throw away an exception the drain has not seen.

        This is the exact shape of the F-24 loss: the task finishes, its
        done-callback discards it from the set, and the later drain finds an empty
        set and returns no errors at all.
        """
        task_set: set[asyncio.Task[None]] = set()

        async def fail_fast() -> None:
            raise ValueError("boom before the drain")

        task = spawn_tracked_task(
            fail_fast(), logger=logger, context="f24-fast-fail", task_set=task_set
        )
        with pytest.raises(ValueError):
            await task
        await asyncio.sleep(0)

        assert task.done(), "precondition: the task failed before any drain ran"

        errors = await drain_pending_tasks(task_set)

        assert any("boom before the drain" in str(error) for error in errors), (
            f"fast failure was lost before the drain: {errors!r}"
        )

    async def test_success_still_leaves_the_set_so_it_cannot_accumulate(self) -> None:
        """Keeping failures for the drain must not turn the set into a leak."""
        task_set: set[asyncio.Task[None]] = set()

        async def succeed() -> None:
            return None

        task = spawn_tracked_task(succeed(), logger=logger, context="f24-ok", task_set=task_set)
        await task
        await asyncio.sleep(0)

        assert task not in task_set

    async def test_cancellation_is_not_reported_as_a_failure(self) -> None:
        """A cancelled task is a cancelled task, not a reason to fail a run."""
        task_set: set[asyncio.Task[None]] = set()

        async def hang() -> None:
            await asyncio.sleep(999)

        task = spawn_tracked_task(hang(), logger=logger, context="f24-cancel", task_set=task_set)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)

        errors = await drain_pending_tasks(task_set)

        assert not any(isinstance(error, asyncio.CancelledError) for error in errors), errors


class _NoOpStrategy:
    """The smallest strategy that satisfies the backtest wiring."""

    name = "f24-noop"

    async def initialize(self, config: Any) -> None:
        return None

    async def on_tick(self, tick: Any) -> list[Any]:
        return []

    async def on_data(self, data: Any) -> list[Any]:
        return []


def _manager() -> RunManager:
    """A RunManager that can run a short backtest with no DB and no network."""
    event_log = AsyncMock()
    event_log.append = AsyncMock()
    event_log.subscribe_filtered = AsyncMock(return_value="sub-1")
    event_log.unsubscribe_by_id = AsyncMock()

    bar_repo = AsyncMock()
    bar_repo.get_bars = AsyncMock(return_value=[])

    loader = MagicMock()
    loader.load = MagicMock(return_value=_NoOpStrategy())
    loader.get_meta = MagicMock(return_value=None)

    return RunManager(
        event_log=event_log,
        bar_repository=bar_repo,
        strategy_loader=loader,
    )


class TestBacktestFinishesErrorWithVisibleReason:
    """Claim 2: the caller of ``start()`` sees ERROR and the reason, not COMPLETED."""

    async def test_fast_failing_spawned_task_ends_the_run_in_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A task that fails before its tick's drain must decide the run's outcome.

        The failure is planted on the real spawn path — ``spawn_tracked_task`` into
        the real ``RunContext.pending_tasks`` of the run under test — and the tick is
        then yielded once so the task finishes and its done-callback runs *before*
        ``on_tick``'s drain reads the set.  That is F-24's window, not a stand-in for
        it: everything after the plant is production code.
        """
        manager = _manager()
        run = await manager.create(
            RunCreate(
                strategy_id="f24-noop",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["BTC/USD"],
                    "timeframe": "1m",
                    "backtest_start": "2024-01-01T00:00:00+00:00",
                    "backtest_end": "2024-01-01T00:02:00+00:00",
                },
            )
        )

        from src.marvin import strategy_runner as runner_module

        spawned: list[asyncio.Task[None]] = []

        async def on_tick_that_fails_fast(self: Any, tick: Any) -> None:
            if spawned:
                return  # only the first tick plants the failure

            async def die_now() -> None:
                raise RuntimeError("order handler crashed")

            spawned.append(
                spawn_tracked_task(
                    die_now(),
                    logger=logger,
                    context="f24-injected-order-handler",
                    task_set=self._task_set,
                )
            )
            # Yield twice: the task runs to failure, and its done-callback removes it.
            await asyncio.sleep(0)
            await asyncio.sleep(0)

        monkeypatch.setattr(runner_module.StrategyRunner, "on_tick", on_tick_that_fails_fast)

        started = await manager.start(run.id)

        assert started.status == RunStatus.ERROR, (
            f"backtest finished {started.status.value} while a spawned task had already crashed"
        )
        assert started.error is not None
        assert "order handler crashed" in started.error

    async def test_a_clean_backtest_still_completes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Claim 2 must not be satisfied by failing every backtest."""
        manager = _manager()
        run = await manager.create(
            RunCreate(
                strategy_id="f24-noop",
                mode=RunMode.BACKTEST,
                config={
                    "symbols": ["BTC/USD"],
                    "timeframe": "1m",
                    "backtest_start": "2024-01-01T00:00:00+00:00",
                    "backtest_end": "2024-01-01T00:02:00+00:00",
                },
            )
        )

        started = await manager.start(run.id)

        assert started.status == RunStatus.COMPLETED, started.error

    async def test_the_fix_adds_no_new_error_channel(self) -> None:
        """The mechanism stays the existing one: task set → drain → terminal state.

        ``task_utils`` must still expose exactly the two helpers it exposed before, so
        D5 cannot have bolted on a parallel error registry to make the test pass.
        """
        public = {name for name in vars(task_utils) if not name.startswith("_")}

        assert public == {
            "annotations",
            "asyncio",
            "logging",
            "Coroutine",
            "Any",
            "spawn_tracked_task",
            "drain_pending_tasks",
        }, sorted(public)
