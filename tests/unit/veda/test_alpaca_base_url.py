"""F-8's remaining half: a published base URL has to reach the client that sends the requests.

Why these three assertions and no others. ``ALPACA_PAPER_BASE_URL`` is a published setting
(``src/config.py:94-97``) and it does reach ``AlpacaCredentials.base_url`` (``src/config.py:51,120``)
-- and then the factory drops it (``src/veda/adapters/factory.py:33-37``), so the adapter builds the
SDK client without ever mentioning it. The SDK's own lever is ``url_override``
(``alpaca/trading/client.py:60,79-83``), whose resolution is ``url_override if url_override else
TRADING_PAPER if paper else TRADING_LIVE`` -- which is why **the override is threaded only on the
paper path** here: an override plus ``paper=True`` on a live host would make a client that believes it
is in a sandbox send live-money orders. The live branch ignoring the setting is asserted, not assumed.

Every assertion lands on the value the **SDK client object itself holds** -- ``RESTClient._base_url``
(``alpaca/common/rest.py:65``) -- because asserting on a field we stored ourselves would only prove we
copied a string. All three are red on ``dev`` today, for the plain reason that the constructor has no
such parameter.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from alpaca.common.enums import BaseURL
from alpaca.trading.client import TradingClient

from src.config import AlpacaConfig
from src.veda.adapters.alpaca_adapter import LIVE_OPT_IN_ENV, AlpacaAdapter
from src.veda.adapters.factory import create_alpaca_adapter

OVERRIDE = "http://127.0.0.1:18081"
KEY = "PKDEVKIT0000000000000000000000000"
SECRET = "devkit00000000000000000000000000000000"


@pytest.fixture
def no_venue_account(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub only the account ping ``connect()`` makes, so the real client still gets built.

    This is the minimum that keeps the test off the network: the client object under test is the SDK's
    own, constructed with the SDK's own URL resolution.
    """
    monkeypatch.setattr(
        # staticmethod so the replacement receives no bound `self` -- and so the stub says
        # plainly that it answers the ping and looks at nothing else.
        TradingClient,
        "get_account",
        staticmethod(lambda: SimpleNamespace(status="ACTIVE")),
        raising=True,
    )


@pytest.mark.asyncio
async def test_paper_client_actually_holds_the_configured_url(no_venue_account: None) -> None:
    adapter = create_alpaca_adapter(
        AlpacaConfig(paper_api_key=KEY, paper_api_secret=SECRET).get_credentials("paper")
    )
    await adapter.connect()

    assert adapter._trading_client is not None
    assert adapter._trading_client._base_url == "https://paper-api.alpaca.markets"
    # An explicitly configured URL is what the setting is for; today it never arrives.
    overridden = AlpacaAdapter(
        api_key=KEY,
        api_secret=SECRET,
        paper=True,
        base_url=OVERRIDE,  # type: ignore[call-arg]
    )
    await overridden.connect()
    assert overridden._trading_client._base_url == OVERRIDE


@pytest.mark.asyncio
async def test_the_url_does_not_move_the_live_client(
    no_venue_account: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configured URL must not be able to redirect a live client -- or accept its orders."""
    monkeypatch.setenv(LIVE_OPT_IN_ENV, "1")
    adapter = AlpacaAdapter(
        api_key=KEY,
        api_secret=SECRET,
        paper=False,
        base_url=OVERRIDE,  # type: ignore[call-arg]
    )
    await adapter.connect()

    # The SDK's own constant, not a string we compare against -- this enum is not a str subclass,
    # and `str()` of it names the member, not the host.
    assert adapter._trading_client._base_url is BaseURL.TRADING_LIVE


@pytest.mark.asyncio
async def test_activities_url_comes_from_the_instance_not_the_class_constant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hand-rolled activities path is the second door, and it hard-codes the host today.

    Only the transport is stubbed -- the URL string under assertion is the one the adapter assembled.
    """
    seen: list[str] = []

    class _CapturingClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> _CapturingClient:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def get(self, url: str, **kwargs: object) -> httpx.Response:
            seen.append(url)
            return httpx.Response(200, json=[], request=httpx.Request("GET", url))

    monkeypatch.setattr("src.veda.adapters.alpaca_adapter.httpx.AsyncClient", _CapturingClient)
    adapter = AlpacaAdapter(api_key=KEY, api_secret=SECRET, paper=True, base_url=OVERRIDE)  # type: ignore[call-arg]
    adapter._connected = True

    from datetime import UTC, datetime

    await adapter.list_trade_activities(after=datetime(2026, 12, 17, tzinfo=UTC))

    assert seen, "the activities path made no request at all"
    assert seen[0].startswith(OVERRIDE), seen[0]
