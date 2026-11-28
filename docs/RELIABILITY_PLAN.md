# Weaver Reliability Plan (2026-11-28)

> Authoritative for the work order (D0…D5, then P2) and the gates below; it **supersedes the
> M15→M16→M17 ordering** in `MILESTONE_PLAN.md`, which stays authoritative for history/counts.
> Budget 200 lines, **checked with `wc -l`**: the disease this plan treats is writing about the
> project instead of building it (47,513 doc lines vs 15,913 code lines), so adding a line requires
> deleting one. The budget itself moved 150→190→200 as reviews added verified defects. No sibling
> document.

## 0. Locked Decisions

| # | Decision | Given | Enforced by |
| --- | --- | --- | --- |
| D-1 | **No funded live trading. Ever.** Alpaca **paper** only. | Owner, 2026-11-28 | §P2 gate **G-PAPER** (five layers; intent is not a control) |
| D-2 | Bursts, not velocity (gaps of 267 / 239 / 229 days). Every stage = one sitting, local, no secrets. | `git log` | Gates below |
| D-3 | No Alpaca key at plan time. Everything before P2 is credential-free. | Owner | D4 uses a keyless public source |
| D-4 | Do not quote any Sharpe/return produced before **G-DET**, **G-WINDOW**, **G-COST** pass. | F-3/F-4 | — |
| D-5 | No change lands without: 方案 → 计划 → external review of both → change → review of the diff; checkpoint review at stage boundaries. **A reviewer that does not answer is not approval.** | Owner, 2026-11-28 | `Reviewed-by: <reviewer> <verdict> <path>` in each commit message; stage verdicts in §5. Gate route is `claude-relay/claude-opus-5-5`, substituted by `openai-codex/gpt-6-astra` while that route is down — and additions from the substitute are treated as new requirements needing their own proof, because its bias is over-engineering |

## 1. Verified Defect Index

Line-by-line on 2026-11-28 @ `fb68da8`. Corrected 2026-11-28 after external review by
`claude-opus-5-5`: **F-3 was overstated and is re-scoped; F-18/F-19 are new.**

| ID | Defect | Evidence | Fix |
| --- | --- | --- | --- |
| F-1 | Strategy orders always fail, silently: producer omits `run_id`/`client_order_id`, consumer indexes them, exception swallowed | `marvin/strategy_runner.py:214-221`, `glados/services/domain_router.py:86-96`, `veda/veda_service.py:416-417`, `events/log.py:395-409`; admitted in `tests/e2e/test_paper_flow.py:7-8` | P2 |
| F-2 | No bar-ingestion path: `save_bars` has no non-test caller; e2e inserts raw SQL | `walle/repositories/bar_repository.py:65`, `tests/e2e/conftest.py` | D4 |
| F-3 | **Timestamp semantics are shifted one bar.** `ClockTick.ts` is the bar *open*; the window filter `<=` hands the strategy the still-forming bar's full OHLC**V**; positions and the equity curve are marked with that bar's `close`, i.e. a price that only exists one bar later → drawdown/Sharpe are marked ahead. **Market-order fills are NOT front-running** (orders queue at T, fill at the next `advance_to` on bar T+1's `open`, which is exactly when bar T's close becomes knowable — the standard convention). So a strategy using `high/low/volume` is contaminated and the risk metrics are optimistic, but fill prices are honest | `glados/clock/base.py:29`, `greta/greta_service.py:282,392-397,230-239`, `glados/clock/realtime.py:68-80`, `greta/models.py:33` | D3 |
| F-4 | Costs/cash unenforced: `GretaService` built without `fill_config`/`initial_cash` → slippage and commission are structurally 0; `_cash` unvalidated (infinite overspend); matching ignores `volume`; a missing bar silently reuses the previous one | `run_manager.py:502-506`, `greta/greta_service.py:492-496,225-231` | D4b |
| F-5 | Backtests not reproducible: tick work is spawned detached (`spawn_tracked_task`), the tick handler awaits two calls and drains nothing, the drain loop sits **after** `clock.wait()`. `enable_backpressure()` exists but `acknowledge()` has no caller outside its own 3 tests → enabling it deadlocks | `run_manager.py:538-548,550-556`, `greta/greta_service.py:249-254,322-327`, `marvin/strategy_runner.py:108-113`, `clock/backtest.py:97-108,131-148` | D2 |
| F-6 | Strategy market data is unseeded `random`, including for **paper/live** runs; credential-free order/candle endpoints return hard-coded fakes; `/healthz` is a constant | `glados/app.py:57,227-231,257-260`, `services/market_data_service.py:48`, `services/order_service.py:64,87`, `routes/health.py:16-24` | **D5 (banner) + P2 precondition** |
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
| F-19 | **A second, unbounded look-ahead channel**: the `FetchWindow` emitted from `on_data` is sent without a tick, so it carries no `as_of`, and the no-`as_of` branch returns the **whole bar cache sorted**, future bars included | `marvin/strategy_runner.py:155-161`, `greta/greta_service.py:285-286` | D3 |
| F-20 | Placeholder values in `docker/example.env` are non-empty (`ALPACA_LIVE_API_KEY=your_api_key`) and `has_live_credentials` is just a non-empty test → copying the template reads as "live configured" | `docker/example.env:33-35`, `config.py:124-128` | G-PAPER |
| F-21 | **A unit test reaches the broker**: `tests/unit/glados/services/test_event_pipeline.py::TestLiveFetchWindowClosedLoop` makes a real HTTP call through `alpaca/common/rest.py:201`, and the run logs `VedaService connect failed (mode=paper)` — one of the two D0 failures is this, and it is F-20 made visible | `baseline.md`, `glados/app.py:129` | D5 |
| F-22 | **Two tests fail on the resolved dependency set; which side is at fault is undiagnosed.** Observed: with `fastapi==0.165.0` (allowed by `requirements.txt:6`'s `>=0.109.0`) the tests' `[getattr(r,"path",None) for r in app.routes]` sees 8 `fastapi.routing._IncludedRouter` entries with no `.path`, so only the 4 docs routes are visible; reproduced outside pytest, and the routers *are* registered (`app.py:393-400`, `health.py:13`). **Not established**: whether the app regressed, the test introspection was always fragile, or both | `baseline.md`, `tests/unit/glados/test_app.py:63` | D1 (diagnose before choosing a fix) |

**Keep, do not rewrite**: immutable `Envelope`; per-run lifecycle and cleanup ordering
(`run_manager.py:227-266`); AST strategy loader; `NUMERIC(18,8)` + `Decimal` ledger; 8 linear
alembic revisions; `get_by_client_order_id` already exists (`veda/persistence.py:135`) — use it;
`tests/unit/greta/test_fill_simulator.py` as the assertion-style template. **Constraint, not a
defect**: `/healthz` is the compose healthcheck for the e2e stack (`docker-compose.e2e.yml:52-58`,
`:73-93`) and is probed by `scripts/ci/compose-smoke.sh:58,66` — probing the broker there bricks
both pipelines whenever no key is present.

## 2. Week 1 — each day stands on its own

**D0 · Baseline, then fix the door — ✅ done 2026-11-28, G-BASE met.** Measured numbers are in §5;
full record at `scratch/d0-baseline-20261128/baseline.md`. The suite had never been run: it is
**3 failed / 1105 passed / 6 skipped** against a real DB (coverage 89.39%, gate 80) and
**202/202 green** in the frontend. The door is fixed by reading the script: README:112-139 named a
nonexistent file and advertised `--keep-up` / `--no-build` that no code parses; its remaining
bullets check out against `scripts/ci/compose-smoke.sh:47-51,58-75`. The smoke run itself was
**not** executed — that moved to D1, so this gate is source-verified only.

**D1 · Restore the pipeline (~half day).** `push: branches: [main]` on backend/frontend CI;
`scripts/ci/**` in every path filter (`backend-ci.yml:4-11`, `frontend-ci.yml:4-7`,
`compose-smoke.yml:4-12`, `e2e.yml:4-12`; `alpaca-integration.yml` already has push); the one-time
**compose smoke execution** moved here from D0; and the backend **lockfile, brought forward from
"D1 and later" into D1** — its justification is reproducibility and CI/local parity, which D0
showed are absent. **It is not F-22's fix**: freezing today's set pins today's failures too, so
F-22 still needs its own diagnosis before anyone chooses between changing the dependency range and
rewriting the assertion. *Removed after D0*: "drop `--ignore=tests/ci`" is a no-op (F-14).
**Gate G-CI**: a push runs all four workflows, and editing a CI script triggers CI.

**D2 · Determinism (~half day).** Do not enable backpressure. Move the pending-task drain into the
tick handler — **mind the constraint the reviewer found**: the tick callback is wrapped in
`asyncio.wait_for(..., timeout=30.0)` (`clock/base.py:66`, `backtest.py:121`), so a drain inside
`on_tick` inherits that 30 s cap; decide whether to parameterize it or drive one tick per cycle from
`run_manager`. Then delete the mechanism
**including its residue** (`clock/backtest.py:55-57,80,97-108,132-148` — not just 97-108) and the
3 tests that are its only callers (`tests/unit/glados/clock/test_backtest.py:360,393,446`).
**Gate G-DET**: same config, 3 consecutive runs → byte-identical `fills` and `equity_curve`, on
**both** `InMemoryEventLog` and Postgres (an in-memory-only pass is a false green).

**D3 · Time semantics, redesigned not flipped (~half day).** `<=`→`<` **alone is wrong**: since
fills already land on bar T+1's open (F-3), shifting the window left would make backtests fill one
bar later than reality — pessimistic bias replacing optimistic bias. Choose one convention and make
the whole chain agree: either (a) `ts` = bar open, windows expose only bars strictly before `ts`,
and fills execute on the next `advance_to` (keeps today's fill behaviour, drops the forming bar and
its `high/low/volume`); or (b) `ts` = bar close. Also close F-19: the no-`as_of` branch must not
return an unfiltered cache. Warm-up shortfall is a **separate, pre-existing** issue on `main`
(only one extra tick is needed after (a), not `slow_period`), so schedule it independently.
**Gate G-WINDOW**: an assertion that every bar a strategy sees at tick T is finalized as of T, and
that the no-`as_of` path cannot return future bars; **it fails on `main`**.

**D4 · Ingestion (~1 day).** One module: source payload → canonical `Bar` → `save_bars`. Two schema
facts shape it: unique on `(symbol, timeframe, timestamp)` (`walle/models.py:101`), and
`ON CONFLICT DO NOTHING` (`bar_repository.py:97-98`) means a revised candle can never overwrite —
decide once, bars immutable (keep it) or `source` joins the key; do not keep it while expecting
refresh. Rules: the alias table and timeframe whitelist live here and **generate** the strategy
`config_schema` enum (F-17), unknown timeframe raises (never the silent 1m fallback at
`market_data_service.py:75-82`); three pre-insert asserts (tz-aware; aligned to `tf` — greta fetches
by exact key at `:229`, so a misaligned bar is invisible and the previous one is reused;
`ts <= now - tf`); after insert diff expected vs `get_bars` reporting
`{requested, inserted, existing, missing_intervals}`, which is also what makes F-16 visible; stamp
source + fetch time on results, because backtest data and paper fills come from **different venues**
and an unlabelled result invites "this is what it earns on Alpaca".
**Gate G-INGEST**: a real symbol with ≥1 year ingested, gaps reported; offline fixtures for wrong
granularity, misaligned timestamp, unconfirmed bar.

**D4b · Costs and cash (~half day, this is what makes numbers mean anything).** Inject
`fill_config` + `initial_cash` from `run.config` into `GretaService` (`run_manager.py:502-506`
currently passes neither, so slippage and commission are structurally 0 — see `greta/models.py:25-30`
for the defaults); reject a buy that exceeds cash (`greta_service.py:492-496` only adds and
subtracts today).
**Gate G-COST**: a 5-bar hand-written backtest with `commission_bps=10` asserts
`total_commission > 0` and the exact fill price; a buy-everything case cannot drive `_cash`
negative. Zero network, runs on a laptop.

**D5 · Stop lying (~half day, three items).** healthz → DB-only; new `/status` with
`paper | mock | not_configured` (`tests/unit/glados/routes/test_health.py`, 4 tests, become
"DB down → 503"). Remove `annualized_return`, `bars_in_position`, `simulation_duration_ms` from
schema + UI (`greta/models.py:112,136`, `glados/schemas.py:140,161`, `haro/src/api/types.ts:76,97,111`,
`haro/src/components/runs/BacktestStatsCard.tsx:49`); **set** `bar_index` from its caller. Fix F-9
so crypto stops returning an empty list posing as normal.
**Gate G-TRUE**: nothing on screen silently fabricates; degraded state is visible.
**Deferred deliberately**: the `WEAVER_ALLOW_MOCKS` teardown — `tests/unit/glados/conftest.py:57`
defaults `veda_service = None`, so 9 candle + 23 order route tests assert on mock output (≤50 with
`MockExchangeAdapter`); a P2-era, domain-by-domain job.

## 3. P2 — Orders That Actually Leave (needs the key)

**Precondition P2-0 (blocks everything else in P2): paper runs must stop eating `random` candles**
(F-6: `app.py:227-231`). Without it, "run paper for a full session" measures a strategy trading a
random walk, and G-PAPER-SOAK is meaningless.

F-1, F-12, F-13. **"Persist-then-submit" is dropped as a design**: with a non-atomic outbox (F-10),
no relay, no offsets consumer and no order-level recovery, it converts "unclaimed position at the
exchange" into "unclaimed PENDING row in the DB". What removes the bug instead:

- `client_order_id` = deterministic **uuid5** (`String(36)` at `walle/models.py:124-125` cannot hold
  a composed `run_id:symbol:n`); idempotency read from the **DB** via the existing
  `get_by_client_order_id` (`veda/persistence.py:135`), not the in-memory `order_manager.get_order`
  (`:159`) that is empty after every restart; adoption at startup by scanning open orders
  (`alpaca_adapter.py:331-333` has no key filter);
- timeout → `UNKNOWN`, never `REJECTED`, then re-query by key — Alpaca treats the key as idempotency
  and rejects duplicates, so a blind resend is wrong
  ([tool docs](https://glama.ai/mcp/servers/alpacahq/alpaca-mcp-server/tools/place_crypto_order));
  plus `PARTIAL_FILL`, a corrected status map, `Decimal` end to end, flatten (`:552`).

**G-PAPER — D-1 made mechanical.** (a) delete the live path: the
`mode = "paper" if has_paper_credentials else "live"` fallback (`app.py:114`), the live credential
fields (`config.py:82,111,124-128`) and `docker/example.env:33-35` (F-20: the placeholders already
read as configured); (b) config fails closed on any non-empty `ALPACA_LIVE_*`; (c) **main control**:
`AlpacaAdapter.__init__` raises unless `paper is True` — the only place a real client is built
(`:157-161`); asserting the config `base_url` proves nothing (F-8); (d) egress as a **denylist**
forbidding `api.alpaca.markets`, since an allowlist of `paper-api.*` would cut off market data on
`data.alpaca.markets` (`:81,:85`); (e) `is_paper` on `/status` and in the Haro header. Plus two
review additions: a **server-side** proof the account really is paper (paper account numbers are
said to start with `PA` — **unverified; confirm against Alpaca docs first**, because (a)–(c) only
prove what we *requested*), and a **reverse test**: a live key in a paper field must refuse start.

**Gates that run without a key**: fault-injecting fake adapter → timeout yields `UNKNOWN` with a
claimable local row (today `:278-285` yields `REJECTED`); official activity payloads as fixtures →
`PARTIAL_FILL` parses and `done_for_day` ≠ `FILLED`.
**G-PAPER-SOAK (needs the key, not to be faked)**: one full paper session + deliberate restart +
network-cut drill, ending with an empty local↔exchange diff.

## 4. Deliberately Cut / Deferred

M15-4…15-10, 15-12…15-17; M16-6…16-9; M17-8, 17-10…17-12; `PORTAINER_UI_RESEARCH.md`;
`docs/archive` (1.5 MB) unmaintained; `docs/TEST_COVERAGE.md:220-231` deleted not corrected;
`events/offsets.py`'s `PostgresOffsetStore` deleted unless a relay lands in the same change; the
backpressure mechanism (D2). F-10 stays deferred **until P2 has a working order flow** — repairing
replay for a path that never worked optimizes a fiction. Convert `test_paper_flow.py:7-8`'s honest
"orders are silently dropped" to `xfail` on F-1 rather than delete the record of it.

## 5. Measured Baseline and Honest Boundaries

Measured 2026-11-28, CPython 3.13.11 (uv), throwaway `postgres:16` on `127.0.0.1:15599` with no
volume, dev compose never started: `backend-lint.sh` **exit 0** · `db-migrate.sh` **exit 0** ·
`backend-test.sh` **3 failed / 1105 passed / 6 skipped, coverage 89.39%** (gate 80) · same script
without `DB_URL` **11 failed / 949 passed / 61 skipped / 93 errors, 81.26%** · frontend
`npm ci`+`npm test` **202/202**, eslint clean. The 6 skips are `tests/integration/veda/test_alpaca_paper.py`,
which need a real paper key. Failures and their one-line causes: F-21 and F-22. Everything above
this line is a measurement; **the "all green / 1114+202 passing" claims in README's milestone log
and `MILESTONE_PLAN.md` are false** and remain uncorrected — out of D0's scope.

Still unverified: the compose smoke run (moved to D1), `tests/e2e` and `tests/ci` (never observed
to pass or fail), `TEST_COVERAGE.md`'s numbers (three different hand-copied values elsewhere),
GitHub secrets and branch protection, whether `alpaca-integration` ever ran, the ~50
mock-dependent-test estimate, and G-PAPER's `PA`-prefix idea (memory-based; check Alpaca docs).

**Re-entry checklist**: `git log --oneline origin/main -5` → read §0 and the unmet gates →
`bash scripts/ci/check-all.sh` (the README smoke entry point is fixed as of this commit, but has
not been executed yet) → start at the first unmet gate.
