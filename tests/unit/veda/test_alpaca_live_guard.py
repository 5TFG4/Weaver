"""P2-3 — the live-money choke point in ``AlpacaAdapter.__init__``.

Requirement (P2 proposal v2 §3, approved): constructing the adapter with
``paper=False`` is refused unless ``WEAVER_ALLOW_LIVE=1`` is present in the process
environment, and the refusal names the configuration it refused.

These are **behaviour** tests: each one calls the constructor and asserts what
happens to that call.  Nothing here inspects adapter internals — no reading of
``_paper``, no check of which client objects exist.

THE LIMIT, stated here because it is easy to over-read this file:
**this is one choke point, not a network boundary.**  It stops *this* code path
(``AlpacaAdapter``, the only place a real ``TradingClient`` is built, and the same
flag that derives the activities URL) from silently reaching live trading.  It
does not and cannot stop a process that constructs its own HTTP request, and it is
not a sandbox.  The real boundary is the one G-LIVE names: a machine this agent
cannot reach (``docs/RELIABILITY_PLAN.md`` §3, G-LIVE).  Do not describe this
guard as "live trading is isolated".

Credentials in this file are fake strings.  No test here calls ``connect()``, and
the refusal happens before the Alpaca SDK is touched, so no socket is opened and
nothing can reach ``api.alpaca.markets``.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from src.veda.adapters.alpaca_adapter import AlpacaAdapter
from src.veda.exceptions import VedaError

# Fake, structurally-plausible strings. Never a real key, and never sent anywhere.
FAKE_KEY = "PKFAKE00000000000000"
FAKE_SECRET = "SKFAKE000000000000000000000000000000"

OPT_IN_ENV_VAR = "WEAVER_ALLOW_LIVE"
# Full URL, not the bare host: "paper-api.alpaca.markets" contains the bare host as a
# substring, so a message naming the *paper* host would satisfy a looser assertion.
LIVE_URL = "https://api.alpaca.markets"


class TestLiveConstructionIsRefused:
    """paper=False with no opt-in: the constructor itself refuses."""

    def test_paper_false_without_opt_in_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Constructing a live adapter without the env opt-in fails at the call."""
        monkeypatch.delenv(OPT_IN_ENV_VAR, raising=False)

        with pytest.raises(VedaError) as excinfo:
            AlpacaAdapter(api_key=FAKE_KEY, api_secret=FAKE_SECRET, paper=False)

        # The refusal is its own error type, not a generic validation complaint:
        # a caller must be able to tell "live is not permitted here" from "you
        # passed an empty key".
        assert type(excinfo.value).__name__ == "LiveTradingNotPermitted"

    def test_refusal_names_the_refused_configuration(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The message says which host was refused and which flag was missing."""
        monkeypatch.delenv(OPT_IN_ENV_VAR, raising=False)

        with pytest.raises(VedaError) as excinfo:
            AlpacaAdapter(api_key=FAKE_KEY, api_secret=FAKE_SECRET, paper=False)

        message = str(excinfo.value)
        assert LIVE_URL in message, f"live host not named: {message}"
        assert OPT_IN_ENV_VAR in message, f"missing flag not named: {message}"
        assert "paper=False" in message, f"the refused flag value not named: {message}"


class TestPaperPathIsUnchanged:
    """Controls: the guard must not disturb anything that already worked."""

    def test_paper_true_constructs_normally(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """paper=True needs no opt-in and still builds — the ordinary path."""
        monkeypatch.delenv(OPT_IN_ENV_VAR, raising=False)

        adapter = AlpacaAdapter(api_key=FAKE_KEY, api_secret=FAKE_SECRET, paper=True)

        assert adapter.paper is True

    def test_live_construction_is_allowed_with_the_opt_in(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The env flag is what governs: with it set, paper=False is not refused.

        This is the other half of "the guard is a flag, not a ban" — without it,
        a change that made the guard unconditional would still look green.
        Construction only; nothing connects.
        """
        monkeypatch.setenv(OPT_IN_ENV_VAR, "1")

        adapter = AlpacaAdapter(api_key=FAKE_KEY, api_secret=FAKE_SECRET, paper=False)

        assert adapter.paper is False


class TestPaperModeDialsThePaperHost:
    """The other half of the guard, which no test pinned until now.

    ``list_trade_activities`` is the hand-rolled HTTP path -- the SDK's own ``paper=`` switch covers the
    rest -- and it derives its URL from ``self._paper``. Before this test, no file under ``tests/`` named
    ``PAPER_TRADING_URL`` (measured: grep over ``tests/`` returned nothing), so "a paper run cannot reach
    the live host" was a reading of ``alpaca_adapter.py:458`` rather than a check. The URL is asserted in
    full, so a derivation that silently picked ``LIVE_TRADING_URL`` fails here instead of in an account.
    """

    async def test_paper_mode_builds_the_paper_url_and_nothing_else(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(OPT_IN_ENV_VAR, raising=False)
        adapter = AlpacaAdapter(api_key=FAKE_KEY, api_secret=FAKE_SECRET, paper=True)
        monkeypatch.setattr(adapter, "_require_connection", lambda: None)

        requested: list[str] = []

        class _Response:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> list:
                return []

        class _Client:
            def __init__(self, **_kwargs: object) -> None:
                return None

            async def __aenter__(self) -> _Client:
                return self

            async def __aexit__(self, *_exc: object) -> bool:
                return False

            async def get(self, url: str, **_kwargs: object) -> _Response:
                requested.append(url)
                return _Response()

        monkeypatch.setattr("src.veda.adapters.alpaca_adapter.httpx.AsyncClient", _Client)

        await adapter.list_trade_activities(after=datetime(2026, 12, 19))

        assert requested == [f"{AlpacaAdapter.PAPER_TRADING_URL}/v2/account/activities"]
        assert all(LIVE_URL not in url for url in requested)
