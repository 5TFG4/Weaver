"""Async task helpers for callback-driven event handlers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any


def spawn_tracked_task(
    coro: Coroutine[Any, Any, Any],
    *,
    logger: logging.Logger,
    context: str,
    task_set: set[asyncio.Task[Any]] | None = None,
) -> asyncio.Task[Any]:
    """Create an asyncio task and log unhandled exceptions with context.

    Args:
        coro: The coroutine to schedule.
        logger: Logger for exception reporting.
        context: Human-readable label for error messages.
        task_set: If provided, the task is added on creation and
                  removed via done-callback.  Used by RunContext to
                  track in-flight work for drain-before-cleanup.
    """
    task = asyncio.create_task(coro)

    def _on_done(done_task: asyncio.Task[Any]) -> None:
        try:
            done_task.result()
        except asyncio.CancelledError:
            # A cancelled task is not a failure, and nobody is waiting on it.
            if task_set is not None:
                task_set.discard(done_task)
            return
        except Exception:
            logger.exception("Background task failed: %s", context)
            # F-24: leave it in the set.  A drain can only collect what is still
            # there, so discarding a finished failure here is how a fast-failing
            # task got logged and then dropped, letting a backtest finish COMPLETED.
            # Successes and cancellations are still discarded, so the set cannot
            # grow with the run; a failed task is reaped by the next drain.
            return

        if task_set is not None:
            task_set.discard(done_task)

    task.add_done_callback(_on_done)
    if task_set is not None:
        task_set.add(task)
    return task


async def drain_pending_tasks(task_set: set[asyncio.Task[Any]] | None) -> list[BaseException]:
    """Await everything in ``task_set`` until it is empty, returning failures.

    Spawned work can spawn more work (fetch_window -> on_data_ready ->
    handle_place_order), so the loop repeats until nothing remains.  Snapshot
    plus explicit removal avoids set-mutation races.

    A task that has already finished is still collected, because
    ``spawn_tracked_task`` leaves failed tasks in the set until a drain reaps them
    (F-24).  Before that, a failure that beat the drain was logged and dropped, and
    a backtest with a crashed order handler reported COMPLETED.
    """
    errors: list[BaseException] = []
    if task_set is None:
        return errors
    while task_set:
        snapshot = list(task_set)
        results = await asyncio.gather(*snapshot, return_exceptions=True)
        task_set -= set(snapshot)
        errors.extend(r for r in results if isinstance(r, BaseException))
    return errors
