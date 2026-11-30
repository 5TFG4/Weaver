"""
Strategy Runner

Runs strategy code in response to clock ticks.
Mode-agnostic: doesn't know if backtest or live.
"""

import asyncio
import logging
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from dateutil.parser import isoparse

from src.events.log import EventLog
from src.events.protocol import Envelope
from src.glados.task_utils import spawn_tracked_task
from src.marvin.base_strategy import ActionType, BaseStrategy, StrategyAction
from src.walle.repositories.bar_repository import Bar

logger = logging.getLogger(__name__)


class StrategyRunner:
    """
    Runs strategy code in response to clock ticks.

    Mode-agnostic: works identically for live and backtest runs.
    The runner translates strategy actions into events that are
    routed appropriately based on run mode.

    Attributes:
        run_id: Current run identifier (set during initialize)
        symbols: Trading symbols for this run
    """

    def __init__(
        self,
        strategy: BaseStrategy,
        event_log: "EventLog",
    ) -> None:
        """
        Initialize StrategyRunner.

        Args:
            strategy: The strategy to run
            event_log: Event log for emitting events
        """
        self._strategy = strategy
        self._event_log = event_log
        self._run_id: str | None = None
        self._config: dict[str, Any] = {}
        self._symbols: list[str] = []
        self._subscription_id: str | None = None
        self._task_set: set[asyncio.Task[Any]] | None = None
        self._current_tick_ts: datetime | None = None

    @property
    def run_id(self) -> str | None:
        """Current run identifier."""
        return self._run_id

    @property
    def symbols(self) -> list[str]:
        """Trading symbols for this run."""
        return self._symbols

    async def initialize(
        self, run_id: str, config: dict[str, Any], task_set: set[asyncio.Task[Any]] | None = None
    ) -> None:
        """
        Initialize for a run.

        Args:
            run_id: Unique run identifier
            config: Strategy config dict (passed through to strategy)
            task_set: Optional task set for tracking spawned tasks
        """
        self._run_id = run_id
        self._config = config
        self._symbols = config.get("symbols", [])
        self._task_set = task_set
        await self._strategy.initialize(config)

        # Subscribe to data.WindowReady events for this run
        self._subscription_id = await self._event_log.subscribe_filtered(
            event_types=["data.WindowReady"],
            callback=self._on_window_ready,
            filter_fn=lambda e: e.run_id == self._run_id,
        )

    async def cleanup(self) -> None:
        """
        Cleanup resources.

        Unsubscribes from event log.
        """
        if self._subscription_id:
            await self._event_log.unsubscribe_by_id(self._subscription_id)
            self._subscription_id = None

    def _on_window_ready(self, envelope: Envelope) -> None:
        """
        Handle data.WindowReady event (sync callback wrapper).

        Since EventLog callbacks are sync, we need to schedule
        the async handler.
        """
        spawn_tracked_task(
            self.on_data_ready(envelope),
            logger=logger,
            context=f"marvin.window_ready run_id={self._run_id}",
            task_set=self._task_set,
        )

    async def on_tick(self, tick: Any) -> None:
        """
        Handle clock tick.

        Delegates to strategy and emits resulting events.

        Args:
            tick: Clock tick with timestamp
        """
        # F-19: remember which tick this runner is working on.  The on_data path has no
        # tick argument of its own, and D2's per-tick drain (run_manager.py) finishes the
        # task that data.WindowReady spawns before tick T+1 is emitted — so this is still
        # tick T while on_data_ready runs.  Move that drain and as_of goes stale.
        self._current_tick_ts = getattr(tick, "ts", None)

        actions = await self._strategy.on_tick(tick)

        for index, action in enumerate(actions):
            await self._emit_action(action, tick=tick, index=index)

    async def on_data_ready(self, envelope: Envelope) -> None:
        """
        Handle data.WindowReady event.

        Passes data to strategy and emits any resulting events.
        Deserializes bar dicts from the event payload into Bar objects
        so strategies can use attribute access (bar.close, etc.).

        Args:
            envelope: Event envelope with data payload
        """
        data = dict(envelope.payload)
        symbol = data.get("symbol", "")
        if "bars" in data:
            data["bars"] = [
                Bar(
                    symbol=symbol,
                    timeframe="",
                    timestamp=isoparse(b["timestamp"]),
                    open=Decimal(b["open"]),
                    high=Decimal(b["high"]),
                    low=Decimal(b["low"]),
                    close=Decimal(b["close"]),
                    volume=Decimal(b["volume"]),
                )
                for b in data["bars"]
            ]

        actions = await self._strategy.on_data(data)

        for index, action in enumerate(actions):
            # No tick reaches this path, so _emit_fetch_window binds as_of to the tick
            # this runner is still working on (F-19).
            await self._emit_action(action, index=index)

    async def _emit_action(self, action: StrategyAction, tick: Any = None, index: int = 0) -> None:
        """
        Emit event for a strategy action.

        Args:
            action: The strategy action to emit
            tick: Optional clock tick for timestamp context
        """
        if action.type == ActionType.FETCH_WINDOW:
            await self._emit_fetch_window(action, tick=tick)
        elif action.type == ActionType.PLACE_ORDER:
            if action.symbol is None or action.side is None or action.qty is None:
                raise ValueError("PLACE_ORDER action requires symbol, side, and qty")
            await self._emit_place_request(action, tick=tick, index=index)
        elif action.type == ActionType.STOP_RUN:
            await self._emit_stop_run()

    async def _emit_fetch_window(self, action: StrategyAction, tick: Any = None) -> None:
        """
        Emit strategy.FetchWindow event.

        The as_of is always attached: a window request without one makes Greta hand
        back the whole bar cache (F-19), which is bars from after the current tick.

        Args:
            action: Fetch window action
            tick: Clock tick for as_of timestamp; falls back to the current tick
        """
        payload: dict[str, Any] = {
            "symbol": action.symbol,
            "lookback": action.lookback,
        }
        as_of = tick.ts if tick is not None and hasattr(tick, "ts") else self._current_tick_ts
        if as_of is not None:
            payload["as_of"] = as_of.isoformat()
        envelope = Envelope(
            type="strategy.FetchWindow",
            payload=payload,
            run_id=self._run_id,
            producer="marvin.runner",
        )
        await self._event_log.append(envelope)

    async def _emit_place_request(
        self, action: StrategyAction, tick: Any = None, index: int = 0
    ) -> None:
        """
        Emit strategy.PlaceRequest event.

        Args:
            action: Place order action

        Note:
            Decimal values are serialized as strings to preserve precision.
            Consumers should use Decimal(str_value) to deserialize.
        """
        # The idempotency key the broker door requires (src/veda/veda_service.py:416).
        # The runner mints it, not the strategy: box 2 must not learn a broker exists.
        # (run_id, timestamp, index, symbol) — symbol is load-bearing, because a
        # multi-symbol strategy runs one on_data task per WindowReady (F-38) and
        # index 0 of two symbols on one tick would otherwise mint one key and the
        # second order would vanish into the dedup (order_manager.py:43,63).  A
        # data-path order with no tick keys on the literal "no-tick": ruled at CP1
        # to send rather than refuse, since the unticked state is unreachable in
        # production (see tests/integration/veda/test_paper_order_end_to_end.py).
        as_of = tick.ts if tick is not None and hasattr(tick, "ts") else self._current_tick_ts
        seed = (
            f"weaver:order:{self._run_id}:"
            f"{as_of.isoformat() if as_of is not None else 'no-tick'}:{index}:{action.symbol}"
        )
        envelope = Envelope(
            type="strategy.PlaceRequest",
            payload={
                "client_order_id": str(uuid5(NAMESPACE_URL, seed)),
                "symbol": action.symbol,
                "side": action.side.value if action.side else None,
                "qty": str(action.qty),
                "order_type": action.order_type.value,
                "limit_price": str(action.limit_price) if action.limit_price else None,
                "stop_price": str(action.stop_price) if action.stop_price else None,
            },
            run_id=self._run_id,
            producer="marvin.runner",
        )
        await self._event_log.append(envelope)

    async def _emit_stop_run(self) -> None:
        """Emit run.StopRequested event when strategy requests a stop."""
        envelope = Envelope(
            type="run.StopRequested",
            payload={"reason": "strategy_requested"},
            run_id=self._run_id,
            producer="marvin.runner",
        )
        await self._event_log.append(envelope)
