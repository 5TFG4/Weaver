"""
GLaDOS Application Factory

Creates and configures the FastAPI application.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from src.config import WeaverConfig, get_config
from src.events.protocol import Envelope
from src.glados.routes.account import router as account_router
from src.glados.routes.candles import router as candles_router
from src.glados.routes.fills import router as fills_router
from src.glados.routes.health import router as health_router
from src.glados.routes.orders import router as orders_router
from src.glados.routes.runs import router as runs_router
from src.glados.routes.sse import router as sse_router
from src.glados.routes.strategies import router as strategies_router
from src.glados.services.liveness import LIVENESS_INTERVAL_SECONDS, Liveness, Refusals
from src.glados.services.market_data_service import (
    DEFAULT_LOOKBACK,
    load_latest_window,
    resolve_as_of,
)

logger = logging.getLogger(__name__)


async def handle_live_fetch_window(
    envelope: Envelope,
    *,
    event_log: Any,
    bar_repository: Any,
    run_manager: Any,
) -> None:
    """Answer a ``live.FetchWindow`` with a ``data.WindowReady``.

    Module-level so the consumer chain can be exercised without a database; the
    lifespan subscribes this exact function, so the wiring under test is the wiring in
    production.

    The source is the ``BarRepository`` built during startup, read again on every
    request: edit a bar in the database and the next window changes.  P2-0 removed the
    ``app.state.market_data_service`` mock this used to call — it drew an invented walk,
    so a paper run traded numbers no exchange had quoted (F-6).

    A window that cannot be served raises.  ``load_latest_window`` refuses an empty
    store and one whose newest bar is more than 2×timeframe before ``as_of``, naming the
    newest timestamp it found, and the exception is left to propagate rather than being
    turned into a second error channel: answering with an empty window would be the
    same lie F-9 removed from the candles route.
    """
    payload = envelope.payload
    symbol = payload.get("symbol")
    if not symbol:
        return

    lookback = int(payload.get("lookback", DEFAULT_LOOKBACK))
    timeframe = payload.get("timeframe")

    if timeframe is None and envelope.run_id is not None:
        run = await run_manager.get(envelope.run_id)
        if run is not None:
            timeframe = run.config.get("timeframe", "1m")
    if timeframe is None:
        timeframe = "1m"

    bars = await load_latest_window(
        bar_repository=bar_repository,
        symbol=symbol,
        timeframe=timeframe,
        lookback=lookback,
        as_of=resolve_as_of(payload.get("as_of")),
    )

    window_ready = Envelope(
        type="data.WindowReady",
        producer="glados.market_data",
        run_id=envelope.run_id,
        corr_id=envelope.corr_id,
        causation_id=envelope.id,
        payload={
            "symbol": symbol,
            "bars": [
                {
                    "timestamp": bar.timestamp.isoformat(),
                    "open": str(bar.open),
                    "high": str(bar.high),
                    "low": str(bar.low),
                    "close": str(bar.close),
                    "volume": str(bar.volume),
                }
                for bar in bars
            ],
            "lookback": lookback,
        },
    )
    await event_log.append(window_ready)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """
    Application lifespan context manager.

    Handles startup and shutdown events:
    - Startup: Initialize Database, EventLog, VedaService, SSE subscription
    - Shutdown: Close database connections, cleanup resources
    """
    settings: WeaverConfig = app.state.settings

    # =========================================================================
    # Startup - Always-initialized services (no DB required)
    # =========================================================================

    # F-43: no mock order book is mounted on the app any more. The order routes answer from VedaService or
    # return 503; MockOrderService still exists for tests that want a stand-in, it just is not reachable over HTTP.

    # No market-data client here.  P2-0 (F-6) removed ``app.state.market_data_service``:
    # it held an invented-candle generator, nothing ever replaced it, and the live path
    # below called it unconditionally.  Market data now comes from the BarRepository
    # created with the database further down, and a request that store cannot answer
    # fails instead of being filled in.

    # SSEBroadcaster (always available)
    from src.glados.sse_broadcaster import SSEBroadcaster

    app.state.broadcaster = SSEBroadcaster()
    logger.info("SSEBroadcaster initialized")

    # Initialize placeholders (may be set to real implementations below)
    event_log = None
    database = None

    # =========================================================================
    # Startup - DB-dependent services
    # =========================================================================

    # 1. Initialize Database (if DB_URL is configured)
    db_url = os.environ.get("DB_URL")
    if db_url:
        from src.config import DatabaseConfig
        from src.walle.database import Database

        db_config = DatabaseConfig(url=db_url)
        database = Database(db_config)
        app.state.database = database
        logger.info("Database initialized")

        # 2. Initialize EventLog with database session
        from src.events.log import PostgresEventLog

        event_log = PostgresEventLog(session_factory=database.session_factory)
        app.state.event_log = event_log
        logger.info("EventLog initialized")

        from src.walle.repositories.fill_repository import FillRepository

        app.state.fill_repository = FillRepository(database.session_factory)
        logger.info("FillRepository initialized")

        # 3. Subscribe SSEBroadcaster to EventLog for real-time events
        broadcaster = app.state.broadcaster

        async def on_event(envelope: Envelope) -> None:
            """Forward events from EventLog to SSE clients."""
            await broadcaster.publish(envelope.type, envelope.payload)

        unsubscribe = await event_log.subscribe(on_event)
        app.state.event_log_unsubscribe = unsubscribe
        logger.info("SSEBroadcaster subscribed to EventLog")

        # 4. Initialize VedaService (if Alpaca credentials configured)
        if settings.alpaca.has_paper_credentials or settings.alpaca.has_live_credentials:
            from src.veda.adapters.factory import create_adapter_for_mode
            from src.veda.veda_service import create_veda_service

            # Use paper credentials by default for safety
            mode = "paper" if settings.alpaca.has_paper_credentials else "live"
            credentials = settings.alpaca.get_credentials(mode)  # type: ignore[arg-type]
            adapter = create_adapter_for_mode(credentials)

            try:
                veda_service = create_veda_service(
                    adapter=adapter,
                    event_log=event_log,
                    session_factory=database.session_factory,
                    config=settings,
                )
                await veda_service.connect()
                app.state.veda_service = veda_service
                logger.info(f"VedaService initialized and connected (mode={mode})")
            except Exception:
                logger.warning(
                    "VedaService connect failed (mode=%s) — live/paper trading unavailable",
                    mode,
                    exc_info=True,
                )
                app.state.veda_service = None
    else:
        raise RuntimeError(
            "DB_URL environment variable is required. "
            "Use docker-compose.dev.yml to start a local PostgreSQL."
        )

    if event_log is None:
        raise RuntimeError("EventLog must be initialized before runtime wiring")

    # =========================================================================
    # Startup - Services that may use EventLog
    # =========================================================================

    # RunManager runtime dependencies
    from src.glados.services.run_manager import RunManager
    from src.marvin.strategy_loader import PluginStrategyLoader

    strategy_loader = PluginStrategyLoader()
    bar_repository = None
    run_repository = None
    result_repository = None

    if database is not None:
        from src.walle.repositories.bar_repository import BarRepository
        from src.walle.repositories.result_repository import ResultRepository
        from src.walle.repositories.run_repository import RunRepository

        bar_repository = BarRepository(database.session_factory)
        run_repository = RunRepository(database.session_factory)
        result_repository = ResultRepository(database.session_factory)

    run_manager = RunManager(
        event_log=event_log,
        bar_repository=bar_repository,
        strategy_loader=strategy_loader,
        run_repository=run_repository,
        result_repository=result_repository,
        veda_service=getattr(app.state, "veda_service", None),
    )
    app.state.run_manager = run_manager
    app.state.strategy_loader = strategy_loader
    app.state.bar_repository = bar_repository
    app.state.run_repository = run_repository
    app.state.result_repository = result_repository

    recovered_count = await run_manager.recover()
    if recovered_count > 0:
        logger.info("Recovered %d runs from persistence", recovered_count)

    logger.info("RunManager initialized with runtime dependencies")

    # D-4: Wire DomainRouter as standalone singleton
    from src.glados.services.domain_router import DomainRouter

    domain_router = DomainRouter(event_log=event_log, run_manager=run_manager)
    app.state.domain_router = domain_router

    domain_router_subscription_id = await event_log.subscribe_filtered(
        event_types=["strategy.FetchWindow", "strategy.PlaceRequest"],
        callback=domain_router.route,
    )
    app.state.domain_router_subscription_id = domain_router_subscription_id
    logger.info("DomainRouter wired to strategy.* events")

    # Wire live.PlaceOrder to VedaService handler when VedaService is available
    app.state.veda_place_order_subscription_id = None
    veda_service = getattr(app.state, "veda_service", None)  # type: ignore[assignment]
    if veda_service is not None:
        veda_place_order_subscription_id = await event_log.subscribe_filtered(
            event_types=["live.PlaceOrder"],
            callback=veda_service.handle_place_order,
        )
        app.state.veda_place_order_subscription_id = veda_place_order_subscription_id
        logger.info("VedaService wired to live.PlaceOrder events")

    # Wire live.FetchWindow to the stored bars and emit data.WindowReady
    async def on_live_fetch_window(envelope: Envelope) -> None:
        await handle_live_fetch_window(
            envelope,
            event_log=event_log,
            bar_repository=bar_repository,
            run_manager=run_manager,
        )

    liveness = Liveness(
        run_manager=run_manager,
        bar_repository=bar_repository,
        refusals=app.state.refusals,
        veda_service=veda_service,
    )
    app.state.liveness = liveness
    liveness_task = asyncio.create_task(_liveness_loop(liveness))

    stop_subscription_id = await run_manager.subscribe_stop_requests()
    logger.info("run.StopRequested wired to RunManager.stop (it had no consumer at all)")

    live_fetch_window_subscription_id = await event_log.subscribe_filtered(
        event_types=["live.FetchWindow"],
        callback=on_live_fetch_window,
    )
    app.state.live_fetch_window_subscription_id = live_fetch_window_subscription_id
    logger.info("Stored bars (BarRepository) wired to live.FetchWindow events")

    yield

    liveness_task.cancel()
    with suppress(asyncio.CancelledError):
        await liveness_task

    # =========================================================================
    # Shutdown
    # =========================================================================

    if stop_subscription_id:
        await event_log.unsubscribe_by_id(stop_subscription_id)

    # Unsubscribe from EventLog
    if hasattr(app.state, "event_log_unsubscribe") and app.state.event_log_unsubscribe:
        app.state.event_log_unsubscribe()
        logger.info("SSEBroadcaster unsubscribed from EventLog")

    if (
        hasattr(app.state, "domain_router_subscription_id")
        and app.state.domain_router_subscription_id
        and hasattr(app.state, "event_log")
        and app.state.event_log is not None
    ):
        await app.state.event_log.unsubscribe_by_id(app.state.domain_router_subscription_id)
        logger.info("DomainRouter unsubscribed from EventLog")

    if (
        hasattr(app.state, "veda_place_order_subscription_id")
        and app.state.veda_place_order_subscription_id
        and hasattr(app.state, "event_log")
        and app.state.event_log is not None
    ):
        await app.state.event_log.unsubscribe_by_id(app.state.veda_place_order_subscription_id)
        logger.info("VedaService unsubscribed from EventLog")

    if (
        hasattr(app.state, "live_fetch_window_subscription_id")
        and app.state.live_fetch_window_subscription_id
        and hasattr(app.state, "event_log")
        and app.state.event_log is not None
    ):
        await app.state.event_log.unsubscribe_by_id(app.state.live_fetch_window_subscription_id)
        logger.info("live.FetchWindow consumer unsubscribed from EventLog")

    # Disconnect VedaService (exchange adapter)
    veda_svc = getattr(app.state, "veda_service", None)
    if veda_svc is not None and hasattr(veda_svc, "is_connected") and veda_svc.is_connected:
        await veda_svc.disconnect()
        logger.info("VedaService disconnected")

    # Close database connection
    if hasattr(app.state, "database") and app.state.database:
        await app.state.database.close()
        logger.info("Database closed")


# Matched by suffix: the route is /api/v1/runs/{run_id}/{action}.
async def _liveness_loop(liveness: Liveness) -> None:
    """The increment's one periodic task: report, then refresh, forever.

    A pass that raises is logged, never swallowed into a dead loop — a heartbeat that stopped is the
    exact failure this file exists to make visible, and the loop dying quietly would be its successor.
    """
    while True:
        await asyncio.sleep(LIVENESS_INTERVAL_SECONDS)
        try:
            await liveness.run_once()
        except Exception:
            logger.exception("liveness pass failed; the next pass is still scheduled")


# Flattening is a money route by construction: it closes real positions at a real venue, so the key is
# required whatever `environment` says, and a refusal is counted like any other (D-21).
_MONEY_ROUTES: frozenset[str] = frozenset({"start", "stop", "flatten"})


def create_app(settings: WeaverConfig | None = None) -> FastAPI:
    """
    Create and configure the FastAPI application.

    Args:
        settings: Optional WeaverConfig. If None, uses default config.

    Returns:
        Configured FastAPI application instance.
    """
    if settings is None:
        settings = get_config()

    app = FastAPI(
        title="Weaver API",
        version="0.1.0",
        description="Weaver Trading System API",
        lifespan=lifespan,
    )

    # Configure CORS middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",  # React dev server
            "http://localhost:5173",  # Vite dev server
            "http://127.0.0.1:3000",
            "http://127.0.0.1:5173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Store settings in app state for dependency injection
    app.state.settings = settings
    # Owned here, not by ``Liveness``: a refusal that arrives before the lifespan builds anything is still
    # a refusal, and the line must be able to say so.
    app.state.refusals = Refusals()

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next: Any) -> Any:
        """Enforce token auth on API routes when configured."""
        if request.method == "OPTIONS":
            return await call_next(request)

        path = request.url.path
        if not path.startswith("/api/v1"):
            return await call_next(request)

        security = settings.security

        def refuse(reason: str, response: JSONResponse) -> JSONResponse:
            # Counted here, at the door that made it: this is the only place that knows a refusal
            # happened and why.  The liveness line reads the count; nothing else writes it.
            app.state.refusals.note(reason)
            return response

        # Starting a run places orders; stopping one flattens the account.  These two
        # are gated regardless of `environment` (config.py:205-209 gates the rest and
        # is untouched).  One branch decides the door.
        is_money_route = (
            path.startswith("/api/v1/runs/") and path.rsplit("/", 1)[-1] in _MONEY_ROUTES
        )
        if not is_money_route and not security.is_auth_required(settings.environment):
            return await call_next(request)

        token = security.api_token
        if not token:
            # Fail-closed either way: a money route is never open because its secret is
            # absent.  503 for the money pair, 500 for the existing auth-on path.
            return refuse(
                "no API token configured (SECURITY_API_TOKEN unset)",
                JSONResponse(
                    status_code=503 if is_money_route else 500,
                    content={
                        "detail": "Authentication is enabled but SECURITY_API_TOKEN is not configured",
                    },
                ),
            )

        expected_header = security.api_key_header
        api_key_value = request.headers.get(expected_header)
        auth_header = request.headers.get("Authorization")
        bearer_value = ""
        if auth_header and auth_header.lower().startswith("bearer "):
            bearer_value = auth_header[7:].strip()

        if api_key_value == token or bearer_value == token:
            return await call_next(request)

        return refuse(
            "missing or wrong API key",
            JSONResponse(
                status_code=401,
                content={"detail": "Unauthorized"},
                headers={"WWW-Authenticate": "Bearer"},
            ),
        )

    # Register routes
    app.include_router(health_router)
    app.include_router(runs_router)
    app.include_router(sse_router)
    app.include_router(orders_router)
    app.include_router(account_router)
    app.include_router(fills_router)
    app.include_router(candles_router)
    app.include_router(strategies_router)

    return app


# Default app instance for uvicorn
app = create_app()
