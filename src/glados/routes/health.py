"""
Health and Status Routes

``/healthz`` is the compose healthcheck, so it answers exactly one question: can
this process reach the database it must have?  It used to return a constant ``ok``
and could never fail (F-30), which meant the healthcheck certified nothing.

``/status`` is the operator-facing "what is this app actually running on" surface:
the trading mode plus the D4 provenance banner.  Nothing else — no polling
endpoint, no history, no alerts.

Deliberate limit on what may be added here: market data and broker dependencies do
**not** belong in ``/healthz``.  A throttled data feed or a disconnected broker is a
degraded dependency, not a dead process, and failing the healthcheck for either
takes a working app out of rotation.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import text

from src.config import WeaverConfig
from src.glados.schemas import HealthResponse, StatusResponse
from src.veda.ingest import source_banner

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["health"])

#: A healthcheck must fail faster than the orchestrator's own timeout, and a database
#: that has been black-holed (rather than refused) must still produce an answer.
_PROBE_TIMEOUT_SECONDS = 2.0

#: ``SELECT 1`` — the probe is the claim, so the statement is written once, here.
_DB_PROBE_STATEMENT = text("SELECT 1")


async def probe_database(request: Request) -> str | None:
    """Run the database probe.  Return ``None`` when healthy, otherwise the reason.

    The reason is returned rather than raised so the caller decides the status code,
    and so the same string the operator sees is the one that gets logged.
    """
    database = getattr(request.app.state, "database", None)
    if database is None:
        return "database not configured"

    try:
        async with asyncio.timeout(_PROBE_TIMEOUT_SECONDS):
            async with database.engine.connect() as connection:
                await connection.execute(_DB_PROBE_STATEMENT)
    except TimeoutError:
        return f"database probe timed out after {_PROBE_TIMEOUT_SECONDS}s"
    except Exception as exc:  # noqa: BLE001 - any probe failure means "not healthy"
        return f"{type(exc).__name__}: {exc}"
    return None


@router.get("/healthz", response_model=HealthResponse)
async def healthz(request: Request, response: Response) -> HealthResponse:
    """Database liveness probe.

    Returns 200 with ``status="ok"`` only when ``SELECT 1`` came back, and 503 with
    the reason otherwise.
    """
    reason = await probe_database(request)
    version = request.app.version

    if reason is not None:
        logger.warning("healthz probe failed: %s", reason)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="unavailable", version=version, detail=reason)

    return HealthResponse(status="ok", version=version)


def resolve_trading_mode(request: Request) -> Literal["paper", "mock", "not_configured"]:
    """Decide the mode from what is wired, not from what was asked for.

    ``paper`` — a broker adapter is connected and the credentials behind it are paper
    credentials, which is the only mode ``create_app`` ever connects (``app.py:114``).
    ``mock`` — credentials exist but nothing connected, so every price comes out of the stored bars, which P2-0
    makes refuse rather than invent when there is nothing current to serve. Orders no longer belong to this mode:
    since F-43 an unconfigured order read answers 503 instead of inventing a book.
    ``not_configured`` — no broker credentials at all, and no adapter.

    Known gap, not papered over: a **live**-money adapter has no word in this
    vocabulary, and this function does not call it ``paper``.  It reports
    ``not_configured``, which is true of the paper path and understates the danger.
    D-1 deletes the live path (``app.py:114``), so the unrepresentable state is being
    removed rather than renamed here.
    """
    settings: WeaverConfig = request.app.state.settings
    has_credentials = settings.alpaca.has_paper_credentials or settings.alpaca.has_live_credentials
    veda_service = getattr(request.app.state, "veda_service", None)

    if veda_service is not None:
        return "paper" if settings.alpaca.has_paper_credentials else "not_configured"

    if has_credentials:
        # Credentials exist but no adapter is connected: the app answers from mocks.
        return "mock"
    return "not_configured"


@router.get("/status", response_model=StatusResponse)
async def status_endpoint(request: Request) -> StatusResponse:
    """What this app is really running on: trading mode plus data provenance.

    The banner is rendered by ``src.veda.ingest.source_banner`` and assembled nowhere
    else.  There is no application-level declared source to report — bars carry no
    source column and ``data_source`` lives on a run's config — so the banner is
    ``source_banner(None)``, which says *unverified* about an unknown source.
    """
    return StatusResponse(
        mode=resolve_trading_mode(request),
        source_label=source_banner(None),
    )
