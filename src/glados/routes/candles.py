"""
Candles Routes

REST endpoints for market data queries.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.glados.dependencies import get_bar_repository
from src.glados.schemas import CandleListResponse, CandleResponse
from src.walle.repositories.bar_repository import Bar as StoredBar
from src.walle.repositories.bar_repository import BarRepository

router = APIRouter(prefix="/api/v1/candles", tags=["candles"])


def _utc_now() -> datetime:
    """Return the current UTC time."""
    return datetime.now(UTC)


def _timeframe_to_delta(timeframe: str) -> timedelta:
    """Map a supported timeframe string to a timedelta."""
    interval_map = {
        "1m": timedelta(minutes=1),
        "5m": timedelta(minutes=5),
        "15m": timedelta(minutes=15),
        "1h": timedelta(hours=1),
        "4h": timedelta(hours=4),
        "1d": timedelta(days=1),
    }
    delta = interval_map.get(timeframe)
    if delta is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported timeframe for inferred candle window: {timeframe}",
        )
    return delta


def _align_default_end(anchor: datetime, timeframe: str) -> datetime:
    """Align implicit end timestamps to the start of the timeframe bucket."""
    anchor = anchor.astimezone(UTC)
    if timeframe.endswith("m"):
        minutes = int(timeframe[:-1])
        aligned_minute = anchor.minute - (anchor.minute % minutes)
        return anchor.replace(minute=aligned_minute, second=0, microsecond=0)
    if timeframe.endswith("h"):
        hours = int(timeframe[:-1])
        aligned_hour = anchor.hour - (anchor.hour % hours)
        return anchor.replace(hour=aligned_hour, minute=0, second=0, microsecond=0)
    if timeframe.endswith("d"):
        return anchor.replace(hour=0, minute=0, second=0, microsecond=0)
    return anchor


def _resolve_bar_window(
    *,
    timeframe: str,
    limit: int,
    start: datetime | None,
    end: datetime | None,
) -> tuple[datetime, datetime | None]:
    """Resolve a deterministic window for real-data candle queries."""
    if start is not None:
        return start, end

    delta = _timeframe_to_delta(timeframe)
    effective_end = end or _align_default_end(_utc_now(), timeframe)
    effective_start = effective_end - (delta * (limit - 1))
    return effective_start, effective_end


def _stored_bar_to_response(bar: StoredBar, timeframe: str) -> CandleResponse:
    """Convert a bar read from the store to CandleResponse.

    ``trade_count`` and ``vwap`` are not part of the ``bars`` table, so a stored answer
    carries what the store actually has rather than inventing the missing fields.
    """
    return CandleResponse(
        symbol=bar.symbol,
        timeframe=timeframe,
        timestamp=bar.timestamp,
        open=str(bar.open),
        high=str(bar.high),
        low=str(bar.low),
        close=str(bar.close),
        volume=str(bar.volume),
    )


@router.get("", response_model=CandleListResponse)
async def get_candles(
    symbol: str = Query(..., description="Trading symbol (e.g., BTC/USD)"),
    timeframe: str = Query(..., description="Candle timeframe (e.g., 1m, 5m, 1h)"),
    start: datetime | None = Query(default=None, description="Inclusive start time (UTC)"),
    end: datetime | None = Query(default=None, description="Inclusive end time (UTC)"),
    limit: int = Query(default=100, ge=1, le=1000),
    bar_repository: BarRepository | None = Depends(get_bar_repository),
) -> CandleListResponse:
    """
    Get OHLCV candles, answered from the bars already in the store.

    With no stored-bar repository wired the answer is 503 with the reason — P2-0 deleted
    the mock generator that used to fill this gap, and F-9's rule says an unserviceable
    request must not be dressed up as data.

    There is deliberately no broker-sourced path here.  The route used to prefer
    ``VedaService.get_bars`` whenever a broker was configured, and that call has never
    answered (F-41), so the preference only ever 503'd while the bars sat in the table
    below it (D-14: the branch was dead).  A live candle source returns as its own
    increment with a named consumer, not as a preference inside this door.
    """
    resolved_start, resolved_end = _resolve_bar_window(
        timeframe=timeframe,
        limit=limit,
        start=start,
        end=end,
    )
    if bar_repository is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"No candle source available for {symbol}: no stored-bar repository is wired, "
                "and this door answers only from the store (F-41)"
            ),
        )
    effective_end = (
        resolved_end if resolved_end is not None else _align_default_end(_utc_now(), timeframe)
    )
    stored = await bar_repository.get_bars(
        symbol=symbol,
        timeframe=timeframe,
        start=resolved_start,
        end=effective_end,
    )
    stored_items = [_stored_bar_to_response(bar, timeframe) for bar in stored]
    return CandleListResponse(
        symbol=symbol,
        timeframe=timeframe,
        items=stored_items,
        # max(), not items[-1]: the answer must state its own age correctly even if the
        # store hands rows back in the other order.
        newest_timestamp=(max(item.timestamp for item in stored_items) if stored_items else None),
    )
