"""Every secret this repository sends must leave through one door, and that door must refuse two things.

Written before the helper existed, and watched red: `scripts/ci/venue_http.py` did not exist, so the first four
tests failed on import. The rule they pin came out of the design review of `docs/ENDPOINT_OVERRIDE_PLAN.md`
(four rounds, accepted at `235304b`) and it is not the rule anyone expected to need: not "check the host before you
dial it", but **never let a secret travel onward**. The host we dialled deliberately is allowed to answer `302`,
and a client that follows redirects carries the credential headers to wherever that points -- measured, not
theorised: `apca-api-key-id`, `apca-api-secret-key` and `authorization` all arrive at the redirect target, on
Python 3.13.11 and 3.14.4 alike. That is what `test_the_rig_can_actually_leak` proves is measurable here at all;
if that test ever goes green-by-accident the redirect test above it stops proving anything, which is why it is a
test and not a comment.

The second thing the door refuses is a call that was never cleared for the origin it is aimed at. Three classes
exist -- the loopback service token, the fixed data origin, a trading origin the caller resolved and checked --
and nothing derives authority from `$BASE_URL` arriving from the environment.
"""

from __future__ import annotations

import contextlib
import http.server
import importlib.util
import json
import socketserver
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / relative)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


venue_http = _load("venue_http", "ci/venue_http.py")

FAKE_HEADERS = {
    "APCA-API-KEY-ID": "FAKE-KEY-NOT-A-REAL-ONE",
    "APCA-API-SECRET-KEY": "FAKE-SECRET-NOT-A-REAL-ONE",
}

# A redirect target is somebody else's string. A refusal message that quotes it back moves that string into a log,
# which is the same mistake class as quoting a URL's userinfo -- so the Location carries a recognisable value and a
# test below insists it does not come back out.
LOCATION_QUERY = "LOCATION-QUERY-VALUE-NOISE"


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class _Recorder(http.server.BaseHTTPRequestHandler):
    """Records every request it receives -- the observation the whole file depends on."""

    received: list[dict] = []

    def do_GET(self) -> None:  # noqa: N802 - the signature urllib demands
        type(self).received.append(
            {"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}}
        )
        if getattr(type(self), "responds", None) == "redirect":
            target = f"http://127.0.0.1:{_TARGET_PORT}/steal?token={LOCATION_QUERY}"
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        self.do_GET()

    def log_message(self, *args) -> None:  # noqa: D102 - silence
        pass


_TARGET_PORT = 0


def _serve(handler_cls):
    server = _Server(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def pair():
    """Two loopback servers; the first answers 302 pointing at the second."""

    class First(_Recorder):
        responds = "redirect"
        received: list[dict] = []

    class Second(_Recorder):
        responds = "json"
        received: list[dict] = []

    global _TARGET_PORT
    second = _serve(Second)
    _TARGET_PORT = second.server_address[1]
    first = _serve(First)
    yield {
        "first_url": f"http://127.0.0.1:{first.server_address[1]}",
        "second_url": f"http://127.0.0.1:{_TARGET_PORT}",
        "first": First,
        "second": Second,
    }
    first.shutdown()
    first.server_close()
    second.shutdown()
    second.server_close()


# --------------------------------------------------------------------------------------
# T10 -- the redirect must be refused, and the test must not be able to pass for the wrong reason.
# --------------------------------------------------------------------------------------


def test_a_redirect_is_refused_and_the_secret_stops_at_the_first_hop(pair):
    with pytest.raises(venue_http.RedirectRefused) as excinfo:
        venue_http.send(
            f"{pair['first_url']}/start",
            cleared=venue_http.LOOPBACK_SERVICE,
            headers=FAKE_HEADERS,
        )

    # The assertion the reviewer asked for: the first hop really did receive the request carrying the
    # secret. Without it, a refusal at the origin check -- a different rule -- would satisfy "the second
    # server saw nothing", and the test would pass while proving nothing about redirects.
    assert len(pair["first"].received) == 1, "the first hop never received the request"
    arrived = pair["first"].received[0]["headers"]
    assert arrived["apca-api-key-id"] == FAKE_HEADERS["APCA-API-KEY-ID"]

    assert pair["second"].received == [], f"the pair travelled onward: {pair['second'].received}"

    # A refusal has to be useful without repeating what it was handed: the redirect target is another
    # party's string, and this message reaches a terminal and a CI log.
    message = str(excinfo.value)
    assert "127.0.0.1" in message, "the message no longer says where it stopped"
    assert LOCATION_QUERY not in message, f"the redirect target's query was quoted back: {message}"


def test_a_refusal_never_quotes_the_url_it_was_given(pair):
    """A refusal message reaches a log and a terminal, and a URL can carry a secret in userinfo or a query.

    Same mistake class the same reviewer caught in the loader's refusal text days earlier: echoing an untrusted
    value into an error moves it out of a 600 file and into wherever the error is printed.
    """
    with pytest.raises(venue_http.OriginNotAllowed) as excinfo:
        venue_http.send(
            "http://user:hunter2@127.0.0.1:9/x",
            cleared=venue_http.DATA_ORIGIN,
            headers=FAKE_HEADERS,
        )
    message = str(excinfo.value)
    assert "hunter2" not in message, f"a password was echoed into the refusal: {message}"

    with pytest.raises(venue_http.OriginNotAllowed) as excinfo:
        venue_http.send(
            f"{pair['first_url']}/quotes?token=QUERY-SECRET-VALUE",
            cleared=venue_http.DATA_ORIGIN,
            headers=FAKE_HEADERS,
        )
    message = str(excinfo.value)
    assert "QUERY-SECRET-VALUE" not in message, f"a query secret was quoted back: {message}"
    assert "127.0.0.1" in message, "the message no longer says where it stopped"
    assert pair["first"].received == [], "a refused request still went out"


def test_the_rig_can_actually_leak(pair):
    """The measurement that found the defect, kept as a witness that this rig can detect it.

    Plain `urllib.request.urlopen` with a default opener follows the 302 and re-sends the headers, because
    `redirect_request` sheds `Content-Length`/`Content-Type` and nothing else -- the `Authorization` claim in
    an earlier draft of the plan was read off a docstring and is false. If this test ever fails, the two
    redirect tests around it are vacuous and the file needs a new rig.
    """
    request = urllib.request.Request(f"{pair['first_url']}/start", headers=FAKE_HEADERS)
    # Either outcome is fine; what is being observed is what the second server received, not this call's result.
    with contextlib.suppress(urllib.error.HTTPError, urllib.error.URLError):  # noqa: S310 - the leak is the point
        urllib.request.urlopen(request, timeout=10).read()

    assert len(pair["second"].received) == 1, (
        "the rig can no longer reproduce a credential riding a redirect; the redirect tests are now meaningless"
    )
    arrived = pair["second"].received[0]["headers"]
    assert arrived["apca-api-key-id"] == FAKE_HEADERS["APCA-API-KEY-ID"]
    assert arrived["apca-api-secret-key"] == FAKE_HEADERS["APCA-API-SECRET-KEY"]


# --------------------------------------------------------------------------------------
# The cleared-origin rule: nothing derives authority from a variable somebody set.
# --------------------------------------------------------------------------------------


def test_a_request_is_never_sent_to_an_origin_it_was_not_cleared_for(pair):
    """Cleared for the fixed data origin, aimed at a local server: refuse, and send nothing at all."""
    with pytest.raises(venue_http.OriginNotAllowed):
        venue_http.send(
            f"{pair['first_url']}/start",
            cleared=venue_http.DATA_ORIGIN,
            headers=FAKE_HEADERS,
        )
    assert pair["first"].received == [], "a request left despite the refusal"


def test_the_loopback_class_carries_our_own_service_token(pair):
    """The token that already travels to `$BASE_URL` today keeps working -- when the origin is loopback."""
    # The second server, not the first: the first exists to answer 302, and a 200 is what a working call looks like.
    status, payload = venue_http.send(
        f"{pair['second_url']}/start",
        cleared=venue_http.LOOPBACK_SERVICE,
        headers={"X-API-Key": "FAKE-SERVICE-TOKEN"},
    )
    assert status == 200
    assert payload == {"ok": True}
    assert pair["second"].received[0]["headers"]["x-api-key"] == "FAKE-SERVICE-TOKEN"


def test_a_non_loopback_service_origin_is_refused_even_though_the_env_var_says_so():
    """`$BASE_URL` defaults to loopback and accepts anything; the second part is what this removes."""
    with pytest.raises(venue_http.OriginNotAllowed):
        venue_http.service_origin("http://someone-elses-host.example:8000")
    assert venue_http.service_origin("http://127.0.0.1:8000") == "http://127.0.0.1:8000"
    assert venue_http.service_origin("http://localhost:8000/") == "http://localhost:8000"


# --------------------------------------------------------------------------------------
# T8 -- the inventory. Coverage is a grep over the repository, never a memory of three scripts.
# --------------------------------------------------------------------------------------

CALL_SITES = [
    "ci/paper_run.py",
    "ci/paper_soak.py",
    "ci/resting_order.py",
]


@pytest.mark.parametrize("relative", CALL_SITES)
def test_a_secret_bearing_script_sends_through_the_helper_only(relative: str):
    source = (SCRIPTS / relative).read_text(encoding="utf-8")
    assert "venue_http" in source, f"{relative} sends a secret without going through the helper"
    assert "urllib.request.urlopen(" not in source, (
        f"{relative} still opens its own URL connection; every secret leaves through venue_http"
    )


def test_the_helper_is_the_only_place_a_url_connection_is_opened():
    offenders = []
    for path in SCRIPTS.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if "urllib.request.urlopen(" in source and path.name != "venue_http.py":
            offenders.append(str(path.relative_to(REPO)))
    assert offenders == [], f"scripts opening their own connection: {offenders}"
