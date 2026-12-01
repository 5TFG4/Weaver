# Credentials and Venue Accounts

> Written 2026-11-30 after the owner opened a second paper account and could not tell from any document which
> key did what. Until then this lived only in code and in chat, so the honest answer to "where does your key
> come from" was a filesystem search. That is the gap this file closes.
>
> **Every claim below carries a file, a line, or a run id.** Where something is not built yet it says so. A
> document that describes a state the repository does not have is worse than no document.

## 1) Where a key comes from, in what order

| Source | Names | Who puts it there | Reach |
| --- | --- | --- | --- |
| GitHub Actions secrets | `ALPACA_PAPER_API_KEY`, `ALPACA_PAPER_API_SECRET` today; `ALPACA_TEST_API_KEY`, `ALPACA_TEST_API_SECRET` **planned, not yet created** | The owner, in repository settings | CI only. Injected per job (`.github/workflows/alpaca-integration.yml:72-73`, `:118-120`); the driver reads `os.environ` (`scripts/ci/venue_snapshot.py:33-34`) |
| Local `.env`, generated | `docker/example.env` is the tracked template (placeholders only, verified by classification on 2026-11-30, no value printed); `docker/init-env.sh` copies it and injects secrets | Whoever runs it, on their own machine | Local dev and compose (`docker/docker-compose.yml:16-17`) |
| Nowhere else | -- | -- | **Never in git, never pasted into a chat or a log, never printed by a report.** `.gitignore:128` is `.env*`, so a filled `.env` cannot be staged by accident; the template is the tracked exception |

**The dev machine has no key today, by design.** Its shell has zero `ALPACA_*` variables and no `.env` on disk, and
the venue tests skip when credentials are absent (`tests/alpaca_helpers.py:12-13`). Every real venue action in
this project's history has happened inside CI. "Cannot reach the broker locally" is a guard, not a gap.

## 2) Two accounts, split by blast radius rather than by importance

| Account | Key pair | What runs here | What it may destroy |
| --- | --- | --- | --- |
| `test-paper` (new, owned by the owner, named by him 2026-11-30) | `ALPACA_TEST_*` -- **to be created; nothing reads it yet** | The venue lane on every push touching veda; the seeded fast gate; manual presses | Everything. The lane's teardown calls `close_all_positions` once per test: **6 account-wide wipes per lane run** (measured, section 3) |
| `soak-paper` (the old paper account; rename pending the owner) | `ALPACA_PAPER_*` | Forward paper soak -- the strategy running for observation, the state a human reads | Nothing automated. Once the lane moves off it, **no automated step will ever empty this account**, which is what makes its contents trustworthy evidence |

**Hard rule: no fallback from `ALPACA_TEST_*` to `ALPACA_PAPER_*`.** A destructive caller that cannot find test
credentials must fail loudly. A fallback would mean some future self-test silently empties the account a human
is reading, and nothing would light up. This is the same shape as everything else this week: an observation or
a guard that turns itself off silently is not a guard.

## 3) What spending actually looks like, measured

| Door | Cost per run | Source |
| --- | --- | --- |
| Venue lane (`alpaca-paper`) | **6 order-shaped calls + 6 account-wide cleanups** | `[lane-spend] 本次车道累计：6 笔下单/平仓（被计数包裹的调用；未走适配器的路径不计入），6 次收尾全账户清理（会撤销并平掉整个账户）` -- run `46566898264`, job `142368017849`, head `f5e452ef4b230fd5737e43a1e69119be0b470cf2` |
| Seeded fast gate | designed at **<= 2 orders/run** (about 30-60/month, paper). No separate counter: the orders are already visible in the press's own `本运行订单` line | Not built yet |
| Real-market press | <= 2 (one entry, one close) | Press `46559595962`: one buy filled at 60300.5, one close |

**The second number in the lane row is the one that mattered.** It explains a leftover `BTCUSD` position that
vanished, and it is why a press now reads the account raw at the start of every run: if that read comes back
empty when residue was expected, the report says **"possibly cleared by a lane run"** and that press draws no
conclusion about leftovers. **Do not "optimise" the six cleanups into one** -- that trades the lane's per-test
isolation, which is the lane's whole purpose, to save paper orders.

## 4) Decision log

| # | Ruling | Given |
| --- | --- | --- |
| CRED-1 | Split accounts by blast radius: destructive automation on `test-paper`, human-facing soak on `soak-paper` | Owner, 2026-11-30 |
| CRED-2 | No fallback between the two pairs; absent test credentials is a hard failure | Proposed with CRED-1, pending reviewer sign-off |
| CRED-3 | Measured numbers go into commit messages, not PR bodies -- git keeps them forever and needs no token scope (`gh pr edit` was denied by the token on 2026-11-30) | Reviewer, 2026-11-30 |
| CRED-4 | Leave the lane's six account-wide cleanups alone; visibility, not optimisation | Reviewer, 2026-11-30 |
| CRED-5 | A press prints the venue account raw before it starts, and draws no residue conclusion from an empty read | Reviewer, 2026-11-30, with the measured basis above |
| CRED-6 | Reports should name the account they ran against (account number last 4, cash, status -- never the key) | Raised 2026-11-30, **not implemented** |

## 5) What is not true yet

- `ALPACA_TEST_*` exists in no workflow, script, or secret store as of this writing. Until it does, **all
  automation still runs on the old paper account**, and that account is still the one being wiped per push.
- Nothing prints which account a run used (CRED-6). Until then, "which account" is answered by reading workflow
  files, which is exactly what this file is meant to replace.
- The venue's order-list naming for crypto is still unobserved, so nothing translates symbols on the order
  namespace (`scripts/ci/paper_run.py:274-275` compares them untranslated on purpose).
- A close is currently requested at the run's recorded quantity, which exceeded the venue's holding once
  (0.00100000 asked against 0.0009975 held, press `46559595962`; accepted). Named here so it is recognised if
  it is ever refused. **No alignment, clamp, or reconciliation machinery is authorised.**
