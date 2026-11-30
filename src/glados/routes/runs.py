"""
Runs Routes

REST endpoints for run management.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.glados.dependencies import get_result_repository, get_run_manager
from src.glados.exceptions import (
    RunNotFlattenableError,
    RunNotFoundError,
    RunNotStartableError,
)
from src.glados.schemas import (
    BacktestResultResponse,
    RunCreate,
    RunListResponse,
    RunResponse,
    RunStatus,
)
from src.glados.services.run_manager import Run, RunManager
from src.veda.ingest import source_banner
from src.veda.models import RunFlatten
from src.walle.repositories.result_repository import ResultRepository

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


def _run_to_response(run: Run) -> RunResponse:
    """Convert internal Run to RunResponse."""
    return RunResponse(
        id=run.id,
        strategy_id=run.strategy_id,
        mode=run.mode,
        status=run.status,
        config=run.config,
        error=run.error,
        created_at=run.created_at,
        started_at=run.started_at,
        stopped_at=run.stopped_at,
    )


@router.get("", response_model=RunListResponse)
async def list_runs(
    page: int = Query(default=1, ge=1, description="Page number (1-based)"),
    page_size: int = Query(default=20, ge=1, le=100, description="Items per page"),
    run_status: RunStatus | None = Query(
        default=None,
        alias="status",
        description="Optional status filter",
    ),
    run_manager: RunManager = Depends(get_run_manager),
) -> RunListResponse:
    """
    List all runs with pagination.

    N-10: Accepts page and page_size query params.
    """
    runs, total = await run_manager.list(status=run_status)
    # Apply pagination
    start = (page - 1) * page_size
    end = start + page_size
    paginated = runs[start:end]
    return RunListResponse(
        items=[_run_to_response(r) for r in paginated],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=RunResponse, status_code=status.HTTP_201_CREATED)
async def create_run(
    request: RunCreate,
    run_manager: RunManager = Depends(get_run_manager),
) -> RunResponse:
    """Create a new trading run.

    Raises:
        400: the config was refused — an unaccepted key, an unparsable cost value, or a
            violation of the strategy's own ``config_schema``.  Refusing here is the point:
            before P2-1 an unaccepted key was stored and ignored, and a schema violation
            fell out of this handler as a 500, which reports a caller mistake as a server
            one.
    """
    try:
        run = await run_manager.create(request)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return _run_to_response(run)


@router.get("/{run_id}", response_model=RunResponse)
async def get_run(
    run_id: str,
    run_manager: RunManager = Depends(get_run_manager),
) -> RunResponse:
    """Get run by ID."""
    run = await run_manager.get(run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run not found: {run_id}",
        )
    return _run_to_response(run)


@router.post(
    "/{run_id}/flatten",
    response_model=RunFlatten,
    summary="Close the positions this run opened",
    description=(
        "A deliberate act, separate from stopping: closes **only** the symbols this run opened, at this "
        "run's own size, and cancels its working orders. It changes no run status, so the response says "
        "what closed and what was refused instead of pretending to return a run. Requires the key."
    ),
    tags=["runs"],
)
async def flatten_run(
    run_id: str,
    run_manager: RunManager = Depends(get_run_manager),
) -> RunFlatten:
    """Flatten one run's own holdings; ``RunManager.flatten`` says what is refused and why."""
    try:
        return await run_manager.flatten(run_id)
    except RunNotFlattenableError as exc:
        # Phone-readable: the UI puts this string in front of him verbatim, so it names the run and the reason.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found") from None


@router.post("/{run_id}/stop", response_model=RunResponse)
async def stop_run(
    run_id: str,
    run_manager: RunManager = Depends(get_run_manager),
) -> RunResponse:
    """Stop a running run."""
    try:
        run = await run_manager.stop(run_id)
        return _run_to_response(run)
    except RunNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run not found: {run_id}",
        )


@router.post("/{run_id}/start", response_model=RunResponse)
async def start_run(
    run_id: str,
    run_manager: RunManager = Depends(get_run_manager),
) -> RunResponse:
    """
    Start a pending run.

    M8-P0 / C-02: This route was missing — frontend startRun() always 404'd.

    Returns:
        RunResponse with RUNNING status

    Raises:
        404: Run not found
        409: Run is not in PENDING status (already started)
    """
    try:
        run = await run_manager.start(run_id)
        return _run_to_response(run)
    except RunNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run not found: {run_id}",
        )
    except RunNotStartableError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run {run_id} cannot be started (not in pending status)",
        )


@router.get("/{run_id}/results", response_model=BacktestResultResponse)
async def get_run_results(
    run_id: str,
    run_manager: RunManager = Depends(get_run_manager),
    result_repository: ResultRepository | None = Depends(get_result_repository),
) -> BacktestResultResponse:
    """Get backtest results for a completed run."""
    if result_repository is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No results found for run: {run_id}",
        )

    record = await result_repository.get_by_run_id(run_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No results found for run: {run_id}",
        )

    # A run that declared nothing is source_banner's "unknown", not a default invented here.
    run = await run_manager.get(run_id)
    declared = run.config.get("data_source") if run is not None else None
    return BacktestResultResponse.from_record(record, source_label=source_banner(declared))
