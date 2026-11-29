"""Integration: the persisted equity curve keeps its precision (F-25, D3).

F-25 was: ``GretaService`` holds ``Decimal`` equity points, ``RunManager._persist_result``
wrote ``float(point[1])`` into JSONB, and the UI then read a curve the ledger never
computed.  These tests drive the real write path (``RunManager._persist_result``) and the
real read path (``ResultRepository.get_by_run_id``) against PostgreSQL.

The value carrying the assertion has 34 significant digits — the shape a weighted-average
entry price produces (``total_cost / qty`` in ``GretaService._apply_fill``).  A ``float``
cannot hold it, which is exactly how F-25 was invisible.

Note on pre-D3 rows: they were written through ``float()``, so their stored digits are
already rounded.  Reading them back as ``Decimal`` normalizes their *type*, it cannot
undo that rounding — mixed formats in the column are not the problem, irreversible
rounding is.  No migration ships with this change because no deployment exists.

Run with: DB_URL=postgresql+asyncpg://... pytest tests/integration/test_equity_curve_precision.py
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.glados.schemas import BacktestResultResponse
from src.glados.services.run_manager import RunManager
from src.greta.models import BacktestResult, BacktestStats
from src.veda.ingest import source_banner
from src.walle.models import BacktestResultRecord
from src.walle.repositories.result_repository import ResultRepository

T0 = datetime(2024, 1, 1, 9, 30, tzinfo=UTC)
T1 = datetime(2024, 1, 1, 9, 31, tzinfo=UTC)

# 34 significant digits; float() collapses this to 100100.33333333333.
LONG_EQUITY = Decimal("100100.3333333333333333333333333333")

pytestmark = pytest.mark.integration


def _make_result(run_id: str) -> BacktestResult:
    """Backtest result whose equity points need more than a float can hold."""
    return BacktestResult(
        run_id=run_id,
        start_time=T0,
        end_time=T1,
        timeframe="1m",
        symbols=["BTC/USD"],
        stats=BacktestStats(),
        final_equity=LONG_EQUITY,
        equity_curve=[(T0, Decimal("100000")), (T1, LONG_EQUITY)],
        fills=[],
        total_bars_processed=2,
    )


def _make_record(run_id: str, equity_curve: list[dict[str, object]]) -> BacktestResultRecord:
    """Minimal persisted record, for writing a row in a chosen on-disk shape."""
    return BacktestResultRecord(
        run_id=run_id,
        start_time=T0,
        end_time=T1,
        timeframe="1m",
        symbols=["BTC/USD"],
        final_equity=str(LONG_EQUITY),
        simulation_duration_ms=1,
        total_bars_processed=2,
        stats={"total_return": 0.0},
        equity_curve=equity_curve,
        fills=[],
    )


class TestEquityCurvePrecision:
    """F-25: Decimal in, Decimal out, no float in between."""

    async def test_persist_and_read_preserves_every_digit(self, database) -> None:
        """The curve read back equals the curve the ledger computed, digit for digit."""
        repo = ResultRepository(database.session_factory)
        manager = RunManager(result_repository=repo)

        await manager._persist_result(_make_result("run-f25-precision"))

        loaded = await repo.get_by_run_id("run-f25-precision")
        assert loaded is not None
        points = loaded.equity_curve
        assert [p["timestamp"] for p in points] == [
            "2024-01-01T09:30:00+00:00",
            "2024-01-01T09:31:00+00:00",
        ]
        assert all(isinstance(p["equity"], Decimal) for p in points)
        # str() rather than ==: a float round-trip collapses the tail digits, and a
        # Decimal-to-float compare would then still be "close" but silently wrong.
        assert str(points[1]["equity"]) == "100100.3333333333333333333333333333"

    async def test_pre_d3_number_shaped_row_still_parses(self, database) -> None:
        """A legacy JSON-number row reads back as Decimal (float-rounded, but typed).

        The stored digits of such a row were fixed by ``float()`` before D3; the read
        path normalizes the type, it does not recover precision.
        """
        repo = ResultRepository(database.session_factory)
        await repo.save(
            _make_record("run-f25-legacy", [{"timestamp": T0.isoformat(), "equity": 100000.50}])
        )

        loaded = await repo.get_by_run_id("run-f25-legacy")
        assert loaded is not None
        equity = loaded.equity_curve[0]["equity"]
        assert isinstance(equity, Decimal)
        assert equity == Decimal("100000.5")


class TestEquityCurveBoundary:
    """The two ends of one curve have different, pinned types (D3 ruling 2026-11-28).

    Storage and the repository speak ``Decimal``; the API exit speaks ``float``, because
    a chart axis is not a ledger (``glados/schemas.py`` ``EquityCurvePoint``).  Both
    directions are asserted so neither end can drift quietly: putting ``float()`` back on
    the write path fails the first leg, and letting the wire carry a string fails the
    second.
    """

    async def test_decimal_in_storage_number_on_the_wire(self, database) -> None:
        """Same curve: exact Decimal out of the repository, JSON number out of the API."""
        repo = ResultRepository(database.session_factory)
        manager = RunManager(result_repository=repo)

        await manager._persist_result(_make_result("run-f25-boundary"))

        loaded = await repo.get_by_run_id("run-f25-boundary")
        assert loaded is not None
        # Internal consumer: exact, typed.
        stored = loaded.equity_curve[1]["equity"]
        assert isinstance(stored, Decimal)
        assert str(stored) == "100100.3333333333333333333333333333"

        # API exit: a number, rounded at the boundary and nowhere earlier.
        wire = BacktestResultResponse.from_record(loaded, source_label=source_banner("coinbase"))
        point = json.loads(wire.model_dump_json())["equity_curve"][1]
        assert isinstance(point["equity"], float)
        assert point["equity"] == float(Decimal("100100.3333333333333333333333333333"))
        # Unrelated field must not move with this change.
        assert point["timestamp"] == "2024-01-01T09:31:00+00:00"
