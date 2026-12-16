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
import urllib.error
import urllib.request
from typing import Any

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


def log(message: str) -> None:
    print(f"[paper-soak] {message}", flush=True)


def dump(label: str, payload: Any) -> None:
    log(f"{label} = {json.dumps(payload, ensure_ascii=False, default=str)}")


def api(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    """One call to the running service, authenticated the way the routes require."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"{BASE_URL}{path}",
        method=method,
        data=data,
        headers={"X-API-Key": TOKEN, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"null")
        except json.decoder.JSONDecodeError:
            return exc.code, raw.decode(errors="replace")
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


def our_net_position() -> float | None:
    """What our books say we hold, summed over the fills and signed by their side.

    The column names were read off the schema rather than guessed: ``fills`` carries its own ``side``
    and calls the size ``quantity`` (``qty``/``ts`` do not exist on it), so no join is needed.
    """
    rows = psql(
        "select coalesce(sum(case when lower(side)='buy' then quantity else -quantity end)::text,'none') from fills"
    )
    if not rows:
        return None
    try:
        return float(rows[0])
    except ValueError:
        return None


# ------------------------------------------------------------------ segment: soak -------------


def soak_window(run_id: str, minutes: float | None = None) -> None:
    """Keep the run trading for SOAK_MINUTES, watching the one thing the soak is for: does it keep
    being fed, and does it keep its own state. A soak that silently stopped trading and still
    finished green is the failure mode this whole file exists to prevent."""
    window = SOAK_MINUTES if minutes is None else minutes
    log(f"soaking {window} minutes, polling every {POLL_SECONDS}s")
    deadline = time.monotonic() + window * 60
    passes = 0
    stale_passes = 0
    newest_seen = ""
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
        status = (state or {}).get("status")
        if status != "running":
            FAILURES.append(f"pass {passes}: the run is no longer running (status {status!r})")
        if snapshot is None:
            NOT_COVERED.append(
                f"pass {passes}: the venue's books could not be read (see the line above)"
            )
        if passes % 10 == 1:
            log(
                f"pass {passes}: bars={bar} newest={newest_seen or 'no bar yet'} run={status} "
                f"venue_position={venue_position(snapshot)}"
            )
        time.sleep(POLL_SECONDS)
    OBSERVED["soak_passes"] = passes
    if passes == 0:
        FAILURES.append("the soak window ran zero passes, so nothing was observed")
    if stale_passes == passes and passes > 0:
        # The service's own refresh never produced a newer bar for the whole window: this is not a
        # soak of a trading system, whatever else happened.
        FAILURES.append(
            f"the newest bar never advanced across {passes} passes -- the soak never traded forward"
        )
    elif stale_passes:
        log(
            f"{stale_passes} of {passes} passes saw no newer bar; that is counted, not averaged away"
        )
    OBSERVED["soak_stale_passes"] = stale_passes


# ------------------------------------------------------------------ segment: restart ----------


def restart_service(run_id: str) -> None:
    """Kill it, wait for silence, start it again the way the workflow did, then ask the recovery
    question. F-11 in the plan is the standing claim under test: ``recover()`` reloads only runs in
    ``running``/``pending``, so a paper run is expected to come back -- and a restart that quietly
    orphaned it is what a forward soak can show and a unit test cannot."""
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
    # the line that survives in the log is ``{"orders": 0, ...}``, which reads exactly like "the restart
    # lost our orders".
    dump(
        "before restart",
        {
            "orders": len(before_orders) if before_raw is not None else "unread",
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
    if status != "running":
        FAILURES.append(
            f"after the deliberate restart the run is {status!r}, not running -- recovery did not bring "
            "it back (plan F-11 claims running/pending runs are reloaded)"
        )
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
            "orders": len(after_orders) if after_raw is not None else "unread",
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
    resumed = wait_for(
        "a bar newer than the last one seen before the cut",
        lambda: (newest_bar() or (0, ""))[1] > OBSERVED.get("bars_newest", ""),
        300,
    )
    if not resumed:
        FAILURES.append(
            "after the network cut, no newer bar landed within 300s -- the feed did not resume"
        )
    else:
        OBSERVED["bars_newest"] = (newest_bar() or (0, ""))[1]
    state = run_state(run_id)
    if (state or {}).get("status") != "running":
        FAILURES.append(
            f"after the network cut the run is {(state or {}).get('status')!r}, not running"
        )
    NOT_COVERED.append(
        "partial writes and in-flight orders during the cut -- the drill blackholed DNS to 127.0.0.1 "
        "(connection refused), which is not the same as a stalled or half-delivered request"
    )


# ------------------------------------------------------------------ segment: reconcile ---------


def reconcile() -> None:
    """Our books against the venue's, as numbers from each side, before anything is flattened."""
    ours = our_net_position()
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
    elif abs(ours - theirs) > 1e-9:
        FAILURES.append(
            f"the local-to-venue diff is not empty: our books say {ours}, the venue says {theirs} "
            f"for {SYMBOL} -- nothing has been flattened yet, so this is a real disagreement"
        )
    else:
        log(f"local and venue agree on the position for {SYMBOL}: {ours}")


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
    if not cleared:
        FAILURES.append("the venue still shows a position 180s after our flatten")
    else:
        log("venue position is flat after our flatten")
    dump("final venue snapshot", venue_snapshot())


# ------------------------------------------------------------------ segment: evidence ----------


EVIDENCE_QUERIES = {
    # Column whitelists, deliberately: the export is the day's decisions, not the day's environment.
    # No header dumps, no env, no account number -- the reason the existing jobs refuse artifacts.
    # ``config`` is exported on purpose: item 2 asks that the day's *config* still exist at replay
    # time. Strategy parameters are not secrets; no key, token or account number is in any list here.
    "runs": "select id, strategy_id, mode, status, config, error, created_at, started_at, stopped_at from runs order by created_at",
    "orders": "select client_order_id, exchange_order_id, run_id, symbol, side, order_type, qty, limit_price, status, filled_qty, filled_avg_price, submitted_at, filled_at, cancelled_at, reject_reason from veda_orders order by created_at",
    "fills": "select order_id, symbol, side, quantity, price, filled_at, exchange_fill_id from fills order by filled_at",
    "bars": f"select symbol, timeframe, timestamp, open, high, low, close, volume from bars where timeframe='{TIMEFRAME}' order by timestamp",
}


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
            with open(target, "w") as sink:
                proc = subprocess.run(
                    ["psql", "-Atc", f"copy ({sql}) to stdout with csv header"],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
                if proc.returncode != 0:
                    sink.write("")
                    log(
                        f"evidence {name}.csv: read unavailable (exit {proc.returncode}): {proc.stderr.strip()[:160]}"
                    )
                    continue
                sink.write(proc.stdout)
            written.append(f"{name}.csv")
            log(f"evidence {name}.csv: {len(proc.stdout.splitlines())} lines")
        except Exception as exc:  # noqa: BLE001
            log(f"evidence {name}.csv: write unavailable ({type(exc).__name__}: {exc})")
    # The first dispatch died here, two lines before its verdict: the directory did not exist, the
    # ``open`` raised, and the run ended with observations in the log and **no verdict line at all**
    # (run 49707581708, ``grep -c VERDICT`` over its own log: 0). A verdict has to survive a failed
    # export, because the export is the copy of the day -- not the reading of it.
    try:
        with open(EVIDENCE_CSV, "w") as sink:
            sink.write(
                json.dumps({"observed": OBSERVED, "files": written}, indent=2, default=str) + "\n"
            )
    except OSError as exc:
        NOT_COVERED.append(
            f"the evidence export -- {EVIDENCE_CSV} could not be written ({type(exc).__name__}: {exc})"
        )
        return
    log(f"evidence summary at {EVIDENCE_CSV}: files={written}")


# ------------------------------------------------------------------ main -----------------------


def main() -> int:
    log(
        f"config: strategy=sma-crossover symbol={SYMBOL} timeframe={TIMEFRAME} qty={QTY} "
        f"soak={SOAK_MINUTES}min poll={POLL_SECONDS}s cut={CUT_SECONDS}s venue={os.environ.get('ALPACA_PAPER_BASE_URL', 'unset')}"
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

    soak_window(run_id)
    restart_service(run_id)
    post_restart = min(20.0, SOAK_MINUTES / 6)
    log(f"post-restart observation window: {post_restart} minutes")
    soak_window(run_id, post_restart)
    if CUT_SECONDS > 0:
        cut_network(run_id)
        # Sampling window, not the soak: a 12-minute probe watches this for 1.0 minute, a 6-hour run for 10.
    # That is fine for a probe and is NOT enough to support the sentence D-25 asks a 6-hour session to
    # support. Before a 6-hour run is credited, either this window has to run its own length or the
    # verdict line has to say how long it actually sampled.
    soak_window(run_id, min(10.0, SOAK_MINUTES / 12))
    reconcile()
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


def _verdict() -> int:
    for line in FAILURES:
        log(f"REAL FAILURE: {line}")
    for line in NOT_COVERED:
        log(f"NOT COVERED: {line}")
    dump("observed", OBSERVED)
    if FAILURES:
        print(f"VERDICT: FAIL -- {len(FAILURES)} real failure(s), {len(NOT_COVERED)} not covered")
        return 1
    if NOT_COVERED:
        print(f"VERDICT: NOT COVERED -- {len(NOT_COVERED)} path(s) untested, 0 real failures")
        return 2
    print(
        f"VERDICT: PASS -- {OBSERVED.get('soak_passes')} passes of a forward paper session, a deliberate "
        "restart and a network cut survived, and the venue agreed with our books before the flatten"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
