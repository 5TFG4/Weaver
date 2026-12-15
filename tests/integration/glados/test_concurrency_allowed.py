"""Concurrency is a requirement, stated by the owner on 2026-11-30.

Asked whether a second run should be refused while one is trading, he answered, rendered from his Chinese: *"Concurrency,
 obviously concurrency… why, because something is running on the live account, should I not be able to backtest something else
 afterwards?"*. An earlier increment (S3-a) refused a second live/paper start; **D-20** retires
that refusal. What stays pinned here is the half of his sentence that is a requirement rather than a preference:
**a backtest may always run beside a live/paper run that is trading.** A backtest owns no broker, so refusing
one would block analysis for no reason at all.

The other half — two live/paper runs holding the same account — is deliberately not asserted here. It is
**F-40**'s job: ``close_all_positions`` is account-level, so until Stop closes only what its own run opened,
stopping one run liquidates the other's positions. That fix is S3-b, and it comes with its own cases.

Nothing here reaches a broker or a network: the ``weaver`` fixture installs a recording adapter in place of
the real one (``tests/integration/glados/test_flatten.py:400-420``) and the strategy is silent.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx

from src.glados.schemas import RunMode
from tests.integration.glados.test_flatten import (
    BOUND_TIMEOUT_SECONDS,
    PEER_HOST,
    PEER_PORT,
    SilentStrategy,
    WeaverHarness,
)

BACKTEST_START = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
BACKTEST_BARS = 60


async def _start_over_http(weaver: WeaverHarness, run_id: str) -> httpx.Response:
    """``POST /runs/{id}/start`` over the real ASGI stack, with the credential this config carries.

    Auth is on in the test config (``get_test_config``: ``auth_required=True``), so an unauthenticated call
    would be refused for the wrong reason. The header name is read from settings, as ``test_flatten.py:822``.
    """
    security = weaver.app.state.settings.security  # type: ignore[attr-defined]
    transport = httpx.ASGITransport(app=weaver.app, client=(PEER_HOST, PEER_PORT))
    async with httpx.AsyncClient(transport=transport, base_url="http://weaver.test") as client:
        return await client.post(
            f"/api/v1/runs/{run_id}/start",
            headers={security.api_key_header: security.api_token},
        )


async def test_a_backtest_may_run_while_a_live_or_paper_run_is_trading(
    weaver: WeaverHarness,
) -> None:
    """The owner's requirement, in his own framing: analysis does not queue behind a live run.

    Asserted as ``200`` and not merely ``!= 409``, so this proves the backtest still *completes* beside a
    trading run rather than only that it was not refused.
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

    response = await asyncio.wait_for(
        _start_over_http(weaver, run.id), timeout=BOUND_TIMEOUT_SECONDS * 6
    )

    assert response.status_code == 200, (
        f"the backtest start returned {response.status_code} while a paper run was trading: {response.text}. "
        "Backtests touch no broker, so nothing may make analysis wait for a run to stop"
    )
    held = weaver.run_manager._runs[holder.id]  # noqa: SLF001  (a test reading the registry it inspects)
    assert held.status.value == "running", (
        "starting a backtest disturbed the run that was already trading"
    )
