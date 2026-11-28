# Weaver Reliability Plan (2026-11-28)

> **Document Charter**
> **Primary role**: verified defect index + execution plan after a 229-day hiatus.
> **Authoritative for**: work ordering (D1…D5, then P1 → P2) and the exit gates below. It
> **supersedes the M15 → M16 → M17 ordering** in `MILESTONE_PLAN.md`; that file stays authoritative
> for milestone history and test counts.
> **Not authoritative for**: architecture invariants (`ARCHITECTURE.md`), history
> (`AUDIT_FINDINGS.md`).
> **Size rule**: ~200 lines, hard. The project's failure mode is documenting instead of building
> (47,513 doc lines vs 15,913 code lines). Findings extend the table; nobody starts a sibling
> "authoritative" document.

## 0. Locked Decisions

| # | Decision | Given | Enforced by |
| --- | --- | --- | --- |
| D-1 | **No funded live trading. Ever.** Only Alpaca **paper**. | Owner, 2026-11-28, this session | §P2 gate G2-4 (five layers — an intent is not a control) |
| D-2 | Owner works in bursts (history: 267 / 239 / 229 day gaps). Plan for re-entry, not velocity. | `git log`, 2026-11-28 | Every gate runs in one sitting, locally, without secrets |
| D-3 | No Alpaca key at plan time (may arrive that evening). Everything before P2 is **credential-free**. | Owner, 2026-11-28 | §P1 market data comes from a keyless public source |
| D-4 | Backtest numbers are **unusable** until G1-1…G1-4 pass. Do not quote any Sharpe/return produced before this plan. | F-2/F-3/F-4/F-16 | — |

## 1. Verified Defect Index

Read line by line on 2026-11-28 in `reliability-rebase` @ `fb68da8`. `lead` = verified personally.

| ID | Defect | Evidence | Fix |
| --- | --- | --- | --- |
| F-1 | Strategy orders always fail, silently: producer omits `run_id`/`client_order_id`, consumer indexes them, exception swallowed | `marvin/strategy_runner.py:214-221`, `glados/services/domain_router.py:86-96`, `veda/veda_service.py:416-417`, `events/log.py:395-409`; admitted in `tests/e2e/test_paper_flow.py:7-8` | P2 |
| F-2 | No bar-ingestion path: `save_bars` has no non-test caller; e2e inserts raw SQL | `walle/repositories/bar_repository.py:65`, `tests/e2e/conftest.py` | P1 |
| F-3 | One-bar look-ahead: tick `ts` is bar **open**, filter is `<=`, so the strategy gets the still-forming bar's full OHLC and fills at the same knowable instant | `glados/clock/base.py:29`, `greta/greta_service.py:282`, `marvin/strategy_runner.py:191-192` | P1 |
| F-4 | Costs/cash unenforced: `GretaService` built without `fill_config`/`initial_cash`; `_cash` unvalidated; matching ignores `volume`; a missing bar silently reuses the previous one | `run_manager.py:502-506`, `greta/greta_service.py:492-496,225-231` | P1 |
| F-5 | Backtests not reproducible. Tick work is spawned as detached tasks; the tick handler awaits only two calls and drains nothing. `enable_backpressure()` exists but **`acknowledge()` has zero callers in `src/` and in `tests/` except three unit tests** — enabling it deadlocks on the first tick | `clock/backtest.py:97-108,131-147`, `run_manager.py:538-548`, `greta/greta_service.py:249-254`, `marvin/strategy_runner.py:108-113` | P1 |
| F-6 | Strategy market data is unseeded `random`; credential-free order/candle endpoints return hard-coded fakes; `/healthz` is a constant | `glados/app.py:57,258-262`, `services/order_service.py:64,87`, `routes/health.py:16-24` | D5 |
| F-7 | A test **locks the fake-data fallback in as a contract** | `tests/unit/glados/routes/test_candles.py:141-146` | D5 |
| F-8 | `live` vs `paper` is unrepresentable, and the documented switch is decorative: `RunMode.PAPER/LIVE` have zero branches in `src/`; the config `base_url` is **never read by the trading client** (alpaca-py picks the URL from `paper=`); configuring only live keys starts a live adapter | grep over `src/`, `alpaca_adapter.py:157-161,80-85,375`, `config.py:90-95,113,120`, `app.py:114` | G2-4 |
| F-9 | Crypto has no historical-data path: `_crypto_data_client` built and never used; `get_bars` uses the stock client for every symbol → `BTC/USD` returns an **empty list, not an error** | `alpaca_adapter.py:168` vs `:462-483` | D5 |
| F-10 | Crash recovery promised, not wired: outbox not in the caller's transaction; `consumer_offsets` table exists, `events/offsets.py` has zero consumers; no order-level recovery exists | `events/log.py:339-353`, `events/offsets.py`, `run_manager.py:628-674` | deferred (§5) |
| F-11 | Restart loses history: `get()` reads an in-memory dict, `recover()` reloads only `running`/`pending` → completed runs 404 | `run_manager.py:316,652`, `routes/runs.py:87-91` | D5 |
| F-12 | Reconciliation bugs: `activity_types` sends only `"FILL"` (no `PARTIAL_FILL`); `done_for_day` → `FILLED`; **every** exception → `REJECTED` with `exchange_order_id=None`, so a timeout can orphan a real position; `Decimal` → `float` on the order path | `alpaca_adapter.py:389,593,278-285,232-263` | P2 |
| F-13 | No order state machine in `src/`, while `TEST_COVERAGE.md` §5.1 claims invalid transitions are covered | grep `VALID_TRANSITIONS`/`can_transition` = 0 | P2 |
| F-14 | CI does not cover `main`: backend/frontend/smoke/e2e trigger on `pull_request` only; `scripts/ci/**` is in no path filter; `tests/ci` is `--ignore`d by the CI script itself; ~55 SQL tests skip silently without `DB_URL`; `parametrize` appears 0 times | `.github/workflows/*.yml`, `scripts/ci/backend-test.sh:7`, `tests/conftest.py:196-201` | D1 |
| F-15 | Never-computed fields are persisted and displayed: `annualized_return`, `bars_in_position`, `simulation_duration_ms`; `FillSimulation.bar_index` unset by its caller | `greta/models.py:112,136,166`, `run_manager.py:182,201` | D5 |
| F-16 | Reported `total_bars` is a **tick count**, not a bar count, so data gaps cannot show up in any summary | `greta/greta_service.py:562,383` (appended per tick at `:551`) | P1 |
| F-17 | Run creation rejects any symbol outside five hard-coded values, so ingesting a real universe hits validation, not data | `marvin/strategies/sma_strategy.py:34`, `sample_strategy.py:30-36` | P1 |

**Constraint, not a defect**: `/api/v1/healthz` is the compose healthcheck for the e2e stack
(`docker-compose.e2e.yml:52-58`, `:73-93` `service_healthy`) and is probed by
`scripts/ci/compose-smoke.sh:58,66` — **making healthz probe the broker bricks both pipelines
whenever no key is present.** Broker/mock availability goes on a separate `/status`.

**Keep, do not rewrite**: immutable `Envelope`; per-run lifecycle and cleanup ordering
(`run_manager.py:227-266`); AST strategy loader; `NUMERIC(18,8)` + `Decimal` ledger with immutable
fills; 8 linear alembic revisions; `get_by_client_order_id` already exists
(`veda/persistence.py:135`) — the idempotency fix is to *use* it, not to write it;
`tests/unit/greta/test_fill_simulator.py` as this repo's assertion-style template.

## 2. Week 1 — ordered so every day stands on its own

**D1 · Restore the pipeline** (~1 h, zero dependencies, do it first). Add
`push: branches: [main]` to backend/frontend CI; add `scripts/ci/**` to every path filter
(`backend-ci.yml:4-11`, `frontend-ci.yml:4-7`, `compose-smoke.yml:4-12`, `e2e.yml:4-12`;
`alpaca-integration.yml:4-9` already has push — don't duplicate); drop `--ignore=tests/ci` from
`scripts/ci/backend-test.sh:7`; add a backend lockfile (deps are all `>=` while Dockerfiles pin
3.13 and the host has 3.14 — until this exists every gate below carries a "local ≠ CI" footnote).
**Gate**: a push to this branch runs all four workflows; editing a CI script triggers CI.

**D2 · Determinism** (~half day). Do **not** enable backpressure (F-5): drain `ctx.pending_tasks`
at the end of the `on_tick` handler in `run_manager.py:538-543`, reusing the existing
while+`gather` drain at `:550-556`, then **delete** `clock/backtest.py:97-108` and the three unit
tests that are its only callers (`tests/unit/glados/clock/test_backtest.py:360,393,446`).
**Gate G2a**: same config, three consecutive runs → byte-identical `fills` and `equity_curve`,
run on **both** `InMemoryEventLog` and Postgres (the non-determinism is Postgres commit latency;
an in-memory-only run is a false green).

**D3 · Window semantics** (~half day). `greta_service.py:282` `<=` → `<` **and** a warm-up preload
in the same change: `greta.initialize` loads only `[start, end]` (`:183`), so after the switch the
first `slow_period` ticks would see no bars and `sma_strategy.py:166-167` returns nothing —
signals shift right and, with `backtest_start` at the data edge, "non-zero fills" fails. Add
`warmup_bars` and load `start - warmup_bars × tf`. Rewrite the test that pins the look-ahead
(`tests/unit/greta/test_greta_events.py:209-247`); measured, that is the **only** window-content
test — the other `as_of` cases assert symbol/corr_id, so the blast radius here is small.
**Gate G3**: a permanent assertion that every bar handed to a strategy at tick T satisfies
`bar.timestamp < T`, and it **fails on `main`**.

**D4 · Ingestion** (~1 day). One module, one job: source payload → canonical `Bar` → `save_bars`.
Schema facts that shape it: `bars` is unique on `(symbol, timeframe, timestamp)`
(`walle/models.py:101`), `save_bars` is `ON CONFLICT DO NOTHING` (`bar_repository.py:97-98`) so a
revised candle can never overwrite a stored one, and there is **no source/venue or ingested_at
column** — decide once: bars are immutable and never refreshed (keep DO NOTHING), or add `source`
to the unique key. Do not keep DO NOTHING while expecting refresh to work.
Hard rules, each locally assertable with a hand-written HTTP fixture (CI stays offline):
- symbol alias table + timeframe whitelist live in this one module and **generate** the strategy
  `config_schema` enum (F-17) instead of drifting from it. Today five different timeframe
  definitions disagree (`clock/utils.py:21-29`, `routes/candles.py:29-36`,
  `market_data_service.py:75-82` which silently falls back to 1m, the strategy schemas, and
  `alpaca_adapter.py:701-709`); an unknown timeframe must **raise**, never fall back.
- three pre-insert asserts: tz-aware; `(ts - epoch) % tf_seconds == 0` (greta looks bars up by
  exact key, `greta_service.py:229`, so a misaligned bar is silently invisible and the previous
  bar gets reused — the exact failure of F-4); `ts <= now - tf` (a public endpoint's last kline
  may be unconfirmed).
- after insert, generate the expected series over `[start, end]` and diff against `get_bars`;
  report `{requested, inserted, existing, missing_intervals}` — never just `rowcount`. This is
  also what fixes F-16's invisibility.
- record source + fetch time on the run/result. Backtest data and paper fills will come from
  **different venues** for the same symbol; without that label, G1-2 gets misread as "this is
  what it earns on Alpaca".
Note (source claim, not re-derived): the Coinbase Exchange candle array is
`[time, low, high, open, close, volume]`, granularity ∈ {60,300,900,3600,21600,86400} (no 4h),
300 candles per request — [Get product candles](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles).
Unpacking it as OHLC silently swaps low for open.

**D5 · Honesty** (~half day). Exactly three things, no global flag yet:
1. healthz → DB-only; new `/status` reporting `paper | mock | not_configured` for broker wiring.
   `tests/unit/glados/routes/test_health.py` (4 tests) becomes "DB down → 503".
2. Remove `annualized_return`, `bars_in_position`, `simulation_duration_ms` from schema + UI
   (`greta/models.py:112,136`, `glados/schemas.py:140,161`, `haro/src/api/types.ts:76,97,111`,
   `haro/src/components/runs/BacktestStatsCard.tsx:49`); **set** `bar_index` from its caller.
3. Fix F-9 so crypto stops returning an empty list; until then the D5-degraded banner shows an
   empty chart even with a key.
Deferred inside D5 on purpose: the `WEAVER_ALLOW_MOCKS` global switch. Measured blast radius —
`tests/unit/glados/conftest.py:57` defaults `app.state.veda_service = None`, so 9 candle +
23 order route tests mostly assert against mock output today, plus 4 mock-contract tests in
`test_market_data_service.py`, up to ~50 if `MockExchangeAdapter` goes. Teardown belongs to P2,
domain by domain, not to this week.

## 3. P2 — Orders That Actually Leave (needs the paper key)

F-1, F-12, F-13. **"Persist-then-submit" is dropped as written**: with a non-atomic outbox
(F-10), no relay, no offsets consumer and no order-level recovery, it converts "an unclaimed
position at the exchange" into "an unclaimed PENDING row in the DB". What actually removes the bug:

- deterministic `client_order_id` as **uuid5** — the column is `String(36)`
  (`walle/models.py:124-125`) while `run.id` is `String(100)`, so any `f"{run_id}:{symbol}:{n}"`
  scheme overflows and fails at insert;
- idempotency check against the **DB** via the existing `get_by_client_order_id`
  (`veda/persistence.py:135`) instead of the in-memory `order_manager.get_order` (`:159`, used by
  `veda_service.py:181`), which is empty after every restart;
- restart adoption: `list_orders` supports only status/symbols/limit
  (`alpaca_adapter.py:331-333`), so adopt by scanning open orders and matching the key locally —
  there is no server-side client-order-id filter to lean on;
- timeout → `UNKNOWN`, never `REJECTED`; keep `exchange_order_id` nullable and re-query by key.
  Alpaca treats `client_order_id` as an idempotency key and rejects duplicates
  ([alpaca-mcp-server tool docs](https://glama.ai/mcp/servers/alpacahq/alpaca-mcp-server/tools/place_crypto_order),
  [apis.io overlay](https://apis.io/overlays/alpaca/alpaca-trading-api-overlay/)), so a blind
  resend is wrong and a query-then-send is correct;
- `PARTIAL_FILL` in reconciliation, corrected status map, `Decimal` end to end, one global
  reconciliation at process start, flatten endpoint (adapter already has `close_all_positions`,
  `alpaca_adapter.py:552`).

**G2-4 — D-1 made mechanical, five layers.** (a) **Delete the path**: remove the
`mode = "paper" if has_paper_credentials else "live"` fallback (`app.py:114`) and the live
credential fields (`config.py:82,111,126-128`) and `docker/example.env:33-35`, because copying
`example.env` is how an operator turns live on. (b) **Config fails closed**: any non-empty
`ALPACA_LIVE_*` → startup raises, not warns. (c) **Construction-site invariant**:
`AlpacaAdapter.__init__` raises unless `paper is True` — this is the only place a real client is
built (`:157-161`); asserting the config `base_url` would prove nothing (F-8). (d) **Deployment**:
egress allows only `paper-api.alpaca.markets`. (e) **Visible**: `is_paper` on `/status` and in the
Haro header, so "this is paper" is human-checkable, not inferred.
**Gate**: with both credential sets present, the process refuses to start a live adapter and the
test asserts `_paper is True`.

**Gates that run today, without a key**: a fault-injecting fake adapter asserting timeout → `UNKNOWN`
with a claimable local row (today: `:278-285` → `REJECTED`); a fixture of official activity payloads
asserting `PARTIAL_FILL` parses and `done_for_day` ≠ `FILLED`; a unit backtest on 5 hand-written
bars with `commission_bps=10` asserting `total_commission > 0` and the exact fill price — zero
network. **Gates that need the key and are not to be faked**: a paper run over one full session, a
deliberate restart, a network-cut drill, ending with an empty local↔exchange diff.

## 4. Deliberately Cut

M15 tasks 15-4…15-10, 15-12…15-17 (links, breadcrumbs, keyboard nav, copy); M16-6…M16-9;
M17-8, 17-10…17-12; `PORTAINER_UI_RESEARCH.md`; `docs/archive` (1.5 MB) stops being maintained;
`docs/TEST_COVERAGE.md:220-231` deleted, not corrected; `events/offsets.py`'s `PostgresOffsetStore`
deleted unless a relay is being built in the same change; the backpressure mechanism (D2).
Keep `tests/e2e/test_paper_flow.py:7-8`'s honest "orders are silently dropped" — convert it to an
explicit `xfail` pointing at F-1 rather than deleting the repo's only truthful record of it.

## 5. Honest Boundaries

Not executed while preparing this: the test suite (no env provisioned), coverage numbers
(README / `TEST_COVERAGE.md` / `MILESTONE_PLAN.md` carry three different hand-copied values),
GitHub secrets and branch protection, whether `alpaca-integration` has ever really run. The ~50
figure for mock-dependent tests is a top-end estimate; the split per file is unverified until D5
flips something. D-4 stays in force until G1-1…G1-4 pass.

**Re-entry checklist**: `git log --oneline origin/main -5` → read §0 and the unmet gates →
`scripts/ci/compose-smoke-local.sh` → start at the first unmet gate.
