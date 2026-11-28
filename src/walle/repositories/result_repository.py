"""
Result Repository

Provides CRUD operations for backtest result records.
M13-2: Stores and retrieves BacktestResultRecord by run_id.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.walle.models import BacktestResultRecord


def _normalize_equity_curve(record: BacktestResultRecord | None) -> BacktestResultRecord | None:
    """Parse ``equity_curve[*]["equity"]`` back to Decimal on the way out (F-25).

    Rows written from D3 on carry the equity as a string, which is what kept every
    Decimal digit.  A **pre-D3 row carries a JSON number**: its digits were already
    rounded by the ``float()`` that wrote it, and this only fixes the type — pre-D3 rows
    are float-rounded, and no read path can undo that.  No migration ships because no
    deployment exists.
    """
    if record is None:
        return None

    curve: Any = record.equity_curve
    if isinstance(curve, list):
        normalized: Any = [
            {**point, "equity": Decimal(str(point["equity"]))}
            if isinstance(point, dict) and point.get("equity") is not None
            else point
            for point in curve
        ]
        record.equity_curve = normalized
    return record


class ResultRepository:
    """Repository for backtest result persistence."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def save(self, record: BacktestResultRecord) -> None:
        """Save or update a backtest result record (upsert via merge)."""
        async with self._session_factory() as session:
            await session.merge(record)
            await session.commit()

    async def get_by_run_id(self, run_id: str) -> BacktestResultRecord | None:
        """Get a backtest result by run ID, with the equity curve as Decimal."""
        async with self._session_factory() as session:
            stmt = select(BacktestResultRecord).where(
                BacktestResultRecord.run_id == run_id,
            )
            result = await session.execute(stmt)
            return _normalize_equity_curve(result.scalar_one_or_none())
