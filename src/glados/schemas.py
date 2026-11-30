"""
GLaDOS API Schemas

Pydantic models for API request/response validation.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

if TYPE_CHECKING:
    from src.walle.models import BacktestResultRecord

# =============================================================================
# Enums
# =============================================================================


class RunMode(StrEnum):
    """Trading run mode."""

    LIVE = "live"
    PAPER = "paper"
    BACKTEST = "backtest"


class RunStatus(StrEnum):
    """Run lifecycle status."""

    PENDING = "pending"  # Created, not started
    RUNNING = "running"  # Actively trading
    STOPPED = "stopped"  # Manually stopped
    COMPLETED = "completed"  # Finished (backtest end or strategy exit)
    ERROR = "error"  # Failed with error


# =============================================================================
# Health
# =============================================================================


class HealthResponse(BaseModel):
    """Health check response.

    ``detail`` is the reason a failing probe failed.  It is ``None`` on success, and
    required-in-spirit on failure: a 503 with no reason is a second lie (F-30).
    """

    status: str
    version: str
    detail: str | None = None


class StatusResponse(BaseModel):
    """Runtime status response — the whole surface is these two fields.

    ``mode`` is ``paper`` only when a broker adapter is actually connected;
    ``mock`` says the prices and orders on screen are simulated; ``not_configured``
    says there is no broker configuration at all.  ``source_label`` is D4's banner,
    rendered by ``src.veda.ingest.source_banner`` — never assembled here.
    """

    mode: Literal["paper", "mock", "not_configured"]
    source_label: str


# =============================================================================
# Run Schemas
# =============================================================================


class RunCreate(BaseModel):
    """Request body for creating a run."""

    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(..., min_length=1)
    mode: RunMode
    config: dict[str, Any] = Field(
        ..., description="Strategy configuration containing symbols, timeframe, etc."
    )

    @model_validator(mode="after")
    def validate_backtest_dates(self) -> RunCreate:
        """Require valid timezone-aware backtest_start/backtest_end when mode is backtest."""
        if self.mode != RunMode.BACKTEST:
            return self

        start_raw = self.config.get("backtest_start")
        end_raw = self.config.get("backtest_end")

        if start_raw is None:
            raise ValueError("config.backtest_start is required for backtest mode")
        if end_raw is None:
            raise ValueError("config.backtest_end is required for backtest mode")

        try:
            start = datetime.fromisoformat(start_raw)
        except (ValueError, TypeError):
            raise ValueError("config.backtest_start must be a valid ISO 8601 datetime")

        try:
            end = datetime.fromisoformat(end_raw)
        except (ValueError, TypeError):
            raise ValueError("config.backtest_end must be a valid ISO 8601 datetime")

        if start.tzinfo is None:
            raise ValueError("config.backtest_start must include timezone (e.g. 'Z' or '+00:00')")
        if end.tzinfo is None:
            raise ValueError("config.backtest_end must include timezone (e.g. 'Z' or '+00:00')")

        if end <= start:
            raise ValueError("config.backtest_end must be after backtest_start")

        return self


class RunResponse(BaseModel):
    """Full run details response."""

    id: str
    strategy_id: str
    mode: RunMode
    status: RunStatus
    config: dict[str, Any]
    error: str | None = None
    # Timestamps
    created_at: datetime
    started_at: datetime | None = None
    stopped_at: datetime | None = None


class RunListResponse(BaseModel):
    """Paginated list of runs."""

    items: list[RunResponse]
    total: int
    page: int = 1
    page_size: int = 20


# =============================================================================
# Backtest Result Schemas
# =============================================================================


class BacktestStatsSchema(BaseModel):
    """Typed schema for backtest statistics.

    Mirrors ``src.greta.models.BacktestStats``.  All percentage fields are
    stored as *percentage points* (e.g. 5.0 means 5 %).
    """

    # Returns
    total_return: float = 0.0
    total_return_pct: float = 0.0

    # Risk metrics
    sharpe_ratio: float | None = None
    sortino_ratio: float | None = None
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0

    # Trade stats
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0

    # Profit metrics
    avg_win: float = 0.0
    avg_loss: float = 0.0
    profit_factor: float | None = None

    # Time in market
    total_bars: int = 0

    # Costs
    total_commission: float = 0.0
    total_slippage: float = 0.0


class EquityCurvePoint(BaseModel):
    """One equity-curve point on its way out of the API.

    Storage holds the exact number: ``RunManager._persist_result`` writes ``str(Decimal)``
    and ``ResultRepository.get_by_run_id`` parses it back to ``Decimal`` (F-25).  This
    boundary **rounds to float on purpose** — a chart axis, not a ledger — so the exact
    value stays in the row and the wire type stays what the client already declares
    (``haro/src/api/types.ts:114`` says ``equity: number``).  Losing digits *here* is the
    convention; losing them in storage was the defect.
    """

    timestamp: datetime
    equity: float

    @field_serializer("timestamp")
    def _as_stored_iso(self, value: datetime) -> str:
        """Emit exactly the ISO string storage holds.

        Pydantic's default renders UTC as ``...Z`` while the stored curve carries
        ``...+00:00``; keeping the stored form means this change does not also move an
        unrelated field on the wire.
        """
        return value.isoformat()


class BacktestResultResponse(BaseModel):
    """Response body for GET /runs/{run_id}/results."""

    model_config = ConfigDict(from_attributes=True)

    run_id: str
    start_time: datetime
    end_time: datetime
    timeframe: str
    symbols: list[str]
    final_equity: str
    total_bars_processed: int
    stats: BacktestStatsSchema
    equity_curve: list[EquityCurvePoint]
    fills: list[dict[str, Any]]
    # Required, with no default, and not on ``BacktestResultRecord``: the table carries no source
    # column and D4 adds none, so the route must supply this from the run config.
    # ``src.veda.ingest.source_banner`` is the only renderer of the string — no branch here, and no
    # re-assembly of it in Haro either.
    source_label: str = Field(
        ...,
        description="Always 'declared source: <source> (unverified)'; there is no verified branch.",
    )

    @classmethod
    def from_record(
        cls, record: BacktestResultRecord, *, source_label: str
    ) -> BacktestResultResponse:
        """Read the stored columns and add the one field the table cannot carry.

        The caller renders ``source_label``; ``src.veda.ingest.source_banner`` renders it there
        and nowhere else.
        """
        stored = {
            name: getattr(record, name) for name in cls.model_fields if name != "source_label"
        }
        return cls(source_label=source_label, **stored)


# =============================================================================
# Order Schemas
# =============================================================================


class OrderSide(StrEnum):
    """Order side."""

    BUY = "buy"
    SELL = "sell"


class OrderType(StrEnum):
    """Order type."""

    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_LIMIT = "stop_limit"


class OrderStatus(StrEnum):
    """Order status."""

    PENDING = "pending"
    SUBMITTING = "submitting"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    PARTIALLY_FILLED = "partial"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    EXPIRED = "expired"


class OrderCreate(BaseModel):
    """Request body for creating an order."""

    run_id: str = Field(..., min_length=1)
    # String(36) in veda_orders (src/walle/models.py:124); failing here is the
    # only way to fail before the broker accepts the order.
    client_order_id: str = Field(..., min_length=1, max_length=36)
    symbol: str = Field(..., min_length=1)
    side: OrderSide
    order_type: OrderType
    qty: str = Field(..., description="Quantity as decimal string")
    limit_price: str | None = Field(default=None, description="Limit price for LIMIT orders")
    stop_price: str | None = Field(default=None, description="Stop price for STOP orders")
    time_in_force: str = Field(default="day")
    extended_hours: bool = Field(default=False)


class OrderResponse(BaseModel):
    """Full order details response."""

    id: str
    run_id: str
    client_order_id: str
    exchange_order_id: str | None = None
    # Order details
    symbol: str
    side: OrderSide
    order_type: OrderType
    qty: str  # Decimal as string for JSON
    price: str | None = None
    stop_price: str | None = None
    time_in_force: str = "day"
    # Fill info
    filled_qty: str = "0"
    filled_avg_price: str | None = None
    # Status & timestamps
    status: OrderStatus
    created_at: datetime
    submitted_at: datetime | None = None
    filled_at: datetime | None = None
    cancelled_at: datetime | None = None
    # Error info
    reject_reason: str | None = None


class OrderListResponse(BaseModel):
    """Paginated list of orders."""

    items: list[OrderResponse]
    total: int
    page: int = 1
    page_size: int = 50


# =============================================================================
# Account & Fill Schemas
# =============================================================================


class PositionSide(StrEnum):
    """Position side."""

    LONG = "long"
    SHORT = "short"


class AccountResponse(BaseModel):
    """Account snapshot response."""

    account_id: str
    buying_power: str
    cash: str
    portfolio_value: str
    currency: str
    status: str


class PositionResponse(BaseModel):
    """Single open position snapshot."""

    symbol: str
    qty: str
    side: PositionSide
    avg_entry_price: str
    market_value: str
    unrealized_pnl: str
    unrealized_pnl_percent: str


class PositionListResponse(BaseModel):
    """List of open positions."""

    items: list[PositionResponse]
    total: int


class FillResponse(BaseModel):
    """Single persisted fill."""

    id: str
    order_id: str
    price: str
    quantity: str
    side: OrderSide
    filled_at: datetime
    exchange_fill_id: str | None = None
    commission: str | None = None
    symbol: str | None = None


class FillListResponse(BaseModel):
    """List of fills for a run."""

    items: list[FillResponse]
    total: int


# =============================================================================
# Candle Schemas
# =============================================================================


class CandleResponse(BaseModel):
    """Single OHLCV candle."""

    symbol: str
    timeframe: str
    timestamp: datetime
    open: str  # Decimal as string for JSON
    high: str
    low: str
    close: str
    volume: str
    trade_count: int | None = None


class CandleListResponse(BaseModel):
    """List of candles."""

    symbol: str
    timeframe: str
    items: list[CandleResponse]
    # How current this answer is. A range query over stored bars can legitimately return
    # history — old data is a correct answer here, unlike a strategy's window request, which
    # refuses stale bars (F-6/P2-0). Saying how old the newest bar is stops a caller from
    # reading a stale range as current. None when there is nothing to date.
    newest_timestamp: datetime | None = None
