#!/usr/bin/env python3
"""Can a resting order that never filled be cancelled? This is S4 item 4, pressed on the real venue.

Why this needs a press and not a unit test: the statement has two halves, and only the venue can
answer the second one. ``our books say it is cancelled`` is a claim about our database; ``the venue
has no working order of ours left`` is a claim about the account, and it is the half that matters
when someone asks whether the system can be believed. ``venue_snapshot.py`` is the only reader of
the venue's side here, and it is read-only by construction.

Why the order is a LIMIT far from the market: every strategy that ships emits MARKET orders
(``src/marvin/base_strategy.py:61``), so a resting order cannot be produced by letting a strategy
trade -- a market order either fills or is refused, it does not sit there. The order is placed
through the production route ``POST /api/v1/orders`` (``src/glados/routes/orders.py:106``), which
maps the body onto an ``OrderIntent`` and hands it to ``VedaService.place_order``, so nothing here
reaches past the code a run would reach. The run itself is never started: a started run would let
the strategy place its own orders and the account would stop being only ours.

Three outcomes, and the middle one is not a pass:

* ``VERDICT: PASS`` -- the venue accepted a limit order far from the market, it stayed unfilled, and
  our cancel removed it from the venue's own open orders.
* ``NOT COVERED`` -- the venue refused the order, or it filled anyway (the price crossed our limit).
  The cancel half is then untested, and the line says so.
* ``REAL FAILURE`` -- the order appeared, stayed working, and the cancel did not remove it. That is
  the failure this press exists to be able to find.

Credential rule (CRED-2): this runs on the disposable account only. The workflow injects
``ALPACA_TEST_*`` under the ``ALPACA_PAPER_*`` names and refuses to run when they are empty; the
soak pair is never injected here (docs/CREDENTIALS_AND_ACCOUNTS.md sections 1-2).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

# The one door every secret leaves through, one directory over. These scripts run as files, not as a package, so
# the sibling import goes through the script's own directory.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import venue_http  # noqa: E402

SYMBOL = os.environ.get("RESTING_SYMBOL", "BTC/USD")
# Notional has to clear the venue's own floor (it writes $10 into its rejection text, code
# 40310000 -- see the paper-run job's comment). The limit price is half the venue ask, so the
# quantity is sized against that halved price, not against the market price.
# Alpaca accepts only ``gtc`` and ``ioc`` for crypto -- https://docs.alpaca.markets/us/reference/postorder
# states "Crypto trading: gtc, ioc" under the TIF breakdown -- and a ``day`` crypto order is a rejection, not a
# fill. The press that first reached the venue heard it from the venue (run 49626369024): our row came back
# ``"status": "rejected"`` with ``reject_reason`` code 42210000, "invalid crypto time_in_force". It had been
# sending "day", copied from the request schema's default, which is equity vocabulary. This is a fact about
# the venue rather than a preference, so a test pins it: see tests/unit/test_resting_order_press.py.
TIME_IN_FORCE = "gtc"
QTY = os.environ.get("RESTING_QTY", "0.001")
# How far below the market the buy limit sits. Half is not a safety margin invented for the test:
# it is the distance at which "did it fill?" has an obvious answer inside a 10-minute press, and it
# is printed in the log so the distance is auditable rather than implied.
LIMIT_FRACTION = float(os.environ.get("RESTING_LIMIT_FRACTION", "0.5"))
BARS_TO_WAIT = int(os.environ.get("RESTING_BARS_TO_WAIT", "300"))
FRESH_SECONDS = int(os.environ.get("RESTING_FRESH_SECONDS", "180"))
# A cancel is judged on the venue's side, so it gets a short wait rather than an instant read.
CANCEL_WAIT_SECONDS = int(os.environ.get("RESTING_CANCEL_WAIT", "120"))
POLL_SECONDS = 5

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
TOKEN = os.environ["API_TOKEN"]

FAILURES: list[str] = []
NOT_COVERED: list[str] = []


def log(message: str) -> None:
    print(f"[resting-order] {message}", flush=True)


def dump(label: str, payload: Any) -> None:
    log(f"{label} = {json.dumps(payload, ensure_ascii=False, default=str)}")


def api(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    """One call to the running service, authenticated the way the routes require."""
    # Through `venue_http`, not `urlopen`: this carries our own service token, and a redirect would carry it to an
    # origin nobody cleared (rule R4, `docs/ENDPOINT_OVERRIDE_PLAN.md`).
    data = None if body is None else json.dumps(body).encode()
    return venue_http.send(
        f"{BASE_URL}{path}",
        cleared=venue_http.LOOPBACK_SERVICE,
        headers={"X-API-Key": TOKEN, "Content-Type": "application/json"},
        method=method,
        body=data,
    )


def venue_open_orders() -> list[dict[str, Any]] | None:
    """The venue's own list of working orders, or ``None`` when the read itself failed.

    ``None`` and ``[]`` are different answers and the difference is the whole point: an empty list is an
    observation ("the venue has nothing working"), while a failed read is the absence of an observation.
    Conflating them turns "we could not see" into "it is gone", and after a cancel that reads as a pass.
    """
    try:
        out = subprocess.run(
            [sys.executable, "scripts/ci/venue_snapshot.py", SYMBOL],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001 - a broken gauge must not become a press failure
        log(f"venue open orders: read unavailable ({exc})")
        return None
    if out.returncode != 0:
        log(
            f"venue open orders: read unavailable (exit {out.returncode}): {out.stderr.strip()[:200]}"
        )
        return None
    try:
        payload = json.loads(out.stdout)
    except json.JSONDecodeError:
        log(f"venue open orders: read unavailable (unparsable output: {out.stdout[:120]!r})")
        return None
    if "open_orders" not in payload:
        # A payload without the key is a shape change in the helper, not an empty account.
        log(f"venue open orders: read unavailable (no open_orders key in {sorted(payload)})")
        return None
    return payload["open_orders"] or []


def market_ask() -> float | None:
    """The venue's own ask, read without placing an order -- the only honest price to sit a limit far under.

    Why this replaced a read of our own ``bars`` table: on the first dispatch (run ``49623379959``) the
    press waited 300s for a fresh 1m close, got zero rows, and reported NOT COVERED without ever reaching
    the order path. Two things were wrong with that dependency. It pulled a *feed* question into a press
    about *cancelling*, and it read the wrong source for a price -- the rule is already written in
    ``alpaca-integration.yml``'s quote step: our bar store holds whatever our own refresh last landed, so
    its newest close is no guarantee about the market at this second. The venue's quote endpoint is, and
    it is read-only.

    Endpoint: https://docs.alpaca.markets/us/reference/cryptolatestquotes-1 -- and, as that step also
    says, a quote guarantees neither a fill nor acceptance. It is used for distance only; it enters no
    verdict, and no fragment of a credential is ever printed.
    """
    key, secret = os.environ.get("QUOTE_KEY"), os.environ.get("QUOTE_SECRET")
    if not key or not secret:
        log("venue ask: read unavailable (QUOTE_KEY / QUOTE_SECRET not injected)")
        return None
    url = (
        "https://data.alpaca.markets/v1beta3/crypto/us/latest/quotes?symbols="
        + urllib.parse.quote(SYMBOL)
    )
    try:
        # Cleared for the fixed data origin, and a redirect off it is refused rather than followed: this carries
        # the venue pair (rule R4).
        status, payload = venue_http.send(
            url,
            cleared=venue_http.DATA_ORIGIN,
            headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
        )
    except Exception as exc:  # noqa: BLE001 - an unread quote is reported, and the press stops honestly
        log(f"venue ask: read unavailable ({type(exc).__name__}: {exc})")
        return None
    if status != 200:
        # The read used to be unable to see a status at all: `urlopen` raised on anything non-2xx and the broad
        # ``except`` turned every HTTP error into "unavailable". Behind this door a status and a body come back, so
        # the check belongs here -- a 503 whose body happens to be shaped like a quote must not become a price.
        log(f"venue ask: read unavailable (status {status})")
        return None
    if not isinstance(payload, dict):
        log(f"venue ask: read unavailable (status {status}, body not a JSON object)")
        return None
    quotes = payload.get("quotes")
    if not isinstance(quotes, dict):
        log(f"venue ask: read unavailable (no quotes object in {sorted(payload)})")
        return None
    quote = quotes.get(SYMBOL)
    if quote is None:
        # The quote step in the paper-run job learned this already: an empty or off-symbol answer speaks.
        log(f"venue ask: no quote returned for {SYMBOL} (keys returned: {sorted(quotes)})")
        return None
    ask = quote.get("ap")
    try:
        value = float(ask)
    except (TypeError, ValueError):
        log(f"venue ask: unparsable ask {ask!r} for {SYMBOL}")
        return None
    if value <= 0:
        log(f"venue ask: non-positive ask {value} for {SYMBOL}")
        return None
    log(f"venue ask for {SYMBOL}: {value} (quote time {quote.get('t')}; no order placed)")
    return value


def wait_for(description: str, probe, timeout: int) -> Any:
    """Poll until the probe answers truthy, and say out loud when the time ran out."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(POLL_SECONDS)
    log(f"timed out after {timeout}s waiting for: {description}")
    return None


def wait_for_state(description: str, probe, want: str, timeout: int) -> str:
    """Poll a state probe until it answers ``want``, and hand back the *state*, never a boolean.

    Why this exists: the first dispatches called ``wait_for`` with a lambda that compared --
    ``venue_state(...) != "unread"`` -- so the probe returned ``True`` the first time the venue answered
    anything at all, ``wait_for`` was satisfied immediately and returned that ``True``, and the code below
    then tested ``resting_state != "present"`` against a boolean. The third dispatch (run ``49694615509``)
    shows what that looked like: the venue had accepted our order (``exchange_order_id`` present, ``gtc``,
    ``status: submitting``), the press gave up in 0.8 seconds -- not 60 -- and printed "the venue listed no
    such open order", **a reading it never took**. A comparison cannot be a polling predicate: the value
    returned has to be the answer the caller goes on to read.
    """
    last = "unread"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        last = probe()
        if last == want:
            return last
        time.sleep(POLL_SECONDS)
    log(f"timed out after {timeout}s waiting for: {description} (last answer: {last})")
    return last


def find_order(client_order_id: str) -> dict[str, Any] | None:
    """Read our own order back. The detail route is keyed by ``id``; the list answers for both."""
    listed = api("GET", "/api/v1/orders?page_size=100")
    if listed[0] != 200:
        log(f"order list read: HTTP {listed[0]} {str(listed[1])[:200]}")
        return None
    items = (listed[1] or {}).get("items") or []
    return next((o for o in items if o.get("client_order_id") == client_order_id), None)


def main() -> int:
    if not wait_for("/api/v1/healthz ready", lambda: api("GET", "/api/v1/healthz")[0] == 200, 120):
        raise SystemExit("the service never came up: /api/v1/healthz never returned 200")

    # --- 0. a price to sit far below, taken from the venue's own quote -------------------------
    ask = wait_for(
        f"a {SYMBOL} quote from the venue, to price the limit against", market_ask, BARS_TO_WAIT
    )
    if not ask:
        # Not a pass, not a cancel failure: the press never reached the venue. The half it could not reach
        # is named, and nothing about the cancel is inferred from the silence.
        log(
            f"the venue returned no readable ask for {SYMBOL} inside {BARS_TO_WAIT}s, so no limit price could be set"
        )
        NOT_COVERED.append(
            f"the whole press -- no venue quote for {SYMBOL} to price a limit against, so no order was placed "
            "and the cancel was never attempted"
        )
        return _verdict()
    limit_price = round(ask * LIMIT_FRACTION, 2)
    log(f"venue ask {ask}; limit buy at {limit_price} ({LIMIT_FRACTION} of ask), qty {QTY}")

    # --- 1. a run to own the order, never started ----------------------------------------------
    status, run = api(
        "POST",
        "/api/v1/runs",
        {
            "strategy_id": "sma-crossover",
            "mode": "paper",
            "config": {"symbols": [SYMBOL], "timeframe": "1m", "qty": float(QTY)},
        },
    )
    if status not in (200, 201):
        raise SystemExit(f"run creation failed: HTTP {status} {run}")
    run_id = run["id"]
    dump(
        "run (never started, so no strategy order can join this account during the press)",
        {"id": run_id, "status": run.get("status")},
    )

    dump("venue open orders (before)", venue_open_orders())
    client_order_id = f"resting-{os.environ.get('GITHUB_RUN_ID', 'local')}-{os.environ.get('GITHUB_RUN_ATTEMPT', '0')}"

    # --- 2. place a limit order far below the market --------------------------------------------
    status, placed = api(
        "POST",
        "/api/v1/orders",
        {
            "run_id": run_id,
            "client_order_id": client_order_id,
            "symbol": SYMBOL,
            "side": "buy",
            "order_type": "limit",
            "qty": QTY,
            "limit_price": f"{limit_price}",
            "time_in_force": TIME_IN_FORCE,  # the only kind of value a crypto venue takes; see the constant
        },
    )
    dump("place limit order", {"http": status, "body": placed})
    if status not in (200, 201):
        reason = (placed or {}).get("detail") if isinstance(placed, dict) else placed
        NOT_COVERED.append(
            f"the venue or our route refused the limit order: HTTP {status} {str(reason)[:300]}"
        )
        api("POST", f"/api/v1/runs/{run_id}/stop")
        return _verdict()
    venue_id = (placed or {}).get("exchange_order_id")
    if not venue_id:
        NOT_COVERED.append(
            "our row exists but carries no exchange_order_id, so the venue side of it was never established"
        )
        api("POST", f"/api/v1/runs/{run_id}/stop")
        return _verdict()

    # --- 3. it rests: our books and the venue's books must both say "working, unfilled" --------
    resting = wait_for(
        "the order visible in our order list", lambda: find_order(client_order_id), 60
    )
    if not resting:
        FAILURES.append(
            f"the place call returned HTTP {status} but the order is not in our order list"
        )
        cleanup_our_order(client_order_id, venue_id)
        api("POST", f"/api/v1/runs/{run_id}/stop")
        return _verdict()
    dump("our order row", resting)
    if float(resting.get("filled_qty") or 0) > 0:
        NOT_COVERED.append(
            f"the limit filled anyway (filled_qty {resting.get('filled_qty')} at {resting.get('filled_avg_price')},"
            f" limit {limit_price}) -- a filled order cannot test cancelling a resting one"
        )
        api("POST", f"/api/v1/runs/{run_id}/flatten")
        api("POST", f"/api/v1/runs/{run_id}/stop")
        return _verdict()

    resting_state = wait_for_state(
        "the venue to list our order as open",
        lambda: venue_state(client_order_id, venue_id),
        "present",
        60,
    )
    if resting_state != "present":
        # Two different reasons, one honest bucket: the venue either said the order is not working, or it
        # never answered. Neither is a failure of the cancel -- there is simply nothing resting to cancel.
        reason = (
            "the read never succeeded"
            if resting_state == "unread"
            else "the venue listed no such open order"
        )
        NOT_COVERED.append(
            f"the venue did not confirm our order as open within 60s ({reason}; client_order_id"
            f" {client_order_id}, exchange_order_id {venue_id}) -- nothing resting to cancel"
        )
        # Re-read rather than assume: this branch is also reached from an unread venue, and an order we
        # cannot see may still be resting. Cancel ours if it is there, and say which case happened.
        cleanup_our_order(client_order_id, venue_id)
        api("POST", f"/api/v1/runs/{run_id}/stop")
        return _verdict()
    log("resting confirmed on both sides: our row is unfilled and the venue lists it as open")

    # --- 4. cancel it, and judge the cancel on the venue's side -----------------------------------
    status, body = api("DELETE", f"/api/v1/orders/{client_order_id}")
    dump("cancel", {"http": status, "body": body})
    if status != 204:
        FAILURES.append(f"the cancel did not succeed: HTTP {status} {str(body)[:300]}")

    # ``absent`` is the only answer that lets the press claim a cancel. An unread venue holds the verdict
    # open, in those words -- neither a pass nor a failure of the cancel.
    final_state = wait_for_state(
        "the venue to stop listing our order",
        lambda: venue_state(client_order_id, venue_id),
        "absent",
        CANCEL_WAIT_SECONDS,
    )
    if final_state == "present":
        FAILURES.append(
            f"the venue still lists our order as open {CANCEL_WAIT_SECONDS}s after the cancel"
            f" (client_order_id {client_order_id}) -- this is the failure the press exists to find"
        )
    elif final_state != "absent":
        NOT_COVERED.append(
            f"the venue-side half of the cancel -- the venue could not be read within {CANCEL_WAIT_SECONDS}s"
            " of the cancel, so its removal was never observed (an unread venue is not an empty one)"
        )

    after = find_order(client_order_id)
    dump("our order row after the cancel", after)
    if after is None:
        FAILURES.append("the order row disappeared from our own list after the cancel")
    else:
        ours_cancelled = str(after.get("status", "")).lower() in {
            "canceled",
            "cancelled",
        } or after.get("cancelled_at")
        if not ours_cancelled:
            FAILURES.append(
                f"our row is not cancelled after the cancel: status {after.get('status')!r},"
                f" cancelled_at {after.get('cancelled_at')!r}"
            )

    # --- 5. no duplicate: one client_order_id, one row, nothing left working -------------------
    listed = api("GET", "/api/v1/orders?page_size=100")
    items = (listed[1] or {}).get("items") or [] if listed[0] == 200 else []
    duplicates = [o for o in items if o.get("client_order_id") == client_order_id]
    dump(
        "rows carrying this client_order_id",
        {"count": len(duplicates), "statuses": [o.get("status") for o in duplicates]},
    )
    if len(duplicates) > 1:
        FAILURES.append(
            f"{len(duplicates)} rows carry client_order_id {client_order_id}; one order must not double-book"
        )
    final_orders = venue_open_orders()
    if final_orders is None:
        NOT_COVERED.append(
            "the end-of-press sweep of the venue's open orders -- the read was unavailable"
        )
    elif any(_matches(client_order_id, venue_id, o) for o in final_orders):
        FAILURES.append("our order is still working on the venue side at the end of the press")

    # Nothing should have filled; flatten only if something did, so a stray holding is not left behind.
    if float((after or {}).get("filled_qty") or 0) > 0:
        log("the order filled after all; flattening so the press leaves no holding")
        api("POST", f"/api/v1/runs/{run_id}/flatten")
    dump("venue open orders (at the end)", venue_open_orders())
    api("POST", f"/api/v1/runs/{run_id}/stop")
    return _verdict()


def _matches(client_order_id: str, venue_id: str, order: dict[str, Any]) -> bool:
    """A venue order is ours if either id matches: the venue's own id, or the client id we chose.

    Both are needed and neither is enough alone. ``scripts/ci/venue_snapshot.py`` echoes ``id`` and
    ``client_order_id`` per order (its own comment says the two are the only handles), and a match on
    either is a match on the order -- while matching on the client id alone would miss an order the
    venue re-keyed, and on the venue id alone would miss the case where our id never reached it.
    """
    return order.get("id") == venue_id or order.get("client_order_id") == client_order_id


def venue_state(client_order_id: str, venue_id: str) -> str:
    """``present`` / ``absent`` / ``unread`` -- three answers, because a failed read is not an absence.

    The cancel's verdict may be built from ``absent`` only. ``unread`` is reported as not covered
    wherever it appears, and it is never silently true.
    """
    orders = venue_open_orders()
    if orders is None:
        return "unread"
    return "present" if any(_matches(client_order_id, venue_id, o) for o in orders) else "absent"


def cleanup_our_order(client_order_id: str, venue_id: str | None) -> None:
    """Cancel the order *this* dispatch created before leaving on an early exit.

    Bounded on purpose: one client_order_id, ours, through our own ``DELETE /api/v1/orders``. This is not a
    "clean the account whenever something looks off" rule -- the account-wide flatten stays the soak's
    closing step and the lane's own cleanup job, and D-20 refuses an interlock. It is here because of the
    residue the bug above produced: a dispatch that abandons the flow mid-way can leave a real GTC limit
    order resting, and whoever reads that account next would be looking at an order nobody created on purpose.
    """
    state = venue_state(client_order_id, venue_id)
    if state != "present":
        log(
            f"cleanup: our order is not listed as open at the venue (read said {state!r}), no cancel issued"
        )
        return
    status, body = api("DELETE", f"/api/v1/orders/{client_order_id}")
    note = "" if status == 204 else f" -- {str(body)[:200]}"
    log(f"cleanup: cancelled the order this dispatch created before exiting (HTTP {status}{note})")


def _verdict() -> int:
    for line in FAILURES:
        log(f"REAL FAILURE: {line}")
    for line in NOT_COVERED:
        log(f"NOT COVERED: {line}")
    if FAILURES:
        print(f"VERDICT: FAIL -- {len(FAILURES)} real failure(s), {len(NOT_COVERED)} not covered")
        return 1
    if NOT_COVERED:
        print(f"VERDICT: NOT COVERED -- {len(NOT_COVERED)} path(s) untested, 0 real failures")
        return 2
    print(
        "VERDICT: PASS -- a resting limit order was placed, confirmed resting on both sides, and cancelled"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
