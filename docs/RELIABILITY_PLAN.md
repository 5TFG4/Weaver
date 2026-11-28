# Weaver Reliability Plan (2026-11-28)

> **Document Charter**
> **Primary role**: verified defect index + execution plan after a 229-day hiatus.
> **Authoritative for**: work ordering (P0 → P3) and the exit gates below. It **supersedes the
> M15 → M16 → M17 ordering** in `MILESTONE_PLAN.md`; that file stays authoritative for milestone
> history and test counts.
> **Not authoritative for**: architecture invariants (use `ARCHITECTURE.md`), history
> (use `AUDIT_FINDINGS.md`).
> **Size rule**: this file is capped at ~150 lines on purpose. The project's failure mode is
> documenting instead of building (47,513 doc lines vs 15,913 code lines as of this writing).
> New findings extend the table below; do not start a sibling "authoritative" document.

## 0. Locked Decisions

| # | Decision | Given | Record |
| --- | --- | --- | --- |
| D-1 | **No funded live trading. Ever.** The only broker target is Alpaca **paper**. | Owner, 2026-11-28, this session | §P2 gate G2-4 must make this mechanical, not just intended |
| D-2 | Owner works in bursts (history: 267 / 239 / 229 day gaps). Plan for re-entry, not continuous velocity. | Observed from `git log`, 2026-11-28 | Every phase gate must be executable by one person in one sitting |
| D-3 | No Alpaca API key available at plan time (may arrive same evening). Everything before P2 must be **credential-free**. | Owner, 2026-11-28 | §P1 uses a keyless public market-data source |
| D-4 | Backtest numbers are treated as **unusable** until G1-1…G1-4 pass. Do not quote Sharpe/return from before this plan. | Derived from F-2/F-3/F-4 | — |

## 1. Verified Defect Index

Every row was read in source, line by line, on 2026-11-28 (worktree `reliability-rebase` @ `fb68da8`).
`owner: lead` = verified personally; `agent+lead` = found by a review agent, confirmed by re-reading.

| ID | Defect | Evidence | Fix |
| --- | --- | --- | --- |
| F-1 | Strategy-driven orders always fail, silently. Producer omits `run_id`/`client_order_id`; consumer indexes them; the exception is swallowed | `marvin/strategy_runner.py:214-221`, `glados/services/domain_router.py:86-96`, `veda/veda_service.py:416-417`, `events/log.py:395-409`; admitted in `tests/e2e/test_paper_flow.py:7-8` | P2 |
| F-2 | No bar-ingestion path exists: `save_bars` has no non-test caller; e2e inserts via raw SQL | `walle/repositories/bar_repository.py:65`, `tests/e2e/conftest.py` | P1 |
| F-3 | One-bar look-ahead. Tick `ts` is the bar **open**; the window filter is `<=`, so the strategy receives the still-forming bar's full OHLC and the fill happens at the same knowable instant | `glados/clock/base.py:29`, `greta/greta_service.py:282`, `marvin/strategy_runner.py:191-192` | P1 |
| F-4 | Costs and cash are unenforced: `GretaService` built without `fill_config`/`initial_cash`; `_cash` never validated; matching ignores `volume`; missing bar reuses the previous one | `glados/services/run_manager.py:502-506`, `greta/greta_service.py:492-496,228-231` | P1 |
| F-5 | Backtests are not reproducible. `enable_backpressure()` exists but **nothing ever calls `acknowledge()`** — enabling it alone deadlocks | `glados/clock/backtest.py:97-107,131-147`, `run_manager.py:538-548` | P1 |
| F-6 | Strategy market data is unseeded `random`; no-credential order endpoints return two hard-coded fake orders; `/healthz` is a constant | `glados/app.py:57,258-262`, `services/order_service.py:64,87`, `routes/health.py:16-24` | P0 |
| F-7 | A test **locks the fake-data fallback in as a contract** | `tests/unit/glados/routes/test_candles.py:141-146` | P0 |
| F-8 | `live` vs `paper` is not representable: `RunMode.PAPER`/`LIVE` have zero branches in `src/`; one global adapter | `glados/app.py:114`, grep over `src/` | P2 |
| F-9 | Crypto has no historical-data path: `_crypto_data_client` is built and never used; `get_bars` uses the stock client only | `veda/adapters/alpaca_adapter.py:168` vs `:481` | P1 |
| F-10 | Crash recovery is promised but unwired: outbox writes are not in the caller's transaction; `consumer_offsets` table exists, `events/offsets.py` has zero references | `events/log.py:339-353`, `events/offsets.py` | deferred (§4) |
| F-11 | Restart loses history: `get()` reads an in-memory dict, `recover()` reloads only `running`/`pending` → completed runs 404 in the API | `run_manager.py:316,652`, `routes/runs.py:87-91` | P0 |
| F-12 | Reconciliation bugs: `activity_types` sends only `"FILL"` (no `PARTIAL_FILL`); `done_for_day` → `FILLED`; every exception → `REJECTED` with `exchange_order_id=None` (a timeout can orphan a real position); `Decimal` → `float` on the order path | `alpaca_adapter.py:389,593,278-285,232-263` | P2 |
| F-13 | Order state machine does not exist in `src/`, while `TEST_COVERAGE.md` §5.1 claims invalid transitions are covered | grep `VALID_TRANSITIONS`/`can_transition` over `src/` = 0 | P2 |
| F-14 | CI does not cover `main`: backend/frontend/smoke/e2e trigger on `pull_request` only; `scripts/ci/**` is in no path filter; `tests/ci` is `--ignore`d by the CI script itself; ~55 SQL tests skip silently without `DB_URL`; `parametrize` appears 0 times | `.github/workflows/*.yml`, `scripts/ci/backend-test.sh:7`, `tests/conftest.py:196-201` | P0 |
| F-15 | Fields that are never computed are still persisted and displayed: `annualized_return`, `bars_in_position`, `simulation_duration_ms`; `FillSimulation.bar_index` is never set by its caller | `greta/models.py:112,136,166`, `run_manager.py:182,201` | P0 |

**Not defects, keep**: immutable `Envelope`; per-run lifecycle and cleanup ordering
(`run_manager.py:227-266`); AST-based strategy loader; `NUMERIC(18,8)` + `Decimal` ledger with
immutable fills; 8 linear alembic revisions; `tests/unit/greta/test_fill_simulator.py` as the
assertion-style template for this repo.

## 2. P0 — Stop Lying (target: half a day)

No new capability. Goal: every number on screen is either real or visibly absent.

1. `WEAVER_ALLOW_MOCKS` (default **false**) gates every fallback: `MockOrderService`,
   `MockMarketDataService`, `/candles` mock branch. When off → 503 + explicit reason.
2. Rewrite `test_candles.py:141-146` to assert the 503 instead of the fake payload (F-7).
3. Remove `annualized_return`, `bars_in_position`, `simulation_duration_ms` from schema + UI; set
   `FillSimulation.bar_index` from its caller instead of removing it (F-15).
4. `/healthz` checks DB and broker presence; frontend renders a degraded banner (currently a
   blank page reads the same as "no data").
5. Serve completed runs from the DB, not the in-memory dict (F-11).
6. CI: add `push: branches: [main]` to backend/frontend workflows; add `scripts/ci/**` to every
   path filter (F-14).

**Measured blast radius** (so the half-day claim is auditable): mock fallback is referenced by
2 test files (`test_dependencies.py`, `test_market_data_service.py`) and 6 order-side files;
the three dead fields touch 2–5 tests and 2–3 frontend files each.

Exit gates (local, no secrets):
**G0-1** with no credentials, `GET /api/v1/orders` and `/api/v1/candles` return 503, not fake 200.
**G0-2** `GET /runs/{id}` for a completed backtest returns 200 **after a process restart**.
**G0-3** `pytest` and `npm test` green; a push to this branch runs backend + frontend CI.

## 3. P1 — First Trustworthy Backtest, Credential-Free (target: 1–2 days)

1. **Ingestion** (`P1-1`): `scripts/ingest_bars.py` + `POST /api/v1/ingest/bars` writing through
   `BarRepository`. Source is a **keyless public candle endpoint** (D-3), normalized to
   `BTC/USD` style symbols, uppercase timeframe tokens, and bar-open UTC timestamps.
   Two hard requirements from the existing schema:
   - `bars` is unique on `(symbol, timeframe, timestamp)` and `save_bars` uses
     `ON CONFLICT DO NOTHING` (`bar_repository.py:98`) — a revised candle can never overwrite a
     stored one. Ingestion therefore reports `{requested, inserted, existing}` and never claims a
     range was refreshed.
   - `symbol` is `String(32)` free text (`walle/models.py:91`) — normalization lives in the
     ingester, not in the repository.
2. **Look-ahead** (`P1-2`): window filter `<` instead of `<=` (`greta_service.py:282`) plus a
   permanent regression assertion: _the last bar handed to a strategy at tick T has
   `timestamp < T`_. Expect strategy tests to change meaning, not just values.
3. **Costs and cash** (`P1-3`): `fill_config` + `initial_cash` flow from `run.config` into
   `GretaService`; reject a buy that exceeds cash; assert `commission > 0` in results.
4. **Determinism** (`P1-4`): do **not** just enable backpressure — nothing calls
   `acknowledge()` (F-5). Define who acknowledges and when: the tick handler acks after the
   fetch → decide → place chain for that tick has settled. Then `enable_backpressure()`.
5. **Crypto bars** (`P1-5`): route by symbol prefix to `_crypto_data_client` (F-9).
6. **Statistical assertions** (`P1-6`): replace sign-only assertions in
   `test_greta_service.py:744-773` with hand-computed Sharpe / max drawdown / profit factor on a
   fixed bar series.

Exit gates:
**G1-1** same config, three consecutive runs → byte-identical `fills` and `equity_curve`.
**G1-2** a real symbol, ≥ 1 year of ingested bars → non-zero fills and `commission > 0`.
**G1-3** the look-ahead regression test fails on `main` and passes here.
**G1-4** missing-bar handling is explicit (error or documented skip), never a stale-price fill.

## 4. P2 — Orders That Actually Leave (needs the paper key, 1–2 days)

F-1, F-8, F-12, F-13, plus: persist-then-submit with a deterministic `client_order_id`,
timeout → `UNKNOWN` (never `REJECTED`), `PARTIAL_FILL` in reconciliation, corrected status map,
`Decimal` end to end, one global reconciliation at process start, and a flatten endpoint.

**G2-4 encodes D-1 mechanically**: config carries `alpaca_live_enabled: bool = False`; the adapter
factory refuses any live base URL while it is false; no shipped compose file ever sets it true; a
test asserts that with both credential sets present and the flag false, no live client is
constructed. Intent is not a control — the flag and the test are.

**G2-1** paper run for one full session + a deliberate restart + a network-cut drill → local and
exchange positions/fills diff empty. **G2-2** order payload contract covered end to end
(`strategy.PlaceRequest → DomainRouter → VedaService → adapter request body`), replacing the
hand-built payloads in `test_live_order_flow.py:664-672`.

## 5. Deferred on Purpose

P3 (later, only after G2-1): risk limits worth having in paper (idempotency, concurrency cap,
kill switch), run clone/compare, export.

Cut, not deferred: M15 tasks 15-4…15-10, 15-12…15-17 (links, breadcrumbs, keyboard nav, copy);
M16-6…M16-9; M17-8, 17-10…17-12; `PORTAINER_UI_RESEARCH.md`; the ~26k archived doc lines move to
`docs/archive/` and stop being maintained; `TEST_COVERAGE.md` §5.1's false ✅ is deleted rather
than corrected. F-10 (outbox atomicity, offsets) stays deferred **until P2 proves a real order
flow exists** — repairing replay for an order path that never worked optimizes a fiction.

## 6. Honest Boundaries

Never executed in this plan's preparation: the test suite (no env provisioned), coverage numbers
(the three in README / `TEST_COVERAGE.md` / `MILESTONE_PLAN.md` are hand-copied snapshots), GitHub
secrets and branch-protection settings, whether `alpaca-integration` has ever really run.
Backend deps are `>=` ranges with **no lockfile** while Dockerfiles pin `python:3.13` and the
host has 3.14 — the container path (`docker/init-env.sh` + compose) is the reliable way in.

**Re-entry checklist** (do this first, next time): `git log --oneline origin/main -5`; read
§0 and this file's gate checkboxes; run `scripts/ci/compose-smoke-local.sh`; then P0 → P1 → P2 by
first unmet gate.
