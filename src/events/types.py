"""
Event Type Constants

Defines all event type namespaces and specific event types used in the system.
Event types follow the pattern: namespace.EventName[.version]
"""

from typing import Final

from asyncpg import Connection, Pool

# =============================================================================
# Database Types
# =============================================================================

# Direct asyncpg types (preferred in current codebase style)
AsyncConnection = Connection
AsyncConnectionPool = Pool


# =============================================================================
# Namespaces
# =============================================================================


class Namespace:
    """Event namespace constants."""

    STRATEGY: Final[str] = "strategy"
    LIVE: Final[str] = "live"
    BACKTEST: Final[str] = "backtest"
    DATA: Final[str] = "data"
    ORDERS: Final[str] = "orders"
    RUN: Final[str] = "run"


# =============================================================================
# Strategy Events (emitted by Marvin)
# =============================================================================


class StrategyEvents:
    """Events emitted by strategy execution."""

    FETCH_WINDOW: Final[str] = "strategy.FetchWindow"
    PLACE_REQUEST: Final[str] = "strategy.PlaceRequest"


# =============================================================================
# Live Events (handled by Veda)
# =============================================================================


class LiveEvents:
    """Events for live trading domain."""

    FETCH_WINDOW: Final[str] = "live.FetchWindow"
    PLACE_ORDER: Final[str] = "live.PlaceOrder"


# =============================================================================
# Backtest Events (handled by Greta)
# =============================================================================


class BacktestEvents:
    """Events for backtesting domain."""

    FETCH_WINDOW: Final[str] = "backtest.FetchWindow"
    PLACE_ORDER: Final[str] = "backtest.PlaceOrder"


# =============================================================================
# Data Events
# =============================================================================


class DataEvents:
    """Events related to market data."""

    WINDOW_READY: Final[str] = "data.WindowReady"


# =============================================================================
# Order Events
# =============================================================================


class OrderEvents:
    """Order lifecycle events."""

    CREATED: Final[str] = "orders.Created"
    PLACED: Final[str] = "orders.Placed"
    FILLED: Final[str] = "orders.Filled"
    PARTIALLY_FILLED: Final[str] = "orders.PartiallyFilled"
    CANCELLED: Final[str] = "orders.Cancelled"
    REJECTED: Final[str] = "orders.Rejected"


# =============================================================================
# Run Events
# =============================================================================


class RunEvents:
    """Run lifecycle events."""

    CREATED: Final[str] = "run.Created"
    STARTED: Final[str] = "run.Started"
    STOP_REQUESTED: Final[str] = "run.StopRequested"
    STOPPED: Final[str] = "run.Stopped"
    COMPLETED: Final[str] = "run.Completed"
    ERROR: Final[str] = "run.Error"


# =============================================================================
# All Event Types (for validation)
# =============================================================================

ALL_EVENT_TYPES: Final[set[str]] = {
    # Strategy
    StrategyEvents.FETCH_WINDOW,
    StrategyEvents.PLACE_REQUEST,
    # Live
    LiveEvents.FETCH_WINDOW,
    LiveEvents.PLACE_ORDER,
    # Backtest
    BacktestEvents.FETCH_WINDOW,
    BacktestEvents.PLACE_ORDER,
    # Data
    DataEvents.WINDOW_READY,
    # Orders
    OrderEvents.CREATED,
    OrderEvents.PLACED,
    OrderEvents.FILLED,
    OrderEvents.PARTIALLY_FILLED,
    OrderEvents.CANCELLED,
    OrderEvents.REJECTED,
    # Run
    RunEvents.CREATED,
    RunEvents.STARTED,
    RunEvents.STOP_REQUESTED,
    RunEvents.STOPPED,
    RunEvents.COMPLETED,
    RunEvents.ERROR,
}
