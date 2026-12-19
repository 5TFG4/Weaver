"""The workflow's quote read is now a script, so it can be tested instead of trusted.

``scripts/ci/venue_quote.py`` was extracted from a ``python3 - <<'PY'`` heredoc in
``.github/workflows/alpaca-integration.yml`` (``docs/ENDPOINT_OVERRIDE_PLAN.md`` §4.9). The heredoc sent both
credentials through ``urllib.request.urlopen``, which follows a redirect and re-sends headers -- measured, not
inferred -- and a heredoc cannot be imported by any test. These tests are the reason the extraction was worth
doing rather than a tidy-up:

* the read goes out through ``venue_http`` (the door that refuses redirects and uncleared origins), with the pair
  in headers and the data origin cleared;
* a non-200 is never a number -- the defect class the review of PR #96 found in the sibling press;
* a missing symbol speaks instead of exiting quietly.

Fake values, two of them, and no request leaves the process: ``venue_http.send`` is replaced in every test here.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ci" / "venue_quote.py"
WORKFLOW = REPO / ".github" / "workflows" / "alpaca-integration.yml"


def _load_quote(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Import the script. It imports ``venue_http`` from its own directory, like its siblings."""
    ci_dir = SCRIPT.parent
    if str(ci_dir) not in sys.path:
        sys.path.insert(0, str(ci_dir))
    spec = importlib.util.spec_from_file_location("venue_quote_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stub_send(
    monkeypatch: pytest.MonkeyPatch, module: types.ModuleType, payload: object, status: int = 200
) -> list[dict]:
    calls: list[dict] = []

    def fake_send(url, *, cleared, headers=None, **kwargs):
        calls.append(
            {"url": url, "cleared": cleared, "headers": dict(headers or {}), "kwargs": kwargs}
        )
        return status, payload

    monkeypatch.setattr(module.venue_http, "send", fake_send)
    return calls


def test_the_workflow_calls_the_script_instead_of_pasting_a_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wiring, stated as wiring. The behaviour lives in the tests below, not in this one.

    ``docs/ENDPOINT_OVERRIDE_PLAN.md`` rejected "a unit test that greps the YAML for `urlopen`" as a substitute for
    testing the request itself, and that rejection stands -- this assertion only says the step is now the tested
    script, and `tests/unit/test_venue_http.py` is what proves the script's door refuses a redirect.
    """
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "python3 scripts/ci/venue_quote.py" in text
    # `urlopen(` specifically: the step's comment still explains why the heredoc was removed, and that prose names
    # the call it replaced. What must be gone is the call.
    assert "urlopen(" not in text, "the heredoc came back"
    assert "python3 - <<" not in text, "a python heredoc is back in this workflow"


def test_the_quote_read_clears_the_data_origin_and_authenticates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_quote(monkeypatch)
    monkeypatch.setenv("QUOTE_KEY", "k")
    monkeypatch.setenv("QUOTE_SECRET", "s")
    calls = _stub_send(
        monkeypatch, module, {"quotes": {"ETH/USD": {"ap": 60300.5, "bp": 60300.0, "t": 1}}}
    )

    assert module.main(["venue_quote", "ETH/USD"]) == 0
    assert len(calls) == 1
    assert calls[0]["cleared"] == module.DATA_ORIGIN
    assert calls[0]["url"].startswith(
        "https://data.alpaca.markets/v1beta3/crypto/us/latest/quotes?"
    )
    # A literal slash, because that is how the venue's own example writes it (`quote()` defaults to safe="/").
    assert "symbols=ETH/USD" in calls[0]["url"], calls[0]["url"]
    assert calls[0]["headers"]["APCA-API-KEY-ID"] == "k"
    assert calls[0]["headers"]["APCA-API-SECRET-KEY"] == "s"


def test_an_error_status_is_not_a_number(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sibling defect, prevented here rather than fixed later: a 503 body must not print a price."""
    module = _load_quote(monkeypatch)
    monkeypatch.setenv("QUOTE_KEY", "k")
    monkeypatch.setenv("QUOTE_SECRET", "s")
    _stub_send(
        monkeypatch, module, {"quotes": {"ETH/USD": {"ap": 123.0, "bp": 122.0, "t": 1}}}, status=503
    )

    # `main` raises and `__main__` turns that into exit 1 plus the workflow's fallback line -- the same shape the
    # heredoc had, so the step's `|| echo ...` still works unchanged.
    with pytest.raises(RuntimeError) as refused:
        module.main(["venue_quote", "ETH/USD"])
    assert "503" in str(refused.value)
    assert "123.0" not in str(refused.value), "an error body became a quote"


def test_a_missing_symbol_says_so_instead_of_passing_silently(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """`quotes: {}` and a symbol the venue did not answer are different observations; neither is silence."""
    module = _load_quote(monkeypatch)
    monkeypatch.setenv("QUOTE_KEY", "k")
    monkeypatch.setenv("QUOTE_SECRET", "s")
    _stub_send(monkeypatch, module, {"quotes": {"BTC/USD": {"ap": 1.0}}})

    assert module.main(["venue_quote", "ETH/USD"]) == 0
    out = capsys.readouterr().out
    assert "no quote returned" in out
    assert "BTC/USD" in out, "the keys that did come back are the evidence a later reader needs"


def test_no_credentials_is_said_out_loud_and_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_quote(monkeypatch)
    monkeypatch.delenv("QUOTE_KEY", raising=False)
    monkeypatch.delenv("QUOTE_SECRET", raising=False)
    calls = _stub_send(monkeypatch, module, {"quotes": {}})

    with pytest.raises(RuntimeError) as refused:
        module.latest_quotes("ETH/USD")
    assert "QUOTE_KEY" in str(refused.value)
    assert calls == []
