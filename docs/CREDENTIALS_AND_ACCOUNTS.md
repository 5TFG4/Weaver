# Credentials and Venue Accounts

> Written at the 2026-11-30 / 2026-12-01 boundary (the owner's zone, America/New_York, was still the 30th while > UTC had reached the 1st), after the owner opened a second paper account and could not tell from any document which
> key did what. Until then this lived only in code and in chat, so the honest answer to "where does your key
> come from" was a filesystem search. That is the gap this file closes.
>
> **Every claim below carries a file, a line, or a run id.** Where something is not built yet it says so. A
> document that describes a state the repository does not have is worse than no document.

## 1) Where a key comes from, in what order

| Source | Names | Who puts it there | Reach |
| --- | --- | --- | --- |
| GitHub Actions secrets | **`ALPACA_TEST_API_KEY` / `ALPACA_TEST_API_SECRET`** -- the only pair injected into any job (lane and press both map it into the app's single paper config, `src/config.py:67`, per the reviewer's ruling not to invent a second reader). `ALPACA_PAPER_*` is stored but **injected nowhere** since 2026-12-15 UTC | The two CI jobs above; nothing else |
| Local `.env`, generated | `docker/example.env` is the tracked template (placeholders only, verified by classification 2026-11-30 America/New_York / 2026-12-01 UTC, no value printed); `docker/init-env.sh` copies it and injects secrets | Whoever runs it, on their own machine | Local dev and compose (`docker/docker-compose.yml:16-17`) |
| Deployment host (ruled D-9/D-11) | Two files **outside the repository**, mode 600: dev carries paper only, prod carries paper and live | The owner, on the host | **The application recognises exactly one filename: `.env`** (`src/config.py:23`, `:77`, `:142` -- `SettingsConfigDict(env_file=".env")`). The plan's sentence "the app reads only the file `WEAVER_CREDENTIALS` names" describes a mechanism that **was never implemented**: that name appears only in `docs/RELIABILITY_PLAN.md:24`, `:30`, and nowhere in `src/`, `scripts/`, or `docker/`. Ruled 2026-12-01: the document moves to match the code; the variable is **not** to be implemented, because a third supply path is exactly what this file exists to prevent |
| Nowhere else | -- | -- | **Never in git, never pasted into a chat or a log, never printed by a report.** `.gitignore:128` is `.env*`, so a filled `.env` cannot be staged by accident; the template is the tracked exception |

**Which key wins when two exist: unverified.** pydantic-settings is documented to prefer process environment over the `.env` file, but that is third-party behaviour and this line will not be stated without its own source page; until one is cited here, check the running process rather than trusting an ordering. Note also that compose interpolates `${ALPACA_PAPER_API_KEY}` from the calling shell (`docker/docker-compose.dev.yml:18-20`) **and** reads a project `.env` for the same substitution -- one file, two readers, the easiest place to lose track of which key is live.

**The dev machine has no key today, by design.** Its shell has zero `ALPACA_*` variables and no `.env` on disk, and
the venue tests skip when credentials are absent (`tests/alpaca_helpers.py:12-13`). Every real venue action in
this project's history has happened inside CI. "Cannot reach the broker locally" is a guard, not a gap.

## 2) Two accounts, split by blast radius rather than by importance

| Account | Key pair | What runs here | What it may destroy |
| --- | --- | --- | --- |
| `test-paper` (nicknamed by the owner, shown in his Alpaca dashboard 2026-12-14 America/Detroit) | `ALPACA_TEST_API_KEY` / `ALPACA_TEST_API_SECRET` -- **added to Actions secrets 2026-12-15 UTC** | The venue lane and every press authenticate here | **Everything, by design**: the lane's teardown calls `close_all_positions` once per test (6 account-wide wipes per run) and a press flattens positions |
| `soak-paper` (the old paper account; **renamed by the owner 2026-12-14 America/New_York**) | `ALPACA_PAPER_*` | Forward paper soak -- the strategy running for observation, the state a human reads | Nothing automated. Once the lane moves off it, **no automated step will ever empty this account**, which is what makes its contents trustworthy evidence |

**Hard rule: no fallback from `ALPACA_TEST_*` to `ALPACA_PAPER_*` -- a bottleneck inside one process, not a network boundary.** A destructive caller that cannot find test
credentials must fail loudly. A fallback would mean some future self-test silently empties the account a human
is reading, and nothing would light up. This is the same shape as everything else this week: an observation or
a guard that turns itself off silently is not a guard.

## 3) What spending actually looks like, measured

| Door | Cost per run | Source |
| --- | --- | --- |
| Venue lane (`alpaca-paper`), triggered by any of the three paths named in section 2 | **6 order-shaped calls + 6 account-wide cleanups** | `[lane-spend] 本次车道累计：6 笔下单/平仓（被计数包裹的调用；未走适配器的路径不计入），6 次收尾全账户清理（会撤销并平掉整个账户）` -- run `46566898264`, quoted as printed; in English: lane total this run: 6 order/close calls (calls wrapped by the counter; paths that bypass the adapter are not counted), 6 end-of-run account-wide cleanups (each cancels and flattens the whole account), job `142368017849`, head `f5e452ef4b230fd5737e43a1e69119be0b470cf2` |
| Seeded press (synthetic bars written by the press itself) | <= 2 orders per run by design (one entry, one close). **Measured so far: one order attempt per press** -- press `49464748101` placed 0.001 ETH and the venue refused it (`code 40310000`); press `49468952327` never reached a second call because the rig crashed on its own bug (F-42 scanner). No monthly figure is claimed: too few presses exist to divide by. **Never two presses against the same account at the same time** -- every job brings its own fresh database, so the only shared surface is the venue account; **a habit to keep, not a lock to build** (an interlock was considered and refused, D-20) | press logs named in the cell. **Recorded, not fixed:** our fill says 0.01500000 while the venue holds 0.0149625, and BTC showed the same shape (asked to close 0.00100000 against a held 0.0009975) -- a venue-side rounding difference measured twice on two symbols; no alignment, clamping or reconciliation added (ruled out earlier), the flatten derives the net position from fills and did clear it |
| Resting-order press (`resting-order`, dispatch-only) | **Dispatched once, and it spent nothing: 0 orders placed, 0 account-wide cleanups** | Run `49623379959` (head `5a4e6fb`, 2026-12-15): it stopped before the order path -- `VERDICT: NOT COVERED -- no bar to price the limit order against` -- so no `POST /orders` was ever issued. **The cell records a measured zero, not a planned one.** A later dispatch that reaches the venue is expected to cost 1 order-shaped call plus the cancel, and that number goes here only when a run prints it |
| Real-market press | <= 2 (one entry, one close) | Press `46559595962`: one buy filled at 60300.5, one close |
| Soak (`paper-soak`, dispatch-only, D-25) | **Not executed yet -- no measured spend exists, so this cell carries no number and no estimate** (the rule this table exists to enforce) | Its own words, from the branch: it is one run of the shipped strategy over real tape, so the shape is the seeded press's shape (entry plus close) stretched over hours, **but nothing has been observed and an observed number is what a cell is for**. **It shares the one disposable account with the lane above, which clears that account six times per run**: a soak in flight is reconciled against a state the lane created underneath it, so **while a soak runs, change nothing that trips the Alpaca lane -- and the lane's trigger list is ``on:`` in ``.github/workflows/alpaca-integration.yml``, three paths today, one of which is that workflow file itself, so editing the lane's own definition is itself a lane run** -- the list is pointed at rather than copied here, because a copied list goes stale silently and a pointer does not; said aloud at job start, and **no lock, queue or guard code is built for it** (D-20 refuses the interlock; the habit is the mechanism). **The closing flatten here is issued by the job, on this account, and is recorded as automation spending against the disposable account only** -- on ``soak-paper`` the closing flatten stays the owner's own command (D-25)

**The second number in the lane row is the one that mattered.** It explains a leftover `BTCUSD` position that
vanished, and it is why a press now reads the account raw at the start of every run: if that read comes back
empty when residue was expected, the report says **"possibly cleared by a lane run"** and that press draws no
conclusion about leftovers. **Do not "optimise" the six cleanups into one** -- that trades the lane's per-test
isolation, which is the lane's whole purpose, to save paper orders.

``Measured numbers live in this section and nowhere else.`` `RELIABILITY_PLAN.md` D-13 keeps the rule (the lane stays push-triggered) and points here; the stale "six"/"8" figures there are deleted rather than corrected in place, so this table has no twin.

## 4) Decision log

| # | Ruling | Given |
| --- | --- | --- |
| CRED-1 | Destructive automation runs on the disposable account only; the soak account is never an automation target | Owner, 2026-11-30 America/New_York; **implemented 2026-12-15 UTC** (lane + press inject `ALPACA_TEST_*` only) |
| CRED-2 | No fallback between the two pairs; absent test credentials is a hard failure | Reviewer, 2026-12-01 UTC -- **signed**. Its basis is measured, not hoped: `ALPACA_TEST_*` exists nowhere yet (section 5), so **as of today every push touching one of the lane's three trigger paths -- src/veda/**, tests/integration/veda/**, or the workflow file itself (alpaca-integration.yml:16-17, :21-22) -- runs its account-wide teardown against the account the owner is reading, so a test-only change costs the same 6 + 6** -- that is the real form of key-mixing, not a hypothetical |
| CRED-3 | Measured numbers go into commit messages, not PR bodies -- git keeps them forever and needs no token scope (`gh pr edit` was denied by the token on 2026-11-30 America/New_York) | Reviewer, 2026-12-01 UTC |
| CRED-4 | Leave the lane's six account-wide cleanups alone; visibility, not optimisation | Reviewer, 2026-12-01 UTC |
| CRED-5 | A press prints the venue account raw before it starts, and draws no residue conclusion from an empty read | Reviewer, 2026-12-01 UTC, with the measured basis above |
| CRED-6 | Reports name the account they ran against: venue-returned status, currency and cash, plus **our own requested mode, labelled as ours**. **The venue cannot prove a key's nature** -- the account schema carries no `paper` attribute ([OpenAPI reference](https://docs.alpaca.markets/us/reference/getaccount-1.md#1)) and `PAPER_ONLY` is only a status value, not a paper-vs-live test; the base URL stays out of the line because nothing in our code reads it (F-8). Never any credential, not even a fragment. | Reviewer, 2026-12-01 UTC; **print implemented, venue flag answered no** |

## 5) What is not true yet

The venue lane and the press now authenticate to `test-paper`, and the first such run is on the record: run `49463994045` (job `152267786446`) printed, as it printed then in the language it printed then: `[lane-account] 被清理的账户：状态=AccountStatus.ACTIVE 币种=USD 现金=976.91｜账户号本栈未透出…｜paper=True…` -- not the 860.04 the soak account carried on 2026-12-01. (The probe's wording has since been translated to English; quoting the English under this run id would be quoting a line that never printed.) **What that does not prove**: that the automation cannot reach the soak account. `ALPACA_PAPER_API_KEY`/`SECRET` are still in Actions secrets and the workflow simply stopped referencing them (head `69c11ed` onward), so "automation cannot touch soak" is a fact about the workflow text, not a structural fact -- removing that pair is the owner's act, after he has confirmed nothing else uses it. **The owner ruled on 2026-12-15 UTC that they stay -- his words, rendered: "why delete? leave them there" -- so no further argument for deleting them is owed here.** The same reason this row exists applies to its neighbour, which was missing: **the Actions secret store also holds two entries named `ALPACA_API_KEY` / `ALPACA_API_SECRET` (found by listing names only, 2026-12-15 UTC; no value has been read, printed, or tested by anyone here). Their contents are unknown and unverified, no workflow references them, and the owner's ruling on them is the same: they stay.** A reader who finds only the paper row and stops would conclude CI holds no credential that could move real money, and the name list contradicts that conclusion -- which is the whole reason for writing this sentence rather than staying silent. **Nothing here asks for a rename, a deletion, or a probe: whether a key is live is answered by asking the owner, never by spending it.** The account id reaches this stack -- `AccountInfo.account_id` (src/veda/models.py:163), filled from the venue at src/veda/adapters/alpaca_adapter.py:514 -- but the teardown probe does not print it, and this change adds no printing or checking for it.
- The venue answers no identity question about a key, but it is not silent either: environment is the domain you call (paper trading is `paper-api.alpaca.markets`, live is `api.alpaca.markets`) and credentials do not cross that line -- the docs say so directly: "you cannot use your live account's credentials for paper trading, or vice versa" (https://docs.alpaca.markets/us/docs/authentication, read 2026-12-15 UTC). So a lane that authenticates against the paper domain has evidence of the mode it asked for; what the stack does not say is which account it is: the id is available (`AccountInfo.account_id`, src/veda/models.py:163, filled at src/veda/adapters/alpaca_adapter.py:514) and the probe simply does not print it -- an earlier sentence here blamed that silence on the model not carrying the field, which was false. An earlier sentence of mine here -- "the machine cannot check whether it is paper" -- was too strong and is corrected by that source.
- The venue's order-list naming for crypto is still unobserved, so nothing translates symbols on the order
  namespace (`scripts/ci/paper_run.py:274-275` compares them untranslated on purpose).
- A close is currently requested at the run's recorded quantity, which exceeded the venue's holding once
  (0.00100000 asked against 0.0009975 held, press `46559595962`; accepted). Named here so it is recognised if
  it is ever refused. **No alignment, clamp, or reconciliation machinery is authorised.**
