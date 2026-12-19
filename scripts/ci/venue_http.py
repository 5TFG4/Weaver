"""Every secret this repository sends leaves through here, and this module refuses two things.

Written for `docs/ENDPOINT_OVERRIDE_PLAN.md` (rule R4, accepted in review at `235304b`). The rule is not "check the
host before dialling" -- that check exists and is not enough, because the host we dialled deliberately is allowed to
answer `302`, and a client that follows redirects carries our credential headers to wherever that points. Measured on
this repository's own interpreters (3.13.11 and 3.14.4): `apca-api-key-id`, `apca-api-secret-key` and `authorization`
all arrive at the redirect target. So:

1. **a redirect is refused** (`RedirectRefused`) -- a 30x is an unexpected answer, not a route;
2. **a request aimed at an origin it was not cleared for is never sent at all** (`OriginNotAllowed`) -- the caller
   names the origin it was cleared for, and an environment variable never clears itself.

Three clearance classes exist, and they are not interchangeable:

- `LOOPBACK_SERVICE` -- our own `X-API-Key` service token, to our own local service (`127.0.0.1` / `localhost` /
  `::1`, any port, plain http allowed because that is what the lanes run on).
- `DATA_ORIGIN` -- the fixed historical/quote host, for the quote reads.
- an explicit trading origin string -- produced by the caller after the money-class check, never guessed here.

It stays in the standard library on purpose: `scripts/ci` and `scripts/devkit` run with no third-party dependencies,
and adding an HTTP client to a script that needs none, to satisfy a rule about redirects, is a rule wagging the
library. `tests/unit/test_venue_http.py` is what makes the custom opener legal rather than hopeful -- including the
test that proves this rig can reproduce a leak at all.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

LOOPBACK_SERVICE = "loopback-service"
DATA_ORIGIN = "https://data.alpaca.markets"
TRADING_ORIGINS = {
    "paper": "https://paper-api.alpaca.markets",
    "live": "https://api.alpaca.markets",
}

# Bracketed and bare, because `http://[::1]:8000` and `http://::1:8000` are not the same string and only one of
# them is a URL.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

DEFAULT_TIMEOUT = 30.0


class SecretTransportError(RuntimeError):
    """Something we send would have gone somewhere it was not cleared to go."""


class OriginNotAllowed(SecretTransportError):
    """The URL's origin is not the one the caller was cleared for. Nothing was sent."""


class RedirectRefused(SecretTransportError):
    """The origin answered with a redirect. The secret stops here; the answer is treated as a failure."""


def origin_of(url: str) -> str:
    """`scheme://host[:port]`, lowercased where it matters, no path, no trailing slash.

    Deliberately narrow: userinfo, a query or a fragment in what is supposed to be an origin is a mistake, and
    comparing the whole URL would make two legitimate requests to the same server look like two origins.

    **A refusal names the origin and never the URL.** These exceptions are printed -- by a press's log line, by a
    workflow step, by whoever is debugging at the time -- and a URL can carry a password in its userinfo or a token
    in its query. The same reviewer who found the redirect found this, in the same class as the loader refusal that
    once quoted a pasted value back. `tests/unit/test_venue_http.py` refuses to let a message repeat either.
    """
    parsed = urllib.parse.urlsplit(url)
    if not parsed.scheme or not parsed.hostname:
        raise OriginNotAllowed("not an origin-carrying URL (no scheme or no host)")
    if parsed.username or parsed.password:
        raise OriginNotAllowed(
            f"{_origin_text(parsed)} carries userinfo; a URL we send credentials to never should"
        )
    return _origin_text(parsed)


def _origin_text(parsed: urllib.parse.SplitResult) -> str:
    """The safe projection of a parsed URL: scheme, host, port. Never userinfo, path, query or fragment."""
    host = (parsed.hostname or "").lower()
    netloc = f"[{host}]" if ":" in host else host
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return f"{parsed.scheme.lower()}://{netloc}"


def service_origin(base_url: str) -> str:
    """Validate and normalise a local-service base URL, or refuse it.

    `$BASE_URL` defaults to loopback and accepts anything. The default stays; the acceptance is what goes -- a
    service token is not allowed to follow the variable to a host somebody else named.
    """
    origin = origin_of(base_url)
    scheme, _, netloc = origin.partition("://")
    if scheme not in {"http", "https"}:
        raise OriginNotAllowed(f"{origin} is not http(s)")
    # Bracketed IPv6 keeps its own brackets, so the host is inside them, and a port is outside.
    host = netloc[1:].split("]", 1)[0] if netloc.startswith("[") else netloc.split(":", 1)[0]
    if host not in LOOPBACK_HOSTS:
        raise OriginNotAllowed(
            f"{origin} is not a loopback service origin (host {host!r}); the service token goes to our own local "
            "service, and a base URL from the environment does not clear itself"
        )
    return origin


def _safe_origin(url: str) -> str:
    """`origin_of` without the exception: what a refusal message is allowed to name."""
    try:
        return _origin_text(urllib.parse.urlsplit(url))
    except (ValueError, AttributeError):
        return "<unparsable URL>"


class _RefusingRedirects(urllib.request.HTTPRedirectHandler):
    """Turn a 30x into a failure instead of a new destination.

    Raising from `redirect_request` is the documented way: the handler is consulted before anything is resent, so
    no header ever leaves towards the target.
    """

    def redirect_request(  # noqa: D102 - the signature is the standard library's; called positionally
        self,
        req,
        _fp,
        code,
        _msg,
        _headers,
        newurl,
    ):
        # Origins, never the full strings: the target of a redirect is another party's text and it can carry a
        # token in its query -- which is what `test_a_redirect_is_refused...` insists on.
        raise RedirectRefused(
            f"{_safe_origin(req.full_url)} answered {code} pointing at {_safe_origin(newurl)}; a redirect would "
            "carry our headers to an origin nobody cleared"
        )


_OPENER = urllib.request.build_opener(_RefusingRedirects())


def send(
    url: str,
    *,
    cleared: str,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    body: bytes | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[int, Any]:
    """One request, with the two refusals applied. Returns `(status, parsed_body)` like the callers expect.

    `cleared` is `LOOPBACK_SERVICE`, `DATA_ORIGIN`, or an explicit trading origin the caller resolved and checked.
    An HTTP error status comes back as a status and a body rather than an exception -- these presses distinguish
    "the venue refused" from "we could not see", and a raised 4xx would erase that.
    """
    origin = origin_of(url)
    if cleared == LOOPBACK_SERVICE:
        service_origin(url)
    elif origin != origin_of(cleared):
        raise OriginNotAllowed(
            f"this call is cleared for {origin_of(cleared)!r} and is aimed at {origin!r}; nothing was sent"
        )

    request = urllib.request.Request(url, method=method, data=body, headers=dict(headers or {}))
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, _body(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, _body(exc.read())


def _body(raw: bytes) -> Any:
    try:
        return json.loads(raw or b"null")
    except json.decoder.JSONDecodeError:
        return raw.decode(errors="replace")
