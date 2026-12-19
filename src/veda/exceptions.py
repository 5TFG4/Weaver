"""
Veda Exceptions

Exception hierarchy for Veda module errors.
"""

from __future__ import annotations

from decimal import Decimal

from src.veda.models import OrderStatus


class VedaError(Exception):
    """Base exception for Veda module."""

    pass


class ExchangeConnectionError(VedaError):
    """Failed to connect to exchange."""

    pass


class SourceUnavailable(VedaError):
    """A historical-data source could not answer, which is not the same as "no data".

    A blocked, throttled, or malformed response must surface as a failure: returning
    an empty list here is how F-9 made crypto history look legitimately empty.
    """

    pass


class LiveTradingNotPermitted(VedaError):
    """Live trading was configured in a process that has not opted in to it.

    Raised by ``AlpacaAdapter.__init__`` when ``paper=False`` and ``WEAVER_ALLOW_LIVE``
    is not ``"1"``. It is a distinct type so a caller can tell "live is not permitted
    here" from a validation complaint about the credentials themselves.

    **Limit, do not over-read it:** this is a choke point inside one process, not a
    network boundary. It stops the one code path that builds a live client; it cannot
    stop a process that makes its own request with the same keys. See the comment at
    the check (`src/veda/adapters/alpaca_adapter.py`) and G-LIVE in
    `docs/RELIABILITY_PLAN.md` §3 for where the real boundary is.
    """

    pass


class TradingEndpointRefused(VedaError):
    """A trading endpoint was claimed that this money class may not dial.

    Raised by ``resolve_trading_base_url`` (and so by ``AlpacaAdapter.__init__``) when a configured base URL is not
    the venue's own trading host for the declared class, or is not a usable origin at all. A distinct type so a
    caller can tell "this endpoint is not ours to dial" from a complaint about the credentials themselves.

    **The rule it enforces, and the one it does not.** An operator's endpoint is honoured after normalisation, so a
    pasted ``/v2`` suffix works; the limit is on *where credentials may travel*, because every request carries
    ``APCA-API-KEY-ID``/``APCA-API-SECRET-KEY`` in headers. A ``paper`` profile cannot name the live host, which is
    what keeps an endpoint from turning a simulated run into a real-money one. See
    ``docs/ENDPOINT_OVERRIDE_PLAN.md`` rules R1-R3.
    """

    pass


class RateLimitError(VedaError):
    """Exchange rate limit exceeded."""

    def __init__(self, retry_after_seconds: int | None = None) -> None:
        self.retry_after = retry_after_seconds
        super().__init__(f"Rate limit exceeded. Retry after {retry_after_seconds}s")


class OrderNotFoundError(VedaError):
    """Order not found."""

    def __init__(self, client_order_id: str) -> None:
        self.client_order_id = client_order_id
        super().__init__(f"Order not found: {client_order_id}")


class OrderNotCancellableError(VedaError):
    """Order cannot be cancelled (already in terminal state)."""

    def __init__(self, client_order_id: str, status: OrderStatus) -> None:
        self.client_order_id = client_order_id
        self.status = status
        super().__init__(f"Order {client_order_id} cannot be cancelled (status: {status.value})")


class InsufficientFundsError(VedaError):
    """Insufficient funds for order."""

    def __init__(self, required: Decimal, available: Decimal) -> None:
        self.required = required
        self.available = available
        super().__init__(f"Insufficient funds: need {required}, have {available}")


class InvalidOrderError(VedaError):
    """Order validation failed."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"Invalid order: {reason}")


class SymbolNotFoundError(VedaError):
    """Trading symbol not found."""

    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        super().__init__(f"Symbol not found: {symbol}")
