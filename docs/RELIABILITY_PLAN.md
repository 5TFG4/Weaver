# Weaver Reliability Plan (2026-11-28)


> Authoritative for the **gates (§3)**, the **defect index (§1)**, the **locked decisions (§0)**, and the
> **shape and phases (§6–§7)**. It is no longer a work order: what was done is in `git log` and in the
> commit messages, and `MILESTONE_PLAN.md` stays authoritative for history/count.
> **Budget rule**: this file pays for every line it adds by deleting a stale one (`wc -l` restated below).
> `docs/DOCS_INDEX.md:33` still asks for ~150 lines; the file's own pay-as-you-go rule is what is followed,
> and the gap is left as a known disagreement rather than silently reconciled.
> **No sibling document** — the base design that lived in `scratch/…/DESIGN-v4-20261129.md` was folded here
> on the reviewer's `AGREE` of 2026-11-30 (fourth round), and its scratch copy is now the record of how it
> was argued, not a second authority.
> 2026-11-30 fold: **370 lines left** (the completed Week-1/P2 work order, 108; three dated stage records,
> 262) and the header's length-chain was cut to the few lines below. Nothing was dropped: the deletions are
> Budget now `wc -l` = **484 — 4 over the 480 declared 2026-11-29.** §7's delivered prose is cut to each phase's rule plus its pinning test; §5's dated baselines and §1's closed rows stay, on the reviewer's 2026-11-30 call that they are the provenance behind §6's money rules. The growth is D-18 through D-22 — the owner's own rulings of 2026-11-30, recorded the day he gave them — and a ruling is not trimmed to meet a number.
## 0. Locked Decisions

| # | Decision | Given | Enforced by |
| --- | --- | --- | --- |
| D-1 | **No funded live trading. Ever.** Alpaca **paper** only. → **REVERSED IN PART by the owner on 2026-11-29 (this session, America/Detroit): live trading is the intended end state.** What still stands, and what the owner did *not* change: (i) **everything built so far is the dev side and stays paper-only** — the shape he named is dev runs paper, code changes and tests happen there, and only a verified build is promoted to prod, "like a normal trading system"; (ii) **no stage approved for live may trade real money until he approves that stage explicitly**; (iii) promotion stays a human act — `WEAVER_ALLOW_LIVE` is the gate that walks through, which is precisely why it was built before live was ever on the table. Deleting "Ever" removed a prohibition; it did not license anything by itself. | Owner, 2026-11-28, amended 2026-11-29 | §P2 gate **G-PAPER** (five layers; intent is not a control) |
| D-2 | Bursts, not velocity (gaps of 267 / 239 / 229 days). Every stage = one sitting, local, no secrets. | `git log` | Gates below |
| D-3 | No Alpaca key at plan time. Everything before P2 is credential-free. | Owner | D4 uses a keyless public source |
| D-4 | Do not quote any Sharpe/return produced before **G-DET**, **G-WINDOW**, **G-COST** and **F-26**'s fill-timing assertion pass — a limit/stop strategy's Sharpe rests on the current bar's `low`/`high`, which G-COST alone does not cover. | F-3/F-4 | — |
| D-9 | Credential layout, two files outside the repo on host-backed storage (`…/anchor/.weaver/`): **`credentials.dev.json`** — both sections on the paper endpoint, so the live-shaped path runs with money structurally unreachable — and **`credentials.prod.json`** — where the owner keeps the real paper and real live pairs, also as his own record. The app never picks a file by name: it reads only the file `WEAVER_CREDENTIALS` names, and with no such variable it runs credless. A live section additionally needs `WEAVER_ALLOW_LIVE=1` in the process environment, **updated 2026-11-29 (P2-3): what exists now is a choke point, not the denylist this row originally assumed — `AlpacaAdapter` refuses to be constructed with `paper=False` unless `WEAVER_ALLOW_LIVE=1` is in the process environment, checked before any client exists. That stops this code path; it is not egress control, and nothing here stops a process that opens its own request with the same keys** — corrected 2026-11-29: P2-3 is where it gets built; until then nothing but a missing environment variable stands between these files and a live request**. **Corollary the owner agreed to the same day: the `live` section of the deployment file stays empty until a real deployment target exists** - D-1 removes any present need for a live key, and Alpaca credentials do not cross environments, so encrypting a secret that is deliberately not there protects nothing. Archiving a live key is the owner's password manager (outside this mount), not this repo's credential files. Owner accepts the residual risk of a long-lived plaintext secret on a mount the agent can read, on his stated threat model that an actor able to edit this file already owns the account. | Owner, 2026-11-29 |
| D-7b | Substitutions named so far, so the next session does not re-litigate who signed what: **D3 stage gate, D4 proposal, D4 diff, D1b proposal, D5 proposal** — all `openai-codex/gpt-6-astra` by owner ruling, after `claude-relay/claude-opus-5-5` failed four calls with no verdict. Each is per-gate; the designated reviewer must be retried and its sign-off re-requested when its route returns. **Route fact, recorded because it changes what the substitutions were worth:** when the route returned on 2026-11-29 (D5 diff), the designated reviewer stated it holds **no record** of the D3 stage checkpoint or the D4 requests — those four failures delivered nothing, so those gates were genuinely carried by the substitute under an owner ruling, not by a reviewer who declined. | Owner, 2026-11-29 |
| D-11 | Both credential files are filled (2026-11-29): dev carries **paper only** (its `live` section deliberately
| D-12 | **Fill visibility (convention, ruled 2026-11-29 in the P2 review).** A simulated fill becomes visible to a strategy — position, marks, equity curve, `orders.Filled` — when the **information used to compute it** is knowable: same tick for a fill priced from the bar's open alone; one tick later for anything that consumed `high`, `low` or `close`. Cash and position deltas are **reserved at decision time**, so a spend limit cannot be defeated by the deferral itself. Pending means pending: no partial appearance of a deferred fill. Fills still deferred at the last tick are applied **before** the final equity point is recorded. Rationale, in one line: a fill that needed a bar's range is knowable at that bar's close. | Ruled in the P2 review, **approved by the reviewer verdict on that review (opus, 2026-11-29)**, not by the lead alone |
| D-13 | **The Alpaca lane keeps running for real on every push (owner ruled 2026-11-29, America/New_York).** Asked whether the integration lane should stop placing real paper orders per push (the measured count and its run/job ids live in `CREDENTIALS_AND_ACCOUNTS.md` section 3 -- numbers are stored in one place only) (**two more order-shaped calls per ``src/veda/**`` push since 2026-11-30: one lane case now opens a position and closes **half** of it by quantity, the case a run actually relies on, the shape D-21 made the only exit route — measured at the lane, not assumed, and the case passed. Two corrections to the figure above, both from the log: the lane has **no** ``DB_URL``, so the four ``test_paper_order_end_to_end`` cases have always skipped here — **and they were never the spend: they forbid the network by design and install ``RecordingAdapter`` (``test_paper_order_end_to_end.py:15-25``, ``:263-275``), so they place no venue order anywhere, and they already run on the backend lane, which does carry a database**, and "six" was the plan's number, never a count of this job** — **so quote no number at all, and read this with it: the lane's own cleanup calls ``close_all_positions()`` (``test_alpaca_paper.py:58-69``), an account-wide flatten plus cancel, so firing the lane while a manual paper observation is in flight destroys the exact state being read. Sequencing, not an interlock — nothing is built for it, the lane simply must not run concurrently** — **a docs-only commit costs the lane too, because a ``pull_request`` path filter reads the whole PR diff and this PR's diff touches ``src/veda/**`` — measured at ``4ce7095``, where a one-line documentation push ran the venue again**; the owner was given the number and answered "you all handle it -- go with opus's recommendation"**), the owner answered that the choice is mine and that narrowing the tests later, to avoid other problems, is also fine. Chosen: **keep it push-triggered** — coverage against the real API is worth more than a quieter inbox, and a paper account cannot lose money (D-1). Narrowing the trigger to `veda/` paths or to a scheduled run is a permitted future change and must be stated when made, not slipped in. **Measured while deciding it**: `main` has **no branch protection** (`gh api .../branches/main/protection` → 404) and the agent's own token has **admin** on this repository, so anything that can edit a workflow can decide what runs with the repository secrets; that is the same threat model the owner already accepted for the credential files, one floor higher up. **Owner's answer 2026-11-29: leave it alone for now — "I have to make sure you understand what we are building" — so no credential was deleted and none will be until he asks.** His answer also supplied the target this row had been guessing at (see D-1's amendment: dev paper → prod live). Recommendation on the record, **not acted on**: keep `ALPACA_PAPER_API_KEY/SECRET` in secrets (right mechanism, already what runs the lane) and **delete the live pair `ALPACA_API_KEY/SECRET` from GitHub** — D-1 gives no present need, it is a second copy besides the deployment file the owner already fills, and if live ever happens the right shape is a GitHub environment with required reviewers, or G-LIVE's separate machine, not a key readable by every run. **2026-11-30, two measured corrections and the automation clause.** (a) **The bare "8 orders" in this row is no longer citable.** Read from the lane's own log on five recent runs, including runs whose diffs touched `src/veda/**`: `7 passed, 4 skipped`, every skip `DB_URL environment variable not set` — the four `test_paper_order_end_to_end.py` cases skip there. **That is duplication, not a gap, and the coverage story I told twice was wrong — the reviewer's correction, re-verified against the files: those four cases forbid the network by design and install `RecordingAdapter` (`test_paper_order_end_to_end.py:15-25`, `:263-275`), so they were never real-venue tests, and they already run in CI on the backend lane, which carries `services: postgres` and `DB_URL` (`backend-ci.yml:35-51`, with the four names visible in the saved lane log). Adding a database to the venue lane closes nothing and spends nothing extra.** What is genuinely uncovered, named properly: **the chain from a running service to the real venue.** Six venue-level cases pass in CI (`test_get_account_returns_real_data`, `test_submit_and_get_order_roundtrip`, `test_cancel_pending_order`, `test_list_orders_includes_submitted`, `test_get_positions_after_fill`, `test_close_position_by_qty_is_the_shape_the_venue_accepts`); the stop-and-flatten checks of D-21 have fired **0 times** against a live venue. And the account-wide teardown is not missing either — the venue tests' own fixture calls `close_all_positions()` (`test_alpaca_paper.py:58-69`) and those run in CI once the key is present, so **the standing rule that nothing else touches this account while one observation is in flight stays in force**: an absence in one job's log is not a fact about the account. (b) **Nothing is scheduled, and the sentence that described a schedule was wrong twice over.** A `schedule:` block reached `dev` with #34 because the commit that was supposed to strip it was an `--amend` that changed only the message and left the change unstaged — so both the ruling to strip it and the claim that it had been stripped were false of the merged tree; this correction removes it, and the reason it is not merely untidy is that GitHub evaluates `schedule:` on the default branch: **promote `dev` to `main` some day and a daily press the owner never approved starts running.** The ruling that replaces it: the press is a **manual** gate, its wait is its own window (`PAPER_RUN_ORDER_WAIT` 2700s, timeout 75) and not a knob to turn for a result, a run with no signal stays `PATH NOT COVERED`, and **re-running it on a calendar is not evidence**. No order budget is recorded anywhere in this row, because nobody has counted the spend — an uncounted number is not a budget. **Overlap, not cadence, is the constraint that survives** — the press's venue reads are **account-wide**, so two observations in flight read each other's positions and open orders and the four checks stop meaning anything, and **an interval longer than the press does not prevent that either**: a manual re-press, a retry, or another workflow can walk into the same account — a manual re-press, a retry, or another workflow can walk into the same account; the control is the operating order — one observation at a time — not a number on a clock. Related ruling carried into the same change: **`PATH NOT COVERED` exits 2, not 0** (1 stays reserved for `REAL FAILURE`), because this job's only product is a verdict and an unfired verification must not wear the colour of a passed one. | Owner, 2026-11-29 + measurement by lead |
    empty), prod carries the real paper and live pairs; both mode 600, outside the repo. For P2 that means: the app reads only the file `WEAVER_CREDENTIALS` names and never goes looking for the other; values are never logged or
    echoed (prefix + last 4, or a boolean); the dev container keeps its denylist to `api.alpaca.markets`. Residual risk
    accepted by the owner on his own threat model. | Owner, 2026-11-29 |
| D-10 | Real money is out of scope **for every stage in this plan** — G-LIVE licenses nothing, and the 2026-11-29 amendment to D-1 changed the destination, not the current scope: The
    owner asked that a funded future be considered rather than left unasked, so §3 names the two things worth naming;
    the rest is that day's decision. | Owner, 2026-11-29 |
| D-7 | Gate substitution: when the designated reviewer (`claude-relay/claude-opus-5-5`) cannot answer, the owner may name a substitute for that gate only; a reviewer that did not answer is never approval. Substitutes' *additions* need proof, their deletions and factual corrections are taken. | Owner, 2026-11-28, after two failed opus calls | §5 review log |
| D-6 | **No gate may claim a backtest produced orders or fills by pointing at `COMPLETED`** — it must assert the expected count itself. Expires when D5 closes F-24. | External review, 2026-11-28 | F-24; every gate in §2–§3 |
| D-5 | No change lands without: proposal → plan → external review of both → change → review of the diff; checkpoint review at stage boundaries. **A reviewer that does not answer is not approval.** | Owner, 2026-11-28 | `Reviewed-by: <reviewer> <verdict> <path>` in each commit message; stage verdicts in §5. Gate route is `claude-relay/claude-opus-5-5`, substituted by `openai-codex/gpt-6-astra` while that route is down — and additions from the substitute are treated as new requirements needing their own proof, because its bias is over-engineering |
| D-14 | **Crypto first; stocks are a later extension under the same rules.** Ruled by the owner 2026-11-30 
| D-15 | **The negative list is a scope statement, not a prohibition.** Multi-user and low-latency are out 
because each replaces the system's shape; custody, research, portfolio optimization and monitoring stay out 
unchanged. Per-run budgets (no seam today — budget before parallelism), strategy-managed allocation, multiple 
venues and multiple data sources are **later work**, each with its cost named in §6. Whether an out-of-process 
setter may raise a limit ceiling is **undecided by the owner (2026-11-29)** and must be ruled before any 
allocator interface is written; in-process it is already answered no. | Owner, 2026-11-29 |
(this session): the funded market is crypto, and taking up stocks later must pass through §4–§6 unchanged. 
Measured consequences: a run may already declare only crypto (`ingest/canonical.py:41-54`, stocks refused at 
`marvin/strategy_loader.py:85-92`); the broker's wired bar path is equities-only (`alpaca_adapter.py:526`, the 
crypto client at `:212` is built and never used), so a broker-sourced crypto bar path is **work to do**, and bars 
stay on Coinbase through S1–S4. It also makes `GET /api/v1/candles` a dead branch (§6) — **corrected 2026-11-30: that branch was never a choice to leave unused, it is an always-raising read (F-41, measured in a real press).** | Owner, 2026-11-30 |
| D-16 | **Who picks and who closes.** The designated reviewer chooses the next increment and its boundary, `AGREE`s the written plan *before* code, checkpoints during the work, and signs the finished result. A PR may be opened without asking. **Merge was the owner's decision until 2026-11-30, when he took himself out of the loop: "honestly, I pass every PR you send now without reading what is in it; stop asking me, just assume I agree" — he had been approving without reading, so the ask was theatre. Standing consent from here: reviewer sign-off plus green lanes is what a change needs, merges happen without asking him, and he is told what landed afterwards. What he has not waived is the gate that was never about him — **no merge without the reviewer's sign-off, and nothing merges on an unrun check** — and "do not ask me" is not "do not tell me". **Promotion to `main` is not covered by this consent**: he was offered it in the same exchange and chose not to take it, so `main` still moves only when he says so.** Under D-7's substitution the named bias travels with the substitute — over-engineering and over-defence is its known failure mode, the author's and the reviewer's too: additions need proof, deletions and factual corrections are taken. **2026-11-30, same owner, who holds it now:** "use astra in place of opus as the first choice until I explicitly say to put opus back first; fall back to opus while astra's quota is short; the moment quota is back, continue with astra until I say opus is first again" — the seat is held by Astra as first choice, with the previous reviewer as the fallback when her quota is out and the fallback ending when it returns; **a reviewer that did not answer is never approval either way**, and D-7's bias clause is the reason the substitution carries no new licence to add machinery. Names who holds D-5; changes nothing in D-5 or D-7. | Owner, 2026-11-30 | §7's phase entries; the PR→merge order | **Lane truth, measured 2026-12-15 UTC from the files' own `on:` blocks**: code lanes run on a pull request head, and a full-suite lane runs only on a push to `main` (`backend-ci.yml`/`frontend-ci.yml`: `push: branches: [main]`; `compose-smoke.yml`/`e2e.yml`: `pull_request` only). Certification therefore happens at the PR head, and `dev` is green only in the sense that every PR entering it was green -- a merge commit on `dev` may show three Analyze checks and nothing else, and that is the configuration, not a gap.
| D-17 | **`main` is protected, and it was not parked to S5 after all.** Required PR, enforced on administrators, force-push and branch deletion blocked, **zero required approvals so the owner is never locked out of his own repo**. The reviewer waived this until S5 (money control, not hygiene) and the owner overrode the waiver the same day S1 merged. Status read back from the API: `pr_required=true`, `enforce_admins=true`, `allow_deletions=false`. **Not tested**: that a direct push is actually refused — testing it means pushing at the protected branch. | Owner, 2026-11-30 (overriding the reviewer's waiver) | GitHub, not this repo's files — which is exactly why it is recorded here. **Residual, stated so nobody over-reads it**: zero required approvals plus an admin token means it stops accidents (direct push, force-push, deletion), not a determined holder of this repo's token — the money control at S5 remains the machine the agent cannot reach |
| D-18 | **One `dev`, one `main`; `main` only ever receives merges from `dev`.** `dev` is the daily line and `main` is a stable release; promotion is irregular and his. **Neither branch is edited directly** — worktree, then PR. "there could also be a fixed CI/CD flow or something" was offered as a possibility, not a requirement, so nothing was built for it; what exists already runs on PRs into both. | Owner, 2026-11-30 (this session): "one main and one dev; main only ever merges from dev; dev cannot be edited directly either, it goes in by worktree then PR. When dev is sound, promote to main from time to time as the stable release" | Branch protection read back from the API on both branches: `enforce_admins: true`, `allow_force_pushes: false`, `allow_deletions: false`, PR required with 0 approvals. Neither branch takes a direct push from anyone, admin token included. |
| D-19 | **Deployment topology is undecided, so no design may assume co-location.** Two backend processes sharing one broker account is therefore not designed for, and it is not what S3-a's rail was built against — that rail is single-process by design, stated in `start()`'s docstring. | Owner, 2026-11-30 (this session), asked which machine runs the box and which branch it follows: "maybe it goes on one machine? Maybe not the same machine? Hard to say, depends" | **No new code may read a local file, a loopback address, or "the same host" as a control.** **The branch half came back the same day and he let it go: "that does not matter right now, does it? Your call". Decided here, ours and not his: his box follows `dev`** — nothing reaches `dev` except through a signed PR with lanes read from logs, so `dev` is *verified, not yet released*, and following it needs no release ceremony. **`main` was proposed for promotion and the reviewer declined it for now (2026-11-30, DISAGREE): delegating "which branch do I follow" does not import the separate consent D-16 requires for a release branch, and the paper lane's account-wide teardown (above) makes a promotion push a poor neighbour for the manual verification that comes first.** So `main` stands where it is, carrying the Stop-liquidates behaviour he ordered removed (D-21) — a known stale trap, now named rather than assumed away, and promotion stays his to authorize, not a permanent refusal. **The stale behaviour is harmless only while `dev` is what actually runs — that is the decision above, not a verified fact about his machine, and the ops sheet's step 1 is the check that turns it into one.** The topology half is still open and still forbids what it forbids. **`main` at `09881b9` still carries pre-D-21 Stop-liquidates-the-account, so "stable release" must not be read as "current money semantics"; the promotion trigger is the first funded deployment, or anyone starting to follow `main` (2026-11-30).** |
| D-20 | **Concurrency is a requirement; the S3-a refusal is retired.** Each run selects **one of the deployed paper accounts**, and selecting the same account twice is **human error, deliberately not interlocked**. Retires: S3-a's refusal of a second live/paper start (code deleted, `ConcurrentRunError` gone). Does not retire: §6's per-run budget question, or D-15's open limit-setter ruling. | Owner, 2026-11-30 (this session): "concurrency? Obviously concurrent" / "why would I not be allowed to backtest something else while a live run is going"; on duplicate accounts: "if the same account gets picked twice, leave it for now; if it breaks, count it as human error" | `tests/integration/glados/test_concurrency_allowed.py` pins the half he stated aloud (a backtest beside a trading run); **F-40's fix is the prerequisite** for two runs holding one account safely; per-run account selection is not built and arrives with its own plan. |
| D-21 | **Stop does not touch the account; flattening is its own deliberate act, reachable at the run.** Stop stops placing orders, cancels **that run's own** working orders and tears the loop down; it leaves every position where it is, because the account outlives every run and a restart must not market-liquidate a hold at whatever price the loop exited at. ``POST /runs/{id}/flatten`` closes only the symbols that run opened, at that run's own size; ``close_all_positions`` left ``ExchangeAdapter`` so production has no route to an account-wide liquidator. | Owner, 2026-11-30 (this session): "does a stop have to flatten? Is that reasonable? …this is an account that keeps existing; both the paper and the real account keep existing for real — I find stop-then-liquidate strange", and on the shape: "obviously it closes only its own" | ``test_flatten.py``'s "a stop sends no position call at all" (pressed twice) and ``test_flatten_per_run.py`` (six cases: closes its own symbol only, refuses on opposite sides, two presses one close, cancels its own order, 409 for backtest/unstarted, no key no close); ``compose-smoke.sh`` gates the new door (404 through nginx, 401 direct) |
| D-22 | **No per-order cap, no exposure cap, no daily-loss stop, no hard stop: the owner rejects the whole limits increment.** Asked which number he could state from memory — one order's maximum size, all positions combined, the daily loss at which new orders stop, and which clock defines a day — he called the questions themselves wrong, twice, and stopped answering. Nothing in ``src/`` carries a limit knob and none is to be built "for later". | Owner, 2026-11-30 (this session): "what the hell do we need a limit for", "first principles — make sure astra follows this too, ok?", and on the third question "same as the ones before — I do not even want to type" | §7's S3 entry reads as closed rather than pending, and the reviewer's own next-increment proposal (limits and a hard stop, one shared risk function) was withdrawn in the same session. Any future change to that is his to ask for. |
| D-23 | **Decisions are written in the change that acts on them, with date + time zone + who ruled; this outranks any line-count discipline.** `RELIABILITY_PLAN.md` remains the sole authority (defects, gates, stages, money-path rulings) and **484 is a ceiling, not a target**. **One sibling document per subject family until the owner is asked** -- that family today is "who may touch a venue account": `docs/CREDENTIALS_AND_ACCOUNTS.md`, and this row is also its pointer, so anyone reading only the plan can find it. **A third sibling needs the owner's nod.** Measured numbers are stored in one place and referenced elsewhere (lane spend: CREDENTIALS section 3). | Owner ("all these decisions and judgements — you are not going to write any of them down?"), 2026-12-01 UTC; recorded by the reviewer |

## 1. Verified Defect Index

Line-by-line on 2026-11-28 @ `fb68da8`. Corrected 2026-11-28 after external review by
`claude-opus-5-5`: **F-3 was overstated and is re-scoped; F-18/F-19 are new.**

| ID | Defect | Evidence | Fix |
| --- | --- | --- | --- |
| F-1 | **Closed by S1, 2026-11-30** — strategy orders always failed, silently: the producer omitted **both** `run_id` and `client_order_id`, the consumer indexed both, and the exception was swallowed. `payload["run_id"]` at `veda_service.py:416` fired first. The runner now mints a deterministic uuid5 key `(run_id, ts, index, symbol)` (`strategy_runner.py`), the consumer takes `run_id` from the envelope and refuses a keyless request loudly, and crypto's door default is the GTC the paper lane proves. Proven end-to-end from the real producer: `tests/integration/veda/test_paper_order_end_to_end.py`. **Still open**: F-23's cross-run id comparability (deliberately not delivered — `run_id` is in the seed, so two runs cannot block each other), and F-39/P2-4's refusal-visible-on-run-status | old: `marvin/strategy_runner.py:226-238`, `glados/services/domain_router.py:86-96`, `veda/veda_service.py:416-417`, swallowed at `events/log.py:391-410`; both keys indexed since `3528617` (2026-02-02); the honest admission lived at `tests/e2e/test_paper_flow.py:7-8` | S1 ✓ |
| F-2 | No bar-ingestion path: `save_bars` has no non-test caller; e2e inserts raw SQL | `walle/repositories/bar_repository.py:65`, `tests/e2e/conftest.py` | D4 |
| F-3 | **Timestamp semantics are shifted one bar.** `ClockTick.ts` is the bar *open*; the window filter `<=` hands the strategy the still-forming bar's full OHLC**V**; positions and the equity curve are marked with that bar's `close`, i.e. a price that only exists one bar later → drawdown/Sharpe are marked ahead. **Market-order fills are NOT front-running** (orders queue at T, fill at the next `advance_to` on bar T+1's `open`, which is exactly when bar T's close becomes knowable — the standard convention). So a strategy using `high/low/volume` is contaminated and the risk metrics are optimistic, but fill prices are honest | `glados/clock/base.py:29`, `greta/greta_service.py:282,392-397,230-239`, `glados/clock/realtime.py:68-80`, `greta/models.py:33` | **D3 ✓ `9b9080c`** (bar-open convention; other fill modes = F-26) |
| F-4 | Costs/cash unenforced: `GretaService` built without `fill_config`/`initial_cash` → slippage and commission are structurally 0; `_cash` unvalidated (infinite overspend); matching ignores `volume`; a missing bar silently reuses the previous one | `run_manager.py:502-506`, `greta/greta_service.py:492-496,225-231` | D4b |
| F-5 | Backtests not reproducible: tick work is spawned detached (`spawn_tracked_task`), the tick handler awaits two calls and drains nothing, the drain loop sits **after** `clock.wait()`. `enable_backpressure()` exists but `acknowledge()` has no caller outside its own 3 tests → enabling it deadlocks | `run_manager.py:538-548,550-556`, `greta/greta_service.py:249-254,322-327`, `marvin/strategy_runner.py:108-113`, `clock/backtest.py:97-108,131-148` | D2 |
| F-6 | **Half closed by P2-0 (2026-11-29).** The live/paper path no longer reads `random`: `handle_live_fetch_window` reads stored bars, refuses stale or missing ones with the newest timestamp named, and the mock class plus its `app.state` wiring are deleted (production-reachable random source greps to 0). **Still open:** credential-free **order** endpoints still hand back hard-coded fakes (candles were closed here: 503 with a reason, or stored rows) — untouched here. The original refs `app.py:57,227-231,257-260` and `market_data_service.py:48` were pre-P2-0 addresses and no longer exist; `order_service.py:64,87` still stands  **2026-12-01: the bound moved one step, by the reviewer's ruling with its cost named and accepted.** A real 45-minute paper press (run `46541962553`) logged a continuous stream of refusals at exactly this boundary in the strategy's own window path (`app.py:79`, the responder that publishes `data.WindowReady`); what the log shows is those refusals, and no wider claim is made from it. **The contract now, stated exactly: a window is served while its newest closed bar opened no earlier than two periods before the tick — age equal to the bound included, so the window served can be one period older than the newest bar that exists — and one step past that it is refused, naming the newest timestamp the store held. It does not promise the bar that just closed**: that one cannot be readable at the tick asking for it (a 1m bar opened at 00:34 closes at 00:35, and the refresher runs once a minute over closed bars only), and no alignment of refresh timing changes the source's own latency. Pinned on both sides at unit and integration level; one second past the bound still fails loudly. | `services/order_service.py:64,87` (remaining half) | **P2-2** |
| F-7 | A test locks the fake-data fallback in as a contract | `tests/unit/glados/routes/test_candles.py:141-146` | D5 |
| F-8 | `live` vs `paper` unrepresentable and the documented switch is decorative: `RunMode.PAPER/LIVE` have zero branches (`domain_router.py:77` routes both to `live.*`); the trading client is chosen solely by `paper=`; the config `base_url` is read by nothing in `src/`; **live-only credentials select a live adapter** | `alpaca_adapter.py:157-161,375`, `config.py:90-95`, `app.py:114` | G-PAPER |
| F-9 | Crypto has no historical-data path: `_crypto_data_client` built, never used; `get_bars` uses the stock client for every symbol → `BTC/USD` returns an **empty list, not an error** — fixed for the empty-list half; **the unused crypto client remains and is now measured live: F-41. **2026-11-30: that remaining half died with the path it corrected — the broker-sourced candle route is deleted, so nothing left calls the broken client; the crypto client itself went with it** | `alpaca_adapter.py:168` vs `:462-483` | D5 |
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
| F-32 | **Half closed by P2-0 (2026-11-29)**: a source failure on the live path now refuses loudly instead of serving stale bars — missing store, empty store, and `age > 2 × timeframe` each raise naming the newest timestamp actually found. **Remaining half, still open**: the refusal reaches the event log only; a run's status and SSE still cannot see it, so a consumer watching the run still cannot tell "refused" from "quiet market". Stage named for it: **P2-4 · surface source refusals on run status** (same machinery as F-24's terminal status) | `market_data_service.py` (closed half); run status (open half) | **P2-4** |
| F-33 | **A cold start with the database down exits instead of serving 503**: `/healthz` reports 503 honestly once the process is up, but startup dies in `recover()` before anything can answer, so an orchestrator sees a crash loop rather than a degraded service | `run_manager.py:675` | **D5b** |
| F-34 | **Closed by P2-3 (2026-11-29)**: the lane can no longer report a green that tested nothing **in the credless case** — `scripts/ci/alpaca-integration.sh` prints `NOT EXECUTED: paper credentials not configured` and exits non-zero when the pair is absent or a placeholder (it checks presence only, never validity, and never prints a value, D-11), and the workflow installs `docker/backend/requirements.lock.txt` with `hashFiles(...lock)` as the cache key. Measured locally, not inferred: bare `pytest tests/integration/veda/` with no credentials gives `6 skipped` and **exit 0** (the old fake green); the script gives **exit 1**. **Consequence, corrected by the substitute reviewer from runner logs**: this repo already has both secret pairs configured, so the lane runs **here** and executes **six real paper orders per push** (green); it is red only on credless clones and forks. The fake green it used to print existed only in the credless case. That the **live** pair also sits in this repo's secrets is flagged to the owner under §5's P2-2 note, together with the boot path that would have used it. **Unverified**: GitHub-side behaviour (no runner observation here, only local YAML parse and the commands run directly) | `scripts/ci/alpaca-integration.sh`, `alpaca-integration.yml:44,51,58` | closed |
| F-35 | **A limit order fills beyond its own bound**: `_get_base_price` returns `intent.limit_price` as the reference price and slippage is then added in the unfavourable direction, so a limit buy always fills **above** its limit and a limit sell always below. A limit is meant to be the worst acceptable price, not a reference to move past. Fix: cap at the bound (`min`/`max`), and keep the honest half of the trade-off — capping also means **no price improvement when a gap trades through the limit**, a pessimistic error we accept and document rather than pretend to fix | `greta/fill_simulator.py:98-101`, `:54-55` | P2-1 |
| F-36 | **A stop ignores a gap through**: the same function returns `intent.stop_price` even when the bar opens beyond it, so a gap-up stop-buy fills at `stop + slippage` instead of `open + slippage` — optimistic in exactly the situation that costs money | `greta/fill_simulator.py:103-106` | P2-1 (same site as F-35's cap) |
| F-37 | **`fill_at="worst"` does not do what its name says**: the branch returns `bar.open` under the comment `# Worst case would need to know side, skip for now`. A config option whose name promises a worst-case price must either compute one or be deleted — leaving it invites a backtest result to be described as conservative when nothing about it is. (The neighbouring `vwap` is a labelled `(high+low+close)/3` approximation, documented in place; noted here so nobody reads it as a volume-weighted price) | `greta/fill_simulator.py:114-119` | P2-1 |
| F-38 | **Same-tick order determinism is only proven for one source**: the FIFO/queue fix makes insertion order equal event-log append order, and append order is deterministic only for orders appended from **a single strategy callback** (what G-DET leg 2 measures: one tick, one action list). Two concurrently running `on_data` tasks — a multi-symbol strategy, where each `data.WindowReady` spawns its own task — still race to append, so a same-tick cash refusal under that shape would follow scheduling again. Delivery order over **pooled** Postgres is also unmeasured: both G-DET legs run the no-pool setup at `app.py:88`. Red-first check when this is taken up: a **multi-symbol** seam control, same construction as `control_leg2.py` | `greta_service.py:_on_place_order` (its docstring states the scope); event-log append path | **P2-5** (named here; must close before any multi-symbol paper run) |
| F-39 | **A malformed `PlaceOrder` payload was dropped with no trace at all** (`_on_place_order` returned on `KeyError`/`ValueError`) — F-24's shape: the strategy places an order, nothing happens, and nothing says why. **Partly closed in P2-1**: the branch now logs the run id and the error, which makes it debuggable. **Still open**: it is not a visible rejection to the consumer (no `orders.Rejected`, nothing on run status) | `greta_service.py:_on_place_order` (log added) | remaining half **P2-4** |
| F-29 | **A version spec that does nothing**: `docker/e2e/Dockerfile:17` passes `playwright>=1.40.0 pytest-playwright>=0.5.0` unquoted, so the shell treats `>=` as a redirect — nothing is pinned (a measured build pulled 1.65.2) and the build writes junk files named `=1.40.0` and `=0.5.0`. Found while fixing F-28; deliberately not fixed there, because D1b was approved as two changes | e2e build log `d4-ingest/e2e-build_d1b_20261129.log` | D5 |
| F-40 | **Stop liquidates the whole account while another live/paper run holds it.** Concurrency is the owner's requirement (D-20), so this is the prerequisite for it, not an enhancement: the flatten takes no symbol and closes everything the account holds, and S1b wired Stop to call it (`run_manager.py:828` → `veda_service.py:450 flatten_all` → `alpaca_adapter.py:617-620`). With two runs trading, stopping A flattens B's positions — and anything the owner opened by hand. | `src/veda/interfaces.py:129` (the contract line), `src/veda/adapters/alpaca_adapter.py:617-620` (the account-wide call), `src/glados/services/run_manager.py:812-830` (the live/paper stop branch). | **Fixed 2026-11-30 by D-21, not by the fix originally stated here** (which said "per-run flatten on stop" — the trigger moved): one adapter method `close_position(symbol)` — the vendored SDK already has it (`alpaca/trading/client.py:296`, a `DELETE /positions/{symbol}`), so the venue closes per symbol and nothing reimplements a close as an opposite order; `interfaces.py` loses `close_all_positions` so production cannot reach an account-wide liquidator; which symbols to close comes from rows that already exist (S1's `client_order_id` seed carries `run_id`, fills are persisted). No holdings table, no ledger, no attributor. |
| F-41 | **`GET /api/v1/candles` answers 503 whenever its source is the Alpaca adapter**: `alpaca_adapter.py:517` builds one params dict carrying the crypto-shaped key `symbol_or_symbols` and `:527` always calls the stock client's `get_stock_bars`, which does not accept that key. The key is wrong whatever the symbol, so the raise is not crypto-specific (read from `:517`, measured on `BTC/USD`), and the `CryptoHistoricalDataClient` constructed at `:213` is never reached by `get_bars` at all. Consequence is the one D-14 already names: that route is a dead branch. What it cost was one wasted press and a wrong diagnosis, **not a blocked capability** — strategies read bars from the `bars` table (`greta_service.py:225`), a different door. Two history notes: F-9's fix is the only reason this is legible at all (before it the same failure came back as "no data", which is how a path that never worked survived this long), and D-14's dead-branch clause is now a dated correction rather than a design choice. Rule, earned twice today: **a route's error is an answer about the route — ask the store, and name the configuration with the claim.** **Closed by deletion, not by repair:** the route answers from the store alone now, and the broker-sourced candle path (`interfaces.py`, both adapters, `VedaService.get_bars`) is gone; a live candle source returns as its own increment with a named consumer (D-14). The half that mattered more than the raise: **with a broker configured the stored candles could not be read at all** — `routes/candles.py` gated on `veda_service is not None`, so the door reported failure while the data sat in the table it refused to look at. Pinned by a test that was red first: the door answers 200 from the store with a broker configured and a live source refusing. | dispatch run 46521040357; red test green at deletion | S4 |
| F-28 | **E2E image build fails**: the bundled Playwright node needs `libatomic.so.1` since 1.65 ([official
note](https://github.com/microsoft/playwright/blob/main/docs/src/intro-python.md)); it is missing from `python:3.13-slim-bookworm`, so `playwright install chromium --with-deps` dies **during the image
build** — no e2e test has ever run in CI, and none could | PR #20 run 46204874343 | D1b |
| F-26 | **Only the market-order-at-`open` fill is time-honest; the rest of the fill model reads the bar that is still forming.** `fill_at="close"` fills at the current bar's `close` and `"vwap"` at `(high+low+close)/3`, and `_limit_can_fill`/`_stop_triggered` decide from the current bar's `low`/`high` — prices that exist only after the tick that queued the order, so a limit/stop backtest is front-running its own trigger. F-3's "fill prices are honest" and D3's open-marking are narrowed to **market orders at the default `fill_at=open`** | `greta/fill_simulator.py:102-113`, `:115-125`, `:127-137` | D4b |
| F-23 | **Backtest ids are `uuid4`**: with no `client_order_id` from the strategy (none of `src/marvin` sets one), Greta falls back to `f"backtest-{uuid4()}"` (`:345`) and `order_id = str(uuid4())` (`:399`, which is only the pending-order key and `orders.Placed` id — the id inside `fills` comes from `:345`, since `fill_simulator.py:63` assigns `order_id=intent.client_order_id`), so two correct runs have no comparable ids; P2 must fix **both** sites, not stop at `:345`. D2's G-DET compares them by relabeling instead | `greta_service.py:345,399`, `greta/models.py:48-57` | P2 |
| F-22 | **Two tests fail on the resolved dependency set; which side is at fault is undiagnosed.** Observed: with `fastapi==0.165.0` (allowed by `requirements.txt:6`'s `>=0.109.0`) the tests' `[getattr(r,"path",None) for r in app.routes]` sees 8 `fastapi.routing._IncludedRouter` entries with no `.path`, so only the 4 docs routes are visible; reproduced outside pytest, and the routers *are* registered (`app.py:393-400`, `health.py:13`). **Not established**: whether the app regressed, the test introspection was always fragile, or both | `baseline.md`, `tests/unit/glados/test_app.py:63` | D5 item 4 |
| F-42 | **A venue rejection is invisible in the product.** A strategy order can reach the venue and come back `status: rejected` with a `reject_reason` code, and nothing in the app shows it: `VedaService.place_order` has no handling for it, so the strategy believes an order exists (measured 2026-12-15 UTC, run `49464748101`: `{"code":40310000,"message":"cost basis must be >= minimal amount of order 10"}` on a MARKET order of 0.001 ETH, ~$3, under the venue's $10 minimum). Same family as F-1 -- orders that never move -- new variant: the order left, was refused, and nobody was told. **Fix via the already-open P2-4 (surface rejections in run status); do NOT add a minimum-notional pre-check**, which would copy venue rules locally and rot the day they change. | Reviewer, 2026-12-15 UTC; press log is the source | **Two doors, one measured (2026-12-15 UTC):** the only observed refusal came through the exception door, whose message is str(exc) of whatever the submit call raised (the venue's sentence when the venue raised, our own bug's text when our code raised) and whose error_code is our constant ALPACA_ERROR rather than Alpaca's. The 200-with-status=rejected door is zero-observation -- real in code, never walked in production. Closing depends on which door a real venue uses. **What #55 already changed, so the front half of this row is not read as today's state (2026-12-15 UTC):** the 200-with-rejected door now carries the venue's text to the existing outlets, so on that door nobody is left uninformed any more. What remains open is the other half -- the run-status outlet (P2-4): a strategy that believes it holds a position it never got is still not corrected anywhere a human reads. Row stays open on that half.
| F-43 | **An unconfigured order read answered with invented orders.** `GET /api/v1/orders` and `/orders/{id}` fell back to `MockOrderService` when no trading service was configured, returning HTTP 200 with a fabricated book (`order-123`, `run-123`) that no reader could tell from a real near-empty book; `/healthz` at least named the mode. Closed by deletion 2026-12-15 UTC: both reads now require VedaService and answer 503 like the POST beside them (`routes/orders.py:100-103`), the mock book is no longer mounted on the app (`app.py`), and no demo-mode flag was added -- a flag would have made the fabrication configurable instead of gone. Two tests that insisted the fabricated answer keep working were deleted rather than repaired. | **Trigger, not a gate (no phase depends on it, so it earns no gate name):** the orders page in an unconfigured deployment is unobserved -- the next change touching that page carries the observation and its conditions (light/dark, viewport, interface language, which environment).
| F-44 | **A failed subscriber callback is eaten by one log line** (`events/log.py:163-171`, same shape at `:407`/`:475`) -- the same mechanism that once hid F-1: a producer omits a field, a consumer raises, the line swallows it, the money path stops, tests stay green. **Ruled as accepted, not fixed (2026-12-15 UTC, Reviewer), after the executor's read-back killed the proposed shape.** (1) Order-granularity visibility exists today: `status=rejected` plus the venue's sentence is served by `GET /api/v1/orders`; both doors reach it -- the exception door always did, the 200-with-rejected door since #55. (2) The run is NOT marked ERROR for a refusal: marking a healthy run failed because a $0.14 order was refused invents a new wrong label; the Reviewer's own proposal was withdrawn on that semantics, her third design overturned by evidence. (3) A place request without `run_id` is unattributable by construction; this project does not build a delivery path to make it visible (`veda_service.py:595-611` logs and returns). (4) VedaService holds no run-side edge (`create_veda_service(adapter, event_log, session_factory, config)`, `veda_service.py:701-705`; only `run_manager.py:568/710/728/741` writes `RunStatus.ERROR`), so run-level attribution would need a new dependency, a new subscription or a cross-layer write -- all on the ban list. (5) **The adapter's broad `except Exception` is not narrowed unless somebody opens and approves “subscriber-callback failures must be visible” as its own change**; narrowing alone swaps a visible wrong label for a silent disappearance -- the executor's sentence, kept verbatim because it is the reason. (6) The mislabel is permanent by shape: our own exceptions are recorded as `REJECTED` + `ALPACA_ERROR` and `str(e)` carries no class name, so our bug reads like a venue sentence in the order record. Only authorised edit if ever taken: prefix `type(e).__name__` -- no status change, no classification, no code table; chosen today: write the line, do not touch the code. **Ban list for anyone reopening this**: no new table, queue, dead-letter, retry, alert, health check, event type or callback registration; "visible" may only ever mean "an existing state becomes a value an existing reader already displays". (7) **The strategy's own bookkeeping is the same disease one layer up, and it is ruled into this row rather than given its own key.** `sma_strategy.py:247-248` sets `_has_position = True` before the venue answers (`sample_strategy.py:122-135` same shape), and the signal is flip-based, so a refused buy neither retries nor is ever re-claimed: a run refused for a $0.14 minimum goes quiet permanently while claiming it is in the market. Fixing that honestly needs one of three things that do not exist -- a result channel back to the strategy, a position source the strategy may read, or a runner subscription to `orders.*` -- all on the ban list, and the edge itself is an architecture decision belonging to the owner. **Concrete trigger, not "someday": F-12 already requires a path by which venue order results land in the application; whoever builds that path changes `_has_position` from self-recorded bookkeeping to that path's result in the same change.** Until then this is not an invisibility defect -- `GET /api/v1/orders` shows that order `status=rejected` with the venue's sentence -- it is a defect of internal state being more optimistic than the visible fact. Do not mix the two. |

**Keep, do not rewrite**: immutable `Envelope`; per-run lifecycle/cleanup ordering
(`run_manager.py:227-266`); AST strategy loader; `NUMERIC(18,8)` + `Decimal` ledger; 8 linear alembic revisions; `get_by_client_order_id` exists (`veda/persistence.py:135`) — use it;
`tests/unit/greta/test_fill_simulator.py` as the assertion template. **Constraint, not a defect**: `/healthz` is the compose healthcheck (`docker-compose.e2e.yml:52-58,73-93`) and is probed
by `compose-smoke.sh:58,66` — probing the broker there bricks both pipelines without a key.

**Harvested before the Week-1/P2 narrative was deleted** (these five source refs lived only in that
narrative; they belong to the index, which is the most valuable object in this file):
`greta/greta_service.py:492-496` (deferred-fill flush order), `market_data_service.py:75-82`
(as-of resolution), `glados/schemas.py:140` (run-config shape), `greta/models.py:25-30` (fill model
fields in declaration order — the projection recipe), `tests/conftest.py:57` (shared fixture that
reaches the network — F-31's remaining half).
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

**G-LIVE (D-10) — real money.** D-1's prohibition was reversed in part on 2026-11-29: live is a destination, not a forbidden stage. What this block licenses is still nothing — the owner approves the stage, and until he does no code here may touch a funded account. If he ever does, two things are worth naming now and nothing else
is: the deployment lives somewhere this agent cannot reach (measured 2026-11-29 — this session runs on the owner's WSL
host as the owner, all of D readable, so no folder on this machine is a boundary), and going live is an explicit human
act, never a config line or an automated restart. Neither reduces the risk of losing money; that risk belongs to the
strategy and no plumbing removes it. **Three consequences the reversal creates immediately, and nothing beyond them** (the six-condition gate this block once carried was cut on the owner's ruling that stacking guards onto a stage is over-defence — three named consequences is not a re-stacking, they are the things that became true the moment live was on the table): **(1) branch protection is a money control now, not hygiene** — `main` has no protection and this agent's token has admin, so anyone who can push can change what trades real money; that is the exact scenario the owner's own threat model named. **(2) the live key belongs on the deploy target, not in CI** — a deploy is not a trading session; the promotion path is dev-verified → built → run on prod, and no workflow needs a funded key to do that. **(3) the money paths in this repo are the untested ones**: the live/paper buying-power check in `VedaService` has no test, and the live-only-credentials boot path fails closed but is also untested — both are on the promotion path, not on a someday list. Everything else is a decision for that day, made by the owner. The six-condition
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
§0; restored from `565d571` and re-applied by full-file rewrite, then checked for every top-level section it has (now §0–§8). **Rule for whoever edits
this file next: slice it only on anchors verified unique, or rewrite the whole file — and check the section list
afterwards.**


**D0, measured 2026-11-28** (uv CPython 3.13.11; throwaway `postgres:16` on `127.0.0.1:15599`, no
volume, dev compose untouched): lint 0 · migrations 0 · `backend-test.sh` **3 failed / 1105 passed /
6 skipped, 89.39%** (gate 80) ·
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
owner's instruction of 2026-11-29 in the P2-0 task ("do not delete any existing content to make room"), which suspends that rule here.

## 6. The Shape

*The four things this software does: **read the market → decide by rule → keep the books → be able to
stop.** One owner, one process, one machine per deployment.*

**Not built now.** Multi-user (accounts, permissions, isolation between them) and low-latency execution are
not on any roadmap: each replaces the shape of this system — one owner, one process, one machine is why one
person can maintain it — so building either means reopening this design, not extending it. Still out, and
unchanged by anything below: **this system does not hold money (the broker does), is not a research
platform, is not a portfolio optimizer, and is not a monitoring product** — the first of those is what makes
§6.1's "no fabricated money answer" and box 4's no-local-cash rule mean anything. Everything else below is
**later work with a named cost**; none of it is forbidden, none of it is scheduled, and for two of the four
the plugin seam already exists (venues, data sources) while for the other two it does not.

- **Parallel strategies with per-run budgets — no seam today.** N runs already execute in parallel and share
  **one broker account and one wallet**, not knowing what the other spent (`run_manager.py:475-483` gates
  only its own run; `glados/app.py:186-196` builds one adapter from one credential pair and one service for
  all runs). What it costs: a per-run budget enforced *at the door*, and order attribution that is not a
  caller-supplied string (`glados/schemas.py:289-290`, `run_id` never validated against an existing run at
  `routes/orders.py:118`) — behind the single shared token (`config.py:196`), which is **not even checked
  outside `environment == "production"`** (`:209,229`). There is no budget concept and no limit surface
  anywhere in `src/`. **The budget comes before the parallelism**: multiplying an order path that has never
  worked just multiplies the failure.
- **Strategies managing strategies.** The owner left the decisive question open on purpose (2026-11-29:
  "not decided — we are not doing this now anyway, consider it later"): whether a strategy may raise another strategy's limit ceiling. The
  constraint is recorded now because it is what a limit *means*: **a ceiling an in-process program cannot
  lift.** That constraint already answers the question **no, in this shape** — box 2 is an in-process plugin —
  so what remains genuinely undecided is narrower: whether some setter **outside** the process may raise it.
  That cannot be ruled usefully before the door and auth-on-by-default exist (§6.1), because today anything
  on the LAN starts and stops runs, and an external setter would be indistinguishable from a stranger.
- **More exchanges — the seam exists.** `ExchangeAdapter` is an ABC with a factory that already swaps in a
  mock. What it costs is not the interface: it is **one truth per venue** (cash and fills per venue, never an
  invented global cash), a symbol-and-price-convention mapping per venue (`ingest/canonical.py:41-54` carries
  crypto with no broker mapping today), and **one door with the venue as an argument** — a door per venue is
  how limits and the hard stop stop being complete.
- **More data sources — the seam exists.** `BarSource` is a `Protocol` (`ingest/__init__.py:89`), so a source
  is a file; the read rule is §6.2's, not restated here. What a second source makes immediate is the key:
  with `bar_repository.py:96-98` as written, **the first writer wins forever**, so a `source` column alone
  would not make it safe.

Plugin-izing these means **an interface at each existing seam, not a framework.**

Five boxes, one job each, none allowed to do another's job:

| # | box | its only job | forbidden knowledge |
|---|---|---|---|
| 1 | clock | say what time it is and which bars are visible | strategies, broker |
| 2 | strategy (plugin) | bars in → actions out | that a broker exists |
| 3 | **the door** | an intent becomes a broker request — limits, no-double-send, hard stop, refusal reason. **Today three doors, not one**: §1's `F-1`/`F-34` rows and §7 S1's caller-pin test name them | strategies |
| 4 | broker gateway | speak Alpaca; paper and funded behind one shape | strategy logic |
| 5 | books + liveness | orders, fills, equity; one line proving it is still working | decides nothing |

**A backtest is not a second system.** Same clock, same strategy, same door; only box 4 is replaced by
a fill model. Boxes 1–3 are already shared (`run_manager.py:528,641`; `domain_router.py:53-92`). Box 4
is not shared and cannot be — on one side the broker's fill is the truth, on the other a model of it.
**The seam is `src/glados/services/domain_router.py:76`.** greta's cash rule
(`src/greta/greta_service.py:602-612`) is the backtest's own book, not a copied risk function; the
shared risk function **does not exist on either side yet**, and when built it lives in one module both
sides import.

### 6.1 Where truth lives, and what may never be fabricated

**Money truth belongs to the broker**: paper/live paths keep no local cash account; cash comes from
`get_account()`. **Rule: no code path may answer a money question with a fabricated number, and a
fabricated answer may not look like a real one.** Three violations stand today, plus one dead surface:

1. **Any submit exception becomes `REJECTED`** (`src/veda/adapters/alpaca_adapter.py:322-329`) — the books
   assert a broker verdict the code never received. `OrderStatus` has nine states and none uncertain
   (`src/veda/models.py:44-60`), so there is nowhere to put "we don't know". Fix: add the state and make a
   timeout land there; `tests/unit/veda/test_alpaca_connection.py` is where a timeout must stop being a
   fake verdict.
2. **A mock adapter with a fabricated $50,000** (`src/veda/adapters/mock_adapter.py:67-74`), chosen when
   credentials are absent (`src/veda/adapters/factory.py:64-65`).
3. **`MockOrderService` wired unconditionally** (`src/glados/app.py:128`), so `GET /api/v1/orders` answers
   pre-filled fake fills (`src/glados/routes/orders.py:183-192`) in the same response shape as the truth.
   **Deleted, not deferred to deployment.**
4. **A dead adapter surface that answers with silence**: `get_latest_bar`/`get_latest_quote`/
   `get_latest_trade` swallow every exception and return `None` (`alpaca_adapter.py:563,583,602`), `list_orders` (`:373`) returns `[]` on error, and `stream_bars`/`stream_quotes` (`:605,:609`) are stubs.
   **None has a caller in `src/`** (the look-alike calls at `market_data_service.py:160`,
   `order_manager.py:175`, `routes/orders.py:172` hit other classes). By this section's own rule:
   **deleted, not repaired** — and the deletion must take the `@abstractmethod` declarations with the
   implementations (`src/veda/interfaces.py:152-153,214-223,230-238`, `mock_adapter.py:225,321,337,350`),
   or `AlpacaAdapter` stays abstract and cannot be constructed.

**Live by absence — narrowed by P2-3, not closed.** `mode = "paper" if has_paper_credentials else "live"`
is at `src/glados/app.py:191` under a comment claiming paper is the safe default. P2-3 added the adapter
guard: `paper=False` without `WEAVER_ALLOW_LIVE=1` raises `LiveTradingNotPermitted` before any client
exists (`alpaca_adapter.py:139-146`) — **a choke point, not egress control**, as its own comment says.
Still owed, and it belongs to **S1**: the config loader must refuse a live-only credential set with a
named reason, so the funded decision is refused where configuration is read, not discovered where a
connection is built.

**Perimeter** — four external things: market data, broker, the owner, and **a network caller**, which
holds the most rights today. `host` defaults to `0.0.0.0` (`src/config.py:146`); auth applies only when
`environment == "production"` (`:209`), which defaults to `"development"` (`:229`). Behind it sits not
only `POST /api/v1/orders` (`src/glados/routes/orders.py:131`) but `DELETE /api/v1/orders/{id}` (`:136`)
and `POST /runs/{id}/start|stop` (`src/glados/routes/runs.py:110,126`) — already called by the shipped UI
(`haro/src/api/runs.ts:44,51`, `haro/src/api/orders.ts:37`). **Anything on the LAN can cancel orders or
start and stop runs.** Fix: auth on by default.

**The agent is inside the perimeter**: its token holds admin, and `main` gained branch protection on
2026-11-30 (D-17) — which stops accidents (direct push, force-push, deletion) and not a determined
holder of this repo's token, so the mitigation for funded trading is still a machine the agent cannot reach.
Three things the owner's 2026-11-30 answer made true, replacing what this paragraph used to claim: the
`0.0.0.0` bind (`config.py:146`) is **intended**, because the box serves his phone and a second machine;
the backend's caller **is the proxy**, so per-caller identity does not exist and must not be faked by
reading `X-Forwarded-For` — whoever can open the UI can press the buttons, which is acceptable for paper
and is why funded money needs TLS and a real login on the UI host (S5); S5's machine is **his own server**,
stated as a shape only — no host, no path, nothing reachable written into this repo. Two read-side facts ride
with it: the SSE bridge's `subscribe` is **unfiltered**, so a type added later reaches the browser by default
and must be chosen knowingly; and `/events/stream` sits **outside the S1b gate** on purpose, at S5's auth-on.

### 6.2 Market data

**Present tense**: a written bar can **never be corrected** — ingest writes `ON CONFLICT DO NOTHING`
under a key of `(symbol, timeframe, timestamp)` with no source (`src/walle/repositories/bar_repository.py:96-98`,
`src/walle/models.py:101`), so **the first writer wins forever**. That, not a hypothetical second
source, is the honest reason to touch the key. Norm regardless: **no read path gets a default source.**
The same repository feeds both sides today — the backtest reads what the strategy reads
(`src/greta/greta_service.py:225`, `market_data_service.py:135`) — so through S4 there is **one series**
and no venue difference to name.

**`GET /api/v1/candles` is a dead branch for the market we trade** (D-14): its broker-preference path
(`src/glados/routes/candles.py:143`) reaches the **equities-only** client (`alpaca_adapter.py:526`), so a
crypto symbol with credentials configured raises `SourceUnavailable` → **503** (`:150-160`), and without
credentials it reads the **same stored table** the strategy reads. It has **no caller in the shipped UI**
(`candles` appears 0 times under `haro/src/`; the only chart is `haro/src/components/runs/EquityCurveChart.tsx`).
**Decision: serve stored bars for crypto, or delete the route.** Leaving a route that answers 503 for
every symbol the system can trade is the same dishonesty as a fabricated number.

**A row must name the price the decision was made at.** `VedaOrder` and `FillRecord` carry no
decision-price or venue field (`src/walle/models.py:124-145,242-255`); without it, "the strategy lost" and
"the venue I watched disagreed with the venue I traded" are the same unreadable row.

**Composite reading belongs to taking up stocks, not to S1–S4** (§7's last line): whichever source may
fill a gap at ingest; a window assembled from more than one source raises, in the refusal shape already
shipped for staleness (`market_data_service.py:147`); `source` joins the key reads use; and a bar carries
a source label, because the venues' bars carry **different price definitions** (quote-derived versus
trade-derived) — a property of the venue, not a bug to patch. *Not load-bearing until someone re-reads
the vendor page: this round had no network, and the claim must be re-verified before any gate rests on it.*

## 7. Capability Phases

Names are `S1…S6` here; the file's other vocabulary is `D*/P*/G*/F-*` (§0–§3). S1–S5 map onto the
existing stages; **S6 is not a stage of this plan, so D-10 stands unchanged** — going funded remains the
owner's act.

- **S1 — landed 2026-11-29: an order a strategy decided actually goes out.** The runner mints a deterministic
  36-char `client_order_id`, the consumer takes `run_id` from the envelope, the door refuses an over-long id.
- **S1b — landed 2026-11-30: flatten exists, is wired, and cannot be reached by a stranger.**
  `run.StopRequested` had **no consumer at all**; `RunManager` consumes it now, on a manager-level task because
  an inline stop cancels the clock task it stands in. One `close_all_positions`, live/paper only, never from a **Stop since D-21 (2026-11-30: the trigger moved, the wiring did not)** — flattening is its own act at the run;
  `test_a_backtest_stop_sends_no_broker_call` is the pin. Gate token-only, always on, fail-closed, the key in
  the proxy and never in the browser; **loopback was withdrawn as a credential here** — every serving shape
  proxies, so the peer address *is* the proxy.
- **S2 — landed 2026-11-30: it feeds itself and cannot hide.** Bars arrive with no human through the one path
  that already existed (`scripts/ingest_bars.py` → `veda/ingest.ingest`), on a tick for the pairs run records
  declare; refusals are counted by the door that refused, and liveness is a log line, not a drip into every
  browser — 14 emitted-nowhere constants gone, `run.Heartbeat` among them (`test_liveness.py` is the proof).
- **S3 — it can be limited.** **S3-b moved the flatten off Stop (D-21) and then closed the gap that left: a flatten
  records the close it asked for, so a second press of the same run's button cannot take another run's holding of the same
  symbol.** What else this phase meant by "limited" the owner rejected outright (D-22): no limit knob anywhere, kill switch still unbuilt.
- **S4 — it can be believed.** One unattended paper day with orders and fills readable from rows that
  already exist, plus a replay; the same strategy making the same **decisions** in backtest and on paper.
  Acceptance includes the flatten rehearsed on paper.
   **One claim about the press is withdrawn (Reviewer, 2026-12-15 UTC).** Synthetic bars remove the *window* wait, not the *flip* wait -- the flip is decided by real market data, and the strategy fires only when the boolean flips between evaluations (src/marvin/strategies/sma_strategy.py:115). Measured three times on the same bar shape with qty changed twice (0.001 -> 0.005 -> 0.015; the venue's own minimum-notional floor, F-42, decided acceptance): refused at +36 min, the rig's own AttributeError at +41:51, and an order at +22m10s that filled in 11ms (press 49485654035, filled_avg_price=1369.50000000). Covered now on a non-BTC symbol: order reaches the venue, a real fill, a flatten that clears the venue-side position, a second flatten that asks nothing. Not covered: cancellation -- not a rig gap but the consequence of the only strategy we run, which emits market orders (base_strategy.py:61); the rig prints NOT COVERED on every press and that line is the record. So "minute-scale press" is no longer a claim this plan makes. **Two S4 rulings (Astra; the wording below is the lead's relay of 2026-12-15 UTC, not her text).** Q1: the replay item goes first, and the audit of the replay entry point is done before anything is built for it. Q2: "the same strategy making the same decisions in backtest and on paper" stays an acceptance item -- where it is the venue channel that blocks it, S4 simply stays incomplete, and no other evidence stands in for it. **G-DET baseline, both legs, confirmed the same day by a re-run at `164f57f`:** leg 1 (market orders, zero cost, `fill_at=open`) is `ec8e0f69b5b3ddf7`, 2673 B; leg 2 (the FIFO cash race, costs on, two competing LIMIT BUYs) is `a45fccbb9f53d801`, 707 B -- two legs, two hashes, never merged and never one reused for the other. Each leg was run twice: the four projections are pairwise byte-identical and each equals its recorded baseline with `cmp` empty, not merely hash-equal; verdicts `leg 1 memory/postgres GREEN fills=4 runs=3 ticks_per_run=48` and `leg 2 ... GREEN fills=1 runs=3 ticks_per_run=12`; artifacts `scratch/gdet-164f57f-gdetrun1215/` (`RESULTS.md`, `MANIFEST.sha256`). **What that re-run does not cover, kept visible on purpose:** leg 1 exercises no cost path (costs are G-COST's job); both legs build `PostgresEventLog` without a connection pool the way `app.py:88` does, so pooled delivery order and the multi-symbol `on_data` race remain F-38 / P2-5 debt; the 0-4 ms jitter seam controls were not re-run. One drift is recorded because it is evidence, not noise: leg 1's raw order ids are now bare uuids (`9b108717-...`) instead of `backtest-<uuid4>`, because F-23 deleted greta's `or f"backtest-{uuid4()}"` fallback -- and after the shared first-seen relabelling the projection is unchanged, which is exactly what pinning a baseline hash buys. **Precondition for the replay item, ruled 2026-12-15 UTC (Reviewer Astra):** The bars and the configuration of the observed paper day must still exist when the replay runs -- no new persistence mechanism, no requirement that it live on the owner's machine, no restart of the old run: a new backtest run over the same window, strategy version and config is enough, via the existing entry. The 48 synthetic bars prove the entry works, they are not a replay of that day, and "CI structurally cannot replay" overstates it -- a service container dies at job end, not at paper-run end, so data is readable until then; data already destroyed cannot be reconstructed. If the data is not there, the item stays incomplete: no new re-run interface, no lowered acceptance. **Item ③ was probed read-only on 2026-12-15 UTC and stays open: the rows that exist are not enough to complete it, and nothing in this probe establishes that the two modes agree *or* disagree (reviewer narrowing, same day -- my first write-up said "not checkable today", which is stronger than the evidence). What is established: both modes produce the strategy's intent from the same code (src/marvin/strategy_runner.py:216-257, copied verbatim by src/glados/services/domain_router.py:89-96) -- shared production code, while the windows each run actually received and the actions it actually emitted have not been compared. "Same window" must be verified from the windows received, not from matching `backtest_start`/`backtest_end` in config. Reading the events back needs no new interface: `PostgresEventLog.read_from` (src/events/log.py:360-379) reads them in order and the rows are queryable read-only, so the absence of a product endpoint is not an obstacle to verification and none is requested. Two limits stated at their exact size: the `PlaceRequest` payload carries no tick/as_of (strategy_runner.py:243-253), while `strategy.FetchWindow` carries `as_of` (:201-214) and `data.WindowReady` stores the market timestamp (src/glados/app.py:87-104) -- whether those suffice to tie each decision to its bars is still unverified. Ids generated per run and append wall-clock are not decision differences and may not be counted as one. What was measured: the local database holds no comparable rows right now (`bars=0 runs=0 fills=0 outbox=0 backtest_results=0`) because the integration fixture truncates every table item ③ would read -- `outbox` first, then `bars`, `runs`, `fills`, `backtest_results` (tests/integration/conftest.py:96-102) -- against the same test database, so the intent rows do not survive the next suite either -- which database that is has a source rather than an assumption: `scripts/ci/backend-test.sh` sets no URL, `tests/conftest.py:193` reads `os.environ.get("DB_URL")` and skips the suite when it is unset (:201), so the run hits whatever the caller exported, and the caller exported `…@127.0.0.1:15731/weaver_test` -- the URL the replay probe queried, and the run reported 1320 passed rather than the skipped integration set an unset URL produces. Measured, not inferred: the 48 bars the replay probe read at 13:30 UTC were gone at 14:17 UTC, with no venue call and no product write between; **the suite run in that window is dated by an artifact, not by memory: `.pytest_cache/v/cache/nodeids` carries mtime 14:03:52 UTC -- a local artifact, not re-checkable later -- written by `scripts/ci/backend-test.sh`, which runs `tests/integration` against this same `DB_URL`.** **Operating consequence, ruled not built: evidence goes in a database the tests do not empty; the truncation stays as it is and no interface is added.** F-44 point 7 may not be used as a cross-mode disagreement: the self-recorded position flag flips before the result is known inside both modes -- a symmetric optimism inside each mode, not a between-mode disagreement. It is stronger than a prohibition: buy sets it at src/marvin/strategies/sma_strategy.py:247-248 and sell clears it at :259-260 through the same flip, so the flag cannot inject a divergence into the intent sequence at all.
- **S5 — funded deployment.** Runs where the agent cannot reach: funded key only there, auth on, mocks
  deleted, open orders accounted for after a crash. The capability half is work; the machine and the key are the owner's act.
- **S6 — funded.** The owner's act, awake. D-10 unchanged; this plan does not schedule it.

**Stocks are not a phase.** Taking them up means the crypto-only symbol refusal, a stock ingest path and
stock validation, all of which pass through §6 unchanged (D-14).

## 8. Fold Accounting

The 2026-11-30 fold moved the base design into this file on the reviewer's `AGREE` (fourth round of
design review; `scratch/d0-baseline-20261128/DESIGN-v4-20261129.md` keeps how it was argued, which is not
a second authority). **What left, measured**: the completed Week-1/P2 work order (§2, 108 lines); the three
dated stage records at the old `:383`, `:497`, `:562` (262 lines); and the header's length-chain, cut to
two sentences. Their content is held by `git log` and the commit messages — `3550d7c`, `25f22e1`,
`c4dccb4`, `fe1014d` — and the five source refs that lived only in the deleted narrative were harvested
into §1 before deletion. **§0's rulings, §1's index and §3's gates did not move.** §2's
number is retired, not renumbered: §0/§1/§3/§4/§5 keep their numbers because rulings, gates and F-rows cite
them across git history.
