"""
Candles Routes

REST endpoints for market data queries.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.glados.dependencies import get_bar_repository, get_veda_service
from src.glados.schemas import CandleListResponse, CandleResponse
from src.veda import VedaService
from src.veda.exceptions import SourceUnavailable
from src.veda.models import Bar
from src.walle.repositories.bar_repository import Bar as StoredBar
from src.walle.repositories.bar_repository import BarRepository

logger = logging.getLogger(__name__)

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


def _bar_to_response(bar: Bar, timeframe: str) -> CandleResponse:
    """Convert Veda bar data to CandleResponse."""
    return CandleResponse(
        symbol=bar.symbol,
        timeframe=timeframe,
        timestamp=bar.timestamp,
        open=str(bar.open),
        high=str(bar.high),
        low=str(bar.low),
        close=str(bar.close),
        volume=str(bar.volume),
        trade_count=bar.trade_count,
    )


@router.get("", response_model=CandleListResponse)
async def get_candles(
    symbol: str = Query(..., description="Trading symbol (e.g., BTC/USD)"),
    timeframe: str = Query(..., description="Candle timeframe (e.g., 1m, 5m, 1h)"),
    start: datetime | None = Query(default=None, description="Inclusive start time (UTC)"),
    end: datetime | None = Query(default=None, description="Inclusive end time (UTC)"),
    limit: int = Query(default=100, ge=1, le=1000),
    veda_service: VedaService | None = Depends(get_veda_service),
    bar_repository: BarRepository | None = Depends(get_bar_repository),
) -> CandleListResponse:
    """
    Get OHLCV candles.

    Only real sources answer: ``VedaService`` when one is configured, otherwise the bars
    already in the store.  With neither, the answer is 503 with the reason — P2-0 deleted
    the mock generator that used to fill this gap, and F-9's rule (``SourceUnavailable``
    above) says an unserviceable request must not be dressed up as data.
    """
    if veda_service is not None:
        resolved_start, resolved_end = _resolve_bar_window(
            timeframe=timeframe,
            limit=limit,
            start=start,
            end=end,
        )
        try:
            bars = await veda_service.get_bars(
                symbol=symbol,
                timeframe=timeframe,
                start=resolved_start,
                end=resolved_end,
                limit=limit,
            )
        except SourceUnavailable as exc:
            # F-9: the source could not answer, and that is not "no candles".  Before
            # this the adapter handed back an empty list and the route served
            # ``200 OK`` with ``items: []``, so no consumer could tell a dead data
            # path from a symbol that simply did not trade.  The mock fallback is
            # deliberately NOT used as a cover for a failed real source.
            logger.warning("candles %s %s: source unavailable: %s", symbol, timeframe, exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Candle source unavailable for {symbol}: {exc}",
            ) from exc
        live_items = [_bar_to_response(bar, timeframe) for bar in bars]
        return CandleListResponse(
            symbol=symbol,
            timeframe=timeframe,
            items=live_items,
            # max(), not items[-1]: the answer must state its own age correctly even if a
            # source hands back rows in the other order.
            newest_timestamp=(max(item.timestamp for item in live_items) if live_items else None),
        )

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
                f"No candle source available for {symbol}: no live data source is configured "
                "and no stored-bar repository is wired"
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
        # max() for the same reason as the live branch above.
        newest_timestamp=(max(item.timestamp for item in stored_items) if stored_items else None),
    )
