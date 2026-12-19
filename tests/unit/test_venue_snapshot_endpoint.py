"""T9 -- the read-it-yourself rig sends its credentials to the resolved host, like every other consumer.

``scripts/ci/venue_snapshot.py`` builds its own ``TradingClient`` from ``ALPACA_PAPER_API_KEY``/``SECRET`` because
it must not inherit the product's view of the account ("the rig reads for itself"). That independence is about
**what it asks the venue** -- the queries below the client stay deliberately duplicated. It was never about
**where its credentials go**: the pair is the same pair, and rule R2 of ``docs/ENDPOINT_OVERRIDE_PLAN.md`` says the
host it may travel to is decided once, by ``resolve_trading_base_url``, not once per script.

Before this change the rig passed no base URL at all, so an operator who pointed the paper profile somewhere else
would have had the product dial one host and the rig dial another -- and the two would disagree in a log line
rather than in a refusal.

Nothing here opens a socket: ``TradingClient`` is replaced in the rig's own namespace before ``main()`` runs.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ci" / "venue_snapshot.py"
PAPER_HOST = "https://paper-api.alpaca.markets"
LIVE_HOST = "https://api.alpaca.markets"


def _load_rig() -> types.ModuleType:
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    spec = importlib.util.spec_from_file_location("venue_snapshot_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _EmptyClient:
    def __init__(self, calls: list[dict], **kwargs) -> None:
        calls.append(kwargs)

    def get_all_positions(self):
        return []

    def get_orders(self):
        return []


def _stub_client(monkeypatch: pytest.MonkeyPatch, module: types.ModuleType) -> list[dict]:
    calls: list[dict] = []
    monkeypatch.setattr(module, "TradingClient", lambda **kwargs: _EmptyClient(calls, **kwargs))
    return calls


def _run(monkeypatch: pytest.MonkeyPatch, module: types.ModuleType) -> int:
    monkeypatch.setenv("ALPACA_PAPER_API_KEY", "k")
    monkeypatch.setenv("ALPACA_PAPER_API_SECRET", "s")
    monkeypatch.setattr(sys, "argv", ["venue_snapshot"])
    return module.main()


def test_the_rig_dials_the_resolved_paper_host_and_says_what_it_saw(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    module = _load_rig()
    calls = _stub_client(monkeypatch, module)

    assert _run(monkeypatch, module) == 0
    assert len(calls) == 1
    assert calls[0]["url_override"] == PAPER_HOST
    assert calls[0]["paper"] is True
    # The rig's own output stays parseable JSON for the driver that captures it -- the point being that sharing
    # the resolver did not turn this into a script that needs the product's own objects to print anything.
    snapshot = json.loads(capsys.readouterr().out)
    assert {"positions", "open_orders", "unfiltered"} <= set(snapshot)


def test_an_endpoint_from_the_environment_is_honoured_inside_the_paper_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same rule, same function: the rig does not get its own idea of where the pair may go."""
    module = _load_rig()
    calls = _stub_client(monkeypatch, module)
    monkeypatch.setenv("ALPACA_PAPER_BASE_URL", f"{PAPER_HOST}/v2")

    assert _run(monkeypatch, module) == 0
    assert calls[0]["url_override"] == PAPER_HOST


def test_the_rig_refuses_a_live_host_before_constructing_a_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It is a paper rig. An endpoint cannot turn it into a reader of the real account.

    This is the money-class check doing its job in a file that has no ``mode`` field and no opt-in path: the
    hardcoded ``paper=True`` is what the resolver compares the claimed host against.
    """
    module = _load_rig()
    calls = _stub_client(monkeypatch, module)
    monkeypatch.setenv("ALPACA_PAPER_BASE_URL", LIVE_HOST)

    with pytest.raises(Exception) as refused:
        _run(monkeypatch, module)
    assert "TradingEndpointRefused" in type(refused.value).__name__
    assert calls == [], "a client was built for a host that was supposed to be refused"


def test_the_rig_resolves_its_origin_when_run_as_a_script_from_its_own_directory() -> None:
    """The import behaviour this file cannot see from inside pytest, found by the same defect next door.

    `docs/ENDPOINT_OVERRIDE_PLAN.md` §4.5 has the rig share the resolver, and the review round on this PR found a
    sibling script whose share did not resolve when the file was *executed* -- `sys.path[0]` is `scripts/ci`, not
    the repository root, while pytest has the root in its own path and cannot tell the difference. This spawns a
    real interpreter from that directory with a stripped environment and asks the rig's own module what it resolved,
    which is the assertion that would have caught it.
    """
    probe = (
        "import importlib.util as u; "
        f"spec = u.spec_from_file_location('vs', {str(SCRIPT)!r}); "
        "m = u.module_from_spec(spec); spec.loader.exec_module(m); "
        "print('RESOLVED', m.resolve_trading_base_url(paper=True, claimed=None))"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(SCRIPT.parent),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},
        check=False,
    )
    assert result.returncode == 0, result.stderr[-400:]
    assert f"RESOLVED {PAPER_HOST}" in result.stdout, result.stdout
