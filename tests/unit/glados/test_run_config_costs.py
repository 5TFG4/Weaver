"""Costs and principal travel through the run config (P2-1), and unknown keys are refused.

Two defects meet in this file.

**The wired-out half.**  ``FillSimulationConfig``'s four cost fields default to 0
(``greta/models.py:25,29-30``) and the only production construction site —
``run_manager.py:519-524`` — passed neither ``fill_config`` nor ``initial_cash``, so every
backtest the system ever ran traded for free on 100000 of phantom cash, and the
implemented ``close``/``vwap``/``worst`` branches were unreachable from production.  That
is not "unimplemented", it is **wired out**, which is why a config-only fix is the right
shape: ``initial_cash / slippage_bps / commission_bps / fill_at`` ride the existing
``RunRecord.config`` JSONB.  No column, no migration.

**The silently-ignored-key half.**  A run config key nobody reads was stored and dropped
without a word (v1 §0).  Now a key outside **run keys ∪ the strategy's own
``config_schema``** is refused at creation with the accepted list in the message.  The
union matters: rejecting against a fixed list would have refused ``fast_period`` and every
other real strategy parameter (review MF2).

These go through the real production path — ``RunManager._start_backtest`` with the
``DomainRouter`` wiring of ``app.py:186-196`` (without it there is no order path in a
backtest at all) — because "the run config works" is only worth asserting end to end.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from tests.fixtures.strategies import MockStrategyLoader

from src.events.log import InMemoryEventLog
from src.events.types import RunEvents
from src.glados.schemas import RunCreate, RunMode, RunStatus
from src.glados.services.domain_router import DomainRouter
from src.glados.services.run_manager import RunManager, parse_run_costs
from src.greta.greta_service import GretaService
from src.greta.models import BacktestResult, FillSimulationConfig
from src.marvin.base_strategy import (
    ActionType,
    BaseStrategy,
    StrategyAction,
    StrategyOrderSide,
    StrategyOrderType,
)
from src.marvin.strategy_meta import StrategyMeta
from src.veda.models import OrderSide
from src.walle.repositories.bar_repository import Bar

SYMBOL = "BTC/USD"
T0 = datetime(2024, 1, 1, 9, 30, tzinfo=UTC)
T1 = T0 + timedelta(minutes=1)
T2 = T0 + timedelta(minutes=2)

# Strategy parameters a real strategy declares; used by the "not a typo" test.
SMA_LIKE_SCHEMA = {
    "type": "object",
    "properties": {
        "symbols": {"type": "array", "items": {"type": "string"}},
        "timeframe": {"type": "string"},
        "fast_period": {"type": "integer"},
    },
}


def make_bar(
    timestamp: datetime, open_: Decimal, high: Decimal, low: Decimal, close: Decimal
) -> Bar:
    return Bar(
        symbol=SYMBOL,
        timeframe="1m",
        timestamp=timestamp,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=Decimal("1000.00"),
    )


def plain_bars() -> list[Bar]:
    """T0/T1/T2 as rising opens, T1 low 105.00 so a 108.00 limit fills there."""
    return [
        make_bar(T0, Decimal("100.00"), Decimal("105.00"), Decimal("95.00"), Decimal("101.00")),
        make_bar(T1, Decimal("110.00"), Decimal("115.00"), Decimal("105.00"), Decimal("111.00")),
        make_bar(T2, Decimal("120.00"), Decimal("125.00"), Decimal("115.00"), Decimal("121.00")),
    ]


def dipping_last_bar() -> list[Bar]:
    """Same first two bars; the last one dips to 100.00 so a 104.00 limit decides *there*.

    T1's low is 105.00, above the 104.00 limit, so the order is still pending after T1;
    T2's low is 100.00, so T2 is the tick that decides it — and T2 is the run's last tick.
    """
    return [
        make_bar(T0, Decimal("100.00"), Decimal("105.00"), Decimal("95.00"), Decimal("101.00")),
        make_bar(T1, Decimal("110.00"), Decimal("115.00"), Decimal("105.00"), Decimal("111.00")),
        make_bar(T2, Decimal("120.00"), Decimal("125.00"), Decimal("100.00"), Decimal("118.00")),
    ]


class OneOrderStrategy(BaseStrategy):
    """Emits one order on the first tick and nothing afterwards; records its config."""

    def __init__(self, action_factory: Any) -> None:
        super().__init__()
        self._action_factory = action_factory
        self.received_config: dict[str, Any] = {}
        self.ticks = 0

    async def initialize(self, config: dict[str, Any]) -> None:
        await super().initialize(config)
        self.received_config = dict(config)

    async def on_tick(self, tick: Any) -> list[StrategyAction]:
        self.ticks += 1
        if self.ticks == 1:
            return [self._action_factory()]
        return []

    async def on_data(self, data: dict[str, Any]) -> list[StrategyAction]:
        return []


def market_buy() -> StrategyAction:
    return StrategyAction(
        type=ActionType.PLACE_ORDER,
        symbol=SYMBOL,
        side=StrategyOrderSide.BUY,
        qty=Decimal("1"),
        order_type=StrategyOrderType.MARKET,
    )


def limit_buy(limit_price: Decimal) -> StrategyAction:
    return StrategyAction(
        type=ActionType.PLACE_ORDER,
        symbol=SYMBOL,
        side=StrategyOrderSide.BUY,
        qty=Decimal("1"),
        order_type=StrategyOrderType.LIMIT,
        limit_price=limit_price,
    )


class CapturingRunManager(RunManager):
    """Keeps the raw ``BacktestResult`` before persistence normalizes it.

    ``_persist_result`` turns equity into float (run_manager.py:206-ish, F-25's lesson),
    so the capture happens at that boundary and the assertions see exact Decimals.
    """

    captured: BacktestResult | None = None

    async def _persist_result(self, result: BacktestResult) -> None:
        self.captured = result
        await super()._persist_result(result)


def build_manager(
    bars: list[Bar],
    strategy: BaseStrategy,
    meta: StrategyMeta | None = None,
) -> CapturingRunManager:
    """RunManager over an in-memory event log and a stubbed bar repository.

    ``meta`` is what makes the unknown-key rule bite: a loader that cannot produce a
    schema cannot know the strategy's half of the accepted union, and refuses nothing
    (see ``run_manager._reject_unknown_config_keys``).  Production's
    ``PluginStrategyLoader`` always answers for a strategy that loads.
    """
    event_log = InMemoryEventLog()
    bar_repo = MagicMock()
    bar_repo.get_bars = AsyncMock(return_value=bars)
    loader = MockStrategyLoader(strategy=strategy)
    if meta is not None:
        loader.get_meta = lambda _strategy_id: meta  # type: ignore[method-assign]

    return CapturingRunManager(
        event_log=event_log,
        bar_repository=bar_repo,
        strategy_loader=loader,
    )


async def run_backtest(
    manager: CapturingRunManager,
    config: dict[str, Any],
) -> BacktestResult:
    """Create + start one backtest with the production order-routing wiring in place.

    ``RunManager.start`` returns the :class:`Run`, which carries no fills — the raw
    :class:`BacktestResult` is captured at the persistence boundary, which is also where
    production would first lose digits to ``float``.
    """
    router = DomainRouter(event_log=manager._event_log, run_manager=manager)  # type: ignore[arg-type]
    await manager._event_log.subscribe_filtered(  # type: ignore[union-attr]
        event_types=["strategy.FetchWindow", "strategy.PlaceRequest"],
        callback=router.route,
    )
    run = await manager.create(
        RunCreate(strategy_id="costs-strategy", mode=RunMode.BACKTEST, config=config)
    )
    finished = await manager.start(run.id)
    assert finished.status == RunStatus.COMPLETED, finished.error
    assert manager.captured is not None, "no BacktestResult was captured at the persist boundary"
    return manager.captured


def base_config(**extra: Any) -> dict[str, Any]:
    return {
        "symbols": [SYMBOL],
        "timeframe": "1m",
        "backtest_start": T0.isoformat(),
        "backtest_end": T2.isoformat(),
        **extra,
    }


class TestCostsReachTheLedgerFromRunConfig:
    """initial_cash / slippage_bps / commission_bps must be more than stored text."""

    @pytest_asyncio.fixture
    async def costed_result(self) -> BacktestResult:
        manager = build_manager(plain_bars(), OneOrderStrategy(market_buy))
        return await run_backtest(
            manager,
            base_config(
                initial_cash="1000.00",
                slippage_bps="10",
                commission_bps="10",
            ),
        )

    async def test_run_config_cost_reaches_the_fill(self, costed_result: BacktestResult) -> None:
        """Fill price 110.11 and commission 0.11011, both hand-computed.

        MARKET BUY 1 queued on tick T0 → decided at T1 from bar T1's open 110.00::

            slippage  = 110.00 * 10/10000 = 0.11
            fill      = 110.00 + 0.11      = 110.11
            commission= 1 * 110.11 * 10/10000 = 0.11011
            slippage recorded = 0.11 * 1   = 0.11

        On main this reads 110.00 / 0 / 0: the config was stored, never read.
        """
        fills = costed_result.fills
        assert len(fills) == 1, [str(f.fill_price) for f in fills]
        assert fills[0].side == OrderSide.BUY
        assert fills[0].fill_price == Decimal("110.11")
        assert fills[0].commission == Decimal("0.11011")
        assert fills[0].slippage == Decimal("0.11")

    async def test_run_config_initial_cash_reaches_the_equity_curve(
        self, costed_result: BacktestResult
    ) -> None:
        """Equity points 1000.00 / 999.77989 / 1009.77989 — principal came from config.

        Zero fills at T0; at T1 the buy settles; at T2 the position is marked at T2's
        open 120.00::

            cash after fill = 1000.00 - (110.11 + 0.11011) = 889.77989
            T0: 1000.00
            T1: 889.77989 + 1 * 110.00 = 999.77989
            T2: 889.77989 + 1 * 120.00 = 1009.77989

        ``initial_cash`` today comes from ``GretaService.__init__``'s parameter default
        (100000), so a run that declares 1000.00 still reports 100000-scale equity.
        """
        curve = costed_result.equity_curve
        assert [p[1] for p in curve] == [
            Decimal("1000.00"),
            Decimal("999.77989"),
            Decimal("1009.77989"),
        ]
        assert costed_result.final_equity == Decimal("1009.77989")
        # total_return is measured against the declared principal, not the parameter default.
        assert costed_result.stats.total_return == Decimal("9.77989")


class TestFillAtIsReachable:
    """``fill_at`` from run config: the branches existed, the wire did not."""

    async def test_fill_at_close_prices_differently_from_open(self) -> None:
        """Same strategy, same bars; only ``fill_at`` differs: 110.11 vs 111.111.

            open  : base 110.00 + 0.11      = 110.11
            close : base 111.00 + 0.111     = 111.111   (111.00 * 10/10000 = 0.111)

        A D-12 consequence, stated so the numbers are not a surprise: a ``close`` fill
        consumed the close, so it becomes visible one tick later than the ``open`` fill.
        Both still appear in the finished run's fills, which is what this compares.
        """
        open_run = await run_backtest(
            build_manager(plain_bars(), OneOrderStrategy(market_buy)),
            base_config(initial_cash="1000.00", slippage_bps="10", commission_bps="10"),
        )
        close_run = await run_backtest(
            build_manager(plain_bars(), OneOrderStrategy(market_buy)),
            base_config(
                initial_cash="1000.00", slippage_bps="10", commission_bps="10", fill_at="close"
            ),
        )

        assert len(open_run.fills) == 1 and len(close_run.fills) == 1
        assert open_run.fills[0].fill_price == Decimal("110.11")
        assert close_run.fills[0].fill_price == Decimal("111.111")
        assert close_run.fills[0].fill_price != open_run.fills[0].fill_price


class TestEndOfRunFlush:
    """A fill still deferred when the last tick ends must not vanish from the final number."""

    async def test_limit_decided_on_the_final_bar_is_counted_in_final_equity(self) -> None:
        """BUY limit 104.00, decided on the run's last tick T2: final equity 1016.00.

            T1: bar low 105.00 > 104.00  -> still pending
            T2: bar low 100.00 <= 104.00 -> decided; D-12 defers it to T3, which never comes

        The flush at the end of the run applies it and re-marks:

            cash = 1000.00 - 104.00 = 896.00; position 1 marked at T2's open 120.00
            final equity = 896.00 + 120.00 = 1016.00

        The closing equity point is re-marked rather than a fourth point appended: one
        point per tick is what ``total_bars_processed`` and the return-based risk metrics
        count, and a run's closing number must not depend on whether its last fill
        happened to need a bar's range.
        """
        manager = build_manager(
            dipping_last_bar(), OneOrderStrategy(lambda: limit_buy(Decimal("104.00")))
        )
        result = await run_backtest(manager, base_config(initial_cash="1000.00"))

        assert len(result.fills) == 1, "a deferred fill was dropped at the end of the run"
        assert result.fills[0].fill_price == Decimal("104.00")
        assert result.final_equity == Decimal("1016.00")
        assert result.equity_curve[-1] == (T2, Decimal("1016.00"))
        assert len(result.equity_curve) == 3


class TestDeclaredDefaultsAreUnchanged:
    """A run that names no costs must trade exactly as it did before P2-1.

    This is the invariant G-DET rests on.  P2-1 gave the production path the *ability* to
    carry costs; it did not give it costs, because silently re-pricing every stored run would
    be a worse defect than the one being fixed — it would look like the strategy changed its
    mind.  The numbers below are the ones ``FillSimulationConfig`` and ``GretaService``
    already fell back to, and the G-DET fixture (market orders at ``fill_at="open"``, no cost
    keys, 48 bars) must hash the same before and after.
    """

    def test_an_empty_config_falls_back_to_the_pre_p2_values(self) -> None:
        fill_config, initial_cash = parse_run_costs({})

        assert fill_config == FillSimulationConfig()
        assert fill_config.slippage_bps == Decimal("0")
        assert fill_config.commission_bps == Decimal("0")
        assert fill_config.min_commission == Decimal("0")
        assert fill_config.fill_at == "open"
        assert initial_cash == Decimal("100000")

    def test_run_keys_the_platform_reads_are_all_accepted(self) -> None:
        """Every key ``RUN_CONFIG_KEYS`` lists is one the code really reads.

        A key in that set that nothing consumed would be the stored-and-ignored defect
        re-imported through the front door of the refusal list, so the list is checked against
        the values it is supposed to produce rather than taken on trust.
        """
        fill_config, initial_cash = parse_run_costs(
            {
                "initial_cash": "250.00",
                "slippage_bps": "3",
                "commission_bps": "7",
                "fill_at": "close",
            }
        )

        assert initial_cash == Decimal("250.00")
        assert fill_config.slippage_bps == Decimal("3")
        assert fill_config.commission_bps == Decimal("7")
        assert fill_config.fill_at == "close"


class TestUnknownRunConfigKeysRefused:
    """Accepted keys are run keys ∪ the strategy's own config_schema (review MF2)."""

    def _manager(self, strategy: BaseStrategy) -> CapturingRunManager:
        meta = StrategyMeta(
            id="costs-strategy",
            class_name="OneOrderStrategy",
            config_schema=SMA_LIKE_SCHEMA,
        )
        return build_manager(plain_bars(), strategy, meta=meta)

    async def test_typo_refused_at_creation(self) -> None:
        """A misspelt cost key is refused at create, naming the key and the accepted set."""
        manager = self._manager(OneOrderStrategy(market_buy))
        with pytest.raises(ValueError) as excinfo:
            await manager.create(
                RunCreate(
                    strategy_id="costs-strategy",
                    mode=RunMode.BACKTEST,
                    config=base_config(slippage_bp="10"),
                )
            )

        message = str(excinfo.value)
        assert "slippage_bp" in message
        for expected in ("slippage_bps", "commission_bps", "initial_cash", "fast_period"):
            assert expected in message, f"accepted keys missing from the refusal: {expected}"

    async def test_real_strategy_parameter_is_accepted_end_to_end(self) -> None:
        """``fast_period`` is not an unknown key: it belongs to the strategy's schema.

        Rejected against a fixed run-level list, this would have refused every strategy
        parameter in the product — the bug the review caught (MF2).  The value must also
        still reach the strategy verbatim.
        """
        strategy = OneOrderStrategy(market_buy)
        manager = self._manager(strategy)
        run = await manager.create(
            RunCreate(
                strategy_id="costs-strategy",
                mode=RunMode.BACKTEST,
                config=base_config(fast_period=7, initial_cash="1000.00"),
            )
        )
        assert run.config["fast_period"] == 7

        await manager.start(run.id)
        assert strategy.received_config.get("fast_period") == 7

    async def test_new_cost_keys_are_accepted(self) -> None:
        """The four P2-1 keys are run keys, not strategy keys, and pass for any strategy."""
        manager = self._manager(OneOrderStrategy(market_buy))
        run = await manager.create(
            RunCreate(
                strategy_id="costs-strategy",
                mode=RunMode.BACKTEST,
                config=base_config(
                    initial_cash="1000.00",
                    slippage_bps="10",
                    commission_bps="10",
                    fill_at="open",
                ),
            )
        )
        assert run.config["fill_at"] == "open"

    async def test_loader_without_a_schema_refuses_nothing(self) -> None:
        """Stated limit of the rule, pinned rather than glossed.

        A loader that returns no ``config_schema`` cannot know the strategy's half of the
        union, so the check is inert — exactly as inert as the existing JSON Schema
        validation next to it, and for the same reason.  Production's
        ``PluginStrategyLoader`` answers for every strategy that loads, so the gap is a
        test-harness shape, not a production one; if that ever changes, this test is the
        place where the hole is written down.
        """
        manager = build_manager(plain_bars(), OneOrderStrategy(market_buy))
        run = await manager.create(
            RunCreate(
                strategy_id="costs-strategy",
                mode=RunMode.BACKTEST,
                config=base_config(slippage_bp="10"),
            )
        )
        assert run.config["slippage_bp"] == "10"


class TestFinalizeFailureIsNotCompletion:
    """A failed final flush must not arrive wearing a persistence label.

    P2-1 review item 3, 2026-11-29.  ``greta.finalize()`` (D-12's end-of-run landing of fills
    still inside their deferral window) sat inside the *persistence* try, so an exception from
    it was reported as "Result persistence failed: …".  That is F-24's shape one step on: a
    failure is relabelled into a benign-sounding bucket, and the reader who sees "persistence"
    goes looking at the database while the real problem is that a decided trade vanished from
    the closing equity.  The two failures need different messages because they mean different
    things: one lost rows, the other lost a trade.
    """

    async def test_a_failing_finalize_reports_its_own_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manager = build_manager(plain_bars(), OneOrderStrategy(market_buy))

        async def broken_finalize(self: GretaService) -> None:
            raise RuntimeError("deferred fills could not be landed")

        monkeypatch.setattr(GretaService, "finalize", broken_finalize)

        run = await manager.create(
            RunCreate(
                strategy_id="costs-strategy",
                mode=RunMode.BACKTEST,
                config=base_config(initial_cash="1000.00"),
            )
        )
        finished = await manager.start(run.id)

        assert finished.status == RunStatus.ERROR, f"run status was {finished.status}"
        assert finished.error is not None
        assert "deferred fills could not be landed" in finished.error
        # The label is the assertion under test: before the fix this same run reported
        # "Result persistence failed: deferred fills could not be landed".
        assert "persistence" not in finished.error.lower()

        types = [e.type for _, e in await manager._event_log.read_from(-1)]  # type: ignore[union-attr]
        assert RunEvents.ERROR in types
        assert RunEvents.COMPLETED not in types
