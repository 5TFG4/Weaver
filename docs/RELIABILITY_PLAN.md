# Weaver Reliability Plan (2026-11-28)

> Authoritative for the work order (D0…D5, then P2) and the gates below; it **supersedes the
> M15→M16→M17 ordering** in `MILESTONE_PLAN.md`, which stays authoritative for history/counts.
> Budget 124 lines — the value `wc -l` reports at this commit, restated whenever it changes rather
> than quietly exceeded (chain 150→190→200→203→217→236→254→276→299 as defects and stage records were verified;
> each increase was paid by deleting stale narrative, never by dropping a `file:line`). Adding a line
> still means deleting one. No sibling document.
## 0. Locked Decisions

| # | Decision | Given | Enforced by |
| --- | --- | --- | --- |
| D-1 | **No funded live trading. Ever.** Alpaca **paper** only. | Owner, 2026-11-28 | §P2 gate **G-PAPER** (five layers; intent is not a control) |
| D-2 | Bursts, not velocity (gaps of 267 / 239 / 229 days). Every stage = one sitting, local, no secrets. | `git log` | Gates below |
| D-3 | No Alpaca key at plan time. Everything before P2 is credential-free. | Owner | D4 uses a keyless public source |
| D-4 | Do not quote any Sharpe/return produced before **G-DET**, **G-WINDOW**, **G-COST** and **F-26**'s fill-timing assertion pass — a limit/stop strategy's Sharpe rests on the current bar's `low`/`high`, which G-COST alone does not cover. | F-3/F-4 | — |
| D-9 | Credential layout, two files outside the repo on host-backed storage (`…/anchor/.weaver/`): **`credentials.dev.json`** — both sections on the paper endpoint, so the live-shaped path runs with money structurally unreachable — and **`credentials.prod.json`** — where the owner keeps the real paper and real live pairs, also as his own record. The app never picks a file by name: it reads only the file `WEAVER_CREDENTIALS` names, and with no such variable it runs credless. A live section additionally needs `WEAVER_ALLOW_LIVE=1` in the process environment, and the egress denylist to `api.alpaca.markets` stays in force regardless. **Corollary the owner agreed to the same day: the `live` section of the deployment file stays empty until a real deployment target exists** - D-1 removes any present need for a live key, and Alpaca credentials do not cross environments, so encrypting a secret that is deliberately not there protects nothing. Archiving a live key is the owner's password manager (outside this mount), not this repo's credential files. Owner accepts the residual risk of a long-lived plaintext secret on a mount the agent can read, on his stated threat model that an actor able to edit this file already owns the account. | Owner, 2026-11-29 |
| D-7b | Substitutions named so far, so the next session does not re-litigate who signed what: **D3 stage gate, D4 proposal, D4 diff, D1b proposal, D5 proposal** — all `openai-codex/gpt-6-astra` by owner ruling, after `claude-relay/claude-opus-5-5` failed four calls with no verdict. Each is per-gate; the designated reviewer must be retried and its sign-off re-requested when its route returns. **Route fact, recorded because it changes what the substitutions were worth:** when the route returned on 2026-11-29 (D5 diff), the designated reviewer stated it holds **no record** of the D3 stage checkpoint or the D4 requests — those four failures delivered nothing, so those gates were genuinely carried by the substitute under an owner ruling, not by a reviewer who declined. | Owner, 2026-11-29 |
| D-10 | Real money is out of scope — D-1 stands, including "Ever" — and this block licenses nothing while it stands.
    The owner asked that a funded future be considered rather than left unasked, so §3 carries **G-LIVE (D-10) — real money.** D-1 stands: no funded live trading, ever. Only the owner can reverse it, as a recorded
§0 decision, and nothing here licenses it meanwhile. If he ever does, two things are worth naming now, and nothing
else is: the deployment lives somewhere this agent cannot reach (measured 2026-11-29 — this session runs on the owner's
WSL host as the owner, all of D readable, so no folder on this machine is a boundary), and going live is an explicit
human act, never a config line or an automated restart. Neither reduces the risk of losing money; that risk belongs to
the strategy and no plumbing removes it. Everything else is a decision for that day, made by the owner. Shorn of the
six-condition draft this first carried, on the owner's ruling that a list of guards for a forbidden stage is
over-defence.

## 4. Deliberately Cut / Deferred

M15-4…15-10, 15-12…15-17; M16-6…16-9; M17-8, 17-10…17-12; `PORTAINER_UI_RESEARCH.md`; `docs/archive`
(1.5 MB) unmaintained; `TEST_COVERAGE.md:220-231` deleted not corrected; `PostgresOffsetStore` deleted
unless a relay lands with it; the backpressure mechanism (D2). F-10 waits **until P2 has working order
flow** — repairing replay for a path that never worked optimizes a fiction. Keep
`test_paper_flow.py:7-8`'s honest comment as an `xfail` pointing at F-1 rather than delete the repo's
only truthful record of it.

## 5. Measured Baseline and Honest Boundaries

**Process record**: `565d571` wrote the block above without the review D-5 requires. Doc text is not exempt.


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
**Re-entry checklist**: `git log --oneline origin/main -5` → §0 plus the unmet gates → `bash
scripts/ci/check-all.sh` (the smoke lane fails per F-27) → start at the first unmet gate.
