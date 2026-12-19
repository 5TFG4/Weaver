#!/usr/bin/env python3
"""Drive one real paper run over the real HTTP API, then read the venue back.

This is the verification the plan's ``G-PAPER-SOAK`` has been waiting for, in its smallest useful
shape: one run, one order, Stop, one flatten, one more flatten. It changes no product code and
calls no state-changing venue endpoint of its own — the venue is only ever *read*.

Four things count as a real failure, stated before the code that checks them:

1. **Stop liquidates.** After ``/stop``, this run's own filled quantity must still be at the venue.
2. **Stop leaves our resting orders open.** Covered only if a resting order existed to cancel.
3. **The first flatten never reaches the venue.** ``close_requests`` empty, or the venue's position
   for the symbol does not move afterwards.
4. **The second flatten closes again.** A second request for a close the venue already accepted.

Two verdicts are *not* a pass and are printed as such: no order appeared inside the wait window,
and no resting order existed to cancel. Both print a ``NOT COVERED`` line naming the path, and the run
ends ``PATH NOT COVERED``, rather than reporting green, because an absence in one probe is not a fact
about the world.

Four words close every run of this file, and they are what a reader greps for, so they are named here rather
than left to be rediscovered: ``REAL FAILURE`` (something broke), ``NOT COVERED`` (a path this probe could not judge,
printed per entry and never as a pass), ``PATH NOT COVERED`` (the run-ending verdict for that state, which exits 2
rather than 0), and ``VERDICT`` (the prefix on the summary lines). A line carries one marker, not two.

Environment: ``BASE_URL``, ``API_TOKEN``, and the ``ALPACA_PAPER_*`` pair for the venue read-back.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Any

# The one door every secret leaves through, one directory over. These scripts run as files, not as a package, so
# the sibling import goes through the script's own directory.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import venue_http  # noqa: E402

# The run's shape, in the log so nobody has to guess what was tested. The quantity is explicit and
# small on purpose: the strategies' own defaults are 1 unit per order (sample_strategy.py:130) and
# nobody is asked to move real-shaped money to watch a chain work.
SYMBOL = os.environ.get("PAPER_RUN_SYMBOL", "BTC/USD")
TIMEFRAME = os.environ.get("PAPER_RUN_TIMEFRAME", "1m")
QTY = os.environ.get("PAPER_RUN_QTY", "0.001")
FAST_PERIOD = int(os.environ.get("PAPER_RUN_FAST", "5"))
SLOW_PERIOD = int(os.environ.get("PAPER_RUN_SLOW", "15"))
BARS_TO_WAIT = int(
    os.environ.get("PAPER_RUN_BARS_TO_WAIT", "300")
)  # the app's own refresh, 60s passes
ORDER_WAIT_SECONDS = int(os.environ.get("PAPER_RUN_ORDER_WAIT", "900"))
POLL_SECONDS = 10
# How old the newest bar may be and still count as "the service is refreshing by itself".
FRESH_SECONDS = int(os.environ.get("PAPER_RUN_FRESH_SECONDS", "180"))

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
TOKEN = os.environ["API_TOKEN"]

FAILURES: list[str] = []
NOT_COVERED: list[str] = []
VENUE_REJECTS: list[str] = []


def log(message: str) -> None:
    print(f"[paper-run] {message}", flush=True)


def dump(label: str, payload: Any) -> None:
    log(f"{label} = {json.dumps(payload, ensure_ascii=False, default=str)}")


def api(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    """One call to the running service, authenticated the way the routes require.

    Through `venue_http` rather than `urlopen` because this carries our own service token: a redirect would carry it
    to an origin nobody cleared, and `$BASE_URL` arriving from the environment does not clear an origin either
    (rule R4, `docs/ENDPOINT_OVERRIDE_PLAN.md`).
    """
    data = None if body is None else json.dumps(body).encode()
    return venue_http.send(
        f"{BASE_URL}{path}",
        cleared=venue_http.LOOPBACK_SERVICE,
        headers={"X-API-Key": TOKEN, "Content-Type": "application/json"},
        method=method,
        body=data,
    )


def venue(symbol: str | None = None) -> Any:
    """The venue's own books, through the adapter — read-only, and incapable of anything else.

    Positions come from the service's own ``/account/positions`` (so we read what the running code
    reads). Open orders are not exposed by any route, so that one field needs the venue directly;
    ``venue_snapshot.py`` prints them and touches nothing.
    """
    status, payload = api("GET", "/api/v1/account/positions")
    if status != 200:
        msg = f"the venue read itself failed: HTTP {status} {payload}"
        raise SystemExit(msg)
    items = payload.get("items", []) if isinstance(payload, dict) else []
    positions = [p for p in items if symbol is None or p.get("symbol") == symbol.replace("/", "")]
    # Unconditional, not "when the filter drops something": once the filter learned the venue's own
    # spelling it stops dropping anything, and a conditional raw print would go silent exactly then --
    # which is when a third spelling (BTC/USDT, an asset_id, another endpoint) would first appear.
    # The rule behind it, for anyone adding a print here: observation is unconditional; only the
    # explanation may be conditional. A gate of the form "print if X" must ask whether this run could
    # miss the thing (did the step execute), never whether some known defect is still present -- a fix
    # to that defect closes the eye silently, and nothing in the rig turns red.
    if symbol is not None:
        # Printed, not matched away. A filter that drops a real holding turns `{"positions": []}` into
        # a statement about the venue that was never observed — it only ever said "nothing matched this
        # spelling". The unfiltered symbols are the observation the venue actually returned.
        dump(
            "venue side, unfiltered",
            {
                "symbol used to filter": symbol,
                "unfiltered row count": len(items),
                "unfiltered symbols": [item.get("symbol") for item in items],
            },
        )

    try:
        proc = subprocess.run(
            [sys.executable, "scripts/ci/venue_snapshot.py", symbol or ""],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        parsed = json.loads(proc.stdout) if proc.returncode == 0 else {}
        open_orders = parsed.get("open_orders", [])
        unfiltered = parsed.get("unfiltered") or {}
        if unfiltered:  # same rule as the position list above: the raw list prints every read
            # Named here because the filter lives in two places: the route list above and the snapshot
            # below. The cancel check's precondition stays unexplainable unless the order side is printed raw too.
            dump("venue side, unfiltered (raw)", unfiltered)
        if proc.returncode != 0:
            log(
                "venue open-order read unavailable, the cancel check will be recorded as NOT COVERED: "
                f"{proc.stderr.strip()[:160]}"
            )
    except Exception as exc:  # noqa: BLE001 - a missing SDK must not erase the rest of the run
        open_orders = []
        log(
            f"venue open-order read unavailable, the cancel check will be recorded as NOT COVERED: {exc}"
        )

    return {"positions": positions, "open_orders": open_orders}


def position_qty(snapshot: dict[str, Any]) -> float:
    # Third site reading a venue symbol, missed when the two filters were taught the venue's spelling:
    # press 46559595962 held 0.0009975 under BTCUSD (visible in its own dumps) while this line returned
    # 0.0, which made the 120s position-change check compare 0.0 against 0.0 and report a failure that
    # never happened. The transform belongs here too, for the same reason: positions only.
    rows = [p for p in snapshot["positions"] if p.get("symbol") == SYMBOL.replace("/", "")]
    return float(rows[0]["qty"]) if rows else 0.0


def run_orders(run_id: str) -> list[dict[str, Any]]:
    status, payload = api("GET", f"/api/v1/orders?run_id={run_id}&page_size=200")
    if status != 200:
        raise SystemExit(f"order read failed: HTTP {status} {payload}")
    orders = list(payload.get("items", []))
    # The venue answers a rejection with a code and a sentence, and until today that answer never reached the
    # verdict: run 49464748101 (dict shape, code 40310000, "cost basis must be >= minimal amount of order 10")
    # printed it in the log while the verdict line said only NOT COVERED; the bare-string shape is 49468952327's traceback.
    # log while the verdict line said only NOT COVERED. "The venue refused us" and "there was nothing to evaluate" are
    # two different facts; reading them as one costs the whole point of pressing.
    for o in orders:
        if o.get("status") == "rejected":
            reason = o.get("reject_reason")
            # Measured, twice: reject_reason is not always an object. A press died at +41:51 on
            # AttributeError: 'str' object has no attribute 'get' (run 49468952327 traceback) because
            # these two lines assumed a dict -- the rig's own crash, reproduced locally before it was fixed.
            # Read both shapes; do not start classifying which codes are fatal, that is the venue's business.
            if isinstance(reason, str):
                code, detail = None, reason
            else:
                reason = reason or {}
                code, detail = reason.get("code"), reason.get("message")
            VENUE_REJECTS.append(f"{o.get('id')} code={code} message={detail!r}")
    return orders


def filled_total(run_id: str) -> float:
    return sum(float(o.get("filled_qty") or 0) for o in run_orders(run_id))


def wait_for(description: str, probe, timeout: int) -> Any:
    """Poll until the probe returns something truthy, or say plainly that it never did."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(POLL_SECONDS)
    log(f"TIMEOUT after {timeout}s: {description} never appeared")
    return None


def main() -> int:
    log(
        f"config: strategy=sma-crossover symbol={SYMBOL} timeframe={TIMEFRAME} qty={QTY} "
        f"fast={FAST_PERIOD} slow={SLOW_PERIOD} longest order wait {ORDER_WAIT_SECONDS}s"
    )

    health = wait_for("/api/v1/healthz ready", lambda: api("GET", "/api/v1/healthz")[0] == 200, 120)
    if not health:
        raise SystemExit("the service never came up: /api/v1/healthz never returned 200")

    # --- 1. create the run, then let the service's own bar refresh do its job -------------------
    status, run = api(
        "POST",
        "/api/v1/runs",
        {
            "strategy_id": "sma-crossover",
            "mode": "paper",
            "config": {
                "symbols": [SYMBOL],
                "timeframe": TIMEFRAME,
                "fast_period": FAST_PERIOD,
                "slow_period": SLOW_PERIOD,
                "qty": float(QTY),
            },
        },
    )
    if status not in (200, 201):
        raise SystemExit(f"run creation failed: HTTP {status} {run}")
    run_id = run["id"]
    dump("run", {"id": run_id, "status": run.get("status")})

    # S2's liveness pass (app.py:375-386, liveness.py:78-94) ingests the pairs a waiting or running
    # run needs, every 60s. If that is not producing fresh bars, the honest output is its own real
    # failure — the run is never started and no outside loop is allowed to stand in for it.
    fresh = wait_for(
        f"{SYMBOL}/{TIMEFRAME} bars fresh enough to trade",
        lambda: _fresh_bars(),
        BARS_TO_WAIT,
    )
    if not fresh:
        log(
            f"REAL FAILURE: the app's own bar refresh produced no fresh {SYMBOL}/{TIMEFRAME} bar inside {BARS_TO_WAIT}s"
        )
        api("POST", f"/api/v1/runs/{run_id}/stop")
        return 1
    dump("bar store (filled by the app's own refresh)", fresh)

    # --- 2. start, and wait for this run's own order to appear ---------------------------------
    # Read the venue before anything of ours exists. While the spelling is still wrong this prints nothing
    # extra; once the trading side asks by the name the venue uses, a holding left by an earlier press
    # becomes visible to the by-symbol read, and "the venue already holds this" would start the press true
    # for a reason unrelated to this run. Leftovers have to be seen, not absorbed -- and not deferred to
    # the owner resetting the account each time.
    dump("venue side (before this run started)", venue(SYMBOL))

    status, started = api("POST", f"/api/v1/runs/{run_id}/start")
    dump("start", {"http": status, "status": (started or {}).get("status")})

    ordered = wait_for(
        "an order from this run",
        lambda: bool(run_orders(run_id)),
        ORDER_WAIT_SECONDS,
    )
    if not ordered:
        NOT_COVERED.append(
            f"the order path -- no order from this run seen inside the {ORDER_WAIT_SECONDS}s window, cause not settled "
            "(the crossover of a seeded series is decided by real tape, so it may be timing or it may be the chain)"
        )
        _finish(run_id)
        return _verdict()

    before = {"orders": run_orders(run_id), "venue": venue(SYMBOL)}
    dump("this run's orders", before["orders"])
    dump("venue side (after the order)", before["venue"])
    run_filled = filled_total(run_id)
    venue_before = position_qty(before["venue"])

    # --- 3. Stop: this run's holding must survive, and our resting orders must not -----------
    status, stopped = api("POST", f"/api/v1/runs/{run_id}/stop")
    dump("stop", {"http": status, "status": (stopped or {}).get("status")})
    time.sleep(5)

    after = venue(SYMBOL)
    dump("venue side (after Stop)", after)
    venue_after_stop = position_qty(after)
    if run_filled <= 0 or venue_before <= 0:
        # Said as it is: nothing to judge. This branch used to print "holding preserved" whenever the venue side
        # showed no position -- including when the symbol filter had matched nothing at all, which is the
        # state presses 46552654314 and 46555282845 were actually in. "The holding survived" is a claim
        # about the venue, and it is the very thing D-21 rules on; it may only be made from a holding the
        # read actually saw.
        NOT_COVERED.append(
            f"Stop must not clear the holding -- this run filled {run_filled}, venue-visible position {venue_before}"
            ' -- there is no visible holding to judge here, and this is not "holding preserved"'
        )
    elif venue_after_stop <= 0:
        FAILURES.append(
            f"Stop liquidated the holding -- this run filled {run_filled}, the venue position went from {venue_before} to {venue_after_stop}"
        )
    else:
        log(
            f"after Stop this run filled {run_filled} / venue holding {venue_before} -> {venue_after_stop}: "
            "holding preserved (visible on both sides)"
        )

    resting_before = [o for o in before["venue"]["open_orders"] if o.get("symbol") == SYMBOL]
    resting_after = [o for o in after["open_orders"] if o.get("symbol") == SYMBOL]
    if not resting_before:
        NOT_COVERED.append(
            "the cancel step -- this symbol had no unfilled order at all before Stop, so cancelling had nothing to verify"
        )
    elif resting_after:
        dump("orders still resting after Stop", resting_after)
        FAILURES.append(
            f"{len(resting_after)} unfilled order(s) still resting on this symbol after Stop"
        )
    else:
        log(
            "there were resting orders before Stop and none after: the cancel step covered and passing"
        )

    # --- 4. flatten once: the venue must actually be asked, and must act ----------------------
    status, first = api("POST", f"/api/v1/runs/{run_id}/flatten")
    dump("first flatten", {"http": status, "body": first})
    requested = (first or {}).get("close_requests") or []
    if not requested:
        FAILURES.append(
            f"the first flatten asked the venue for no close at all: HTTP {status} {first}"
        )
        # The wait below is skipped, and skipping it silently would hand the run coverage it never
        # looked at: no close was asked for, so there is no change that could be waited for.
        NOT_COVERED.append(
            "the position change after a close -- the first flatten requested no close, so there was no change left to wait for"
        )
    else:
        moved = wait_for(
            "the venue position changed because of this close request",
            lambda: position_qty(venue(SYMBOL)) != venue_after_stop,
            120,
        )
        dump("venue side (after the first close)", venue(SYMBOL))
        if not moved:
            FAILURES.append("the venue position did not change within 120s after the first flatten")
        else:
            log("the venue position changed because of this close request: covered and passing")

    # --- 5. flatten again: nothing new may be asked for ------------------------------------------
    status, second = api("POST", f"/api/v1/runs/{run_id}/flatten")
    dump("second flatten", {"http": status, "body": second})
    again = (second or {}).get("close_requests") or []
    if again:
        FAILURES.append(f"the second flatten asked for a close again: {again}")
    elif not requested:
        # Nothing to compare against: if the first press asked for no close, the second cannot ask again.
        # Recording that as a pass would be the false green this job exists to catch.
        NOT_COVERED.append(
            "the repeat close -- the first flatten asked for no close, so the second one asking for nothing follows from the same premise and is not a pass"
        )
    else:
        log("the second flatten asked for no further close: covered and passing")
    if not (second or {}).get("refused"):
        NOT_COVERED.append(
            "the second flatten gave no explanation (refused is empty) -- an empty response that looks successful has no business reaching the owner's phone"
        )
    dump("venue side (after the second close)", venue(SYMBOL))
    dump("this run's final orders", run_orders(run_id))

    _finish(run_id)
    return _verdict()


def _fresh_bars() -> dict[str, Any] | None:
    """Read the store the strategy actually reads, not the HTTP door that is known-broken.

    The first version of this probe asked ``GET /api/v1/candles``. Against a deployment with a broker
    configured the route is allowed to answer only from a live source (F-9's rule: a dead source must
    not be dressed up as "no candles"), and the live source cannot answer at all — the real run's log
    quoted the SDK directly: ``get_stock_bars() got an unexpected keyword argument
    'symbol_or_symbols'``, on the stock client, for a symbol that is not stock. That 503 was the
    route telling the truth (see F-9); it was never evidence that bars were missing.

    So the check goes to the table itself — the one Greta serves strategies from
    (``greta_service.py:225``) and the one the service's own liveness refresh fills
    (``liveness.py:78-94``). If the refresh is not landing rows, this says so; nothing outside the
    service is asked to fill them in.
    """
    sql = (
        "select count(*), coalesce(extract(epoch from now() - max(timestamp)), -1) "
        "from bars where symbol = :'sym' and timeframe = :'tf'"
    )
    try:
        proc = subprocess.run(
            # The statement goes in on stdin, not via -c: psql does not interpolate the :'name'
            # variables in a -c command, so -c sends `:'sym'` to the server verbatim and the server
            # answers `syntax error at or near ":"`. Measured in run 46524964012 and reproduced
            # against a local Postgres: -c fails, stdin returns the row.
            ["psql", "-At", "-F", "|", "-v", f"sym={SYMBOL}", "-v", f"tf={TIMEFRAME}"],
            input=sql,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001 - a missing client must be reported, not disguised as "no bars"
        log(f'bar store read unavailable (this is not "no bars"): {exc}')
        return None
    if proc.returncode != 0:
        log(f'bar store read failed (this is not "no bars"): {proc.stderr.strip()[:160]}')
        return None

    try:
        count_raw, age_raw = proc.stdout.strip().split("|")
        count, age = int(count_raw), float(age_raw)
    except ValueError:
        log(
            f'bar store returned something unreadable (this is not "no bars"): {proc.stdout.strip()[:160]!r}'
        )
        return None

    if count == 0:
        # An empty store has no age to report; printing -1s would read like a bar from the future.
        log(f"bar store: not one bar for {SYMBOL}/{TIMEFRAME}")
        return None
    log(f"bar store: {count} bars, the newest one {age:.0f}s old")
    if count < 2 or age > FRESH_SECONDS:
        return None
    return {"store_rows": count, "newest_age_seconds": round(age)}


def _finish(run_id: str) -> None:
    """Stop this run and nothing else — never the account-wide cleanup (D-13)."""
    status, _payload = api("POST", f"/api/v1/runs/{run_id}/stop")
    log(f"wrap-up: this run's stop -> HTTP {status} (no account-wide cleanup was called)")


def _verdict() -> int:
    log("=" * 72)
    # Both lists always print. A real failure used to return before the not-covered list was ever shown,
    # so a press with one red line and three unevaluable checks read as "one problem" — the reader had no
    # way to learn which checks never had a precondition to stand on. The exit code still follows failures.
    for line in VENUE_REJECTS:
        log(f"venue rejection: {line}")
    for line in FAILURES:
        log(f"REAL FAILURE: {line}")
    for line in NOT_COVERED:
        log(f"NOT COVERED: {line}")
    if FAILURES:
        log(f"VERDICT: {len(FAILURES)} REAL FAILURE, plus {len(NOT_COVERED)} NOT COVERED")
        return 1
    if NOT_COVERED:
        log("VERDICT: PATH NOT COVERED -- this is not a pass")
        # Non-zero, and a different code from a real failure. This job's only product is a verdict, and
        # PATH NOT COVERED is not a verdict about the system: exiting 0 would report a conclusion the press
        # never reached, and put a green badge beside a line that says it is not a pass. A daily press
        # that cannot reach the venue must look like what it is.
        return 2
    log("VERDICT: all four checks covered and passing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
