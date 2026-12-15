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
and no resting order existed to cancel. Both say 链路未覆盖 / 撤单未覆盖 rather than reporting green,
because an absence in one probe is not a fact about the world.

Environment: ``BASE_URL``, ``API_TOKEN``, and the ``ALPACA_PAPER_*`` pair for the venue read-back.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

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
            "券商侧未过滤",
            {
                "过滤用的符号": symbol,
                "未过滤条数": len(items),
                "未过滤符号": [item.get("symbol") for item in items],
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
            # below. 撤单's precondition stays unexplainable unless the order side is printed raw too.
            dump("券商侧未过滤(原始)", unfiltered)
        if proc.returncode != 0:
            log(
                f"venue open-order read unavailable, 撤单检查将记为未覆盖: {proc.stderr.strip()[:160]}"
            )
    except Exception as exc:  # noqa: BLE001 - a missing SDK must not erase the rest of the run
        open_orders = []
        log(f"venue open-order read unavailable, 撤单检查将记为未覆盖: {exc}")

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
    # verdict: run 49464748101 carried code 40310000 ("cost basis must be >= minimal amount of order 10") in the
    # log while the verdict line said only 未覆盖. "The venue refused us" and "there was nothing to evaluate" are
    # two different facts; reading them as one costs the whole point of pressing.
    for o in orders:
        if o.get("status") == "rejected":
            reason = o.get("reject_reason") or {}
            VENUE_REJECTS.append(f"{o.get('id')} code={reason.get('code')} message={reason.get('message')!r}")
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
    log(f"超时 {timeout}s：{description} 没有出现")
    return None


def main() -> int:
    log(
        f"配置: strategy=sma-crossover symbol={SYMBOL} timeframe={TIMEFRAME} qty={QTY} "
        f"fast={FAST_PERIOD} slow={SLOW_PERIOD} 最长等单 {ORDER_WAIT_SECONDS}s"
    )

    health = wait_for("/api/v1/healthz 就绪", lambda: api("GET", "/api/v1/healthz")[0] == 200, 120)
    if not health:
        raise SystemExit("服务没起来：/api/v1/healthz 从未返回 200")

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
        raise SystemExit(f"建运行失败: HTTP {status} {run}")
    run_id = run["id"]
    dump("run", {"id": run_id, "status": run.get("status")})

    # S2's liveness pass (app.py:375-386, liveness.py:78-94) ingests the pairs a waiting or running
    # run needs, every 60s. If that is not producing fresh bars, the honest output is its own real
    # failure — the run is never started and no outside loop is allowed to stand in for it.
    fresh = wait_for(
        f"{SYMBOL}/{TIMEFRAME} 出现足够新鲜的行情",
        lambda: _fresh_bars(),
        BARS_TO_WAIT,
    )
    if not fresh:
        log(
            f"真实失败: 应用自带的行情刷新在 {BARS_TO_WAIT}s 内没有产出 {SYMBOL}/{TIMEFRAME} 的新鲜 bar"
        )
        api("POST", f"/api/v1/runs/{run_id}/stop")
        return 1
    dump("行情存储（应用自己的刷新产出的）", fresh)

    # --- 2. start, and wait for this run's own order to appear ---------------------------------
    # Read the venue before anything of ours exists. While the spelling is still wrong this prints nothing
    # extra; once the trading side asks by the name the venue uses, a holding left by an earlier press
    # becomes visible to the by-symbol read, and "the venue already holds this" would start the press true
    # for a reason unrelated to this run. Leftovers have to be seen, not absorbed -- and not deferred to
    # the owner resetting the account each time.
    dump("券商侧(本运行开始之前)", venue(SYMBOL))

    status, started = api("POST", f"/api/v1/runs/{run_id}/start")
    dump("start", {"http": status, "status": (started or {}).get("status")})

    ordered = wait_for(
        "本运行出现订单",
        lambda: bool(run_orders(run_id)),
        ORDER_WAIT_SECONDS,
    )
    if not ordered:
        NOT_COVERED.append(f"链路未覆盖：{ORDER_WAIT_SECONDS}s 内本运行没有下单（SMA 未出现交叉；合成线的交叉由真行情决定 → 可能是时机，也可能是链路）")
        _finish(run_id)
        return _verdict()

    before = {"orders": run_orders(run_id), "venue": venue(SYMBOL)}
    dump("本运行订单", before["orders"])
    dump("券商侧(下单后)", before["venue"])
    run_filled = filled_total(run_id)
    venue_before = position_qty(before["venue"])

    # --- 3. Stop: this run's holding must survive, and our resting orders must not -----------
    status, stopped = api("POST", f"/api/v1/runs/{run_id}/stop")
    dump("stop", {"http": status, "status": (stopped or {}).get("status")})
    time.sleep(5)

    after = venue(SYMBOL)
    dump("券商侧(Stop 后)", after)
    venue_after_stop = position_qty(after)
    if run_filled <= 0 or venue_before <= 0:
        # Said as it is: nothing to judge. This branch used to print 「仓位保留」 whenever the venue side
        # showed no position -- including when the symbol filter had matched nothing at all, which is the
        # state presses 46552654314 and 46555282845 were actually in. "The holding survived" is a claim
        # about the venue, and it is the very thing D-21 rules on; it may only be made from a holding the
        # read actually saw.
        NOT_COVERED.append(
            f"Stop 不许清仓未覆盖：本运行成交 {run_filled}，券商侧可见仓位 {venue_before}"
            " —— 没有可见持仓可判，这不是「仓位保留」"
        )
    elif venue_after_stop <= 0:
        FAILURES.append(
            f"Stop 平掉了仓位：本运行成交 {run_filled}，券商持仓从 {venue_before} 变成 {venue_after_stop}"
        )
    else:
        log(
            f"Stop 后本运行成交量 {run_filled} / 券商持仓 {venue_before} → {venue_after_stop}："
            "仓位保留（两侧都看得见）"
        )

    resting_before = [o for o in before["venue"]["open_orders"] if o.get("symbol") == SYMBOL]
    resting_after = [o for o in after["open_orders"] if o.get("symbol") == SYMBOL]
    if not resting_before:
        NOT_COVERED.append(
            "撤单未覆盖：Stop 之前该品种本来就没有未成交订单，撤单这一步没有东西可验"
        )
    elif resting_after:
        dump("Stop 后仍挂着的订单", resting_after)
        FAILURES.append(f"Stop 之后仍有 {len(resting_after)} 笔未成交订单挂在该品种上")
    else:
        log("Stop 之前有挂单，Stop 之后清空：撤单覆盖并通过")

    # --- 4. flatten once: the venue must actually be asked, and must act ----------------------
    status, first = api("POST", f"/api/v1/runs/{run_id}/flatten")
    dump("第一次 flatten", {"http": status, "body": first})
    requested = (first or {}).get("close_requests") or []
    if not requested:
        FAILURES.append(f"第一次 flatten 没有向券商请求任何平仓：HTTP {status} {first}")
        # The wait below is skipped, and skipping it silently would hand the run coverage it never
        # looked at: no close was asked for, so there is no change that could be waited for.
        NOT_COVERED.append(
            "平仓后持仓变化未覆盖：第一次 flatten 没有请求任何平仓，就没有可等的变化"
        )
    else:
        moved = wait_for(
            "券商持仓因为这笔平仓请求发生变化",
            lambda: position_qty(venue(SYMBOL)) != venue_after_stop,
            120,
        )
        dump("券商侧(第一次平仓后)", venue(SYMBOL))
        if not moved:
            FAILURES.append("第一次 flatten 之后 120s 内券商持仓没有变化")
        else:
            log("券商持仓因这次平仓请求发生变化：覆盖并通过")

    # --- 5. flatten again: nothing new may be asked for ------------------------------------------
    status, second = api("POST", f"/api/v1/runs/{run_id}/flatten")
    dump("第二次 flatten", {"http": status, "body": second})
    again = (second or {}).get("close_requests") or []
    if again:
        FAILURES.append(f"第二次 flatten 又请求了一次平仓：{again}")
    elif not requested:
        # Nothing to compare against: if the first press asked for no close, the second cannot ask again.
        # Recording that as a pass would be the false green this job exists to catch.
        NOT_COVERED.append(
            "重复平仓未覆盖：第一次 flatten 没有请求任何平仓，第二次「没有再请求」是同一前提的必然结果，不构成通过"
        )
    else:
        log("第二次 flatten 没有再请求任何平仓：覆盖并通过")
    if not (second or {}).get("refused"):
        NOT_COVERED.append(
            "第二次 flatten 没有给出任何说明（refused 为空）：一个看起来成功的空响应不该到业主手机上"
        )
    dump("券商侧(第二次平仓后)", venue(SYMBOL))
    dump("本运行最终订单", run_orders(run_id))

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
        log(f"行情存储读取不可用（这不是没行情）：{exc}")
        return None
    if proc.returncode != 0:
        log(f"行情存储读取失败（这不是没行情）：{proc.stderr.strip()[:160]}")
        return None

    try:
        count_raw, age_raw = proc.stdout.strip().split("|")
        count, age = int(count_raw), float(age_raw)
    except ValueError:
        log(f"行情存储返回读不懂（这不是没行情）：{proc.stdout.strip()[:160]!r}")
        return None

    if count == 0:
        # An empty store has no age to report; printing -1s would read like a bar from the future.
        log(f"行情存储：{SYMBOL}/{TIMEFRAME} 一根都没有")
        return None
    log(f"行情存储：{count} 根，最新一根距今 {age:.0f}s")
    if count < 2 or age > FRESH_SECONDS:
        return None
    return {"store_rows": count, "newest_age_seconds": round(age)}


def _finish(run_id: str) -> None:
    """Stop this run and nothing else — never the account-wide cleanup (D-13)."""
    status, _payload = api("POST", f"/api/v1/runs/{run_id}/stop")
    log(f"收尾：本运行 stop → HTTP {status}（未调用任何全账户清理）")


def _verdict() -> int:
    log("=" * 72)
    # Both lists always print. A real failure used to return before the not-covered list was ever shown,
    # so a press with one red line and three unevaluable checks read as "one problem" — the reader had no
    # way to learn which checks never had a precondition to stand on. The exit code still follows failures.
    # The count, printed without a verdict attached to it. A row count cannot name its own source: >50 means
    # rows beyond what the seed wrote arrived from somewhere, and only in a CI job (fresh database, seed and
    # ingest as the only writers) does "somewhere" narrow to the app itself. Against a long-lived database the
    # same number would mean nothing at all. Read it together with 本次写入 N/50 and the timestamp below.
    # bars the seed wrote, real bars are landing and the flip is a timing question; if it holds exactly 50, they
    # are not, and the next thing to read is the run record's own symbol list. Unconditional -- and _fresh_bars
    # logs "一根都没有" rather than nothing, so an empty store cannot hide behind silence.
    log("收尾时行情存储（只报数与最新时间；根数不证明数据来源）：")
    _fresh_bars()
    for line in VENUE_REJECTS:
        log(f"券商拒单：{line}")
    for line in FAILURES:
        log(f"失败：{line}")
    for line in NOT_COVERED:
        log(f"未覆盖：{line}")
    if FAILURES:
        log(f"结论：真实失败 {len(FAILURES)} 条，另有 {len(NOT_COVERED)} 条未覆盖")
        return 1
    if NOT_COVERED:
        log("结论：链路未覆盖 —— 这不是通过")
        # Non-zero, and a different code from a real failure. This job's only product is a verdict, and
        # 链路未覆盖 is not a verdict about the system: exiting 0 would report a conclusion the press
        # never reached, and put a green badge beside a line that says it is not a pass. A daily press
        # that cannot reach the venue must look like what it is.
        return 2
    log("结论：四条判据全部覆盖且通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
