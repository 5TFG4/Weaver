"""
Veda Interfaces

Abstract interfaces for exchange communication and result types.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from src.veda.models import (
    AccountInfo,
    Bar,
    OrderIntent,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    Quote,
    Trade,
)

# =============================================================================
# Result Types
# =============================================================================


@dataclass(frozen=True)
class OrderSubmitResult:
    """Result of order submission to exchange."""

    success: bool
    exchange_order_id: str | None
    status: OrderStatus
    error_code: str | None = None
    error_message: str | None = None


@dataclass
class ExchangeOrder:
    """Order as represented by the exchange."""

    exchange_order_id: str
    client_order_id: str
    symbol: str
    side: OrderSide
    order_type: OrderType
    qty: Decimal
    filled_qty: Decimal
    filled_avg_price: Decimal | None
    status: OrderStatus
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class TradeActivity:
    """Normalized broker trade activity used for fill reconciliation."""

    activity_id: str
    order_id: str
    symbol: str
    side: OrderSide
    qty: Decimal
    price: Decimal
    transaction_time: datetime
    leaves_qty: Decimal
    cum_qty: Decimal
    order_status: OrderStatus
    activity_type: str


# =============================================================================
# Exchange Adapter Interface
# =============================================================================


class ExchangeAdapter(ABC):
    """
    Abstract interface for exchange communication.

    Implementations:
    - AlpacaAdapter: Real Alpaca API
    - MockExchangeAdapter: For testing
    """

    # =========================================================================
    # Connection Management
    # =========================================================================

    @abstractmethod
    async def connect(self) -> None:
        """Connect to the exchange."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Disconnect from the exchange."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Check if connected to the exchange."""

    # =========================================================================
    # Order Management
    # =========================================================================

    @abstractmethod
    async def submit_order(self, intent: OrderIntent) -> OrderSubmitResult:
        """
        Submit order to exchange.

        Args:
            intent: Order intent from strategy

        Returns:
            OrderSubmitResult with exchange_order_id or error

        Raises:
            ExchangeConnectionError: If exchange unreachable
            RateLimitError: If rate limit exceeded
        """

    @abstractmethod
    async def close_position(self, symbol: str, qty: Decimal) -> str:
        """Close one position, sized by the caller (§6.1, D-21).

        Returns the venue's identity for the closing order, so the caller can record the request.

        Per symbol, per size: the caller states how much of which symbol is its own, and the venue does the
        closing.  There is no account-wide form of this on the contract — an exit route that can liquidate
        a run it was not asked about is not a safety device.  An adapter that cannot close must raise, never
        report a flat account.
        """
        ...

    @abstractmethod
    async def cancel_order(self, exchange_order_id: str) -> bool:
        """
        Cancel an order.

        Args:
            exchange_order_id: Exchange's order ID

        Returns:
            True if cancel request accepted, False if order not found
        """

    @abstractmethod
    async def get_order(self, exchange_order_id: str) -> ExchangeOrder | None:
        """
        Get current order status from exchange.

        Args:
            exchange_order_id: Exchange's order ID

        Returns:
            ExchangeOrder if found, None otherwise
        """

    @abstractmethod
    async def list_orders(
        self,
        status: OrderStatus | None = None,
        symbols: list[str] | None = None,
        limit: int = 100,
    ) -> list[ExchangeOrder]:
        """List orders from exchange."""

    @abstractmethod
    async def list_trade_activities(
        self,
        *,
        after: datetime,
        until: datetime | None = None,
        page_size: int = 100,
    ) -> list[TradeActivity]:
        """List broker trade activities used for fill reconciliation."""

    # =========================================================================
    # Account & Positions
    # =========================================================================

    @abstractmethod
    async def get_account(self) -> AccountInfo:
        """Get account information."""

    @abstractmethod
    async def get_positions(self) -> list[Position]:
        """Get all current positions."""

    @abstractmethod
    async def get_position(self, symbol: str) -> Position | None:
        """Get position for a specific symbol."""

    # =========================================================================
    # Market Data
    # =========================================================================

    @abstractmethod
    async def get_bars(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime | None = None,
        limit: int | None = None,
    ) -> list[Bar]:
        """
        Get historical OHLCV bars.

        Args:
            symbol: Trading symbol (e.g., "BTC/USD")
            timeframe: Bar timeframe (e.g., "1m", "5m", "1h", "1d")
            start: Start datetime (UTC)
            end: End datetime (UTC), defaults to now
            limit: Max bars to return

        Returns:
            List of Bar objects, oldest first
        """

    @abstractmethod
    async def get_latest_bar(self, symbol: str) -> Bar | None:
        """Get the most recent bar for a symbol."""

    @abstractmethod
    async def get_latest_quote(self, symbol: str) -> Quote | None:
        """Get the most recent quote for a symbol."""

    @abstractmethod
    async def get_latest_trade(self, symbol: str) -> Trade | None:
        """Get the most recent trade for a symbol."""

    # =========================================================================
    # Streaming (Future)
    # =========================================================================

    @abstractmethod
    async def stream_bars(
        self,
        symbols: list[str],
    ) -> AsyncIterator[Bar]:
        """Stream real-time bars (future implementation)."""

    @abstractmethod
    async def stream_quotes(
        self,
        symbols: list[str],
    ) -> AsyncIterator[Quote]:
        """Stream real-time quotes (future implementation)."""
