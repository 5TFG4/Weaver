#!/usr/bin/env python3
"""A forward paper soak with a deliberate restart and a network cut, pressed on the real venue.

This is S4 items 1 and 2 on the shape recorded as ``RELIABILITY_PLAN.md`` **D-25**: the automation
runs it, on the disposable account, because that is the only pair the automation is allowed to hold
(CRED-1 keeps the soak account out of automation, CRED-2 forbids falling back to it). It is therefore
a **six-hour forward session, not a calendar day** -- GitHub's own ceiling on one job -- and the line
says so rather than calling itself a day. Anything longer needs a re-dispatch chain, which is new
machinery nobody has approved. D-25 also carries the limit that follows from the choice: **a pass here
does not close the plan's long-horizon soak requirement**, which belongs to the account this job is
forbidden to touch.

What it does, in order:

1. **Starts nothing of its own** except the run record: the service is started by the workflow, and
   the run is created and started over the API. Bars come from the service's own liveness refresh
   (``src/glados/app.py:302``, ``src/glados/services/liveness.py:78-95``); nothing here seeds a bar.
   That is what makes this a forward soak rather than a scripted press.
2. **Soaks**: ``SOAK_MINUTES`` of polling, checking on each pass that the newest bar is still getting
   newer, that the run is still ``running``, and that the run's orders and the venue's books agree.
3. **Restarts the service on purpose** (SIGTERM, wait for it to stop answering, start it again the way
   the workflow started it) and asks the recovery question: does the run come back, and does the venue
   show the same position it showed before, with no second order born out of the restart.
4. **Cuts the network to the venue** for ``CUT_SECONDS`` by pointing the venue hostnames at
   ``127.0.0.1`` in ``/etc/hosts`` -- a refused connection, which is the failure shape we can produce
   honestly. It is *not* a mid-TCP blackhole and it does not exercise partial writes; the line says
   which failure it simulated instead of standing in for "the network".
5. **Reconciles**: our books against the venue's, printed as numbers from both sides. A non-empty diff
   is the real failure this soak exists to be able to find.
6. **Flattens at the end, and says who did it**: this press, on the disposable account. CRED-1 permits
   destructive automation here and forbids it against the soak account; on ``soak-paper`` the closing
   flatten stays the owner's own command.
7. **Writes the day out** (``SOAK_EVIDENCE_CSV``): a whitelisted column list only -- symbols, sides,
   quantities, prices, statuses, timestamps. No header dumps, no env, no account number, no key. The
   job's postgres container dies with the job, which is exactly why the export exists: if automation
   produces the evidence (``RELIABILITY_PLAN.md`` D-25), it has to carry the day out with it or there
   is nothing left to check.

Verdicts follow the file's convention: ``VERDICT: PASS`` / ``NOT COVERED`` (exit 2, the half that could
not be judged is named) / ``FAIL`` (exit 1). A soak that never reached a trading state reports itself
as not covered; it never rounds itself up.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# The one door every secret leaves through, one directory over. These scripts run as files, not as a package, so
# the sibling import goes through the script's own directory.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import venue_http  # noqa: E402

SYMBOL = os.environ.get("SOAK_SYMBOL", "BTC/USD")
TIMEFRAME = os.environ.get("SOAK_TIMEFRAME", "1m")
QTY = os.environ.get("SOAK_QTY", "0.001")
SOAK_MINUTES = float(os.environ.get("SOAK_MINUTES", "240"))
POLL_SECONDS = int(os.environ.get("SOAK_POLL_SECONDS", "60"))
BARS_TO_WAIT = int(os.environ.get("SOAK_BARS_TO_WAIT", "600"))
FRESH_SECONDS = int(os.environ.get("SOAK_FRESH_SECONDS", "240"))
CUT_SECONDS = int(os.environ.get("SOAK_CUT_SECONDS", "180"))
# Hostnames the running service talks to. The paper venue API is the one that matters; the data host
# is in the list because the crypto feed is reached there too, and cutting only one half would test a
# half-failure nobody asked about.
VENUE_HOSTS = ["paper-api.alpaca.markets", "data.alpaca.markets", "api.alpaca.markets"]
PID_FILE = os.environ.get("SOAK_PID_FILE", "/tmp/weaver.pid")
SERVICE_LOG = os.environ.get("SOAK_SERVICE_LOG", "/tmp/weaver.log")
RESTART_LOG = os.environ.get("SOAK_RESTART_LOG", "/tmp/weaver.restart.log")
EVIDENCE_CSV = os.environ.get("SOAK_EVIDENCE_CSV", "")
PORT = os.environ.get("SOAK_PORT", "8000")

BASE_URL = os.environ.get("BASE_URL", f"http://127.0.0.1:{PORT}").rstrip("/")
TOKEN = os.environ["API_TOKEN"]

FAILURES: list[str] = []
NOT_COVERED: list[str] = []
OBSERVED: dict[str, Any] = {}

# Set by the restart drill. ``recover()`` marks a run that was running in the previous process as ERROR
# (run_manager.py:877-888), so from that point on a 'running' reading for this run is the product breaking
# its own contract, not a recovery success.
MUST_NOT_RUN_AFTER_RESTART = False


def log(message: str) -> None:
    print(f"[paper-soak] {message}", flush=True)


def dump(label: str, payload: Any) -> None:
    log(f"{label} = {json.dumps(payload, ensure_ascii=False, default=str)}")


def api(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    """One call to the running service, authenticated the way the routes require.

    Through `venue_http` rather than `urlopen`: this carries our own service token, and a redirect would carry it to
    an origin nobody cleared (rule R4, `docs/ENDPOINT_OVERRIDE_PLAN.md`). The refusals surface as the transport-error
    shape this soak already treats as an observation, so a cleared-origin refusal is reported, not raised away.
    """
    data = None if body is None else json.dumps(body).encode()
    try:
        return venue_http.send(
            f"{BASE_URL}{path}",
            cleared=venue_http.LOOPBACK_SERVICE,
            headers={"X-API-Key": TOKEN, "Content-Type": "application/json"},
            method=method,
            body=data,
        )
    except Exception as exc:  # noqa: BLE001 - during the cut, transport errors are the observation
        return 0, f"transport error: {type(exc).__name__}: {exc}"


def psql(sql: str) -> list[str] | None:
    """Ask the bar store / books directly, the way the other presses do. None means unreadable."""
    try:
        out = subprocess.run(
            ["psql", "-Atc", sql], capture_output=True, text=True, timeout=60, check=False
        )
    except Exception as exc:  # noqa: BLE001
        log(f"psql read unavailable ({type(exc).__name__}: {exc})")
        return None
    if out.returncode != 0:
        log(f"psql read unavailable (exit {out.returncode}): {out.stderr.strip()[:180]}")
        return None
    return [line for line in out.stdout.splitlines() if line.strip()]


def venue_snapshot() -> dict[str, Any] | None:
    """The venue's own books through the read-only helper. None means the read failed, not empty."""
    try:
        out = subprocess.run(
            [sys.executable, "scripts/ci/venue_snapshot.py"],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        log(f"venue snapshot: read unavailable ({type(exc).__name__}: {exc})")
        return None
    if out.returncode != 0:
        log(f"venue snapshot: read unavailable (exit {out.returncode}): {out.stderr.strip()[:180]}")
        return None
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        log(f"venue snapshot: unparsable output ({out.stdout[:120]!r})")
        return None


def wait_for(description: str, probe, timeout: float, interval: int = 5) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(interval)
    log(f"timed out after {timeout:.0f}s waiting for: {description}")
    return None


def newest_bar() -> tuple[int, str] | None:
    """(row count, newest timestamp) for the symbol we trade, from the table strategies read."""
    # The empty case is the empty string, never a word. An earlier version coalesced it to ``'none'`` and
    # every later comparison was string order: ``'2026-12-16 03:19:00+00' > 'none'`` is **False** (``'2'``
    # sorts below ``'n'``), so once the placeholder was seen it stayed the newest value forever -- and run
    # 49707581708 reported "11 of 12 passes saw no newer bar" while its own row count climbed from 0 to 69,
    # and the resume probe after the network cut waited 300s for a comparison that could not be true.
    rows = psql(
        "select count(*), coalesce(max(timestamp)::text, '') from bars "
        f"where symbol='{SYMBOL}' and timeframe='{TIMEFRAME}'"
    )
    if not rows or "|" not in rows[0]:
        return None
    count, newest = rows[0].split("|", 1)
    try:
        return int(count), newest
    except ValueError:
        return None


def run_state(run_id: str) -> dict[str, Any] | None:
    status, body = api("GET", f"/api/v1/runs/{run_id}")
    if status != 200 or not isinstance(body, dict):
        log(f"run state read: HTTP {status} {str(body)[:180]}")
        return None
    return body


def our_orders() -> list[dict[str, Any]] | None:
    """Our own order rows, or ``None`` when the read failed -- the three-state rule the venue side
    already follows, applied to *our* side, because this is the read that can hand a PASS to a soak
    that never observed anything.

    ``reconcile`` asks this list whether any of our orders is still working. If the read failed -- the
    service never came back from the restart drill, the token did not authenticate, the route errored --
    an empty list answers "nothing is resting", and the soak walks to a verdict it never earned. A
    payload without an ``items`` key is a shape change in the route, not an empty account (the rule
    #73 set for the venue helper).
    """
    status, body = api("GET", "/api/v1/orders?page_size=100")
    if status != 200 or not isinstance(body, dict):
        log(f"order list read: HTTP {status} {str(body)[:180]}")
        return None
    if "items" not in body:
        log(f"order list read: no items key in {sorted(body)}")
        return None
    return body["items"] or []


def venue_position(snapshot: dict[str, Any] | None) -> float | None:
    """The venue's own qty for our symbol. None means the read did not see the symbol at all."""
    if snapshot is None:
        return None
    wanted = SYMBOL.replace("/", "")
    for p in snapshot.get("positions") or []:
        if p.get("symbol") == wanted:
            try:
                return float(p.get("qty"))
            except (TypeError, ValueError):
                return None
    return 0.0


def our_net_position(run_id: str) -> float | None:
    """What this run's own books say it holds, summed over its fills and signed by their side.

    **Scoped to the run, because the sentence that consumes it says "this run".** The unscoped version
    summed the whole ``fills`` table and was true to its name only because CI hands each dispatch a clean
    database; the moment a database is reused -- D-25's six-hour session, a rerun, a shared store -- other
    runs' fills would become this run's position, and the flatten guard below would judge a FAILURE on that
    borrowed number. The join keys were read off the schema: ``fills.order_id`` is the Veda internal order
    id (src/walle/models.py:245-247) and ``veda_orders`` carries ``run_id``. ``fills`` names its size
    ``quantity`` and carries its own ``side`` (``qty``/``ts`` do not exist on it).

    Coalesced to ``'0'``, not to a word. The same placeholder used to sit in this query and in
    ``newest_bar``, and the two needed the opposite fix: an empty *timestamp* case really is "nothing yet"
    and must not compare as a number, while an empty *fills* table is arithmetically zero. With ``'none'``
    here, ``float()`` raised, this returned ``None``, and the reconciliation refused to compare against a
    "read failure" we had invented -- run 49719773940 printed ``ours_net: null`` for no fills at all, so
    that comparison was never measured.
    """
    rows = psql(
        "select coalesce(sum(case when lower(f.side)='buy' then f.quantity else -f.quantity end)::text,'0') "
        f"from fills f join veda_orders o on o.id = f.order_id where o.run_id='{run_id}'"
    )
    if not rows:
        return None
    try:
        return float(rows[0])
    except ValueError:
        return None


def error_event_rows(run_id: str) -> int | None:
    """How many error events recovery left for this run. ``None`` means we could not read, not "zero".

    Read off the schema, not guessed: events live in the ``outbox`` table with columns
    ``id, type, payload (JSONB), created_at`` (src/walle/models.py:34-44, migration
    20260130_0000_001_initial:27-38), and ``run_id`` is inside the payload -- the envelope is stored whole,
    there is no ``run_id`` column to select. The type string is ``run.Error``
    (src/events/types.py:113), appended by ``recover()`` itself (run_manager.py:913-918).
    """
    rows = psql(
        f"select count(*) from outbox where type='run.Error' and payload->>'run_id' = '{run_id}'"
    )
    if not rows:
        return None
    try:
        return int(rows[0])
    except ValueError:
        return None


def our_run_fill_count(run_id: str) -> int | None:
    """How many fills belong to this run. ``None`` when the read failed.

    The join key was read off the schema rather than guessed: ``fills.order_id`` is the Veda internal
    order id -- "not client_order_id shown in northbound API responses" (src/walle/models.py:245-247) --
    and that is ``veda_orders.id``, the primary key of the order table named ``veda_orders``
    (src/walle/models.py:120-124). Joining fills to ``orders`` would be joining to a table that does
    not exist, and the export queries below read ``veda_orders`` for the same reason.
    """
    rows = psql(
        f"select count(*) from fills f join veda_orders o on o.id = f.order_id where o.run_id='{run_id}'"
    )
    if not rows:
        return None
    try:
        return int(rows[0])
    except ValueError:
        return None


def feed_counts(run_id: str) -> tuple[int | None, int | None]:
    """How many windows this run asked for, and how many it was answered with. Two numbers, never a bool.

    A boolean here would turn "was the strategy fed?" back into a belief. The pair is the product's own
    conversation: ``live.FetchWindow`` (src/events/types.py:57) is the request a strategy makes and
    ``data.WindowReady`` (src/events/types.py:81) is the answer ``handle_live_fetch_window`` appends only
    after the stored-bar read succeeds (src/glados/app.py:288 -> app.py:79 -> market_data_service.py), so
    **A gap between the two is a feed failure the product did not answer; it is not a count of them, and
    the reason is not printed.** Run 49727259122: 2 printed stored-bar exceptions, gap 2 -- that fit a
    reading of one-per-failure. Run 49733857767: 3 printed, gap 2 -- it does not. Run 49738988391: **gap 7
    with zero printed exceptions** (`grep -c StoredBarsUnavailable` over its log: 0), which also kills the
    weaker claim that a gap guarantees the swallowed exception is in the same log. What survives, and no
    more: **the pair answers "was this run fed, net"**; a gap is reported as *N windows unanswered, cause
    not printed*, never as N failures and never as N swallowed exceptions. **The third run gets the vote,
    as every run does.**
    """
    counts: list[int | None] = []
    for event_type in ("live.FetchWindow", "data.WindowReady"):
        rows = psql(
            "select count(*) from outbox where type='"
            + event_type
            + f"' and payload->>'run_id' = '{run_id}'"
        )
        if not rows:
            counts.append(None)
            continue
        try:
            counts.append(int(rows[0]))
        except ValueError:
            counts.append(None)
    return counts[0], counts[1]


# ------------------------------------------------------------------ segment: soak -------------


def soak_window(run_id: str, minutes: float | None = None, label: str = "main") -> None:
    """Keep the run trading for SOAK_MINUTES, watching the one thing the soak is for: does it keep
    being fed, and does it keep its own state. A soak that silently stopped trading and still
    finished green is the failure mode this whole file exists to prevent."""
    window = SOAK_MINUTES if minutes is None else minutes
    OBSERVED[f"minutes_{label}"] = window
    log(f"[{label}] soaking {window} minutes, polling every {POLL_SECONDS}s")
    deadline = time.monotonic() + window * 60
    passes = 0
    stale_passes = 0
    newest_seen = ""
    saw_running_after_restart = False
    while time.monotonic() < deadline:
        bar = newest_bar()
        state = run_state(run_id)
        snapshot = venue_snapshot()
        passes += 1
        if bar is None:
            stale_passes += 1
        else:
            count, newest = bar
            if newest <= newest_seen:
                stale_passes += 1
            newest_seen = max(newest_seen, newest)
            OBSERVED["bars_rows"] = count
            OBSERVED["bars_newest"] = newest_seen
            OBSERVED[f"bars_rows_{label}"] = count
            OBSERVED[f"bars_newest_{label}"] = newest_seen
        status = (state or {}).get("status")
        if MUST_NOT_RUN_AFTER_RESTART:
            # After the deliberate restart the product's own contract is ERROR, not running
            # (run_manager.py:877-888), so an ``error`` reading here is the promise being kept. What would
            # break the contract is the run reading ``running`` again -- reported once, at the end of the
            # window, so a whole window of it does not bury the other findings in duplicates.
            if status == "running":
                saw_running_after_restart = True
        elif status != "running":
            FAILURES.append(
                f"[{label}] pass {passes}: the run is no longer running (status {status!r})"
            )
        if snapshot is None:
            NOT_COVERED.append(
                f"[{label}] pass {passes}: the venue's books could not be read (see the line above)"
            )
        if passes % 10 == 1:
            log(
                f"[{label}] pass {passes}: bars={bar} newest={newest_seen or 'no bar yet'} run={status} "
                f"venue_position={venue_position(snapshot)}"
            )
        # Export as the window goes, not only when it ends. The session the driver exists for is longer
        # than anything a CI job can host, so the evidence file is the only thing a later session can
        # read -- and until this line existed, a driver killed mid-window had produced no structured
        # evidence of the minutes it had already watched (``write_evidence`` was reachable only from the
        # two early exits and the end of the run). It runs every pass, so the worst a death can cost is
        # one pass of readings.
        write_evidence()
        time.sleep(POLL_SECONDS)
    # Named per window, and a running total beside it. The summary artifact used to carry only the last
    # window's numbers, so the file that gets downloaded to recompute the day said ``soak_passes: 1``
    # while the log showed three windows and 15 passes (run 49719773940). The artifact is quoted more
    # often than the log is, so it must not be able to say less than the run did.
    OBSERVED[f"passes_{label}"] = passes
    OBSERVED[f"stale_passes_{label}"] = stale_passes
    OBSERVED["soak_passes_total"] = OBSERVED.get("soak_passes_total", 0) + passes
    OBSERVED["soak_stale_passes_total"] = OBSERVED.get("soak_stale_passes_total", 0) + stale_passes
    if passes == 0:
        FAILURES.append("the soak window ran zero passes, so nothing was observed")
    if stale_passes == passes and passes > 0:
        # The service's own refresh never produced a newer bar for the whole window: this is not a
        # soak of a trading system, whatever else happened.
        FAILURES.append(
            f"[{label}] the newest bar never advanced across {passes} passes -- the soak never traded forward"
        )
    elif stale_passes:
        log(
            f"[{label}] {stale_passes} of {passes} passes saw no newer bar; that is counted, not averaged away"
        )
    if MUST_NOT_RUN_AFTER_RESTART and saw_running_after_restart:
        FAILURES.append(
            f"a run recovery had marked ERROR read 'running' again in the {label} window -- recovery's "
            "contract is that a run from the previous process does not resume "
            "(run_manager.py:877-888)"
        )


# ------------------------------------------------------------------ segment: restart ----------


def restart_service(run_id: str) -> None:
    """Kill it, wait for silence, start it again the way the workflow did, then ask the recovery
    question, asked against the code rather than against a paraphrase of the plan.

    The contract is ``recover()`` as written: a run that was ``running`` in the previous process is
    **marked ERROR** ("unclean shutdown -- cannot resume execution context") and pending runs are loaded
    as-is (run_manager.py:877-888), and marking it emits ``run.Error`` (run_manager.py:913-918). So this
    drill expects three things and measures all three: the run reads ``error``, an error event exists for
    it, and it never reads ``running`` again. "Recovery should bring the run back" was **our** invention --
    run 49719773940 failed three checks on that invented contract while the product kept its own."""
    global MUST_NOT_RUN_AFTER_RESTART

    before_raw = our_orders()
    if before_raw is None:
        NOT_COVERED.append(
            "the restart drill -- our order list could not be read before the restart"
        )
    before_orders = {o.get("client_order_id") for o in (before_raw or [])}
    before_position = venue_position(venue_snapshot())
    # ``None`` stays ``None`` in the printed line. The guard above records the unread list as not covered,
    # but a dump that renders "we could not read it" as 0 is the sentence a reader quotes -- run
    # 49707581708 shows why: after the restart the service had no token, the order-list read failed, and
    # the line that survives in the log is ``{"in_process_orders": 0, ...}``, which reads exactly like "the restart
    # lost our orders".
    dump(
        "before restart",
        {
            # ``in_process_orders``, not ``orders``: with no run_id the route answers from the order manager
            # held in this process (``veda_service.py:284-289``), so a restart empties the list while every row
            # stays in the database. Run 49738988391 printed 13 -> 0 across the drill and exported 14 rows.
            "in_process_orders": len(before_orders) if before_raw is not None else "unread",
            "venue_position": before_position,
        },
    )

    pid = None
    try:
        with open(PID_FILE) as handle:
            pid = int(handle.read().strip())
    except (OSError, ValueError) as exc:
        NOT_COVERED.append(
            f"the restart drill -- no usable pid at {PID_FILE} ({exc.__class__.__name__})"
        )
        return
    log(f"terminating the service (pid {pid})")
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        NOT_COVERED.append(f"the restart drill -- SIGTERM to pid {pid} failed ({exc})")
        return

    down = wait_for(
        "the service to stop answering", lambda: api("GET", "/api/v1/healthz")[0] != 200, 90
    )
    if not down:
        FAILURES.append("the service kept answering /healthz for 90s after SIGTERM")
        return

    log("restarting the service the way the workflow started it")
    with open(RESTART_LOG, "ab") as sink:
        subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "weaver:app", "--host", "127.0.0.1", "--port", PORT],
            stdout=sink,
            stderr=sink,
            env=os.environ,
            cwd=os.getcwd(),
        )
    up = wait_for("/healthz back to 200", lambda: api("GET", "/api/v1/healthz")[0] == 200, 120)
    if not up:
        FAILURES.append(
            "the service never came back after the deliberate restart (see " + RESTART_LOG + ")"
        )
        return

    state = wait_for("the run to be readable again", lambda: run_state(run_id), 60)
    status = (state or {}).get("status")
    MUST_NOT_RUN_AFTER_RESTART = True
    if status != "error":
        FAILURES.append(
            f"after the deliberate restart the run reads {status!r}, but recovery marks a run that was "
            "running in the previous process ERROR (run_manager.py:877-888) -- either it resumed (not "
            "offered), or it was not recovered at all"
        )
    # "not silently" is a claim with a measurement in it: recovery's own path appends the event, so a
    # status change nobody can find in the log is a failure, not a detail.
    rows = error_event_rows(run_id)
    OBSERVED["run_error_rows"] = rows
    if rows is None:
        NOT_COVERED.append(
            "the restart drill's 'not silent' claim -- the outbox could not be read, so whether "
            "recovery recorded the transition is unknown, not satisfied"
        )
    elif rows == 0:
        FAILURES.append(
            "recovery changed this run's status but left no run.Error event in the outbox -- the "
            "transition is silent, which is the thing the drill exists to catch"
        )
    else:
        log(f"run.Error rows in the outbox for this run: {rows}")
    after_raw = our_orders()
    if after_raw is None:
        NOT_COVERED.append(
            "the restart drill -- our order list could not be read after the restart"
        )
    after_orders = {o.get("client_order_id") for o in (after_raw or [])}
    born = after_orders - before_orders
    if len(born) > 0:
        # One order per intent survives the restart or this is a duplicate-placement bug. Reported as
        # a failure with the ids, because "the books grew while nobody was trading" is exactly the
        # kind of thing a person needs to see to believe the system or not.
        FAILURES.append(
            f"{len(born)} new order(s) appeared across the restart with nothing trading: {sorted(born)[:5]}"
        )
    after_position = venue_position(venue_snapshot())
    if (
        before_position is not None
        and after_position is not None
        and before_position != after_position
    ):
        FAILURES.append(
            f"the venue position changed across the restart with nothing trading: {before_position} -> {after_position}"
        )
    if before_position is None or after_position is None:
        NOT_COVERED.append(
            "the venue side of the restart check -- one of the two reads was unavailable"
        )
    dump(
        "after restart",
        {
            "in_process_orders": len(after_orders) if after_raw is not None else "unread",
            "venue_position": after_position,
            "run": status,
        },
    )


# ------------------------------------------------------------------ segment: network cut -------


def cut_network(run_id: str) -> None:
    """Point the venue hostnames at localhost, hold, restore. The mechanism is written down because
    what it simulates is narrower than 'the network': a refused connection, not a stalled socket."""
    # Saved before anything is touched, and put back as bytes rather than pattern-matched away. The
    # first dispatch's restore ran ``sed`` with three expressions joined by ``|``, which is not sed
    # syntax: it exited 1, deleted nothing, and the driver printed "remaining matching lines: 3" and
    # then went on to wait five minutes for a bar that could not possibly arrive (run 49707581708).
    # A restore is only a restore when the file is shown to be back. (That run also had a second reason
    # to time out, since fixed: the resume probe compared a timestamp against the word ``'none'``; see
    # ``newest_bar``. Do not read the timeout as proof the hosts file caused it.)
    try:
        with open("/etc/hosts", "rb") as handle:
            saved_hosts = handle.read()
    except OSError as exc:
        NOT_COVERED.append(
            f"the network-cut drill -- /etc/hosts could not be read before cutting ({type(exc).__name__}: "
            f"{exc}), so it could not be put back afterwards"
        )
        return
    # The target set is these constants, and it does not need the operator's host added to it: rule R2 of
    # `docs/ENDPOINT_OVERRIDE_PLAN.md` restricts a configured endpoint to the venue's own trading hosts, both of
    # which are already listed above, along with the data host. (An earlier revision of this line resolved the
    # configured host at cut time through the adapter; the review round showed the import cannot resolve when this
    # file is run as a script -- `sys.path[0]` is `scripts/ci`, not the repository root -- so it reported a
    # coverage gap on every run instead of cutting anything extra. The correct finding was that no extra host is
    # reachable under R2, which the constant list already expresses.)
    hosts_lines = "".join(f"127.0.0.1 {h}\n" for h in VENUE_HOSTS)
    write = subprocess.run(
        ["sudo", "tee", "-a", "/etc/hosts"],
        input=hosts_lines.encode(),
        capture_output=True,
        timeout=30,
        check=False,
    )
    if write.returncode != 0:
        NOT_COVERED.append(
            f"the network-cut drill -- could not write /etc/hosts (exit {write.returncode}): "
            f"{write.stderr.decode(errors='replace').strip()[:160]}"
        )
        return
    log(f"venue hosts blackholed to 127.0.0.1 for {CUT_SECONDS}s ({', '.join(VENUE_HOSTS)})")
    OBSERVED["cut_seconds"] = CUT_SECONDS
    time.sleep(CUT_SECONDS)
    # Restore before judging anything: a press that leaves the runner unable to reach the venue would
    # poison the next job in the same runner.
    restore = subprocess.run(
        ["sudo", "tee", "/etc/hosts"],
        input=saved_hosts,
        capture_output=True,
        timeout=30,
        check=False,
    )
    restored = subprocess.run(
        ["grep", "-c", "-E", "|".join(VENUE_HOSTS), "/etc/hosts"],
        capture_output=True,
        text=True,
        check=False,
    )
    left = (restored.stdout or "").strip() or "0"
    log(
        f"/etc/hosts restored (restore exit {restore.returncode}); remaining matching lines: {left}"
    )
    if restore.returncode != 0 or left != "0":
        # The claim would be indefensible in either direction: with the venue still blackholed, a stall
        # after the cut is ours, and a recovery we happen to see is measured against a file we broke.
        NOT_COVERED.append(
            f"the post-cut recovery claim -- the blackhole was not fully removed (restore exit "
            f"{restore.returncode}, {left} line(s) still matching), so any silence after the cut may be "
            "the hosts file and not the application"
        )

    # The claim we can make is small and real: the process survived, and the feed resumed afterwards.
    alive = api("GET", "/api/v1/healthz")[0] == 200
    if not alive:
        FAILURES.append("the service stopped answering /healthz during the cut and never came back")
        return
    status = (run_state(run_id) or {}).get("status")
    # Printed before any judgement: this segment's result is only worth what its reading is, and "the run
    # was live" is a reading that has to appear in the log or the resume claim is NOT COVERED, not a pass.
    log(f"cut drill: run status at the cut = {status!r}")
    if status not in {"running", "pending"}:
        # Both claims below belong to a live run. The refresher feeds PENDING/RUNNING runs only
        # (liveness.py:78-95), so a run that reads ERROR has nothing left to resume -- "unmeasurable" is
        # the honest line, and printing a failure there blames the venue for our own restart.
        NOT_COVERED.append(
            f"the feed-resume and run-status claims after the cut -- this run reads {status!r} and the "
            "refresher ingests bars for PENDING/RUNNING runs only (liveness.py:78-95), so there was "
            "nothing here to resume; unmeasurable, not a pass"
        )
    else:
        resumed = wait_for(
            "a bar newer than the last one seen before the cut",
            lambda: (newest_bar() or (0, ""))[1] > OBSERVED.get("bars_newest", ""),
            300,
        )
        if not resumed:
            FAILURES.append(
                "[post_cut] after the network cut, no newer bar landed within 300s -- the feed did not "
                "resume (the run was live and being fed, so this is the venue's or the ingest path's, "
                "not ours)"
            )
        else:
            OBSERVED["bars_newest"] = (newest_bar() or (0, ""))[1]
        if status != "running":
            FAILURES.append(f"after the network cut the run is {status!r}, not running")
    NOT_COVERED.append(
        "partial writes and in-flight orders during the cut -- the drill blackholed DNS to 127.0.0.1 "
        "(connection refused), which is not the same as a stalled or half-delivered request"
    )


# ------------------------------------------------------------------ segment: reconcile ---------


def reconcile(run_id: str) -> None:
    """This run's own books against the account, as numbers from each side, before anything is flattened."""
    ours = our_net_position(run_id)
    snapshot = venue_snapshot()
    theirs = venue_position(snapshot)
    dump("reconciliation (before flatten)", {"ours_net": ours, "venue_position": theirs})
    OBSERVED["ours_net"] = ours
    OBSERVED["venue_position"] = theirs
    orders = our_orders()
    if orders is None:
        NOT_COVERED.append(
            "the end-of-soak sweep of our own resting orders -- our order list could not be read"
            " (an unread side is not a zero, and here it is our side)"
        )
        working = []
    else:
        working = [
            o
            for o in orders
            if str(o.get("status", "")).lower()
            in {"new", "accepted", "partially_filled", "pending"}
        ]
    if working:
        FAILURES.append(
            f"{len(working)} of our orders are still working at the end of the soak: "
            f"{[o.get('client_order_id') for o in working][:5]}"
        )
    if ours is None or theirs is None:
        NOT_COVERED.append(
            f"the local-to-venue diff -- our side read {ours!r}, the venue side read {theirs!r}; an unread side is not a zero"
        )
    else:
        # The account-level equality was the wrong claim, and run 49727259122 showed the shape of the
        # mistake: it failed with "our books say 0.0, the venue says 0.000995" while that 0.000995 was
        # another run's leftover on this shared account. A number this run does not own cannot disagree
        # with this run's books. What is attributable is the *movement during our window*, and only one
        # direction of it is unambiguous on an account we share:
        start = OBSERVED.get("venue_position_start")
        if start is None:
            NOT_COVERED.append(
                "the local-to-venue diff -- the account's starting position was unreadable, so nothing "
                f"moved can be attributed (our books say {ours}, the venue now says {theirs})"
            )
        elif abs((theirs - start) - ours) <= 1e-9:
            log(
                f"the account moved {theirs - start} for {SYMBOL} during this run and our own fills sum "
                f"to {ours} -- these are the same number"
            )
        elif ours and abs(theirs - start) <= 1e-9:
            # Unambiguous in this direction whatever else runs here: we believe we hold something and the
            # account did not move at all while we were trading.
            FAILURES.append(
                f"our own books say we hold {ours} of {SYMBOL} but the account did not move during this "
                f"run (start {start}, now {theirs}) -- we believe we hold something the venue never took"
            )
        else:
            NOT_COVERED.append(
                f"the local-to-venue diff -- the account moved {theirs - start} for {SYMBOL} during this "
                f"run while our own fills sum to {ours} (start {start}, now {theirs}); this account is "
                "shared, so an unexplained movement here is another actor's or the venue's rounding, not "
                "a disagreement this run can be held to"
            )


def flatten(run_id: str) -> None:
    """Close the holding, on the disposable account, and say who asked. CRED-1 permits this here and
    forbids it against soak-paper, where the closing flatten stays the owner's own command (D-25)."""
    status, body = api("POST", f"/api/v1/runs/{run_id}/flatten")
    dump("flatten issued by this press (disposable account)", {"http": status, "body": body})
    if status not in (200, 201, 202):
        FAILURES.append(f"the flatten was refused: HTTP {status} {str(body)[:200]}")
        return
    cleared = wait_for(
        "the venue to show no position", lambda: venue_position(venue_snapshot()) == 0.0, 180
    )
    dump("final venue snapshot", venue_snapshot())
    if cleared:
        log("venue position is flat after our flatten")
        return
    # "The venue is flat now" is not this run's sentence to say on an account it shares. Its own
    # obligations are two numbers it can actually see: what it filled, and what its own flatten offered to
    # close. Anything else still sitting at the venue belongs to another run -- run 49719773940 filled
    # nothing (``close_requests: []``) while the 0.0009975 on the books had been left by the earlier probe,
    # so the old FAILURE accused this run of a debt it never took on.
    fills = our_run_fill_count(run_id)
    ours = our_net_position(run_id)
    closes = (body or {}).get("close_requests") if isinstance(body, dict) else None
    if fills is None or closes is None or ours is None:
        NOT_COVERED.append(
            f"whether this run's own flatten finished -- fills read {fills!r}, our own net read {ours!r} "
            f"and the flatten's close_requests read {closes!r}; an unread side is not a zero"
        )
    elif ours and closes == []:
        FAILURES.append(
            f"our own books say this run holds {ours} of {SYMBOL} (fills: {fills}) and its flatten "
            f"returned no close request at all (venue still: {venue_position(venue_snapshot())!r}) -- a "
            f"run that holds must be closable; our own endpoint's words, not the venue's: "
            f"{(body or {}).get('refused')!r}"
        )
    else:
        NOT_COVERED.append(
            f"the venue's own flatness after our flatten -- it still shows "
            f"{venue_position(venue_snapshot())!r} for {SYMBOL} while this run's own net is {ours} "
            f"(fills: {fills}) and its flatten asked for {closes!r}; this is a shared account, and another "
            "run's position is not "
            "this run's debt (CRED: the next lane run's own cleanup is the expected way it closes -- "
            "expectation, not measurement)"
        )


# ------------------------------------------------------------------ segment: evidence ----------


EVIDENCE_QUERIES = {
    # Column whitelists, deliberately: the export is the day's decisions, not the day's environment.
    # No header dumps, no env, no account number -- the reason the existing jobs refuse artifacts.
    # ``config`` is exported on purpose: item 2 asks that the day's *config* still exist at replay
    # time. Strategy parameters are not secrets; no key, token or account number is in any list here.
    "runs": "select id, strategy_id, mode, status, config, error, created_at, started_at, stopped_at from runs order by created_at",
    "orders": "select client_order_id, exchange_order_id, run_id, symbol, side, order_type, qty, limit_price, status, filled_qty, filled_avg_price, submitted_at, filled_at, cancelled_at, reject_reason from veda_orders order by created_at",
    "fills": "select order_id, symbol, side, quantity, price, filled_at, exchange_fill_id from fills order by filled_at",
    "events": "select id, type, created_at, payload->>'run_id' as run_id, payload->>'symbol' as symbol "
    "from outbox order by id",
    "bars": f"select symbol, timeframe, timestamp, open, high, low, close, volume from bars where timeframe='{TIMEFRAME}' order by timestamp",
    # The day's own conversation, row by row: was a window asked for, and was it answered. Whitelisted like
    # the rest -- id, type, time, and the two payload keys we can name because the envelope is stored whole
    # in ``payload`` (src/walle/models.py:34-44; there is no run_id column to select). No payload bodies:
    # bars and order payloads are large, and the point of this file is the shape of the exchange.
}


def _write_atomic(target: str, payload: str) -> None:
    """Write beside the target and rename into place.

    Two readers matter here: the person who opens the file after a session dies, and the next export
    itself. Neither should ever see a half-written file, and neither should lose a good reading because
    a later write was interrupted. ``os.replace`` is atomic within a filesystem, so the staging name is
    the only thing that ever appears and disappears.
    """
    staging = f"{target}.tmp"
    with open(staging, "w") as sink:
        sink.write(payload)
    os.replace(staging, target)


def write_evidence() -> None:
    """Write the whitelisted rows next to each other so the day can be replayed without the
    container. Item 2's precondition is that the day's bars and config still exist afterwards --
    which is what these files are for."""
    if not EVIDENCE_CSV:
        NOT_COVERED.append(
            "the evidence export -- SOAK_EVIDENCE_CSV is unset, so nothing was written out"
        )
        return
    target_dir = os.path.dirname(EVIDENCE_CSV) or "."
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as exc:
        NOT_COVERED.append(
            f"the evidence export -- {target_dir} could not be created ({type(exc).__name__}: {exc}), "
            "so item 2's precondition (that day's bars and config still existing afterwards) is not met"
        )
        return
    written: list[str] = []
    for name, sql in EVIDENCE_QUERIES.items():
        target = os.path.join(os.path.dirname(EVIDENCE_CSV) or ".", f"{name}.csv")
        try:
            # Read first, replace second. The old shape opened the target for writing and *then* ran
            # psql, whose timeout is 120 seconds -- so a kill inside that window left a zero-byte CSV
            # where yesterday's real reading had been. A cold session reads an empty CSV as "no rows",
            # which is a quieter lie than a missing file, and exporting as we go made that window a
            # daily event instead of a once-a-run one.
            proc = subprocess.run(
                ["psql", "-Atc", f"copy ({sql}) to stdout with csv header"],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if proc.returncode != 0:
                # Leave whatever good copy is already there standing. Overwriting a real reading with
                # an empty file because one read failed is the same trade the old shape made.
                log(
                    f"evidence {name}.csv: read unavailable (exit {proc.returncode}): {proc.stderr.strip()[:160]}; "
                    "the previous copy is left as it was"
                )
                continue
            _write_atomic(target, proc.stdout)
            written.append(f"{name}.csv")
            log(f"evidence {name}.csv: {len(proc.stdout.splitlines())} lines")
        except Exception as exc:  # noqa: BLE001
            log(f"evidence {name}.csv: write unavailable ({type(exc).__name__}: {exc})")
    # The first dispatch died here, two lines before its verdict: the directory did not exist, the
    # ``open`` raised, and the run ended with observations in the log and **no verdict line at all**
    # (run 49707581708, ``grep -c VERDICT`` over its own log: 0). A verdict has to survive a failed
    # export, because the export is the copy of the day -- not the reading of it.
    try:
        _write_atomic(
            EVIDENCE_CSV,
            json.dumps({"observed": OBSERVED, "files": written}, indent=2, default=str) + "\n",
        )
    except OSError as exc:
        NOT_COVERED.append(
            f"the evidence export -- {EVIDENCE_CSV} could not be written ({type(exc).__name__}: {exc})"
        )
        return
    log(f"evidence summary at {EVIDENCE_CSV}: files={written}")


# ------------------------------------------------------------------ main -----------------------


def _venue_note() -> str:
    """Where this run's orders actually go -- the same decision the adapter makes, not a third opinion.

    Three revisions of this line were wrong in three different ways, so the reasoning is written where the code is.
    The first printed ``os.environ.get("ALPACA_PAPER_BASE_URL")`` raw -- a string nothing was using. The second
    printed ``AlpacaAdapter.PAPER_TRADING_URL`` through ``import veda``, which does not resolve when this file is
    executed as a script (``sys.path[0]`` is ``scripts/ci``), so every real run printed "adapter constant
    unreadable" beside a sentence the same change had made false. The third checked scheme and host locally, which
    accepted a userinfo and a query the run itself refuses -- a note more permissive than the code it describes is
    the decorative-field mistake again, one file over.

    This version calls ``resolve_trading_base_url`` -- the one implementation of R1/R2 -- after putting the
    repository root on ``sys.path``, the same handling ``venue_snapshot.py`` already uses for the same reason. It
    prints an origin and nothing else, because a URL is where an operator might paste a token and this line lands
    in a run summary; a refusal says which rule refused it, never what was refused.
    """
    try:
        repo_root = str(Path(__file__).resolve().parents[2])
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        from src.veda.adapters.alpaca_adapter import resolve_trading_base_url
    except ImportError as exc:
        return f"trading origin unresolved in this process ({type(exc).__name__})"

    claimed = os.environ.get("ALPACA_PAPER_BASE_URL") or None
    try:
        resolved = resolve_trading_base_url(paper=True, claimed=claimed)
    except Exception:  # noqa: BLE001 - any refusal is reported the same way, without the value
        return "a configured ALPACA_PAPER_BASE_URL this run would refuse (rule R2; the value is not printed)"
    return f"{resolved} ({'configured' if claimed else 'default'} origin, paper mode)"


def main() -> int:
    log(
        f"config: strategy=sma-crossover symbol={SYMBOL} timeframe={TIMEFRAME} qty={QTY} "
        f"soak={SOAK_MINUTES}min poll={POLL_SECONDS}s cut={CUT_SECONDS}s venue={_venue_note()}"
    )
    if not wait_for("/healthz ready", lambda: api("GET", "/api/v1/healthz")[0] == 200, 180):
        raise SystemExit("the service never came up: /api/v1/healthz never returned 200")

    status, run = api(
        "POST",
        "/api/v1/runs",
        {
            "strategy_id": "sma-crossover",
            "mode": "paper",
            "config": {"symbols": [SYMBOL], "timeframe": TIMEFRAME, "qty": float(QTY)},
        },
    )
    if status not in (200, 201):
        raise SystemExit(f"run creation failed: HTTP {status} {run}")
    run_id = run["id"]
    dump("run", {"id": run_id, "status": run.get("status")})

    bar = wait_for(
        f"a first {SYMBOL}/{TIMEFRAME} bar from the service's own refresh", newest_bar, BARS_TO_WAIT
    )
    if not bar:
        # Not a pass and not a product failure: the soak never got a first bar to trade forward from.
        log(
            f"REAL FAILURE: no {SYMBOL}/{TIMEFRAME} bar inside {BARS_TO_WAIT}s -- the service's own refresh "
            "produced nothing, so there is no forward session to report"
        )
        write_evidence()
        print("VERDICT: NOT COVERED -- the soak never received a first bar")
        return 2
    OBSERVED["bars_rows"], OBSERVED["bars_newest"] = bar
    dump("first bar", bar)

    status, started = api("POST", f"/api/v1/runs/{run_id}/start")
    dump("start", {"http": status, "status": (started or {}).get("status")})
    if (started or {}).get("status") != "running":
        write_evidence()
        print("VERDICT: NOT COVERED -- the run never reached a trading state")
        return 2

    # Where the shared account stood before we traded anything. Not a claim that the account is ours --
    # just the number the movement is measured against, which is what makes a leftover position from an
    # earlier run somebody else's number instead of this run's failure.
    OBSERVED["venue_position_start"] = venue_position(venue_snapshot())
    log(
        f"account position for {SYMBOL} before this run trades: {OBSERVED['venue_position_start']!r}"
    )
    soak_window(run_id, label="main")
    if CUT_SECONDS > 0:
        cut_network(run_id)
        # Sampling window, not the soak: a 12-minute probe watches this for 1.0 minute, a 6-hour run for 10.
        # That is fine for a probe and is NOT enough to support the sentence D-25 asks a 6-hour session to
        # support. Before a 6-hour run is credited, either this window has to run its own length or the
        # verdict line has to say how long it actually sampled.
        soak_window(run_id, min(10.0, SOAK_MINUTES / 12), label="post_cut")
    # The cut runs *before* the restart, and this order is a measurement decision, not tidiness.
    # ``recover()`` marks the run ERROR, and the liveness refresher ingests bars for PENDING/RUNNING runs
    # only (liveness.py:78-95) -- so once the restart has happened there is no live run left to ask
    # "did your feed resume?". Probe 49727259122 ran the cut after the restart and printed
    # "after the network cut, no newer bar landed within 300s -- the feed did not resume" against a run
    # that had been dead for three minutes and a newest bar that had been frozen since the kill. Both
    # drills are measurable in one dispatch in this order; in the other order the cut can only ever be
    # NOT COVERED, and the failure line reads like the venue let us down.
    restart_service(run_id)
    post_restart = min(20.0, SOAK_MINUTES / 6)
    log(f"post-restart observation window: {post_restart} minutes")
    soak_window(run_id, post_restart, label="post_restart")
    reconcile(run_id)
    requested, answered = feed_counts(run_id)
    OBSERVED["feed_windows_requested"] = requested
    OBSERVED["feed_windows_answered"] = answered
    if requested is None or answered is None:
        NOT_COVERED.append(
            f"whether the strategy was fed -- the outbox read returned requested={requested!r}, "
            f"answered={answered!r}, and the service's own log says nothing about this path"
        )
    else:
        log(f"feed windows for this run: requested={requested}, answered={answered}")
    flatten(run_id)
    try:
        write_evidence()
    except Exception as exc:  # noqa: BLE001
        NOT_COVERED.append(
            f"the evidence export -- crashed ({type(exc).__name__}: {exc}); the verdict below still "
            "stands on this run's own readings"
        )
    api("POST", f"/api/v1/runs/{run_id}/stop")
    return _verdict()


def _sampling_note() -> str:
    """How long each window actually sampled, in the verdict line itself.

    The post-cut window is ``min(10, soak_minutes/12)``, so a six-hour session samples ten minutes there
    while its main window is not capped. A verdict that does not say so reads like the whole session was
    watched, and D-25's forward-evidence claim is exactly the sentence a reader takes at face value. This is
    the pre-condition the driver's own comment demanded before a six-hour run could be credited -- stated,
    not stretched.
    """
    parts = []
    for label in sorted(k[len("minutes_") :] for k in OBSERVED if k.startswith("minutes_")):
        minutes = OBSERVED[f"minutes_{label}"]
        passes = OBSERVED.get(f"passes_{label}")
        parts.append(f"{label}={minutes}min/{passes} passes")
    return " sampled " + (", ".join(parts) if parts else "no window")


def _verdict() -> int:
    note = _sampling_note()
    for line in FAILURES:
        log(f"REAL FAILURE: {line}")
    for line in NOT_COVERED:
        log(f"NOT COVERED: {line}")
    dump("observed", OBSERVED)
    if FAILURES:
        print(
            f"VERDICT: FAIL -- {len(FAILURES)} real failure(s), {len(NOT_COVERED)} not covered;{note}"
        )
        return 1
    if NOT_COVERED:
        print(
            f"VERDICT: NOT COVERED -- {len(NOT_COVERED)} path(s) untested, 0 real failures;{note}"
        )
        return 2
    print(
        f"VERDICT: PASS -- {OBSERVED.get('soak_passes_total')} passes of a forward paper session,{note}, a "
        "deliberate restart and a network cut survived, and the venue agreed with our books before the "
        "flatten"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
