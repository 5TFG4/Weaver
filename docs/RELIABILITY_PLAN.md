# Weaver Reliability Plan (2026-11-28)

> Authoritative for the work order (D0…D5, then P2) and the gates below; it **supersedes the
> M15→M16→M17 ordering** in `MILESTONE_PLAN.md`, which stays authoritative for history/counts.
> Budget: 190 lines — this project's failure mode is writing about itself (47,513 doc lines vs
> 15,913 code lines). Amended once, 2026-11-28: the budget went 150 → 190 because external review
> added three verified defects; if a future edit needs more room, delete a §2/§4 paragraph first.
> Extend the table; do not start a sibling "authoritative" document.

## 0. Locked Decisions

| # | Decision | Given | Enforced by |
| --- | --- | --- | --- |
| D-1 | **No funded live trading. Ever.** Alpaca **paper** only. | Owner, 2026-11-28 | §P2 gate **G-PAPER** (five layers; intent is not a control) |
| D-2 | Bursts, not velocity (gaps of 267 / 239 / 229 days). Every stage = one sitting, local, no secrets. | `git log` | Gates below |
| D-3 | No Alpaca key at plan time. Everything before P2 is credential-free. | Owner | D4 uses a keyless public source |
| D-4 | Do not quote any Sharpe/return produced before **G-DET**, **G-WINDOW**, **G-COST** pass. | F-3/F-4 | — |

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
| F-14 | CI does not cover `main`: 4 of 5 workflows trigger on `pull_request` only; `scripts/ci/**` is in no path filter; `tests/ci` is `--ignore`d by the CI script itself; ~55 SQL tests skip silently without `DB_URL`; `parametrize` appears 0 times | `.github/workflows/*.yml`, `scripts/ci/backend-test.sh:7`, `tests/conftest.py:196-201` | D1 |
| F-15 | Never-computed fields persisted and displayed: `annualized_return`, `bars_in_position`, `simulation_duration_ms`; `FillSimulation.bar_index` unset by its caller | `greta/models.py:112,136,166`, `run_manager.py:182,201` | D5 |
| F-16 | Reported `total_bars` is a **tick count** (appended per tick at `:551`), so data gaps cannot surface in any summary | `greta/greta_service.py:562,383,551` | D4 |
| F-17 | Run creation rejects any symbol outside five hard-coded values → a real universe fails validation, not data | `marvin/strategies/sma_strategy.py:34`, `sample_strategy.py:30-36` | D4 |
| F-18 | **The documented local entry point does not exist.** `README.md:117,124,127` tells you to run `scripts/ci/compose-smoke-local.sh` with three option examples; that file is not in the repo (the real one is `compose-smoke.sh`) | `ls scripts/ci/`, `README.md:112-131` | D0 |
| F-19 | **A second, unbounded look-ahead channel**: the `FetchWindow` emitted from `on_data` is sent without a tick, so it carries no `as_of`, and the no-`as_of` branch returns the **whole bar cache sorted**, future bars included | `marvin/strategy_runner.py:155-161`, `greta/greta_service.py:285-286` | D3 |
| F-20 | Placeholder values in `docker/example.env` are non-empty (`ALPACA_LIVE_API_KEY=your_api_key`) and `has_live_credentials` is just a non-empty test → copying the template reads as "live configured" | `docker/example.env:33-35`, `config.py:124-128` | G-PAPER |

**Keep, do not rewrite**: immutable `Envelope`; per-run lifecycle and cleanup ordering
(`run_manager.py:227-266`); AST strategy loader; `NUMERIC(18,8)` + `Decimal` ledger; 8 linear
alembic revisions; `get_by_client_order_id` already exists (`veda/persistence.py:135`) — use it;
`tests/unit/greta/test_fill_simulator.py` as the assertion-style template.
**Constraint, not a defect**: `/healthz` is the compose healthcheck for the e2e stack
(`docker-compose.e2e.yml:52-58`, `:73-93`) and is probed by `scripts/ci/compose-smoke.sh:58,66` —
probing the broker there bricks both pipelines whenever no key is present.

## 2. Week 1 — each day stands on its own

**D0 · Baseline, then fix the door (~1 h).** The suite has never been run in this session, so
nothing is known about today's pass/fail state. Run backend + frontend tests locally **before**
adding any gate, and write the result into §5. Fix F-18 so the README's own instructions work.
**Gate G-BASE**: a documented single command sequence runs green (or its failures are listed
here, with reasons). *Without this, every later red gate is ambiguous.*

**D1 · Restore the pipeline (~1 h).** `push: branches: [main]` on backend/frontend CI;
`scripts/ci/**` in every path filter (`backend-ci.yml:4-11`, `frontend-ci.yml:4-7`,
`compose-smoke.yml:4-12`, `e2e.yml:4-12`; `alpaca-integration.yml` already has push); drop
`--ignore=tests/ci` (`scripts/ci/backend-test.sh:7`). **Deferred out of D1 on review advice**:
the backend lockfile — `pyproject.toml:12` says `>=3.13`, images pin 3.13, host is 3.14, so
resolving one can eat the whole sitting on wheels. Do it after G-BASE proves the env.
**Gate**: a push runs all four workflows; editing a CI script triggers CI.

**D2 · Determinism (~half day).** Do not enable backpressure. Move the pending-task drain into the
tick handler — **noting the constraint the reviewer found**: the tick callback is wrapped in
`asyncio.wait_for(..., timeout=30.0)` (`clock/base.py:66`, `backtest.py:121`), so a drain inside
`on_tick` inherits a 30 s cap. Decide explicitly: raise/parameterize the timeout, or drive one
tick per cycle from `run_manager` instead of from inside the callback. Then delete the mechanism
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

**D4 · Ingestion (~1 day).** One module: source payload → canonical `Bar` → `save_bars`. Schema
facts that shape it: unique on `(symbol, timeframe, timestamp)` (`walle/models.py:101`);
`ON CONFLICT DO NOTHING` (`bar_repository.py:97-98`) so a revised candle can never overwrite —
decide once whether bars are immutable (keep DO NOTHING) or add `source` to the key; do not keep
DO NOTHING while expecting refresh to work. Rules: symbol alias table + timeframe whitelist live
in this module and **generate** the strategy `config_schema` enum (F-17); unknown timeframe raises
(`market_data_service.py:75-82` currently falls back to 1m silently); three pre-insert asserts
(tz-aware; aligned to `tf` because greta looks bars up by exact key at `:229`; `ts <= now - tf`);
after insert, diff the expected series against `get_bars` and report
`{requested, inserted, existing, missing_intervals}` — this is also what makes F-16 visible.
Record source + fetch time on the result: backtest data and paper fills come from **different
venues**, so a result without a source label invites "this is what it earns on Alpaca".
**Gate G-INGEST**: a real symbol with ≥1 year ingested, gaps reported; offline unit tests using
hand-written fixtures cover wrong-granularity rejection, misaligned timestamp rejection,
unconfirmed-bar drop.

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
**Deferred deliberately**: the `WEAVER_ALLOW_MOCKS` global teardown — `tests/unit/glados/conftest.py:57`
defaults `veda_service = None`, so 9 candle + 23 order route tests assert against mock output (up to
~50 with `MockExchangeAdapter`); a P2-era, domain-by-domain job.

## 3. P2 — Orders That Actually Leave (needs the key)

**Precondition P2-0 (blocks everything else in P2): paper runs must stop eating `random` candles**
(F-6: `app.py:227-231`). Without it, "run paper for a full session" measures a strategy trading a
random walk, and G-PAPER-SOAK is meaningless.

F-1, F-12, F-13. **"Persist-then-submit" is dropped as a design**: with a non-atomic outbox (F-10),
no relay, no offsets consumer and no order-level recovery, it converts "unclaimed position at the
exchange" into "unclaimed PENDING row in the DB". What removes the bug instead:

- deterministic **uuid5** `client_order_id` — the column is `String(36)` (`walle/models.py:124-125`)
  while `run.id` is `String(100)`, so any `f"{run_id}:{symbol}:{n}"` scheme overflows at insert;
- idempotency against the **DB** via the existing `get_by_client_order_id`
  (`veda/persistence.py:135`), not the in-memory `order_manager.get_order` (`:159`, used by
  `veda_service.py:181`) which is empty after every restart;
- adoption at startup by scanning open orders — `list_orders` supports only status/symbols/limit
  (`alpaca_adapter.py:331-333`), there is no server-side key filter;
- timeout → `UNKNOWN`, never `REJECTED`, then re-query by key: Alpaca treats `client_order_id` as
  an idempotency key and rejects duplicates, so a blind resend is wrong
  ([alpaca-mcp tool docs](https://glama.ai/mcp/servers/alpacahq/alpaca-mcp-server/tools/place_crypto_order),
  [apis.io overlay](https://apis.io/overlays/alpaca/alpaca-trading-api-overlay/));
- `PARTIAL_FILL`; corrected status map; `Decimal` end to end; flatten endpoint
  (`alpaca_adapter.py:552`).

**G-PAPER — D-1 made mechanical.** (a) delete the live path: the
`mode = "paper" if has_paper_credentials else "live"` fallback (`app.py:114`), the live credential
fields (`config.py:82,111,124-128`) and `docker/example.env:33-35` (F-20: the placeholders already
read as configured); (b) config fails closed on any non-empty `ALPACA_LIVE_*`; (c) **main control**:
`AlpacaAdapter.__init__` raises unless `paper is True` — the only place a real client is built
(`:157-161`); asserting the config `base_url` proves nothing (F-8); (d) egress as a **denylist**
forbidding `api.alpaca.markets` — an allowlist of `paper-api.*` would cut off market data, which
lives on `data.alpaca.markets` (`:81,:85`); (e) `is_paper` on `/status` and in the Haro header.
Two additions from review: a **server-side** check that the connected account really is paper
(A Alpaca paper account numbers are said to start with `PA` — **unverified here; confirm against
Alpaca docs before implementing**, since (a)–(c) only prove what we *requested*), and a **reverse
test**: a live key placed in the paper fields must refuse to start, not connect silently.

**Gates that run without a key**: fault-injecting fake adapter → timeout yields `UNKNOWN` with a
claimable local row (today `:278-285` yields `REJECTED`); official activity payloads as fixtures →
`PARTIAL_FILL` parses and `done_for_day` ≠ `FILLED`.
**G-PAPER-SOAK (needs the key, not to be faked)**: one full paper session + deliberate restart +
network-cut drill, ending with an empty local↔exchange diff.

## 4. Deliberately Cut / Deferred

M15-4…15-10, 15-12…15-17; M16-6…16-9; M17-8, 17-10…17-12; `PORTAINER_UI_RESEARCH.md`;
`docs/archive` (1.5 MB) stops being maintained; `docs/TEST_COVERAGE.md:220-231` deleted not
corrected; `events/offsets.py`'s `PostgresOffsetStore` deleted unless a relay lands in the same
change; the backpressure mechanism (D2). F-10 stays deferred **until P2 has a working order flow** —
repairing replay for a path that never worked optimizes a fiction. Keep
`tests/e2e/test_paper_flow.py:7-8`'s honest "orders are silently dropped": convert it to `xfail`
pointing at F-1 rather than delete the repo's only truthful record of it.

## 5. Known Baseline and Honest Boundaries

*Fill this in D0:* backend/frontend pass/fail counts, skip counts with and without `DB_URL`.
Still not executed anywhere in this plan: the suite itself, coverage numbers (three different
hand-copied values in README / `TEST_COVERAGE.md` / `MILESTONE_PLAN.md`), GitHub secrets and branch
protection, whether `alpaca-integration` has ever run. The ~50 mock-dependent-test figure is a
top-end estimate; the per-file split is unverified until D5 flips something. The `PA`-prefix idea
in G-PAPER is a memory-based claim and must be checked.

**Re-entry checklist**: `git log --oneline origin/main -5` → read §0 and the unmet gates →
`scripts/ci/check-all.sh` (README's `compose-smoke-local.sh` does not exist, F-18) → start at the
first unmet gate.
