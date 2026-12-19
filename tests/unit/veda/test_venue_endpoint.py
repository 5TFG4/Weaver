"""The trading endpoint an operator writes becomes the endpoint this adapter dials -- inside one money class.

`docs/ENDPOINT_OVERRIDE_PLAN.md` rules R1-R3, accepted in review at `235304b`. Before this change the adapter chose
its host from a class constant and the `paper` flag, while `AlpacaCredentials.base_url` was populated from
`ALPACA_PAPER_BASE_URL` and dropped by the factory -- the register's F-8, "the documented switch is decorative".
These tests are what makes the switch real: T4 is the test that F-8's base-url clause could not pass with.

Three rules, and the order of the refusals matters as much as the refusals:

* **R1** a value is used after normalisation -- a trailing `/v2` is stripped, because both this adapter
  (`list_trade_activities`) and `alpaca-py` (`api_version="v2"`) append their own version segment.
* **R2** the host must be the venue's own host **for the money class the caller declared**. A `paper` adapter cannot
  be pointed at the live host; that is what stops an endpoint from upgrading a simulated run into real money.
* **R3** the live choke point is untouched -- `paper=False` still needs `WEAVER_ALLOW_LIVE=1`, and that guard still
  runs first, so a refused live construction cannot be reached past by way of a base URL.

Everything here runs offline. Credentials are fake strings, and the two SDK clients plus `httpx` are replaced with
recorders, so a refusal that happens "before any client exists" is an observable fact rather than a claim.
"""

from __future__ import annotations

import traceback
from datetime import UTC, datetime

import pytest

from src.config import AlpacaCredentials
from src.veda.adapters import alpaca_adapter as adapter_module
from src.veda.adapters.alpaca_adapter import AlpacaAdapter, resolve_trading_base_url
from src.veda.adapters.factory import create_alpaca_adapter
from src.veda.exceptions import LiveTradingNotPermitted, VedaError

FAKE_KEY = "PKFAKE00000000000000"
FAKE_SECRET = "SKFAKE000000000000000000000000000000"

PAPER_HOST = "https://paper-api.alpaca.markets"
LIVE_HOST = "https://api.alpaca.markets"
DATA_HOST = "https://data.alpaca.markets"


class _RecordingClient:
    """Stands in for a SDK client: records construction, does nothing else."""

    def __init__(self, calls: list[dict], *, raises: Exception | None = None) -> None:
        self.calls = calls
        self.raises = raises

    def factory(self, **kwargs):
        def build(*args, **build_kwargs):
            merged = {"args": args, "kwargs": build_kwargs}
            merged["kwargs"].update(kwargs)
            self.calls.append(merged)
            if self.raises:
                raise self.raises
            return _NullClient()

        return build


class _NullClient:
    def get_account(self):
        return type("A", (), {"status": "ACTIVE"})()

    def __getattr__(self, name):
        def _noop(*_args, **_kwargs):
            return None

        return _noop


@pytest.fixture
def clients(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[dict]]:
    """Replace both SDK clients and the hand-rolled HTTP client with recorders."""
    recording = {"trading": [], "data": [], "http": []}

    monkeypatch.setattr(
        adapter_module, "TradingClient", _RecordingClient(recording["trading"]).factory()
    )
    monkeypatch.setattr(
        adapter_module,
        "StockHistoricalDataClient",
        _RecordingClient(recording["data"]).factory(),
    )
    monkeypatch.setattr(adapter_module.httpx, "AsyncClient", _FakeHttp(recording["http"]))
    return recording


class _FakeHttp:
    """The smallest `httpx.AsyncClient` that lets a test read the URL and the client's own options."""

    def __init__(self, calls: list[dict], **_kwargs) -> None:
        self.calls = calls

    def __call__(self, **kwargs):
        self.calls.append({"constructor": kwargs})
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return None

    async def get(self, url, params=None, headers=None):
        self.calls.append({"url": url, "params": params})
        # The adapter treats the body as a list of activity rows and stops when the page comes up short, so an
        # empty list ends the pagination after the one request whose URL this test is about.
        return type(
            "R",
            (),
            {
                "status_code": 200,
                "json": staticmethod(lambda: []),
                "raise_for_status": staticmethod(lambda: None),
            },
        )()


def _adapter(**kwargs) -> AlpacaAdapter:
    return AlpacaAdapter(api_key=FAKE_KEY, api_secret=FAKE_SECRET, **kwargs)


# --------------------------------------------------------------------------------------
# R1 -- the value is used, after normalisation.
# --------------------------------------------------------------------------------------


async def test_a_suffixed_endpoint_is_stripped_and_dials_exactly_one_version_segment(
    monkeypatch: pytest.MonkeyPatch, clients: dict
):
    """The owner's paste -- `.../markets/v2` -- works rather than being refused.

    Both consumers add their own `v2`: this file builds `f"{base_url}/v2/account/activities"`, and `alpaca-py` builds
    `base_url + "/" + version + path`. A suffixed base would produce `/v2/v2/...`, so the strip is what makes "use
    what I wrote" true instead of doubled.
    """
    adapter = _adapter(paper=True, base_url=f"{PAPER_HOST}/v2")
    await adapter.connect()  # the read requires a connection; the recorder makes that cost nothing
    await adapter.list_trade_activities(after=datetime(2026, 1, 1, tzinfo=UTC))

    urls = [call["url"] for call in clients["http"] if "url" in call]
    assert urls == [f"{PAPER_HOST}/v2/account/activities"], urls


async def test_the_resolved_origin_is_handed_to_the_sdk_as_url_override(clients: dict):
    """The SDK picks its own host unless told otherwise -- so telling it is the whole of R1's second half."""
    adapter = _adapter(paper=True, base_url=f"{PAPER_HOST}/")
    await adapter.connect()

    assert clients["trading"], "no trading client was built"
    kwargs = clients["trading"][0]["kwargs"]
    assert kwargs["url_override"] == PAPER_HOST
    # Money still comes from the flag, not the string (R3): the SDK's own switch is still driven by `paper`.
    assert kwargs["paper"] is True


@pytest.mark.parametrize(
    "claimed,expected",
    [
        (None, PAPER_HOST),
        (f"{PAPER_HOST}/", PAPER_HOST),
        (f"{PAPER_HOST}/v2", PAPER_HOST),
        (f"  {PAPER_HOST}/v2/  ", PAPER_HOST),
        (f"{LIVE_HOST}/v2", LIVE_HOST),
    ],
)
def test_normalisation_keeps_the_origin_and_throws_the_rest_away(claimed, expected):
    paper = expected == PAPER_HOST
    assert resolve_trading_base_url(paper=paper, claimed=claimed) == expected


# --------------------------------------------------------------------------------------
# R2 -- the host must be the venue's own, for the declared money class.
# --------------------------------------------------------------------------------------


def test_an_unknown_host_is_refused_before_any_client_exists(clients: dict):
    """Not a typo guard: every request carries the pair in headers, so an unknown host is a stranger."""
    with pytest.raises(VedaError):
        _adapter(paper=True, base_url="https://evil.example.com")
    assert clients["trading"] == []
    assert clients["data"] == []
    assert clients["http"] == []


def test_a_paper_profile_cannot_name_the_live_host(clients: dict):
    """R2's money-class check: an endpoint cannot upgrade a simulated run to real money."""
    with pytest.raises(VedaError):
        _adapter(paper=True, base_url=LIVE_HOST)
    assert clients["trading"] == []


def test_a_refusal_names_the_origin_and_not_the_claimed_url():
    """Same rule the review applied to `venue_http`: a refusal reaches a log, and a URL may carry a secret."""
    with pytest.raises(VedaError) as excinfo:
        resolve_trading_base_url(
            paper=True, claimed="https://x:hunter2@evil.example.com/v2?token=TOPSECRET"
        )
    message = str(excinfo.value)
    assert "hunter2" not in message
    assert "TOPSECRET" not in message


@pytest.mark.parametrize(
    "claimed",
    [
        "http://paper-api.alpaca.markets",  # plaintext: the pair would go out unencrypted
        "https://paper-api.alpaca.markets:8443",  # a port is a different endpoint
        "https://paper-api.alpaca.markets.evil.example",  # a suffix on the right prefix is not the right host
        "https://user@paper-api.alpaca.markets",  # userinfo
        "not-a-url",
    ],
)
def test_shapes_that_are_never_a_valid_trading_origin_are_refused(claimed):
    with pytest.raises(VedaError):
        resolve_trading_base_url(paper=True, claimed=claimed)


# --------------------------------------------------------------------------------------
# R3 -- the choke point is untouched, and runs first.
# --------------------------------------------------------------------------------------


def test_the_live_guard_still_refuses_first_whatever_base_url_is_claimed(
    monkeypatch: pytest.MonkeyPatch, clients: dict
):
    monkeypatch.delenv("WEAVER_ALLOW_LIVE", raising=False)
    with pytest.raises(LiveTradingNotPermitted):
        _adapter(paper=False, base_url=PAPER_HOST)
    with pytest.raises(LiveTradingNotPermitted):
        _adapter(paper=False, base_url=LIVE_HOST)
    assert clients["trading"] == []


async def test_a_live_adapter_dials_the_live_host_it_was_cleared_for(
    monkeypatch: pytest.MonkeyPatch, clients: dict
):
    monkeypatch.setenv("WEAVER_ALLOW_LIVE", "1")
    adapter = _adapter(paper=False, base_url=LIVE_HOST)
    await adapter.connect()
    kwargs = clients["trading"][0]["kwargs"]
    assert kwargs["url_override"] == LIVE_HOST
    assert kwargs["paper"] is False


# --------------------------------------------------------------------------------------
# F-8's base-url clause: the claim finally has a consumer.
# --------------------------------------------------------------------------------------


def test_the_factory_passes_the_credentials_base_url_and_cannot_silently_drop_it(clients: dict):
    """F-8's base-url clause, closed by a test that would have failed while the argument was dropped.

    The first version of this test passed a paper credential holding the paper host, which is what the adapter
    resolves to when it is given nothing -- so it stayed green with the factory still discarding the argument, and
    the review round caught that. The claim here has to be one the paper profile *cannot* dial: dropping the
    argument then turns a refusal into a success, which is the difference the test needs to see.
    """
    live_claim = AlpacaCredentials(
        api_key=FAKE_KEY, api_secret=FAKE_SECRET, base_url=LIVE_HOST, is_paper=True
    )
    with pytest.raises(VedaError):
        create_alpaca_adapter(live_claim)
    assert clients["trading"] == []

    # And the positive direction, with a claim that is only correct after normalisation: a dropped argument would
    # still resolve to the default here, so this half is about the value the adapter reports, not about money.
    paper_claim = AlpacaCredentials(
        api_key=FAKE_KEY, api_secret=FAKE_SECRET, base_url=f"{PAPER_HOST}/v2", is_paper=True
    )
    assert create_alpaca_adapter(paper_claim).resolved_base_url == PAPER_HOST


def test_no_base_url_means_todays_constant_so_every_existing_call_site_is_unchanged(clients: dict):
    adapter = _adapter(paper=True)
    assert adapter.resolved_base_url == PAPER_HOST


@pytest.mark.parametrize(
    "claimed,secret_fragment",
    [
        ("https://paper-api.alpaca.markets/SECRET-PATH", "SECRET-PATH"),
        ("https://paper-api.alpaca.markets/v2/v2", "/v2/v2"),
        ("https://paper-api.alpaca.markets?token=QUERY-SECRET-VALUE", "QUERY-SECRET-VALUE"),
        ("https://user:hunter2@paper-api.alpaca.markets", "hunter2"),
        ("https://paper-api.alpaca.markets:8443", "8443"),
        # Two reproductions from the review round: the standard library's own message carries the refused text for a
        # non-numeric port and for a netloc with userinfo in it, so the exception *chain* leaks even when our own
        # message does not.
        ("https://paper-api.alpaca.markets:SK-SECRET-TOKEN-123", "SK-SECRET-TOKEN-123"),
        # A full-width character in the authority makes `.hostname` raise under NFKC, and that error text carries
        # the userinfo. Read inside the guard it is a clean refusal; read outside, a crash naming the host.
        ("https://me:pwSECRETPW\uff03@paper-api.alpaca.markets", "pwSECRETPW"),
        ("https://paper-api.alpaca.markets\uff03frag", "\uff03frag"),
        ("https://evil.example", "evil.example"),
        ("FAKE-SECRET-NOT-A-URL", "FAKE-SECRET-NOT-A-URL"),
    ],
)
def test_a_refusal_quotes_neither_the_value_nor_a_piece_of_it(claimed, secret_fragment):
    """The mistake class this review has now caught in three of my own commits.

    A refusal is printed -- CI log, terminal, run summary -- and the refused string is exactly the kind of text a
    person pastes a token into. Naming the *shape* that is wrong is enough for the reader, because the message also
    names the one value that would have been accepted.

    Both the message **and the formatted traceback** are checked, because checking only ``str(exc)`` is what let the
    second round through: ``raise ... from exc`` keeps the standard library's ``ValueError`` as the cause, and its
    message *is* the refused text. Two callers print tracebacks -- ``glados/app.py`` at startup, and
    ``scripts/ci/venue_snapshot.py`` into a CI log on a public repository.
    """
    with pytest.raises(VedaError) as refused:
        resolve_trading_base_url(paper=True, claimed=claimed)
    message = str(refused.value)
    # Case-folded, because the rule lowercases before it parses: comparing case-sensitively is how this very test
    # first passed while the leak was present -- the chained ``ValueError`` carried ``sk-secret-token-123`` while the
    # table asked about ``SK-SECRET-TOKEN-123``. A leak that differs only in case is still a leak.
    folded_message, folded_fragment = message.lower(), secret_fragment.lower()
    assert folded_fragment not in folded_message, f"a refused value was echoed: {message}"
    assert PAPER_HOST in message, "the message no longer says what would have been accepted"

    chain = "".join(
        traceback.format_exception(type(refused.value), refused.value, refused.value.__traceback__)
    )
    assert folded_fragment not in chain.lower(), f"the exception chain leaked it: {chain}"


def test_a_bad_port_is_a_refusal_and_not_a_crash():
    """`.port` is a property that raises ValueError; the first version let that out as a bare crash.

    A caller that catches the endpoint refusal -- which is what every operator-facing path does -- would have seen
    an unhandled ValueError instead, and the message would have been the standard library's, naming the host.
    """
    with pytest.raises(VedaError):
        resolve_trading_base_url(paper=True, claimed="https://paper-api.alpaca.markets:bogus")


@pytest.mark.parametrize(
    "claimed",
    [
        "https://paper-api.alpaca.markets/V2",
        "https://paper-api.alpaca.markets/V2/",
        "HTTPS://PAPER-API.alpaca.markets/v2",
    ],
)
def test_case_is_not_a_second_dialect(claimed):
    """The suffix strip and the host comparison must see the same case handling in both copies of the rule.

    A review round found ``/V2`` accepted by the loader and refused here -- one input, two answers, which is the
    drift this change set out to remove arriving through a capital letter nobody thought to test.
    """
    assert resolve_trading_base_url(paper=True, claimed=claimed) == PAPER_HOST


async def test_the_activities_read_states_that_it_does_not_follow_redirects(
    monkeypatch: pytest.MonkeyPatch, clients: dict
):
    """R4 in the product, stated rather than inherited.

    `httpx` defaults `follow_redirects` to False today, and a default that is not written down is a behaviour a
    later edit or a version bump can change without this file noticing. The headers on this request are the venue
    pair; if they ever rode a redirect, the destination would be whoever the venue's server points at.
    """
    adapter = _adapter(paper=True)
    await adapter.connect()
    await adapter.list_trade_activities(after=datetime(2026, 1, 1, tzinfo=UTC))

    built = [call for call in clients["http"] if "constructor" in call]
    assert built, "no HTTP client was constructed, so this test is watching the wrong thing"
    assert built[0]["constructor"].get("follow_redirects") is False, built[0]["constructor"]


async def test_the_historical_data_client_still_dials_the_constant_data_host(clients: dict):
    """Scope discipline: this change moves the trading host and leaves the data destination alone."""
    adapter = _adapter(paper=True, base_url=PAPER_HOST)
    await adapter.connect()
    assert clients["data"], "no data client was built"
    kwargs = clients["data"][0]["kwargs"]
    assert "url_override" not in kwargs or kwargs["url_override"] is None
