"""
Alpaca Exchange Adapter

Implementation of ExchangeAdapter for Alpaca Markets.
Supports both paper and live trading.
"""

from __future__ import annotations

import asyncio
import os

ADAPTER_META = {
    "id": "alpaca",
    "name": "Alpaca Markets",
    "version": "1.0.0",
    "description": "Alpaca Markets exchange adapter for paper and live trading",
    "author": "Weaver Team",
    "class": "AlpacaAdapter",
    "features": ["paper_trading", "live_trading", "crypto", "stocks"],
}

from collections.abc import AsyncIterator  # noqa: E402
from datetime import datetime  # noqa: E402
from decimal import Decimal  # noqa: E402
from typing import Any  # noqa: E402
from urllib.parse import urlsplit  # noqa: E402

import httpx  # noqa: E402

# Alpaca SDK imports (lazy imported in connect())
try:
    from alpaca.common.exceptions import APIError
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.trading.client import TradingClient
    from alpaca.trading.requests import (
        ClosePositionRequest,
        GetOrdersRequest,
        LimitOrderRequest,
        MarketOrderRequest,
        OrderRequest,
        StopLimitOrderRequest,
        StopOrderRequest,
    )
except ImportError:
    # SDK not installed - will fail at connect() time
    TradingClient = None  # type: ignore
    StockHistoricalDataClient = None  # type: ignore

from src.veda.exceptions import LiveTradingNotPermitted, TradingEndpointRefused  # noqa: E402
from src.veda.interfaces import (  # noqa: E402
    ExchangeAdapter,
    ExchangeOrder,
    OrderSubmitResult,
    TradeActivity,
)
from src.veda.models import (  # noqa: E402
    AccountInfo,
    Bar,
    OrderIntent,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    PositionSide,
    Quote,
    TimeInForce,
    Trade,
)

# P2-3 — the one opt-in that lets this module build a live client at all.
#
# It is read from the **process environment** deliberately: it is not a field of
# `RunConfig`, `AlpacaConfig`, or a credentials file, so no stored run, no checked-in
# config and no `.env` can switch it on.  Turning it on is an act performed on the
# machine that starts the process.
LIVE_OPT_IN_ENV = "WEAVER_ALLOW_LIVE"

# The venue's own trading origins, one per money class. Module-level so the resolver below and the class constants
# cannot drift apart; `docs/ENDPOINT_OVERRIDE_PLAN.md` R2 is the rule they encode.
PAPER_TRADING_ORIGIN = "https://paper-api.alpaca.markets"
LIVE_TRADING_ORIGIN = "https://api.alpaca.markets"


def resolve_trading_base_url(*, paper: bool, claimed: str | None = None) -> str:
    """Return the origin a trading client may dial, or refuse. R1 and R2 of `docs/ENDPOINT_OVERRIDE_PLAN.md`.

    ``claimed`` is what the operator wrote (the credential file's ``endpoint``, or ``ALPACA_*_BASE_URL``). ``None``
    returns today's constant, so every existing call site keeps working untouched -- that is what makes this change
    land without rewriting the callers.

    Normalisation is the honour part, not the guard part: whitespace, a trailing ``/``, and a trailing ``/v2`` are
    removed, because this module builds ``f"{base_url}/v2/account/activities"`` and ``alpaca-py`` builds
    ``base_url + "/" + version + path`` (`alpaca/common/rest.py:108-110`). A suffixed value is what the venue's own
    documentation teaches people to write, so it is corrected rather than refused.

    What is refused is anything that is not https, not the venue's own host, or not the host belonging to the money
    class the caller declared -- because both credentials travel as request headers, so the host we accept is the
    host the pair is sent to.
    """
    expected = PAPER_TRADING_ORIGIN if paper else LIVE_TRADING_ORIGIN
    if claimed is None:
        return expected

    # Lowercased before the suffix is removed, in the same order as the loader's copy of this rule: `.../V2` has to
    # mean the same thing to both, or the two dialects disagree on the one input nobody thought to test. The value is
    # never dialled as written -- `expected` is returned -- so case only ever decides accept/refuse.
    raw = claimed.strip().rstrip("/").lower()
    if raw.endswith("/v2"):
        raw = raw[: -len("/v2")]

    try:
        parsed = urlsplit(raw)
        port = parsed.port
        # `.hostname` too: it applies the IDNA/NFKC checks and raises on a netloc a person pasted full-width
        # characters into -- one of the reviewer's reproductions put a password in that text. Read outside the guard,
        # it escapes as a bare ValueError whose message names the host.
        host = (parsed.hostname or "").lower()
    except ValueError:  # never `as exc` + `from exc`: see the note on the raise below
        raise TradingEndpointRefused(
            "a trading endpoint was configured that cannot be read as an https origin; the only accepted value "
            f"for this money class is {expected}. The refused value is not quoted here on purpose."
            # `from None`, not `from exc`. The standard library's message *is* the refused text -- "Port could not be
            # cast to integer value as 'SK-...'" or "netloc 'me:pw...' contains invalid characters" -- and a cause
            # chain prints it even when our own message does not. Two callers print tracebacks: `glados/app.py` on
            # startup, and `scripts/ci/venue_snapshot.py` into a CI log on a public repository.
        ) from None

    scheme = (parsed.scheme or "").lower()

    def refuse(why: str) -> TradingEndpointRefused:
        return TradingEndpointRefused(
            f"the configured trading endpoint is refused ({why}); the trading pair is sent in request headers, "
            f"so the only accepted value for this money class is {expected}, with or without its /v2 suffix. "
            f"The refused value is not quoted here on purpose: a URL is where people put credentials, and this "
            f"message is printed in logs."
        )

    if scheme != "https":
        # The reason names the *shape* that is wrong and never the value: an unparsable or schemeless string can be
        # the secret itself (a bare token parses as a path, and a `foo:bar` string parses with scheme `foo`).
        raise refuse("it is not an https origin")
    if parsed.username or parsed.password:
        raise refuse("it carries userinfo")
    if port is not None:
        raise refuse("it names a port")
    if parsed.path not in ("", "/"):
        # No `parsed.path` here: a path is where a pasted token or a private segment ends up, and this message is
        # logged. The review of the first version caught exactly this.
        raise refuse("it carries a path; the version segment is added by the client")
    if parsed.query or parsed.fragment:
        raise refuse("it carries a query or fragment")
    if host != urlsplit(expected).hostname:
        # The claimed host is not named either -- see the message-safety note above.
        raise refuse("it is not the venue's own host for the declared money class")
    return expected


def _venue_symbol(symbol: str) -> str:
    """The name Alpaca's **trading** endpoints answer to, from the canonical form we carry.

    A crypto pair is spelled one way on the market-data side (``BTC/USD``) and another on the trading side
    (``BTCUSD``, the legacy symbology the position endpoints document). Both spellings are the venue's
    choice, and neither is reconciled upward: D-14's canonical form stays what every layer above this file
    uses, and nothing here maps back -- a symbol the venue hands back stays the venue's own string.
    That refusal is bounded, not a principle. It becomes a requirement the day either (i) a layer
    above this file starts comparing or filtering by symbol, or (ii) a second venue appears -- and then
    the return mapping is designed around the consumer that appeared, not pre-built as a table now.

    Press 46555282845 is why this exists. The venue reported ``["BTCUSD"]`` while every question we asked
    carried ``BTC/USD``, so the position endpoint answered "no such position" and that answer was written
    into a refusal as a fact about the account: a crypto position could never be closed.

    Stocks already carry no slash and pass through untouched. Only the position family is translated,
    because that is the naming space the press observed; ``submit_order`` is left alone -- presses
    46552654314 and 46555282845 both reached the venue and filled using the canonical form, and a path
    proven by the field is not translated without an observation saying otherwise.
    """
    return symbol.replace("/", "")


class AlpacaAdapter(ExchangeAdapter):
    """
    Alpaca Markets exchange adapter.

    Implements ExchangeAdapter for Alpaca's trading and data APIs.
    Supports paper trading mode for testing.
    """

    # Paper trading base URLs
    PAPER_TRADING_URL = PAPER_TRADING_ORIGIN
    PAPER_DATA_URL = "https://data.alpaca.markets"

    # Live trading base URLs
    LIVE_TRADING_URL = LIVE_TRADING_ORIGIN
    LIVE_DATA_URL = "https://data.alpaca.markets"

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        paper: bool = True,
        base_url: str | None = None,
    ) -> None:
        """
        Initialize Alpaca adapter.

        Args:
            api_key: Alpaca API key
            api_secret: Alpaca API secret
            paper: Whether to use paper trading (default True)
            base_url: The operator's trading endpoint, honoured after normalisation and only inside the money class
                ``paper`` declares. ``None`` (every existing call site) means the venue's own host for that class.
                Refused by ``TradingEndpointRefused`` if it is not https, not the venue's host, or the wrong host
                for the class -- see ``docs/ENDPOINT_OVERRIDE_PLAN.md`` R1-R2.

        Raises:
            LiveTradingNotPermitted: If ``paper=False`` and ``WEAVER_ALLOW_LIVE`` is
                not ``"1"`` in this process. No client is built and no request is sent.
            TradingEndpointRefused: If ``base_url`` is not a trading origin this money class may dial. Checked
                after the live guard, and before any client exists.
            ValueError: If credentials are empty
        """
        # P2-3 — the live-money choke point (P2 proposal v2 §3).
        #
        # Why here: this is the only place `_paper` is ever set, and both things that
        # reach the exchange derive from that one flag — `TradingClient(paper=...)` in
        # connect() (the SDK's own live/paper switch) and the hand-rolled activities
        # URL in list_trade_activities().  Refusing at the flag covers both, which a
        # hostname check would not.  The config `base_url` is now read -- the origin it claims is resolved below,
        # inside the money class this flag picked -- but the flag still decides money, which is what this guard was
        # ever about.
        # Checked before anything else and before any client exists, so a refused
        # construction cannot have sent a request.
        #
        # LIMITS — read these before trusting this line, and do not summarise it as
        # "live trading is isolated":
        #   * It is A CHOKE POINT, NOT A NETWORK BOUNDARY.  It stops this code path.
        #     A process determined to reach live trading can open its own httpx
        #     request with the same keys and nothing here notices; there is no
        #     egress control in this repo — a grep for denylist/allowlist/whitelist/
        #     blocklist over src/ hits one timeframe whitelist and this comment.
        #   * The real boundary is the one G-LIVE names (docs/RELIABILITY_PLAN.md §3):
        #     a machine this agent cannot reach, and going live being an explicit
        #     human act.  This guard is defence-in-depth inside one process, not that
        #     separation.
        #   * It is evaluated once, at construction.  Clearing the env var afterwards
        #     cannot close a client that was already built.
        if not paper and os.environ.get(LIVE_OPT_IN_ENV) != "1":
            raise LiveTradingNotPermitted(
                f"Refusing to construct a live Alpaca adapter: paper=False would target "
                f"{self.LIVE_TRADING_URL} and this process has not opted in — "
                f"{LIVE_OPT_IN_ENV} is not set to '1' in os.environ. "
                f"Set {LIVE_OPT_IN_ENV}=1 only on a machine allowed to trade real money "
                f"(paper=True needs no opt-in)."
            )

        if not api_key or not api_secret:
            raise ValueError("API key and secret are required")

        self._api_key = api_key
        self._api_secret = api_secret
        self._paper = paper
        # Resolved once, here, before any client exists: a refused endpoint cannot have sent a request. The claim
        # came from the operator (`ALPACA_*_BASE_URL`, or a credential file's `endpoint`), and R2 keeps it inside the
        # money class the flag above picked.
        self._resolved_base_url = resolve_trading_base_url(paper=paper, claimed=base_url)

        # Initialize clients (lazy - created on connect())
        self._trading_client: Any = None
        self._stock_data_client: Any = None
        self._connected: bool = False

    @property
    def paper(self) -> bool:
        """Whether adapter is in paper trading mode."""
        return self._paper

    @property
    def resolved_base_url(self) -> str:
        """The trading origin this adapter dials -- what the operator's claim resolved to."""
        return self._resolved_base_url

    @property
    def is_connected(self) -> bool:
        """Whether adapter is connected to Alpaca."""
        return self._connected

    # =========================================================================
    # Connection Management
    # =========================================================================

    async def connect(self) -> None:
        """
        Connect to Alpaca APIs.

        Initializes trading client and data clients, then verifies
        connection by checking account status.

        Raises:
            ConnectionError: If account status is not ACTIVE
            ImportError: If alpaca-py SDK is not installed
        """
        if self._connected:
            return  # Already connected (idempotent)

        if TradingClient is None:
            raise ImportError("alpaca-py SDK is not installed. Install with: pip install alpaca-py")

        # Verify the SDK classes this adapter builds are available (they're imported
        # together, but explicit check is safer than assert which can be disabled with -O)
        if StockHistoricalDataClient is None:
            raise ImportError(
                "alpaca-py SDK is incomplete. "
                "Reinstall with: pip install --force-reinstall alpaca-py"
            )

        # Create trading client
        self._trading_client = TradingClient(
            api_key=self._api_key,
            secret_key=self._api_secret,
            paper=self._paper,
            # Without this the SDK picks its own host from `paper` and the operator's claim changes nothing
            # (`alpaca/trading/client.py:74-84`). `url_override` replaces only the base; the SDK still appends its
            # own `v2`, which is why the resolver strips a suffixed value rather than passing it through.
            url_override=self._resolved_base_url,
        )

        # Create data clients (SDK availability already verified above)
        self._stock_data_client = StockHistoricalDataClient(
            api_key=self._api_key,
            secret_key=self._api_secret,
        )

        # Verify connection by checking account status
        account = await asyncio.to_thread(self._trading_client.get_account)
        if account.status != "ACTIVE":
            # Clean up on failure
            self._trading_client = None
            self._stock_data_client = None
            raise ConnectionError(f"Account status is {account.status}, expected ACTIVE")

        self._connected = True

    async def disconnect(self) -> None:
        """
        Disconnect from Alpaca APIs.

        Clears all clients and resets connection state.
        Safe to call even if not connected (idempotent).
        """
        self._trading_client = None
        self._stock_data_client = None
        self._connected = False

    def _require_connection(self) -> None:
        """
        Guard that raises if not connected.

        Raises:
            ConnectionError: If adapter is not connected
        """
        if not self._connected:
            raise ConnectionError("Adapter is not connected. Call connect() first.")

    # =========================================================================
    # Order Management
    # =========================================================================

    async def submit_order(self, intent: OrderIntent) -> OrderSubmitResult:
        """
        Submit order to Alpaca.

        Args:
            intent: The order intent

        Returns:
            OrderSubmitResult with exchange response

        Raises:
            ConnectionError: If adapter is not connected
        """
        self._require_connection()
        try:
            # Map order parameters
            side = "buy" if intent.side == OrderSide.BUY else "sell"
            time_in_force = self._map_time_in_force(intent.time_in_force)

            # Common parameters for all order types
            common_params: dict[str, Any] = {
                "symbol": intent.symbol,
                "qty": float(intent.qty),
                "side": side,
                "time_in_force": time_in_force,
                "client_order_id": intent.client_order_id,
            }
            if intent.extended_hours:
                common_params["extended_hours"] = True

            # Build the appropriate OrderRequest based on order type
            order_request: OrderRequest
            if intent.order_type == OrderType.LIMIT:
                if intent.limit_price is None:
                    raise ValueError("limit_price is required for LIMIT orders")
                order_request = LimitOrderRequest(
                    **common_params,
                    limit_price=float(intent.limit_price),
                )
            elif intent.order_type == OrderType.STOP:
                if intent.stop_price is None:
                    raise ValueError("stop_price is required for STOP orders")
                order_request = StopOrderRequest(
                    **common_params,
                    stop_price=float(intent.stop_price),
                )
            elif intent.order_type == OrderType.STOP_LIMIT:
                if intent.limit_price is None or intent.stop_price is None:
                    raise ValueError(
                        "limit_price and stop_price are required for STOP_LIMIT orders"
                    )
                order_request = StopLimitOrderRequest(
                    **common_params,
                    limit_price=float(intent.limit_price),
                    stop_price=float(intent.stop_price),
                )
            else:
                order_request = MarketOrderRequest(**common_params)

            # Submit to Alpaca (SDK expects a single OrderRequest object)
            response = await asyncio.to_thread(self._trading_client.submit_order, order_request)

            status = self._map_alpaca_status(response.status)
            if status is OrderStatus.REJECTED:
                # The venue answered HTTP 200 and refused the order in its own sentence -- today we kept the label
                # and threw the sentence away, so every surface downstream (the reject_reason column, the orders.*
                # event, the UI badge) rendered a rejection with an empty reason. F-42.
                # Move the venue's words; do not classify them. No code table, no "which refusals are fatal" list:
                # Alpaca's codes are theirs to define and theirs to change.
                # error_code is left empty here, and an earlier note of mine here was wrong in a way worth keeping:
                # the slot is not empty in production -- the exception door below fills it with our own constant
                # "ALPACA_ERROR" (line 361), while Alpaca's own code (40310000 measured) lives only inside the text.
                # Accurate statement: no surface carries a *venue* code, not "nothing is carried". Parsing the venue's
                # code out is still refused today (routes/orders.py maps reject_reason only); the trigger to revisit
                # is the day a surface filters or displays by code.
                #
                # What error_message holds, since "the venue told us" would overstate it: here it is the venue's own
                # reject_reason; on the other door it is str(exc) of whatever the submit call raised -- the venue's
                # sentence when the venue raised, our own bug's text when our code raised. Both land on REJECTED.
                reason = getattr(response, "reject_reason", None) or response.status
                return OrderSubmitResult(
                    success=False,
                    exchange_order_id=str(response.id),
                    status=status,
                    error_message=str(reason),
                )

            return OrderSubmitResult(
                success=True,
                exchange_order_id=str(response.id),
                status=status,
            )

        except Exception as e:
            return OrderSubmitResult(
                success=False,
                exchange_order_id=None,
                status=OrderStatus.REJECTED,
                error_code="ALPACA_ERROR",
                error_message=str(e),
            )

    async def cancel_order(self, exchange_order_id: str) -> bool:
        """
        Cancel an order on Alpaca.

        Args:
            exchange_order_id: The Alpaca order ID

        Returns:
            True if cancel succeeded

        Raises:
            ConnectionError: If adapter is not connected
        """
        self._require_connection()
        try:
            await asyncio.to_thread(self._trading_client.cancel_order_by_id, exchange_order_id)
            return True
        except Exception:
            return False

    async def get_order(self, exchange_order_id: str) -> ExchangeOrder | None:
        """
        Get order by Alpaca order ID.

        Args:
            exchange_order_id: The Alpaca order ID

        Returns:
            ExchangeOrder if found

        Raises:
            ConnectionError: If adapter is not connected
        """
        self._require_connection()
        try:
            response = await asyncio.to_thread(
                self._trading_client.get_order_by_id, exchange_order_id
            )
            return self._map_alpaca_order(response)
        except Exception:
            return None

    async def list_orders(
        self,
        status: OrderStatus | None = None,
        symbols: list[str] | None = None,
        limit: int = 100,
    ) -> list[ExchangeOrder]:
        """
        List orders from Alpaca.

        Args:
            status: Filter by status
            symbols: Filter by symbols
            limit: Maximum results

        Returns:
            List of ExchangeOrder

        Raises:
            ConnectionError: If adapter is not connected
        """
        self._require_connection()
        try:
            params: dict[str, Any] = {"limit": limit}
            if status is not None:
                params["status"] = self._map_status_to_alpaca(status)
            if symbols is not None:
                params["symbols"] = symbols

            filter_request = GetOrdersRequest(**params)
            response = await asyncio.to_thread(
                self._trading_client.get_orders, filter=filter_request
            )
            return [self._map_alpaca_order(o) for o in response]
        except Exception:
            return []

    async def list_trade_activities(
        self,
        *,
        after: datetime,
        until: datetime | None = None,
        page_size: int = 100,
    ) -> list[TradeActivity]:
        """List trade activities from Alpaca account activities."""
        self._require_connection()

        url = f"{self._resolved_base_url}/v2/account/activities"
        headers = {
            "APCA-API-KEY-ID": self._api_key,
            "APCA-API-SECRET-KEY": self._api_secret,
            "accept": "application/json",
        }

        activities: list[TradeActivity] = []
        page_token: str | None = None

        # Stated, not inherited: `follow_redirects` defaults to False, and an inherited default is a behaviour a
        # later edit can flip without touching this line. These two headers stop at this origin (rule R4).
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            while True:
                params: dict[str, Any] = {
                    "activity_types": "FILL",
                    "after": after.isoformat(),
                    "direction": "asc",
                    "page_size": page_size,
                }
                if until is not None:
                    params["until"] = until.isoformat()
                if page_token is not None:
                    params["page_token"] = page_token

                response = await client.get(url, headers=headers, params=params)
                response.raise_for_status()
                payload = response.json()
                if not payload:
                    break

                activities.extend(self._map_trade_activity(item) for item in payload)

                if len(payload) < page_size:
                    break

                next_page_token = str(payload[-1]["id"])
                if next_page_token == page_token:
                    break
                page_token = next_page_token

        return activities

    # =========================================================================
    # Account & Positions
    # =========================================================================

    async def get_account(self) -> AccountInfo:
        """
        Get Alpaca account info.

        Raises:
            ConnectionError: If adapter is not connected
        """
        self._require_connection()
        response = await asyncio.to_thread(self._trading_client.get_account)
        return AccountInfo(
            account_id=response.id,
            buying_power=Decimal(response.buying_power),
            cash=Decimal(response.cash),
            portfolio_value=Decimal(response.portfolio_value),
            currency=response.currency,
            status=response.status,
        )

    async def get_positions(self) -> list[Position]:
        """
        Get all positions from Alpaca.

        Raises:
            ConnectionError: If adapter is not connected
        """
        self._require_connection()
        response = await asyncio.to_thread(self._trading_client.get_all_positions)
        return [self._map_alpaca_position(p) for p in response]

    async def get_position(self, symbol: str) -> Position | None:
        """Ask the venue whether it holds a position in ``symbol``.

        ``None`` carries exactly one meaning: the venue answered that nothing is open there. Every other
        outcome -- a transport failure, a 5xx, a response we cannot read -- is raised, because the caller
        is ``flatten_run``, and a refusal that says ``the venue reports no position`` has to be a statement
        the venue actually made. Press 46552654314 printed that sentence for a run whose position had
        never been successfully asked about: this ``except Exception`` was the reason (F-9's family, on the
        path that decides whether a holding gets closed).
        """
        try:
            response = await asyncio.to_thread(
                self._trading_client.get_open_position, _venue_symbol(symbol)
            )
        except APIError as exc:
            if exc.status_code == 404:
                return None
            raise
        return self._map_alpaca_position(response)

    # =========================================================================
    # Market Data
    # =========================================================================

    async def get_latest_bar(self, symbol: str) -> Bar | None:
        """Get latest bar for a symbol."""
        try:
            response = await asyncio.to_thread(self._stock_data_client.get_stock_latest_bar, symbol)
            bar_data = response.get(symbol)
            if bar_data:
                return self._map_alpaca_bar(symbol, bar_data)
            return None
        except Exception:
            return None

    async def get_latest_quote(self, symbol: str) -> Quote | None:
        """Get latest quote for a symbol."""
        try:
            response = await asyncio.to_thread(
                self._stock_data_client.get_stock_latest_quote, symbol
            )
            quote_data = response.get(symbol)
            if quote_data:
                return Quote(
                    symbol=symbol,
                    timestamp=quote_data.timestamp,
                    bid_price=Decimal(str(quote_data.bid_price)),
                    bid_size=Decimal(str(quote_data.bid_size)),
                    ask_price=Decimal(str(quote_data.ask_price)),
                    ask_size=Decimal(str(quote_data.ask_size)),
                )
            return None
        except Exception:
            return None

    async def get_latest_trade(self, symbol: str) -> Trade | None:
        """Get latest trade for a symbol."""
        try:
            response = await asyncio.to_thread(
                self._stock_data_client.get_stock_latest_trade, symbol
            )
            trade_data = response.get(symbol)
            if trade_data:
                return Trade(
                    symbol=symbol,
                    timestamp=trade_data.timestamp,
                    price=Decimal(str(trade_data.price)),
                    size=Decimal(str(trade_data.size)),
                    exchange=trade_data.exchange,
                )
            return None
        except Exception:
            return None

    async def stream_bars(self, symbols: list[str]) -> AsyncIterator[Bar]:
        """Stream bars (not yet implemented)."""
        raise NotImplementedError("stream_bars is not yet implemented")

    async def stream_quotes(self, symbols: list[str]) -> AsyncIterator[Quote]:
        """Stream quotes (not yet implemented)."""
        raise NotImplementedError("stream_quotes is not yet implemented")

    # =========================================================================
    # Bulk Operations (for test cleanup and account management)
    # =========================================================================

    async def close_position(self, symbol: str, qty: Decimal) -> str:
        """Close ``qty`` of one symbol, in the venue's own call.

        ``DELETE /positions/{symbol}`` with a quantity (`alpaca/trading/client.py:296`), so the venue sizes
        the closing order and we never reimplement it as a fresh market order.  ``ClosePositionRequest``
        carries ``qty`` or ``percentage`` and **no long/short selector**, which is why the caller compares
        sides before asking (§6.1, D-21).
        """
        self._require_connection()
        order = await asyncio.to_thread(
            self._trading_client.close_position,
            _venue_symbol(symbol),
            ClosePositionRequest(qty=str(qty)),
        )
        # The venue's own identity for that close, handed back so the caller can write the request down.
        # No second request: the close call is already an order at the venue.
        return str(order.id)

    async def close_all_positions(self) -> None:
        """Liquidate everything — **test cleanup only**.

        Off ``ExchangeAdapter`` since D-21: production has no route to an account-wide liquidator.  The
        paper lane's teardown uses this to leave the account flat, which is a fixture's business, not a run's.
        """
        self._require_connection()
        await asyncio.to_thread(self._trading_client.close_all_positions, cancel_orders=True)

    # =========================================================================
    # Mapping Helpers
    # =========================================================================

    @staticmethod
    def _map_order_type(order_type: OrderType) -> str:
        """Map OrderType to Alpaca type string."""
        mapping = {
            OrderType.MARKET: "market",
            OrderType.LIMIT: "limit",
            OrderType.STOP: "stop",
            OrderType.STOP_LIMIT: "stop_limit",
        }
        return mapping[order_type]

    @staticmethod
    def _map_time_in_force(tif: TimeInForce) -> str:
        """Map TimeInForce to Alpaca TIF string."""
        mapping = {
            TimeInForce.DAY: "day",
            TimeInForce.GTC: "gtc",
            TimeInForce.IOC: "ioc",
            TimeInForce.FOK: "fok",
        }
        return mapping[tif]

    @staticmethod
    def _map_alpaca_status(status: str) -> OrderStatus:
        """Map Alpaca status string to OrderStatus."""
        mapping = {
            "new": OrderStatus.SUBMITTED,
            "accepted": OrderStatus.ACCEPTED,
            "pending_new": OrderStatus.SUBMITTING,
            "accepted_for_bidding": OrderStatus.ACCEPTED,
            "partially_filled": OrderStatus.PARTIALLY_FILLED,
            "filled": OrderStatus.FILLED,
            "done_for_day": OrderStatus.FILLED,
            "canceled": OrderStatus.CANCELLED,
            "expired": OrderStatus.EXPIRED,
            "replaced": OrderStatus.CANCELLED,
            "pending_cancel": OrderStatus.ACCEPTED,
            "pending_replace": OrderStatus.ACCEPTED,
            "stopped": OrderStatus.ACCEPTED,
            "rejected": OrderStatus.REJECTED,
            "suspended": OrderStatus.REJECTED,
            "calculated": OrderStatus.ACCEPTED,
        }
        return mapping.get(status, OrderStatus.PENDING)

    @staticmethod
    def _map_status_to_alpaca(status: OrderStatus) -> str:
        """Map OrderStatus to Alpaca query status."""
        mapping = {
            OrderStatus.PENDING: "pending_new",
            OrderStatus.SUBMITTED: "new",
            OrderStatus.ACCEPTED: "open",
            OrderStatus.FILLED: "closed",
            OrderStatus.CANCELLED: "closed",
            OrderStatus.REJECTED: "closed",
        }
        return mapping.get(status, "all")

    def _map_alpaca_order(self, response: Any) -> ExchangeOrder:
        """Map Alpaca order response to ExchangeOrder."""
        filled_price = None
        if response.filled_avg_price is not None:
            filled_price = Decimal(str(response.filled_avg_price))

        return ExchangeOrder(
            exchange_order_id=str(response.id),
            client_order_id=response.client_order_id,
            symbol=response.symbol,
            side=OrderSide.BUY if response.side == "buy" else OrderSide.SELL,
            order_type=self._map_alpaca_order_type(response.type),
            qty=Decimal(str(response.qty)),
            filled_qty=Decimal(str(response.filled_qty)),
            filled_avg_price=filled_price,
            status=self._map_alpaca_status(response.status),
            created_at=response.created_at,
            updated_at=response.updated_at,
        )

    @staticmethod
    def _map_alpaca_order_type(type_str: str) -> OrderType:
        """Map Alpaca order type string to OrderType."""
        mapping = {
            "market": OrderType.MARKET,
            "limit": OrderType.LIMIT,
            "stop": OrderType.STOP,
            "stop_limit": OrderType.STOP_LIMIT,
        }
        return mapping.get(type_str, OrderType.MARKET)

    @staticmethod
    def _map_alpaca_position(response: Any) -> Position:
        """Map Alpaca position response to Position."""
        return Position(
            symbol=response.symbol,
            qty=Decimal(str(response.qty)),
            side=PositionSide.LONG if response.side == "long" else PositionSide.SHORT,
            avg_entry_price=Decimal(str(response.avg_entry_price)),
            market_value=Decimal(str(response.market_value)),
            unrealized_pnl=Decimal(str(response.unrealized_pl)),
            unrealized_pnl_percent=Decimal(str(response.unrealized_plpc)),
        )

    @staticmethod
    def _map_alpaca_bar(symbol: str, bar: Any) -> Bar:
        """Map Alpaca bar response to Bar."""
        return Bar(
            symbol=symbol,
            timestamp=bar.timestamp,
            open=Decimal(str(bar.open)),
            high=Decimal(str(bar.high)),
            low=Decimal(str(bar.low)),
            close=Decimal(str(bar.close)),
            volume=Decimal(str(bar.volume)),
            trade_count=bar.trade_count,
            vwap=Decimal(str(bar.vwap)) if bar.vwap else None,
        )

    @classmethod
    def _map_trade_activity(cls, payload: dict[str, Any]) -> TradeActivity:
        """Map Alpaca account activity payload to TradeActivity."""
        return TradeActivity(
            activity_id=str(payload["id"]),
            order_id=str(payload["order_id"]),
            symbol=str(payload["symbol"]),
            side=OrderSide(str(payload["side"])),
            qty=Decimal(str(payload["qty"])),
            price=Decimal(str(payload["price"])),
            transaction_time=cls._parse_timestamp(str(payload["transaction_time"])),
            leaves_qty=Decimal(str(payload["leaves_qty"])),
            cum_qty=Decimal(str(payload["cum_qty"])),
            order_status=cls._map_alpaca_status(str(payload["order_status"])),
            activity_type=str(payload["type"]),
        )

    @staticmethod
    def _parse_timestamp(value: str) -> datetime:
        """Parse Alpaca timestamps with trailing Z into timezone-aware datetimes."""
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
