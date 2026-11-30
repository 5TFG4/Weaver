"""S3-a — one live/paper run at a time.

The hazard is not theoretical as of 2026-11-30: ``main`` places real paper orders and flattens on stop, and
every run shares **one** broker account — the process builds a single ``VedaService`` and adapter
(``src/glados/app.py:186-196``). What guards it today is ``RunManager.start`` checking the starting run's own
status under the starting run's own lock (``src/glados/services/run_manager.py:479-486``). Nothing counts how
many live/paper runs are running, so two of them trade into one account and neither knows the other exists.

These cases drive ``POST /api/v1/runs/{id}/start`` over the real ASGI stack, because that is where the owner
presses and where the answer has to land: his UI puts the response's ``detail`` string straight into an error
notification (``haro/src/api/client.ts:86-97`` → ``haro/src/hooks/useRuns.ts:112-119``), so the refusal has to
read like a sentence to a person holding a phone.

Nothing here reaches a broker or a network: the ``weaver`` fixture installs a recording adapter in place of
the real one (``tests/integration/glados/test_flatten.py:400-420``) and the strategy is silent.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

# The seams are imported rather than re-implemented: a second copy of the harness would be a second thing to
# keep honest, and the S1b suite is where the recording adapter already lives. The ``weaver`` fixture itself
# arrives through this directory's ``conftest.py``, which re-exports it.
from src.glados.schemas import RunMode, RunStatus
from tests.integration.glados.test_flatten import (  # noqa: F401  (weaver is a fixture)
    BOUND_TIMEOUT_SECONDS,
    PEER_HOST,
    PEER_PORT,
    SilentStrategy,
    WeaverHarness,
)

BACKTEST_START = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
BACKTEST_BARS = 60


async def _post(weaver: WeaverHarness, run_id: str, action: str) -> httpx.Response:
    """One POST to the real ASGI stack, with the credential this deployment's config carries.

    Auth is on in the test config (``src/config.py``'s ``get_test_config``: ``auth_required=True``), so an
    unauthenticated call here would be refused for the wrong reason and prove nothing about this rail. The
    header name is read from settings rather than hard-coded, as in ``test_flatten.py:822``.
    """
    security = weaver.app.state.settings.security  # type: ignore[attr-defined]
    transport = httpx.ASGITransport(app=weaver.app, client=(PEER_HOST, PEER_PORT))
    async with httpx.AsyncClient(transport=transport, base_url="http://weaver.test") as client:
        return await client.post(
            f"/api/v1/runs/{run_id}/{action}",
            headers={security.api_key_header: security.api_token},
        )


async def _start(weaver: WeaverHarness, run_id: str) -> httpx.Response:
    """The door the owner presses: ``POST /runs/{id}/start``."""
    return await _post(weaver, run_id, "start")


async def _stop(weaver: WeaverHarness, run_id: str) -> httpx.Response:
    """The remedy the refusal points at: ``POST /runs/{id}/stop``, which flattens since S1b."""
    return await _post(weaver, run_id, "stop")


def _status(weaver: WeaverHarness, run_id: str) -> RunStatus:
    run = weaver.run_manager._runs.get(run_id)  # noqa: SLF001  (a test reading the registry it is inspecting)
    assert run is not None, (
        f"run {run_id} is not in the manager's registry, so the assertion below is vacuous"
    )
    return run.status


async def test_a_second_paper_start_is_refused_while_the_first_holds_the_account(
    weaver: WeaverHarness,
) -> None:
    """Two paper runs, one account: the second start must be answered, not silently run beside the first.

    The winner is asserted untouched on purpose. The ruling is that refusing a start does something to the
    requester and **nothing** to whoever is already trading — no cancel, no flatten, no status change.
    """
    holder = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(holder.id)
    assert _status(weaver, holder.id).value == "running", "precondition: the first run is running"

    second = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    weaver.started.append(second.id)  # teardown must not leave a paper run started

    response = await _start(weaver, second.id)

    assert response.status_code == 409, (
        f"the second paper start returned {response.status_code}: two runs now share one broker account "
        f"(one VedaService, src/glados/app.py:186-196) and neither knows the other exists. Body: {response.text}"
    )
    detail = response.json()["detail"]
    assert holder.id in detail, (
        f"the refusal says {detail!r}; it must name the run holding the account, because this exact string is "
        "what appears in the owner's error notification (haro/src/api/client.ts:86-97)"
    )
    assert "stop" in detail.lower(), (
        f"the refusal says {detail!r} but not what to do about it; the remedy is stopping the other run, and "
        "since S1b stopping flattens — an operator reading this on a phone needs that sentence, not a code"
    )
    assert _status(weaver, holder.id).value == "running", (
        "the refusal changed the run that was already trading"
    )
    assert _status(weaver, second.id).value == "pending", (
        f"the refused run is {_status(weaver, second.id)}, not pending: a refusal that half-starts a run is "
        "worse than one that lets it through, because the clock may be live while nobody thinks it is"
    )


async def test_a_backtest_may_still_start_while_a_paper_run_holds_the_account(
    weaver: WeaverHarness,
) -> None:
    """The rail is about the shared *account*, not about one run of anything.

    A backtest owns no broker (`test_flatten.py`'s backtest cases pin that a backtest stop sends no broker
    call), so refusing one because a paper run happens to be trading would be a rail that blocks work for no
    reason — and would take the backtest path, which S2 and S1 both rely on, down with it.
    """
    holder = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(holder.id)

    run = await weaver.create_run(
        RunMode.BACKTEST,
        SilentStrategy(),
        extra_config={
            "backtest_start": BACKTEST_START.isoformat(),
            "backtest_end": (BACKTEST_START + timedelta(minutes=BACKTEST_BARS)).isoformat(),
        },
    )

    response = await asyncio.wait_for(_start(weaver, run.id), timeout=BOUND_TIMEOUT_SECONDS * 6)

    assert response.status_code != 409, (
        f"a backtest was refused because a paper run holds the account ({response.text}): backtests touch no "
        "broker, so this would be a rail blocking work for no reason"
    )
    assert response.status_code == 200, (
        f"the backtest start returned {response.status_code} instead of completing: {response.text}. Not the "
        "finding this case pins, but a green here would be measuring something else"
    )
    assert _status(weaver, holder.id).value == "running", "a backtest start disturbed the paper run"


async def test_the_refusal_is_not_a_latch(weaver: WeaverHarness) -> None:
    """Stop the holder and the second run starts fine.

    Without this case, "one live/paper run per process, forever" would pass the first case and still be
    wrong: the operator's way out of a held account is ``POST /runs/{id}/stop``, which since S1b flattens.
    """
    holder = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    await weaver.start(holder.id)
    second = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    weaver.started.append(second.id)

    refused = await _start(weaver, second.id)
    assert refused.status_code == 409, f"precondition: the second start is refused ({refused.text})"

    stopped = await _stop(weaver, holder.id)
    assert stopped.status_code == 200, (
        f"the stop that frees the account returned {stopped.status_code}"
    )

    started = await _start(weaver, second.id)
    assert started.status_code == 200, (
        f"with no run holding the account, the start still returned {started.status_code}: {started.text}. "
        "The rail became a latch — it would lock the deployment after one run ever started"
    )
    assert _status(weaver, second.id).value == "running"


async def test_two_starts_at_one_instant_leave_exactly_one_running(weaver: WeaverHarness) -> None:
    """The window the per-run lock cannot cover: two starts in the same turn of the loop.

    ``start()`` holds a lock **on its own run** (``run_manager.py:479``), so two different run ids do not
    serialize against each other. What makes a global check safe without a global lock is that the scan and
    the status write have no ``await`` between them — this case is what pins that, and it is the case that
    goes red the day someone drops an ``await`` into that window. If it ever goes green only by adding a
    lock, the lock goes in.
    """
    first = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    weaver.started.append(first.id)
    second = await weaver.create_run(RunMode.PAPER, SilentStrategy())
    weaver.started.append(second.id)

    responses = await asyncio.gather(_start(weaver, first.id), _start(weaver, second.id))
    codes = sorted(r.status_code for r in responses)

    assert codes == [200, 409], (
        f"two starts fired together returned {codes}; exactly one run may hold the account, so one 200 and "
        "one refusal is the only correct answer. Both were accepted means the scan and the write are not "
        "atomic in one loop turn, and the rail is decoration"
    )
    running = [
        run_id for run_id in (first.id, second.id) if _status(weaver, run_id).value == "running"
    ]
    assert len(running) == 1, f"both runs are running after the race: {running}"


pytestmark = pytest.mark.integration
