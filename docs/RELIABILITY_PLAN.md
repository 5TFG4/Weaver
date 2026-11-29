# Weaver Reliability Plan (2026-11-28)

> Authoritative for the work order (D0…D5, then P2) and the gates below; it **supersedes the
> M15→M16→M17 ordering** in `MILESTONE_PLAN.md`, which stays authoritative for history/counts.
> Budget 644 lines — the value `wc -l` reports at this commit, restated whenever it changes rather
> than quietly exceeded (chain 150→190→200→203→217→236→254→276→299 as defects and stage records were
> verified; →335→366; each increase was paid by deleting stale narrative, never by dropping a `file:line` —
> except the P2-0 record, which adds 31 lines and deletes none on the owner's ruling of 2026-11-29, §5). Adding
> a line still means deleting one, except where the owner has suspended that rule for a stage record: the
> P2-1's two records add **184 lines and remove nothing but this sentence, which it restates in place**
> (`git diff --numstat` 184/2 — the 2 are the two budget lines above, whose chain and rulings are carried
> forward intact — `wc -l` 374→556), on the same instruction given in its task on 2026-11-29, §5. The P2-3/F-34
> record continues it, and its own numbers were wrong twice and are restated here after checking: **89 lines added, 4
> removed, the 4 being this sentence, the one above it, and two §5 lines the substitute reviewer proved false** (a claim
> that this stage touched §5 only, and a consequence about secrets this repo already has) (`wc -l` 559→**644**), same
> instruction again, §5.
> No sibling document.
## 0. Locked Decisions

| # | Decision | Given | Enforced by |
| --- | --- | --- | --- |
| D-1 | **No funded live trading. Ever.** Alpaca **paper** only. | Owner, 2026-11-28 | §P2 gate **G-PAPER** (five layers; intent is not a control) |
| D-2 | Bursts, not velocity (gaps of 267 / 239 / 229 days). Every stage = one sitting, local, no secrets. | `git log` | Gates below |
| D-3 | No Alpaca key at plan time. Everything before P2 is credential-free. | Owner | D4 uses a keyless public source |
| D-4 | Do not quote any Sharpe/return produced before **G-DET**, **G-WINDOW**, **G-COST** and **F-26**'s fill-timing assertion pass — a limit/stop strategy's Sharpe rests on the current bar's `low`/`high`, which G-COST alone does not cover. | F-3/F-4 | — |
| D-9 | Credential layout, two files outside the repo on host-backed storage (`…/anchor/.weaver/`): **`credentials.dev.json`** — both sections on the paper endpoint, so the live-shaped path runs with money structurally unreachable — and **`credentials.prod.json`** — where the owner keeps the real paper and real live pairs, also as his own record. The app never picks a file by name: it reads only the file `WEAVER_CREDENTIALS` names, and with no such variable it runs credless. A live section additionally needs `WEAVER_ALLOW_LIVE=1` in the process environment, **updated 2026-11-29 (P2-3): what exists now is a choke point, not the denylist this row originally assumed — `AlpacaAdapter` refuses to be constructed with `paper=False` unless `WEAVER_ALLOW_LIVE=1` is in the process environment, checked before any client exists. That stops this code path; it is not egress control, and nothing here stops a process that opens its own request with the same keys** — corrected 2026-11-29: P2-3 is where it gets built; until then nothing but a missing environment variable stands between these files and a live request**. **Corollary the owner agreed to the same day: the `live` section of the deployment file stays empty until a real deployment target exists** - D-1 removes any present need for a live key, and Alpaca credentials do not cross environments, so encrypting a secret that is deliberately not there protects nothing. Archiving a live key is the owner's password manager (outside this mount), not this repo's credential files. Owner accepts the residual risk of a long-lived plaintext secret on a mount the agent can read, on his stated threat model that an actor able to edit this file already owns the account. | Owner, 2026-11-29 |
| D-7b | Substitutions named so far, so the next session does not re-litigate who signed what: **D3 stage gate, D4 proposal, D4 diff, D1b proposal, D5 proposal** — all `openai-codex/gpt-6-astra` by owner ruling, after `claude-relay/claude-opus-5-5` failed four calls with no verdict. Each is per-gate; the designated reviewer must be retried and its sign-off re-requested when its route returns. **Route fact, recorded because it changes what the substitutions were worth:** when the route returned on 2026-11-29 (D5 diff), the designated reviewer stated it holds **no record** of the D3 stage checkpoint or the D4 requests — those four failures delivered nothing, so those gates were genuinely carried by the substitute under an owner ruling, not by a reviewer who declined. | Owner, 2026-11-29 |
| D-11 | Both credential files are filled (2026-11-29): dev carries **paper only** (its `live` section deliberately
| D-12 | **Fill visibility (convention, ruled 2026-11-29 in the P2 review).** A simulated fill becomes visible to a strategy — position, marks, equity curve, `orders.Filled` — when the **information used to compute it** is knowable: same tick for a fill priced from the bar's open alone; one tick later for anything that consumed `high`, `low` or `close`. Cash and position deltas are **reserved at decision time**, so a spend limit cannot be defeated by the deferral itself. Pending means pending: no partial appearance of a deferred fill. Fills still deferred at the last tick are applied **before** the final equity point is recorded. Rationale, in one line: a fill that needed a bar's range is knowable at that bar's close. | Ruled in the P2 review, **approved by the reviewer verdict on that review (opus, 2026-11-29)**, not by the lead alone |
    empty), prod carries the real paper and live pairs; both mode 600, outside the repo. For P2 that means: the app
    reads only the file `WEAVER_CREDENTIALS` names and never goes looking for the other; values are never logged or
    echoed (prefix + last 4, or a boolean); the dev container keeps its denylist to `api.alpaca.markets`. Residual risk
    accepted by the owner on his own threat model. | Owner, 2026-11-29 |
| D-10 | Real money is out of scope — D-1 stands, including "Ever" — and G-LIVE licenses nothing while it stands. The
    owner asked that a funded future be considered rather than left unasked, so §3 names the two things worth naming;
    the rest is that day's decision. | Owner, 2026-11-29 |
| D-7 | Gate substitution: when the designated reviewer (`claude-relay/claude-opus-5-5`) cannot answer, the owner may name a substitute for that gate only; a reviewer that did not answer is never approval. Substitutes' *additions* need proof, their deletions and factual corrections are taken. | Owner, 2026-11-28, after two failed opus calls | §5 review log |
| D-6 | **No gate may claim a backtest produced orders or fills by pointing at `COMPLETED`** — it must assert the expected count itself. Expires when D5 closes F-24. | External review, 2026-11-28 | F-24; every gate in §2–§3 |
| D-5 | No change lands without: 方案 → 计划 → external review of both → change → review of the diff; checkpoint review at stage boundaries. **A reviewer that does not answer is not approval.** | Owner, 2026-11-28 | `Reviewed-by: <reviewer> <verdict> <path>` in each commit message; stage verdicts in §5. Gate route is `claude-relay/claude-opus-5-5`, substituted by `openai-codex/gpt-6-astra` while that route is down — and additions from the substitute are treated as new requirements needing their own proof, because its bias is over-engineering |

## 1. Verified Defect Index

Line-by-line on 2026-11-28 @ `fb68da8`. Corrected 2026-11-28 after external review by
`claude-opus-5-5`: **F-3 was overstated and is re-scoped; F-18/F-19 are new.**

| ID | Defect | Evidence | Fix |
| --- | --- | --- | --- |
| F-1 | Strategy orders always fail, silently: producer omits `run_id`/`client_order_id`, consumer indexes them, exception swallowed | `marvin/strategy_runner.py:214-221`, `glados/services/domain_router.py:86-96`, `veda/veda_service.py:416-417`, `events/log.py:395-409`; admitted in `tests/e2e/test_paper_flow.py:7-8` | P2 |
| F-2 | No bar-ingestion path: `save_bars` has no non-test caller; e2e inserts raw SQL | `walle/repositories/bar_repository.py:65`, `tests/e2e/conftest.py` | D4 |
| F-3 | **Timestamp semantics are shifted one bar.** `ClockTick.ts` is the bar *open*; the window filter `<=` hands the strategy the still-forming bar's full OHLC**V**; positions and the equity curve are marked with that bar's `close`, i.e. a price that only exists one bar later → drawdown/Sharpe are marked ahead. **Market-order fills are NOT front-running** (orders queue at T, fill at the next `advance_to` on bar T+1's `open`, which is exactly when bar T's close becomes knowable — the standard convention). So a strategy using `high/low/volume` is contaminated and the risk metrics are optimistic, but fill prices are honest | `glados/clock/base.py:29`, `greta/greta_service.py:282,392-397,230-239`, `glados/clock/realtime.py:68-80`, `greta/models.py:33` | **D3 ✓ `9b9080c`** (bar-open convention; other fill modes = F-26) |
| F-4 | Costs/cash unenforced: `GretaService` built without `fill_config`/`initial_cash` → slippage and commission are structurally 0; `_cash` unvalidated (infinite overspend); matching ignores `volume`; a missing bar silently reuses the previous one | `run_manager.py:502-506`, `greta/greta_service.py:492-496,225-231` | D4b |
| F-5 | Backtests not reproducible: tick work is spawned detached (`spawn_tracked_task`), the tick handler awaits two calls and drains nothing, the drain loop sits **after** `clock.wait()`. `enable_backpressure()` exists but `acknowledge()` has no caller outside its own 3 tests → enabling it deadlocks | `run_manager.py:538-548,550-556`, `greta/greta_service.py:249-254,322-327`, `marvin/strategy_runner.py:108-113`, `clock/backtest.py:97-108,131-148` | D2 |
| F-6 | **Half closed by P2-0 (2026-11-29).** The live/paper path no longer reads `random`: `handle_live_fetch_window` reads stored bars, refuses stale or missing ones with the newest timestamp named, and the mock class plus its `app.state` wiring are deleted (production-reachable random source greps to 0). **Still open:** credential-free **order** endpoints still hand back hard-coded fakes (candles were closed here: 503 with a reason, or stored rows) — untouched here. The original refs `app.py:57,227-231,257-260` and `market_data_service.py:48` were pre-P2-0 addresses and no longer exist; `order_service.py:64,87` still stands | `services/order_service.py:64,87` (remaining half) | **P2-2** |
| F-7 | A test locks the fake-data fallback in as a contract | `tests/unit/glados/routes/test_candles.py:141-146` | D5 |
| F-8 | `live` vs `paper` unrepresentable and the documented switch is decorative: `RunMode.PAPER/LIVE` have zero branches (`domain_router.py:77` routes both to `live.*`); the trading client is chosen solely by `paper=`; the config `base_url` is read by nothing in `src/`; **live-only credentials select a live adapter** | `alpaca_adapter.py:157-161,375`, `config.py:90-95`, `app.py:114` | G-PAPER |
| F-9 | Crypto has no historical-data path: `_crypto_data_client` built, never used; `get_bars` uses the stock client for every symbol → `BTC/USD` returns an **empty list, not an error** | `alpaca_adapter.py:168` vs `:462-483` | D5 |
| F-10 | Crash recovery promised, not wired: outbox not in the caller's transaction; `consumer_offsets` table exists with zero consumers; no order-level recovery exists | `events/log.py:339-353`, `events/offsets.py`, `run_manager.py:628-674` | deferred (§4) |
| F-11 | Restart loses history: `get()` reads an in-memory dict, `recover()` reloads only `running`/`pending` → completed runs 404 | `run_manager.py:316,652`, `routes/runs.py:87-91` | D5 |
| F-12 | Reconciliation bugs: only `activity_types="FILL"` (no `PARTIAL_FILL`); `done_for_day` → `FILLED`; **every** exception → `REJECTED` with `exchange_order_id=None` (a timeout orphans a real position); `Decimal` → `float` on the order path | `alpaca_adapter.py:389,593,278-285,232-263` | P2 |
| F-13 | No order state machine in `src/`, while `TEST_COVERAGE.md` §5.1 claims invalid transitions are covered | grep `VALID_TRANSITIONS`/`can_transition` = 0 | P2 |
| F-14 | CI does not cover `main`: 4 of 5 workflows trigger on `pull_request` only; `scripts/ci/**` is in no path filter. Measured on 2026-11-28: without `DB_URL` the suite gives **11 failed / 949 passed / 61 skipped / 93 errors**, with it **3 failed / 1105 passed / 6 skipped** — the missing-DB failure mode is errors, not just silent skips. (`--ignore=tests/ci` in the CI script is **inert**: `pyproject.toml:33` already excludes the `ci` marker, so removing it is a no-op.) `parametrize` appears 0 times | `.github/workflows/*.yml`, `scratch/d0-baseline-20261128/baseline.md`, `tests/conftest.py:196-201` | D1 |
| F-15 | Never-computed fields persisted and displayed: `annualized_return`, `bars_in_position`, `simulation_duration_ms`; `FillSimulation.bar_index` unset by its caller | `greta/models.py:112,136,166`, `run_manager.py:182,201` | D5 |
| F-16 | Reported `total_bars` is a **tick count** (appended per tick at `:551`), so data gaps cannot surface in any summary | `greta/greta_service.py:562,383,551` | D4 |
| F-17 | Run creation rejects any symbol outside five hard-coded values → a real universe fails validation, not data | `marvin/strategies/sma_strategy.py:34`, `sample_strategy.py:30-36` | D4 |
| F-18 | **The documented local entry point does not exist.** `README.md:117,124,127` tells you to run `scripts/ci/compose-smoke-local.sh` with three option examples; that file is not in the repo (the real one is `compose-smoke.sh`) | `ls scripts/ci/`, `README.md:112-131` | D0 |
| F-19 | **A second, unbounded look-ahead channel**: the `FetchWindow` emitted from `on_data` is sent without a tick, so it carries no `as_of`, and the no-`as_of` branch returns the **whole bar cache sorted**, future bars included | `marvin/strategy_runner.py:155-161`, `greta/greta_service.py:285-286` | **D3 ✓ `9b9080c`** (as_of stamped at the source; the raise is a backstop F-24 can swallow) |
| F-20 | Placeholder values in `docker/example.env` are non-empty (`ALPACA_LIVE_API_KEY=your_api_key`) and `has_live_credentials` is just a non-empty test → copying the template reads as "live configured" | `docker/example.env:33-35`, `config.py:124-128` | G-PAPER |
| F-21 | **A unit test reaches the broker** — D5 fixed this **for that one test only**: the shared unit fixture still makes the real call (F-31), so do not read F-21 as closed repo-wide: `tests/unit/glados/services/test_event_pipeline.py::TestLiveFetchWindowClosedLoop` makes a real HTTP call through `alpaca/common/rest.py:201`, and the run logs `VedaService connect failed (mode=paper)` — this is one of the three D0 failures (the other two are F-22), and it is F-20 made visible | `baseline.md`, `glados/app.py:129` | D5 |
| F-24 | **Fast-failing detached work is invisible, and a test leans on it.** `task_utils.py:30-38` discards a task from `ctx.pending_tasks` in its done-callback and only logs the exception, so anything finishing before a drain can never reach `drain_errors` (`run_manager.py:564`, helper `task_utils.py:46-66`) — seen live: `AttributeError` swallowed, run still COMPLETED. `tests/fixtures/strategies.py:156` sends `side="buy"` as a plain `str` while `strategy_runner.py:216` reads `.value` (`StrategyAction` is a plain frozen dataclass, `base_strategy.py:38`, nothing coerces it), so every order from that fixture raises and vanishes, while `test_backtest_flow.py::test_backtest_processes_strategy_actions` asserts only status + 3 events — never an order or fill — and CI runs it (`backend-ci.yml:82`) | `task_utils.py:30-38`, `strategies.py:156`, `strategy_runner.py:216` | D5 |
| F-25 | **`equity_curve` loses precision into the DB**: in-memory is `Decimal` (`greta_service.py:543`) but persistence writes `float(point[1])` (`run_manager.py:205-208`), so the stored curve the UI reads is not the curve the ledger computed | `run_manager.py:205-208` | **D3 ✓ `9b9080c`** (storage exact, wire still float; pre-D3 rows stay float-rounded) |
| F-27 | **Compose Smoke can never pass on a GitHub runner as configured**: `docker/docker-compose.yml:9,32` bind-mounts host `/etc/timezone` and `runc` fails to mount it (`OCI runtime create failed … error mounting "/etc/timezone"`), so the lane dies before the app starts. This **falsifies D1's attribution**, which blamed this nested-container host alone | PR #20 run 46204874321 | D1b |
| F-30 | **A health endpoint that cannot fail**: `healthz()` returns `HealthResponse(status="ok", version="0.1.0")` — no DB, no dependency, no path to 503 — while `test_health.py` already expects "DB down → 503". The compose healthcheck and `compose-smoke.sh` therefore certify an app that never checked anything. My earlier wording here ("healthz is DB-only, keep it so") described an intention as a fact; corrected at review | `glados/routes/health.py:23` | D5 |
| F-31 | **The shared unit `client` fixture still constructs a real broker client**: `tests/unit/glados/conftest.py:37` boots the app lifespan, so route tests reach `paper-api.alpaca.markets` and the log shows `APIError: unauthorized`. Harmless with no credentials, but a unit test that depends on the network can pass or fail for reasons this repo does not control. Found while fixing F-21, which is fixed only for the one test that now carries a guard. **P2-0 adds evidence and a known fix**: its new integration fixture builds a credential-free `AlpacaConfig()` and makes no call, while the shared fixture still sends one per route test — the fix is that same config, and it goes in **its own reviewed commit** so it does not hide inside P2-0's diff | `tests/unit/glados/conftest.py:37` | P2, own commit (egress work) |
| F-32 | **Half closed by P2-0 (2026-11-29)**: a source failure on the live path now refuses loudly instead of serving stale bars — missing store, empty store, and `age >= 2 × timeframe` each raise naming the newest timestamp actually found. **Remaining half, still open**: the refusal reaches the event log only; a run's status and SSE still cannot see it, so a consumer watching the run still cannot tell "refused" from "quiet market". Stage named for it: **P2-4 · surface source refusals on run status** (same machinery as F-24's terminal status) | `market_data_service.py` (closed half); run status (open half) | **P2-4** |
| F-33 | **A cold start with the database down exits instead of serving 503**: `/healthz` reports 503 honestly once the process is up, but startup dies in `recover()` before anything can answer, so an orchestrator sees a crash loop rather than a degraded service | `run_manager.py:675` | **D5b** |
| F-34 | **Closed by P2-3 (2026-11-29)**: the lane can no longer report a green that tested nothing **in the credless case** — `scripts/ci/alpaca-integration.sh` prints `NOT EXECUTED: paper credentials not configured` and exits non-zero when the pair is absent or a placeholder (it checks presence only, never validity, and never prints a value, D-11), and the workflow installs `docker/backend/requirements.lock.txt` with `hashFiles(...lock)` as the cache key. Measured locally, not inferred: bare `pytest tests/integration/veda/` with no credentials gives `6 skipped` and **exit 0** (the old fake green); the script gives **exit 1**. **Consequence, corrected by the substitute reviewer from runner logs**: this repo already has both secret pairs configured, so the lane runs **here** and executes **six real paper orders per push** (green); it is red only on credless clones and forks. The fake green it used to print existed only in the credless case. That the **live** pair also sits in this repo's secrets is flagged to the owner under §5's P2-2 note, together with the boot path that would have used it. **Unverified**: GitHub-side behaviour (no runner observation here, only local YAML parse and the commands run directly) | `scripts/ci/alpaca-integration.sh`, `alpaca-integration.yml:44,51,58` | closed |
| F-35 | **A limit order fills beyond its own bound**: `_get_base_price` returns `intent.limit_price` as the reference price and slippage is then added in the unfavourable direction, so a limit buy always fills **above** its limit and a limit sell always below. A limit is meant to be the worst acceptable price, not a reference to move past. Fix: cap at the bound (`min`/`max`), and keep the honest half of the trade-off — capping also means **no price improvement when a gap trades through the limit**, a pessimistic error we accept and document rather than pretend to fix | `greta/fill_simulator.py:98-101`, `:54-55` | P2-1 |
| F-36 | **A stop ignores a gap through**: the same function returns `intent.stop_price` even when the bar opens beyond it, so a gap-up stop-buy fills at `stop + slippage` instead of `open + slippage` — optimistic in exactly the situation that costs money | `greta/fill_simulator.py:103-106` | P2-1 (same site as F-35's cap) |
| F-37 | **`fill_at="worst"` does not do what its name says**: the branch returns `bar.open` under the comment `# Worst case would need to know side, skip for now`. A config option whose name promises a worst-case price must either compute one or be deleted — leaving it invites a backtest result to be described as conservative when nothing about it is. (The neighbouring `vwap` is a labelled `(high+low+close)/3` approximation, documented in place; noted here so nobody reads it as a volume-weighted price) | `greta/fill_simulator.py:114-119` | P2-1 |
| F-38 | **Same-tick order determinism is only proven for one source**: the FIFO/queue fix makes insertion order equal event-log append order, and append order is deterministic only for orders appended from **a single strategy callback** (what G-DET leg 2 measures: one tick, one action list). Two concurrently running `on_data` tasks — a multi-symbol strategy, where each `data.WindowReady` spawns its own task — still race to append, so a same-tick cash refusal under that shape would follow scheduling again. Delivery order over **pooled** Postgres is also unmeasured: both G-DET legs run the no-pool setup at `app.py:88`. Red-first check when this is taken up: a **multi-symbol** seam control, same construction as `control_leg2.py` | `greta_service.py:_on_place_order` (its docstring states the scope); event-log append path | **P2-5** (named here; must close before any multi-symbol paper run) |
| F-39 | **A malformed `PlaceOrder` payload was dropped with no trace at all** (`_on_place_order` returned on `KeyError`/`ValueError`) — F-24's shape: the strategy places an order, nothing happens, and nothing says why. **Partly closed in P2-1**: the branch now logs the run id and the error, which makes it debuggable. **Still open**: it is not a visible rejection to the consumer (no `orders.Rejected`, nothing on run status) | `greta_service.py:_on_place_order` (log added) | remaining half **P2-4** |
| F-29 | **A version spec that does nothing**: `docker/e2e/Dockerfile:17` passes `playwright>=1.40.0 pytest-playwright>=0.5.0` unquoted, so the shell treats `>=` as a redirect — nothing is pinned (a measured build pulled 1.65.2) and the build writes junk files named `=1.40.0` and `=0.5.0`. Found while fixing F-28; deliberately not fixed there, because D1b was approved as two changes | e2e build log `d4-ingest/e2e-build_d1b_20261129.log` | D5 |
| F-28 | **E2E image build fails**: the bundled Playwright node needs `libatomic.so.1` since 1.65 ([official
note](https://github.com/microsoft/playwright/blob/main/docs/src/intro-python.md)); it is missing from
`python:3.13-slim-bookworm`, so `playwright install chromium --with-deps` dies **during the image
build** — no e2e test has ever run in CI, and none could | PR #20 run 46204874343 | D1b |
| F-26 | **Only the market-order-at-`open` fill is time-honest; the rest of the fill model reads the bar that is still forming.** `fill_at="close"` fills at the current bar's `close` and `"vwap"` at `(high+low+close)/3`, and `_limit_can_fill`/`_stop_triggered` decide from the current bar's `low`/`high` — prices that exist only after the tick that queued the order, so a limit/stop backtest is front-running its own trigger. F-3's "fill prices are honest" and D3's open-marking are narrowed to **market orders at the default `fill_at=open`** | `greta/fill_simulator.py:102-113`, `:115-125`, `:127-137` | D4b |
| F-23 | **Backtest ids are `uuid4`**: with no `client_order_id` from the strategy (none of `src/marvin` sets one), Greta falls back to `f"backtest-{uuid4()}"` (`:345`) and `order_id = str(uuid4())` (`:399`, which is only the pending-order key and `orders.Placed` id — the id inside `fills` comes from `:345`, since `fill_simulator.py:63` assigns `order_id=intent.client_order_id`), so two correct runs have no comparable ids; P2 must fix **both** sites, not stop at `:345`. D2's G-DET compares them by relabeling instead | `greta_service.py:345,399`, `greta/models.py:48-57` | P2 |
| F-22 | **Two tests fail on the resolved dependency set; which side is at fault is undiagnosed.** Observed: with `fastapi==0.165.0` (allowed by `requirements.txt:6`'s `>=0.109.0`) the tests' `[getattr(r,"path",None) for r in app.routes]` sees 8 `fastapi.routing._IncludedRouter` entries with no `.path`, so only the 4 docs routes are visible; reproduced outside pytest, and the routers *are* registered (`app.py:393-400`, `health.py:13`). **Not established**: whether the app regressed, the test introspection was always fragile, or both | `baseline.md`, `tests/unit/glados/test_app.py:63` | D5 item 4 |

**Keep, do not rewrite**: immutable `Envelope`; per-run lifecycle/cleanup ordering
(`run_manager.py:227-266`); AST strategy loader; `NUMERIC(18,8)` + `Decimal` ledger; 8 linear alembic
revisions; `get_by_client_order_id` exists (`veda/persistence.py:135`) — use it;
`tests/unit/greta/test_fill_simulator.py` as the assertion template. **Constraint, not a
defect**: `/healthz` is the compose healthcheck (`docker-compose.e2e.yml:52-58,73-93`) and is probed
by `compose-smoke.sh:58,66` — probing the broker there bricks both pipelines without a key.

## 2. Week 1 — each day stands on its own

**D0 · Baseline, then fix the door — ✅ done 2026-11-28, G-BASE met** (record:
`scratch/d0-baseline-20261128/baseline.md`, numbers in §5). Never run before: **3 failed / 1105 passed
/ 6 skipped** with a real DB, 89.39% coverage; frontend 202/202. README:112-139 named a nonexistent
script and advertised `--keep-up` / `--no-build` that no code parses; corrected against
`compose-smoke.sh:15-51,58-75`, then run for real under D1 (§5: fails on this host, for a host
reason).

**D1b · Make the smoke/e2e lanes reachable** (F-27, F-28 — fallout measured by G-CI, not predicted).
Drop the `/etc/timezone` bind-mount; add `libatomic1` to the e2e image. **Gate G-LANES**: both lanes
reach the application. Outcome may stay red; it must be red **about the app**, not about setup.
**MET 2026-11-29** (runs `46215288623`, `46215288586`): Compose Smoke **success**; E2E **success** with
`collected 33 items … 33 passed` — the first e2e tests ever executed in this repo's CI. Backend CI stays
**failure** at `3 failed / 1207 passed / 6 skipped`, which is F-21/F-22 and belongs to D5 item 4.

**D1 · Restore the pipeline — code side done 2026-11-28; run half deliberately open.**
`push: branches: [main]` on `backend-ci.yml` / `frontend-ci.yml`; `scripts/ci/**` in all four path
filters, plus `docker/backend/requirements*.txt` in backend's — a dependency-set change must run the
job that consumes it (added only after review caught its absence). `compose-smoke.yml` and `e2e.yml`
keep `workflow_dispatch` + `pull_request`, so no `main`-side smoke/e2e check exists — the scope choice
the reviewer weighed. Backend CI installs from `requirements.lock.txt`, whose path is
hashed into the cache key while the `==` pins decide versions (`restore-keys: pip-` warm-restores
older caches — a speed concern only, since pip re-installs the pins). `Dockerfile` and
`requirements*.txt` are untouched: a test-environment snapshot, not deployment parity. F-22 is
untouched here and **owned by D5 item 4**.
**Gate G-CI**: **configured, statically checked** — 9 throwaway assertions (output in §5), no
permanent test file — a statement about text I wrote: it shows the trigger is configured, not that it
fires. Run half **not met**: a real
`main` push (not authorized) plus two named triggered runs in §5.

**D2 · Determinism — DONE (`fa9aca8`, `3332b8c`).** Drain moved into the tick handler via one helper
used by all three loops; errors from tasks **still pending at a drain** are carried forward, while
anything failing faster than the drain sees it stays invisible (F-24, owned by D5) — narrowing, not
closing. The 30 s callback timeout stayed on measured grounds (~4.9 → ~6.3 ms/tick on Postgres).
Backpressure and its residue are gone (`backtest.py` fields, `stop()`, three methods, two
`_tick_loop` branches) with its three tests, and `test_progress_increases_during_run` — which used
backpressure only to sample progress — had to be rewritten: deleting a mechanism can reach tests that
are not about it.
**G-DET (standing, not a one-off)**: 3 runs, no jitter → identical on **both** legs — all ten
`SimulatedFill` fields in declaration order, the two uuid ids through **one shared** first-appearance
relabel map (until F-23 lands), the full `equity_curve`, **and a non-zero fill count**; plus the 0–4 ms
jitter control must stay 3/3 identical (it was the deciding gate: 13/16/14 red → green). **What it
proves is self-consistency — same config, same result — not correctness**; three runs agreeing says
nothing about whether the numbers are right. Reference tripwire for catching drift: the relabeled
projection at `fa9aca8` hashes to `sha256` **prefix** `1dc752ea98493ed6` (first 16 hex chars of the SHA-256 of the canonical JSON — compare against a prefix, not a full digest; 4 fills + 48 equity points, 6 runs → 1 projection), and the projection itself is stored beside it at `scratch/d0-baseline-20261128/d2/projection_fa9aca8.json` so a later stage can diff what changed, not just learn that something did. **D3 moved it on purpose**: the same 6 runs post-D3 hash to `f1d084bff80ca580` (projections at `scratch/d0-baseline-20261128/d3-gdet/projection_d3_{before,after}.json`; before == `1dc752ea98493ed6`, so the harness invocation is identical), same G-DET verdict GREEN on both legs, same 4 fills and 48 equity points, and every fill one bar later at `42110.000000000` because the window no longer hands the strategy its own forming bar. Reproducing it needs the harness at `scratch/d0-baseline-20261128/d2/`, which is **not in
the repo** — promoting those 530 lines into maintained code was considered and rejected as the larger
cost, so if a later session cannot find them, this line is a memory, not a gate — and a stage that cannot run it records **gate not executed**, never a pass or an exemption. **D4 left it where D3 put it**: the 6 post-D4 runs hash to the same `f1d084bff80ca580`, byte-identical to D3's after-projection, artifact at `scratch/d0-baseline-20261128/d4-gdet/projection_d4.json` (the stored projection's own bytes are what hash to that prefix).
**Duty**: any stage touching `greta/`, `run_manager` or `clock/` runs G-DET + the jitter control + this
hash, and must list every difference and attribute it to that stage's intended change.
**D3 · Time semantics, redesigned not flipped — DONE (result below).** `<=`→`<` **alone is wrong**:
fills already land on bar T+1's open (F-3), so shifting the window left just trades one bias for
another. One convention had to be chosen and the chain made to agree; F-19 closed with it — no `as_of`
must never mean "unfiltered cache". Warm-up shortfall is **separate and pre-existing** (one extra
tick, not `slow_period`).
**Gate G-WINDOW**: three assertions, each red on `main` before the change — every bar a strategy sees
at tick T is finalized as of T; the no-`as_of` path cannot return future bars; and **the equity point at
T uses only prices already known at T**, because marking on the forming bar is the same timestamp error
as the window filter and the window half can pass without it.

**D4 · Ingestion — DONE (result in the record below).** Unique `(symbol, timeframe, timestamp)`
(`walle/models.py:101`) plus `ON CONFLICT DO NOTHING` (`bar_repository.py:97-98`) settled it as
**immutable bars**: a revised candle never overwrites and no `source`/`ingested_at` column was added.
The label is therefore **always** `declared source: <x> (unverified)`, with no verified branch —
backtest bars and paper fills come from **different venues** for the same symbol, and without that
wording a result reads as "this is what it earns on Alpaca". The symbol table and timeframe whitelist
live here and **generate** the strategy `config_schema` enum (F-17); unknown timeframe raises (no silent
1m fallback, `market_data_service.py:75-82`); three pre-insert asserts (tz-aware; aligned to `tf`, since
greta fetches by exact key at `:229` and a misaligned bar silently reuses the previous one; `ts <= now -
tf`); the report's five counters are what make F-16 visible. **Gate G-INGEST**: ≥1 year of a real symbol
ingested with gaps reported; offline fixtures for wrong granularity, misaligned timestamp, unconfirmed
bar.

**D4b · Costs and cash (~half day, this is what makes numbers mean anything).** Inject
`fill_config` + `initial_cash` from `run.config` into `GretaService` (`run_manager.py:502-506`
currently passes neither, so slippage and commission are structurally 0 — see `greta/models.py:25-30`
for the defaults); reject a buy that exceeds cash (`greta_service.py:492-496` only adds and
subtracts today).
Injected `initial_cash` also invalidates
`test_run_manager_backtest.py::test_equity_curve_uses_timestamp_key_and_exact_decimal_string`, whose
expected value currently comes from `GretaService.__init__`'s default (flagged at D3 review): take it
from the run's config in the same change.
**Gate G-COST**: a 5-bar hand-written backtest with `commission_bps=10` asserting
`total_commission > 0` and the exact fill price; a buy-everything case cannot drive `_cash` negative;
plus **one limit/stop timing assertion covering F-26**.

**D5b · Boot degraded, not dead** (F-33, named at D5's close on the designated reviewer's request). With
the database unreachable at process start, the app must come up and answer `/healthz` with 503 instead of
exiting in `recover()` — an orchestrator restarts a crash loop and a health endpoint that never got to
answer proves nothing about the app. **Gate G-BOOT**: stop the database before launching, then assert the
process serves 503 and logs why; start it again and assert 200. Measured both halves, no softening of the
check.

**D5 · Stop lying (~1 day, five items).** healthz implements the DB check it claims (F-30), staying new `/status` with
`paper | mock | not_configured` (`tests/unit/glados/routes/test_health.py`, 4 tests, become
"DB down → 503"). Remove `annualized_return`, `bars_in_position`, `simulation_duration_ms` from
schema + UI (`greta/models.py:112,136`, `schemas.py:140,161`, `haro/src/api/types.ts:76,97,111`,
`BacktestStatsCard.tsx:49`); **set** `bar_index` from its caller; fix F-9 so crypto stops returning an
empty list posing as normal.
**Item 4 — F-22**: two route tests can never pass on the resolved dependency set, and **the cause is
undiagnosed**: if the app regressed these tests are telling the truth. Diagnose which side is wrong
before believing either direction, then fix that layer — diagnosis and fix together (D1 tried to split them and the split orphaned the defect).
**Gate G-TRUE**: nothing on screen silently fabricates, and no test passes by being unable to fail; degraded
state is visible.
**Deferred deliberately**: the `WEAVER_ALLOW_MOCKS` teardown — `conftest.py:57` defaults
`veda_service = None`, so 9 candle + 23 order tests assert on mock output (≤50 with the mock adapter);
a P2-era, domain-by-domain job.

## 3. P2 — Orders That Actually Leave (needs the key)

**Precondition P2-0 (blocks everything else in P2): paper runs must stop eating `random` candles**
(F-6: `app.py:227-231`). Without it, "run paper for a full session" measures a strategy trading a
random walk, and G-PAPER-SOAK is meaningless.

F-1, F-12, F-13. **"Persist-then-submit" is dropped as a design**: with a non-atomic outbox (F-10),
no relay, no offsets consumer and no order-level recovery, it converts "unclaimed position at the
exchange" into "unclaimed PENDING row in the DB". What removes the bug instead:

- `client_order_id` = deterministic **uuid5** (`String(36)`, `walle/models.py:124-125`, cannot hold a
  composed id); idempotency from the **DB** via the existing `get_by_client_order_id`
  (`veda/persistence.py:135`), not the in-memory `order_manager.get_order` (`:159`) that is empty
  after every restart; adoption at startup by scanning open orders (`:331-333`, no key filter);
- timeout → `UNKNOWN`, never `REJECTED`, then re-query by key: Alpaca treats the key as idempotency
  and rejects duplicates, so a blind resend is wrong ([tool docs](https://glama.ai/mcp/servers/alpacahq/alpaca-mcp-server/tools/place_crypto_order));
  plus `PARTIAL_FILL`, a status map, `Decimal` end to end, flatten (`:552`).

**G-PAPER — D-1 made mechanical.** (a) delete the live path: the
`mode = "paper" if has_paper_credentials else "live"` fallback (`app.py:114`), the live credential
fields (`config.py:82,111,124-128`) and `docker/example.env:33-35` (F-20: the placeholders already
read as configured); (b) config fails closed on any non-empty `ALPACA_LIVE_*`; (c) **main control**:
`AlpacaAdapter.__init__` raises unless `paper is True` — the only place a real client is built
(`:157-161`); asserting the config `base_url` proves nothing (F-8); (d) egress as a **denylist** of
`api.alpaca.markets` — an allowlist of `paper-api.*` would cut off data on `data.alpaca.markets`
(`:81,:85`); (e) `is_paper` on `/status` and in the Haro header. Plus: a **server-side** proof the
account really is paper (paper accounts are said to start with `PA` — **unverified; check Alpaca
docs**, since (a)–(c) prove only what we *requested*), and a **reverse test**: a live key in a paper
field must refuse start.

**Gates runnable without a key**: a fault-injecting fake adapter → timeout yields `UNKNOWN` with a
claimable local row (today `:278-285` yields `REJECTED`); official activity fixtures → `PARTIAL_FILL`
parses and `done_for_day` ≠ `FILLED`.
**G-PAPER-SOAK (needs the key, not fakeable)**: one full paper session + a deliberate restart + a
network-cut drill, ending with an empty local↔exchange diff.

**G-LIVE (D-10) — real money.** D-1 stands: no funded live trading, ever. Only the owner can reverse it, as a recorded
§0 decision, and nothing here licenses it meanwhile. If he ever does, two things are worth naming now and nothing else
is: the deployment lives somewhere this agent cannot reach (measured 2026-11-29 — this session runs on the owner's WSL
host as the owner, all of D readable, so no folder on this machine is a boundary), and going live is an explicit human
act, never a config line or an automated restart. Neither reduces the risk of losing money; that risk belongs to the
strategy and no plumbing removes it. Everything else is a decision for that day, made by the owner. The six-condition
gate this block first carried was cut on the owner's ruling that stacking guards onto a forbidden stage is
over-defence; the review that shape earned asked for more conditions, and the owner overrode the length, not the three
corrections it made (D-1 leads, the list is necessary-not-sufficient, stage names must be real ones).

## 4. Deliberately Cut / Deferred

M15-4…15-10, 15-12…15-17; M16-6…16-9; M17-8, 17-10…17-12; `PORTAINER_UI_RESEARCH.md`; `docs/archive`
(1.5 MB) unmaintained; `TEST_COVERAGE.md:220-231` deleted not corrected; `PostgresOffsetStore` deleted
unless a relay lands with it; the backpressure mechanism (D2). F-10 waits **until P2 has working order
flow** — repairing replay for a path that never worked optimizes a fiction. Keep
`test_paper_flow.py:7-8`'s honest comment as an `xfail` pointing at F-1 rather than delete the repo's
only truthful record of it.

## 5. Measured Baseline and Honest Boundaries

**Process record**: `565d571` wrote G-LIVE without the review D-5 requires — doc text is not exempt. Its follow-up
`885fb0d` then **deleted 209 lines of this plan (§1-§3)** by anchoring a text slice on a string that also appears in
§0; restored from `565d571` and re-applied by full-file rewrite, then checked for §0-§5. **Rule for whoever edits
this file next: slice it only on anchors verified unique, or rewrite the whole file — and check the section list
afterwards.**


**D0, measured 2026-11-28** (uv CPython 3.13.11; throwaway `postgres:16` on `127.0.0.1:15599`, no
volume, dev compose untouched): lint 0 · migrations 0 · `backend-test.sh` **3 failed / 1105 passed /
6 skipped, 89.39%** (gate 80) · without `DB_URL` **11 failed / 949 passed / 61 skipped / 93 errors** ·
frontend **202/202** + eslint clean. Skips need a real key; failures are F-21/F-22 — README's milestone
log and `MILESTONE_PLAN.md` claim an **"all green" that is false**.

**D4, measured 2026-11-28, re-measured 2026-11-29 post-fix** (`src/veda/ingest/`): symbol table injected
**after** `literal_eval`; subsets never widen, `"enum": []` refused, broken imports still discover.
Ruling 2026-11-29: a canonical refusal stays **visible** (`list_rejected()` + `logger.error`), not the
scan's skip. BTC/USD 1h 2025-11-20→2026-11-28 twice: run 1 `{requested 8948, inserted 8948, existing 0,
pre_existing_unknown 0, missing_intervals 5}`, run 2 `{inserted 0, existing 8948, pre_existing_unknown
8948, missing_intervals 5}` — G-INGEST met. `SELECT DISTINCT timeframe` = `1h` alone (8948 rows, min
2025-11-20, max 2026-11-28); SQL's `generate_series` grid over 8953 slots names the same 5:
`2026-05-08T02→06Z`, contiguous. Gap: old and new forms agree only because every stored row is on-grid;
a misaligned row made the row-count form under-report (red-pinned). Live data also surfaced the spill
and bind-param defects. Suite with DB **3 failed / 1207 passed / 6 skipped**: same 3 (F-21/F-22); delta
is new tests (+94 over D3, concurrent work incl.); lint + mypy clean; G-DET unchanged. Flips:
`test_sma_strategy.py:433-450` **plus its unlisted twin `test_sample_strategy.py:191-207`**, both
asserting SPY/AAPL/MSFT — no source can fill those.

**D3, same day** (`9b9080c`, both reviewers signed the diff): convention chosen — `ts` = bar open,
window exposes `ts < tick.ts`, marks use `bar.open`, market-fill timing unchanged. Verified: canonical
suite with DB **3 failed / 1113 passed / 6 skipped** (= D0 baseline + 11 new tests, no new failures);
`tests/integration` with DB 59 passed / 0 failed; lint + mypy clean; G-DET projection
`1dc752ea98493ed6` → `f1d084bff80ca580` with both legs green, jitter 3/3, 4 fills, 48 equity points.
Still open after it: **F-24** (fast failures invisible) and **F-26** (limit/stop and `close`/`vwap`
fills) are not closed; pre-D3 stored rows are float-rounded and cannot be recovered. Not proven: the
realtime/paper clock path, which has no test coverage (the runner's `as_of` change reaches it).

**D1, same day**: `compose-smoke.sh` ran once and **failed** — images built, `db` healthy, backend could
not start: this host's `/etc/timezone` is a **directory** while `docker/docker-compose.yml:9,32` and
`docker/docker-compose.dev.yml:12,36` bind-mount it as a file (my earlier citation
`docker-compose.yml:9-10,32-33` had the wrong path and range — corrected, not quietly reused). Blaming the
host was **wrong** — PR #20 hit it on a GitHub runner too (F-27), so the lane is unrunnable everywhere as
written; `trap` cleanup held. The lock (87 pins) installs into an empty venv and reproduces D0 exactly.

**G-CI offline evidence** (`scratch/d0-baseline-20261128/d1-yaml-check.py`, exit 0, all 9 PASS): push→main
on both fast lanes; `scripts/ci/**` in all four PR filters and both push filters; backend's two events
cover `requirements*.txt`; smoke/e2e still PR+manual.

**G-REPRO qualifier**: the lock was frozen *from* D0, so "a lock-only venv reproduces D0 exactly" proves
the freeze **complete**, not CI reproducible — that needs the runner image pinned too, and
`alpaca-integration.yml:42,46` still installs unpinned `requirements.dev.txt`.

**D2, measured 2026-11-28**: red-first check **failed** (no jitter → old code already 3/3 identical on
both legs), deciding gate became the 0–4 ms jitter control, **13/16/14 red → 3/3 green**; suite after the
deletion **3 failed / 1102 passed / 6 skipped** — baseline minus the three deleted tests.

**Still unverified**: `tests/ci`; `TEST_COVERAGE.md`'s three hand-copied numbers; GitHub secrets and
branch protection; whether `alpaca-integration` ever ran; the ≤50 mock-test estimate; G-PAPER's `PA`
prefix (memory-based, check Alpaca docs). **G-CI run half MET 2026-11-29** (PR #20, four named runs):
Backend CI **failure** (`3 failed, 1113 passed, 6 skipped` — the same F-21/F-22 three, so CI reports
reality instead of staying silent), Frontend **success**, Compose Smoke **failure** before the app starts
(F-27), E2E **failure** during image build (F-28). CI green was never the gate; CI *observable* was.

**D5, measured 2026-11-29** (red-first on all five items; each red was a real assertion, recorded first).
**F-30**: `/healthz` probes `SELECT 1` under a 2 s bound and 503s with the reason — measured live both
halves: DB up `HTTP 200 {"status":"ok",…,"detail":null}`; after `docker stop` `HTTP 503
{"status":"unavailable",…,"detail":"InterfaceError: … connection is closed [SQL: SELECT 1]"}`. Measured
and **not fixed**: a cold start with the DB down never reaches healthz — the lifespan dies in
`run_manager.py:675` (`recover()`), so the 503 speaks only for a process that started. `/status` is
`paper | mock | not_configured` plus D4's `source_banner()` verbatim (measured `not_configured` /
`declared source: unknown (unverified)`) and nothing else. The three never-computed metrics are gone from
schema, API, `types.ts` and the card (grep 0) and from `greta/models.py`; `bar_index` is now a required
keyword its caller passes, so `greta_service.py:619`'s sort key is not decorative. **F-9**: the adapter
raises `SourceUnavailable` where it served `response.get(symbol, [])`, mapped to 503 at the route —
acceptance is HTTP-level on the real route, so an unanswered request is no longer `200 + []`. **F-24**:
`spawn_tracked_task` leaves a *failed* task in `pending_tasks` until a drain reaps it, which feeds the
terminal decision already present at `run_manager.py:580-586`; no new error channel, nothing shared with
candles. The three CI reds became behaviour probes through the ASGI app (healthz and SSE each with their
own) and an offline closed loop over `handle_live_fetch_window` with a module-scoped `TradingClient`
guard — **test isolation only, no runtime-egress claim**. Suite with DB **0 failed / 1249 passed /
6 skipped** (baseline's 3 now green; +39 new tests, each attributed); lint + mypy clean; `haro` 209
passed (was 205) with eslint clean. G-DET both legs GREEN, jitter 3/3, 4 fills, 48 equity points,
projection `f1d084bff80ca580` → `ec8e0f69b5b3ddf7`: only `bar_index` moved (0 → 20/28/36/44 = minutes
after window start), equity byte-identical — intended, not drift. Compose `API healthy (try 2)` +
`SMOKE OK`. F-29 quoted: built once, `playwright 1.65.2` / `pytest-playwright 0.10.0`, `/app` empty (was
`=1.40.0`, `=0.5.0`), image deleted. **Not done / not proven**: the `backtest_results.simulation_duration_ms`
column stays (no migration in scope); live-path source failures on `live.FetchWindow` are logged, not
surfaced; runtime egress control is absent (the guard is module-local); realtime/paper clock untested.
**P2-0, measured 2026-11-29** (red observed per-assertion for two files — 15 failures with their sentences in
`scratch/d0-baseline-20261128/p2a-gdet/red-before-implementation.log` — 15 failed / 5 passed before the
code, 20 passed after). For the other three converted files the red was **inferred, not observed** — an import error after deleting the mock is not an assertion going red; the staleness-bound and substitution probes (`999.25` / `777.75`) do have real red-to-green. `test_a_window_asked_without_as_of_uses_the_wall_clock` is **timing-dependent**: it reads `datetime.now()` and carries an `or` clause for a run that crosses a minute boundary. **F-6's mock is out of the production path**: `app.state.market_data_service` and
its generator are deleted, so no invented-candle source is reachable from `src/`, and the live/paper
consumer reads the `BarRepository` the lifespan already built (`app.py:38-105` →
`services/market_data_service.py:91 load_latest_window`) **on every request** — editing a stored `close`
changes the next window, which is probed rather than argued. `/candles` answers **503 with a reason** when
neither `VedaService` nor the store can serve it, and otherwise returns the store's rows; it also answers
`newest_timestamp` (red-first: `KeyError` without the field, green with it, asserted against a literal rather than
another derived value), because a range query over old bars is a legitimate answer that still has to say how old
it is — the window path refuses staleness, this path states it. **G-DATA met and
measured**: bars ending at T serve while `as_of < T + 2×tf` (`T+119s` on 1m bars, `T+70m` on 1h bars) and
refuse once `as_of ≥ T + 2×tf` (`T+2m` and `T+120m`), naming T; an empty store refuses too, and the bar
opening at `as_of` is never served. Grep gate `MockMarketDataService|random` = **0 hits** in
`market_data_service.py` and `app.py`. One square of **F-32** closes with it: "nothing newer than T" is now
a distinct failure with a timestamp, not "no data". The four mock-contract tests in `test_candles.py` are
behaviour probes (503 + reason, and "what comes back is what the store holds"); none was deleted, and the
same is done in place for `test_market_data_service.py` and `test_dependencies.py`. Suite with DB **0 failed
/ 1272 passed / 6 skipped, 91%** (+23 probes over D5); lint + mypy clean (216 files formatted, mypy
Success/84 files); frontend untouched (`grep -rn candles haro/` empty, so haro was not run). **G-DET
unchanged at `ec8e0f69b5b3ddf7`** — both legs GREEN, jitter control GREEN 3/3, and the new projection bytes
are *identical* to D5's `d5-gdet/projection_d5.json` (diff empty, not just hash-equal); attribution: the
harness loads none of the four modules this stage touched (`glados.app`, `glados.dependencies`,
`glados.routes.candles`, `glados.services.market_data_service` are absent from `sys.modules` after
`import det`), because G-DET drives a backtest and P2-0 changed only the live/paper consumer and the route.
**Not done / not proven**: the refusal still stops at the event log's `logger.exception` — a run's own
status does not carry it, so the rest of F-32 stays open; there is no refresher, so bars never advance
during a paper run and **G-PAPER-SOAK remains blocked on D6**; `/candles` gets no freshness rule (it is a
range query, and a stale historical range is a legitimate answer); §1's F-6 row still cites
`app.py:227-231`/`market_data_service.py:48`, which are now historical addresses. Budget restated below:
this record **adds** 30 lines here and one more in the budget restatement — 31 in total, none deleted — on the
owner's instruction of 2026-11-29 in the P2-0 task ("不要删任何已有内容来腾地方"), which suspends that rule here.

### P2-1 — real costs, a cash limit that binds, and fill visibility (2026-11-29)

**F-35 / F-36 / F-37 (`greta/fill_simulator.py`).**  A LIMIT fill is clamped to its own bound
(`_cap_to_limit_bound`, called inside `simulate_fill`); MARKET and STOP are exempt by
construction and the comment says why — a limit's bound is the worst acceptable price, a stop
is a trigger with no price promise, so its unfavourable slip is kept.  Measured with 5 bps
slip / 10 bps commission: limit buy 41000.00 → **41000.00**, not the 41020.50 the old code
booked; limit sell 43000.00 → **43000.00**, not 42978.50; stop buy at 100.00 → **100.05** with
commission 0.2001 **unchanged**, i.e. the cap does not soften a stop.  Recorded slippage is
recomputed *after* the cap (`abs(fill_price - base) * qty`), otherwise `stats.total_slippage`
bills a charge the cap removed.  The accepted pessimistic half is written at the site: because
`market_ref` for a limit *is* the limit, a bar gapping through it earns no price improvement —
a buy limit at 100.00 on a bar lowing at 95.00 still pays 100.00, pinned by
`test_gap_through_a_limit_gets_no_price_improvement`.  F-36: a stop the bar opens beyond takes
the open as its reference — gap-up stop buy, stop 100.00 / open 105.00 → **105.0525** where the
old code booked 100.05, and gap-down stop sell (stop 100.00 / open 95.00) → **94.9525**; a stop
inside the bar still fills at the stop (100.05), which is the assertion that keeps F-36 from
becoming "always the open".  F-37: **computed, not deleted** — `"worst"` now returns the bar's
high for a buy and its low for a sell (102.00 / 98.00 on the fixture bar, 102.051 with slip);
deleting the branch would have left any stored `fill_at="worst"` falling through to the open,
which is the store-it-and-ignore-it defect this repo spent D0-D5 removing.

**Costs and principal reach the ledger (`glados/services/run_manager.py`).**  `parse_run_costs`
reads `initial_cash / slippage_bps / commission_bps / fill_at` out of `run.config` and the
construction site (was `:519-524`, passing neither argument) now hands `GretaService` a real
`FillSimulationConfig` and `initial_cash`.  **No column, no migration** — they ride the existing
`RunRecord.config` JSONB.  An empty config still yields `FillSimulationConfig()` and 100000
(pinned by `test_an_empty_config_falls_back_to_the_pre_p2_values`, because silently repricing
every stored run would be worse than the bug).  End to end through the production path:
`slippage_bps/commission_bps = 10` on a 110.00 open → fill **110.11**, commission 0.11011,
equity curve `1000.00 / 999.77989 / 1009.77989`; `fill_at="close"` from the run config prices
the same order at **111.111** against 110.11, which is the proof the `close` branch stopped
being dead code.  Three fills, hand-computed curve (10 bps, qty 10, opens 100/110/120/130):
`100000.00 / 99997.7989 / 100096.5995 / 100145.30015`, matched digit for digit, no rounding
anywhere in the chain.

**Unknown run keys refused at the API.**  `_reject_unknown_config_keys` runs in `create()` and
`routes/runs.py` maps `ValueError` → **400** (a `config_schema` violation had been falling out
as a 500, reporting a caller mistake as a server one).  Accepted = `RUN_CONFIG_KEYS` ∪ the
strategy's own `config_schema` properties, so `fast_period=7` passes end to end and reaches
`strategy.initialize` while `slippage_bp` is refused with the accepted list in the message.
Stated limit, deliberate: a loader answering no `config_schema` makes the check inert — the
same knowledge the jsonschema validation beside it needs; being silently stricter there is
exactly the `fast_period` bug (review MF2) wearing a different hat.

**Cash (`greta/greta_service.py`).**  `_required_cash` (buy: notional + commission; sell: 0,
because nothing here is constrained by a position — no short check exists to feed) is compared
against `_cash - _reserved_cash` at **decision** time, so a buy the run cannot pay for emits
`orders.Rejected` naming cost, spendable, cash and reservation, and is dropped from pending.
`_apply_fill` no longer has the field to run negative through.

**D-12 visibility (`fill_consumes_bar_range` + a deferred queue).**  The axis is *what the
decision consumed*, not the order type: only a fill priced from `bar.open` alone is visible on
its own tick; anything reading `high`/`low`/`close` — LIMIT, STOP, and a MARKET at
`close`/`vwap`/`worst` — lands at the top of the next `advance_to`, before any new decision and
before the strategy's turn.  Measured: market-at-open cash 99890.00 and equity 100000.00 on the
fill tick; limit 108.00 invisible at T1 and visible at T2 with its own `timestamp` still T1;
`fill_at="close"` market order deferred (111.00, cash 99889.00).  Cash is **reserved at decision
time**, so a deferred fill cannot be double-spent, and the order stays in `pending_orders` for
the strategy's purposes throughout the window.  Processing order is documented as FIFO at the
iteration site (`_pending_orders` is a dict, and cash is finite): queueing `lim-1` then `mkt-2`
against 1000.00 fills the first and refuses the second because 990.00 > 892.00 of spendable —
the refusal is FIFO's doing, and the test says so.  `finalize()` lands whatever is still in
flight **before** `get_result()` and re-marks the closing equity point instead of appending one
(a fourth point on a three-tick run would invent a return period and change
`total_bars_processed`); `run_manager` calls it immediately before capturing the result.  No
cancel path was built to be tested — `src/greta/` has none, and v6 cut that scope; a comment at
the deferral site states what a cancel arriving after a decision must do if one is ever added.

**The nine zero-cost locks, converted, none deleted.**  Full-suite blast radius of the code
change was **one** named test: `test_greta_service.py::test_limit_order_fills_when_price_reached`
went red `assert 0 == 1` (D-12 defers a limit).  It now carries 5 bps / 10 bps and hand-derived
numbers — fill **41900.00** not 41920.95, commission 41.90, recorded slippage 0, cash 58058.10 —
plus the extra tick.  The other eight stayed green and were converted anyway, because a green
that production could not have contradicted proves nothing: `test_run_manager_backtest.py`
stopped deriving expected equity from `inspect.signature(GretaService.__init__)` and asserts the
run's own declared `initial_cash` "1234.56"; `test_models.py`'s zero defaults are now described
as the *declared* fallback rather than the only reachable values; `test_fill_simulator.py`'s
`default_config` writes its zeros out and its two LIMIT price tests were given real costs (the
buy must read 41000.00 / commission 41.00 / slippage 0, the sell 43000.00 / 43.00 / 0 — at zero
they could not tell a capped fill from an uncapped one); `test_time_semantics.py`'s fixture
declares its zeros and keeps the market-at-open hand test green, which is now also the guard
that D-12 is not a blanket one-bar delay; `test_greta_service.py`'s stats fixture trades with 10
bps both ways, so the three round trips are **+9.58001 / -10.40001 / +5.580006** (still 2W/1L)
with commissions 0.619994 and slippage 0.62 pinned — fields a report prints and nothing had ever
asserted.

**Gates**: suite with DB **1309 passed / 0 failed / 6 skipped, coverage 91.13%**; lint **exit 0**
(6 files reformatted, all of them files this stage touched, no repo-wide run); **mypy Success /
84 files**.  **G-DET unchanged at `ec8e0f69b5b3ddf7`** — both legs GREEN 3/3, jitter control
GREEN, and `p2b-gdet/projection_p2b.json` is **byte-identical** to `p2a-gdet/projection_p2a.json`
(`cmp` empty).  Attribution for why it did not move, rule by rule: the fixture places MARKET
orders only, so F-35's cap and F-36's gap rule are never reached; `fill_at` is `"open"`, so F-37
and every deferred branch are; its config names no cost keys, so `parse_run_costs` returns the
same zeros and 100000 it returned before; its loader (`MockStrategyLoader`) answers no
`config_schema`, so the key refusal is inert by design; four fills of qty 0.5 against 100000
never bind the cash rule; and MARKET-at-open consumes only `bar.open`, so nothing is deferred
and `finalize()` re-marks the last point to the value it already had.

**Not done / not proven**: `min_commission` is still not a run key (dataclass-only, no request
path sets it); a sell reserves no position delta because no position limit exists to reserve
against — the comment says where it goes when one does; the key refusal is inert for any loader
that produces no schema, so a harness loader accepts anything (documented, not theoretical); the
deferral window is exactly one tick and `TimeInForce` expiry is untouched; F-35's no-price-
improvement half is accepted, not fixed; F-31 (the fixture that reaches the network — an
`alpaca … "unauthorized."` line still shows up in `test_runs.py` output) was left alone by
instruction, as its own small commit; `/healthz` gained no dependency, and no DB column or
migration was written.  Budget restated below: the two records here are **114 + 63 lines** and this edits the
budget sentence in place, deleting nothing, on the owner's instruction of 2026-11-29 in the P2-1
task ("预算行按 wc -l 如实重述，不许删任何已有内容腾地方"), which continues the P2-0 suspension of
the add-one-delete-one rule.  Measured, not estimated: `git diff --numstat` for this file is
**184 added / 2 removed** — the 2 being the budget sentence above, restated in place with its
chain and rulings carried forward — and `wc -l` reads **556** where it read 374 at P2-0's record.

### P2-1 review round 2 — FIFO gets its own gate, and a label that tells the truth (2026-11-29)

One MUST-FIX, one condition, one small fix. Measured, all three.

**MUST-FIX — the refusal depends on arrival order, so arrival order is now measured.** G-DET
gained a second leg (`p2b-gdet/det_leg2.py`, `gdet_leg2.py`, `control_leg2.py`,
`make_projection_leg2.py`; leg 1's scripts untouched and its artifacts only regenerated by the
post-fix re-run, byte-identical (`cmp` silent), and leg 2's projector
*imports* leg 1's rather than copying it, because two definitions of "identical" is how two
legs start disagreeing about something other than the code). Construction: BTC/USD, 1m, 12
bars of leg 1's triangle seed; `slippage_bps=10`, `commission_bps=10`,
`initial_cash=200000.00`; two LIMIT BUYs emitted on one tick — A qty 3 @ 42000.00 (cost
126126.00), then B qty 2 @ 42010.00 (cost 84104.020). Each fits alone, both cannot be paid in
either order, so exactly one is refused and *which one* is the whole question; the two differ
in qty and price deliberately, so a swap cannot hide behind the shared first-appearance id
map. Reference: **3/3 identical on memory and postgres, and 6/6** (`gdet_leg2_stability6.log`),
`sha256[:16]=a45fccbb9f53d801` (runs=6 distinct=1 fills=1 equity=12, 707 bytes). The 0-4 ms
jitter control on the strategy side is GREEN on both logs: wall-clock between two decisions
does not renumber the queue. What the review was really about: injecting a random 0-4 ms await
inside the *spawned* place-order handler made the pre-fix code refuse **the other order**
(`control_leg2_seam_memory.log`, `first difference: fills[0].qty: run_1='3' vs run_2='2'`) —
same config, different trade. So the plain leg's stability was real but *unprotected*: the
queue write lived in a task and FIFO meant "whichever coroutine the loop started first". The
write moved into the inline event-log callback (`greta_service.py` `_on_place_order` →
`_queue_intent`; the comment names this control), leaving only `orders.Placed` scheduled — it
decides no money. After: the same seam control GREEN (3 reps × 3 runs memory, 3 runs
postgres), leg 2's hash **unchanged** at `a45fccbb9f53d801` (projections byte-identical
before/after), leg 1 still `ec8e0f69b5b3ddf7` and byte-identical to
`p2a-gdet/projection_p2a.json`. Pinned in-repo by
`test_fill_visibility.py::TestArrivalOrderIsEventOrder`; its first test read
`assert [] == ['inline-1']` against 25f22e1 (observed in a throwaway detached worktree, since
removed).
**Scope, narrowed on review round 3 (2026-11-29) because the earlier wording was wider than the proof**: what was proven is determinism **for orders appended from a single strategy callback** — one tick, one action list, which is leg 2's shape. Two concurrent `on_data` tasks (a multi-symbol strategy, each `data.WindowReady` spawning its own task) still race to append, and pooled-Postgres delivery order was never measured (both legs run the no-pool `app.py:88` setup). That uncovered shape is **F-38**, owned by **P2-5**, with a multi-symbol seam control as its red-first check, and it must close before any multi-symbol paper run. Found while narrowing it: `_on_place_order` returned silently on a malformed payload — an order disappearing without a trace, F-24's shape. It now logs the run id and the error (**F-39**, partly closed here; a visible rejection still belongs to P2-4). The sibling test's pre-fix red is **inferred, not seen** — pre-fix has no
`_emit_placed` to patch.

**Condition — the eight green conversions each get a red condition or lose the gate claim.**
Each site now carries a literal "What turns this red:" line naming a mutation:
`test_fill_simulator.py` (the zero-cost fixture, both market-at-open tests, and the two limit
tests whose conditions are deleting the `_cap_to_limit_bound` call, moving the slippage
recompute above the cap, or computing commission off the pre-cap price);
`test_time_semantics.py` (fixture + the market hand-arithmetic test: a blanket one-bar delay,
or `_get_market_price` answering `fill_at="open"` with a leg other than the open);
`test_greta_service.py` (stats fixture, `test_win_rate_computed`, `test_profit_factor_computed`:
drop the fixture's cost config, or charge one leg instead of both).
`test_run_manager_backtest.py` already named its condition at the assertion — an ignored
`initial_cash` reads 100000 against 1234.56. `test_models.py::test_default_values` is
re-scoped in the review's own words: a lock on the declared fallback, **not** a gate. Honest
re-count for G-COST: gates are the cap pair, the cash refusal and FIFO, the visibility pair,
the run-config end-to-end numbers, the end-of-run flush, F-36, and leg 2; the zero-cost
market-at-open assertions, `test_time_semantics`, and `test_models` are locks and never could
have been gates.

**Small fix — `finalize()` no longer reports as persistence.** Observed red on the shipped
shape: `assert 'persistence' not in 'result persistence failed: deferred fills could not be
landed'`. Attribution against the premise: the run does reach ERROR and emits `run.Error` —
what it did was mislabel a vanished trade as a database problem, which is the harmful part
(F-24's habit of putting a failure in a benign-looking bucket). `run_manager.py` now has two
stages and two labels (`Final fill flush failed: …` vs `Result persistence failed: …`),
pinned by `test_run_config_costs.py::TestFinalizeFailureIsNotCompletion`.

Suite after the round: **1312 passed / 0 failed / 6 skipped**, coverage **91.14%**,
`backend-lint.sh` exit **0**, mypy clean over 84 files. Still unproven: nothing here exercises
live/paper — the cash rule and this ordering rule are `GretaService`-only, and Veda's buying
power is untouched.

### P2-3 + F-34 — one choke point on live money, and a lane that can fail (2026-11-29)

**P2-3 — `AlpacaAdapter.__init__` refuses `paper=False`** unless `WEAVER_ALLOW_LIVE=1` is in the process
environment: `src/veda/adapters/alpaca_adapter.py:139-146` raises `LiveTradingNotPermitted`
(`src/veda/exceptions.py:36-51`), and the message names all three things that were refused — the host it would
have targeted (`https://api.alpaca.markets`), the flag value (`paper=False`), and the variable that was missing.
The constant is read from `os.environ` only (`:78`), never from `RunConfig`, `AlpacaConfig` or `.env`, so no
stored run and no credential file can switch it on: turning it on is an act performed on the machine that starts
the process. The check sits at the one assignment of `_paper` (`:153`), and both exchange-reaching sites derive
from that flag — the SDK's own live/paper switch in `connect()` and the hand-rolled activities URL — so one
check covers both, which the hostname check v2 §3 rejected would not. It runs before any client object exists,
so a refused construction cannot have sent a request.

**Red first, observed** (`scratch/d0-baseline-20261128/p2c-gdet/red.log`): the two refusal assertions failed
`DID NOT RAISE VedaError`, and a probe against the **pre-fix** code shows the configuration was not merely
accepted — it built a **live** client: `TradingClient(paper=False)` recorded, and
`https://api.alpaca.markets/v2/account/activities` recorded as the URL the activities call would have used
(`p2c-gdet/prove_prefix_constructs_live_client.py`). Fake credentials throughout, and the SDK classes plus
`httpx.AsyncClient` were replaced by recorders, so nothing left the process before or after the fix either way:
the claim is only about **which object got built with which flag**, and that is observed, not inferred. The same
probe after the fix refuses at construction with the recorder empty. Two controls in the same file (`paper=True`
unchanged; `paper=False` allowed once the env flag is set) were green **before** the fix too — they are controls,
and are labelled as controls rather than counted as red-first. One pre-existing test needed the opt-in:
`tests/unit/veda/test_alpaca_connection.py::test_connect_live_mode_passes_paper_false` asserts the flag reaches
`TradingClient`, and P2-3 is what made the opt-in a precondition of ever holding that object.

**Limits, in the words the comment carries** (`alpaca_adapter.py:122-138`, repeated in
`tests/unit/veda/test_alpaca_live_guard.py`'s module docstring and on the exception class): **this is one choke
point, not a network boundary.** It stops this code path; a process determined to reach live trading opens its
own `httpx` request with the same keys and nothing here notices — `grep -rniE
"denylist|allowlist|whitelist|blocklist" src/` hits one timeframe whitelist and this very comment, nothing else.
The real boundary is the one G-LIVE names: a machine this agent cannot reach, and going live being an explicit
human act. This row is not "live trading is isolated" and the guard says so where it is written.

**F-34 — the Alpaca lane can now fail.** `scripts/ci/alpaca-integration.sh` refuses to report success without
credentials: absent key or secret, or a template placeholder, prints `NOT EXECUTED: paper credentials not
configured` and exits 1; only then does it `exec pytest tests/integration/veda/ -v --timeout=60`. It gates
presence, never validity, and prints no value (D-11). `alpaca-integration.yml:44,51,58` installs from
`docker/backend/requirements.lock.txt` — the same lock Backend CI installs, not a version typed from memory —
calls the script, and the pip cache key now hashes the lock too, because keying on the unpinned files would let
a stale cache shadow the pin (D1 measured exactly that). Locally observed the same day: **pre-fix**, the old step
command with no secrets was `6 skipped` and **exit 0** — the fake green, measured rather than described;
**post-fix**, the script exits **1** with the `NOT EXECUTED` line, and again with placeholder credentials. The
positive branch was exercised with a stub `pytest` on `PATH` so its command line is observed without sending
anything to `paper-api.alpaca.markets` under junk keys. **GitHub-side behaviour is not verified**: no push, no
runner observation — the YAML was parsed and the two steps read back, and that is the whole of it. Consequence,
stated so it is not a surprise: on a repo where those secrets are unset this lane is now **red** on push/PR
instead of silently green; forks stay excluded by the `if:` already in the file. Pinned in-repo by
`tests/unit/test_alpaca_lane.py` (subprocess exit code + message, workflow runs the script rather than raw
pytest, install and cache key on the lock).

**Measured**: suite with DB **1319 passed / 0 failed / 6 skipped** (P2-1's 1312 + 7 new tests), re-run after the
last edit; `backend-lint.sh` exit **0** (ruff check, ruff format, mypy clean over 84 files). **G-DET not re-run,
deliberately**: the diff is `alpaca_adapter.py`, `exceptions.py`, two test files, one script, one workflow — no
`greta/`, no `clock/`, no `run_manager`, so neither leg's projection can move; had any of those been touched both
legs (`p2b-gdet/`, `ec8e0f69b5b3ddf7` / `a45fccbb9f53d801`) would have been re-projected.

**Not done / not proven**: the **host-level egress denylist** that G-PAPER (d) and D-9's correction name as
P2-3's deliverable **was not built** — v2 §3 replaced "guard the hostname" with "guard the flag", so what landed
is the choke point plus its labels, and nothing in this repo still blocks a packet to `api.alpaca.markets`.
**Corrected on review (2026-11-29): that sentence was false** — this commit edits §0's D-9 and §1's F-34 as well, which is where the closed-status and the guard's real shape are recorded; §5 is not the only place this stage wrote.
GitHub-side behaviour of the lane unverified. `scripts/ci/**` deliberately **not** added to this lane's path
filters — and the reason is stronger than the one first given: `scripts/ci/**` is **already** in `backend-ci.yml`'s path filters and `tests/unit/test_alpaca_lane.py` runs the real script there, so a change to the script is covered without widening this lane's trigger surface. The
lane's positive branch was never run against the real paper API in this session.

**Two facts the first record missed, both found by the substitute reviewer from outside this session.** (a) **The
secrets are already configured on this repo** — `ALPACA_PAPER_API_KEY`/`SECRET` and also `ALPACA_API_KEY`/`SECRET` (the
live pair) are present as repository secrets, and three runner logs (`46222715964`, `46222378578`, `46219731462`,
2026-11-29 ≈03:59) show the **old** bare-pytest step printing `6 passed` — **real orders against the real paper account,
on every push, reported green**. So "this lane is red until the secrets are set" is wrong for this repo: it is red only
on credless clones and forks, and green here, executing six paper orders per run. F-34's "runs zero tests" is scoped to
the credless case accordingly. Whether the **live** pair belongs in this repo's secrets at all is an owner question
raised by (b), not something to decide quietly. (b) **A behaviour change this stage caused and did not mention**: boot
picks `mode = "paper" if has_paper_credentials else "live"` (`app.py:191`), so a deployment with the **live pair only**
now hits the guard at `app.py:193`, which is **outside** the `try` at `:195` — startup fails instead of taking the
warning path. Fail-closed is the right direction, and it closes a route that previously constructed a live adapter and
connected, but it is **untested**: **P2-2's loader must handle live-only credentials explicitly** (refuse with a named
reason during config, not fail at adapter construction) and carry a test for exactly that shape. P2-2's credential loader is
untouched (next item, separate acceptance). No DB column, no migration, `/healthz` unchanged, no credential file
opened and no secret value read.

**Re-entry checklist**: `git log --oneline origin/main -5` → §0 plus the unmet gates → `bash
scripts/ci/check-all.sh` (the smoke lane fails per F-27) → start at the first unmet gate.
