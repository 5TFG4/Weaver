# Real tape: the 2026-12-16 paper session (run `19aaee92-16a9-4dba-9442-4fddba0fe3fd`)

Rows exported from a **real 4.5-hour paper session**: GitHub Actions run `49738988391`, repository
`5TFG4/Weaver`, branch `dev`, strategy `sma-crossover`, config
`{"qty": 0.001, "symbols": ["BTC/USD"], "timeframe": "1m"}`, status `error` at the end of the window.
The export queries live in `scripts/ci/paper_soak.py`; the artifact directory on this box is
`/home/agent/projects/weaver/scratch/long-session-artifact/`.

These three files are **verbatim byte copies** of the artifact's CSVs — no row was added, dropped,
re-ordered, or edited. Verified with `md5sum` at copy time:

| File | Rows (incl. header) | md5 |
| --- | --- | --- |
| `bars_20261216.csv` | 342 (341 bars + header) | `85d4a652fce1c89121134bbf51eed73a` |
| `orders_20261216.csv` | 15 (14 orders + header) | `a37f594f06c66ee41495fc4df66269c6` |
| `fills_20261216.csv` | 14 (13 fills + header) | `6875d9067f332ec4de9f151f70df2358` |

Why a copy instead of the scratch path: `/home/agent/projects/weaver/scratch/...` **is not part of any
branch, so it is not in a CI checkout** — a test reading it would pass on this box and find nothing to
read in the lane.

## What each file is

* `bars_20261216.csv` — the 1-minute BTC/USD tape the service ingested during the session, as rows of
  the `bars` table. `timestamp` is the bar's **open** (`ClockTick.ts`, `src/glados/clock/base.py`);
  the range is `2026-12-16 05:56:00+00` … `11:36:00+00` and the series is contiguous — 341 rows for a
  341-minute span, zero gaps (checked in `test_backtest_matches_paper_session.py`).
* `orders_20261216.csv` — the `veda_orders` rows for that run. 13 of the 14 rows are orders the
  strategy placed (all `filled`); the 14th is the closing request `fl-…` (`_CLOSE_PREFIX`,
  `src/veda/veda_service.py:48`), still `submitted` with `filled_qty = 0`.
* `fills_20261216.csv` — the 13 venue fills. `order_id` is the Veda-internal order id
  (`src/walle/models.py`), which the orders export does **not** carry, so **there is no join key between
  these rows and the orders: only the quantity and price multisets are compared, and no per-order
  correspondence is established.** Measured rather than assumed — `order_id` matches `client_order_id`
  0 of 13 times and `exchange_order_id` 0 of 13 times. That is a fact about the export's column
  whitelist, not a defect in this copy.

## What is deliberately absent

The artifact also listed `events.csv` (the `outbox` rows) but that file was not copied to the
artifact directory, so the paper side has no event log to compare against. The paper half of the
comparison therefore reads the **order rows the paper path wrote**, which is the only record of that
session's decisions that survived the job.

The artifact's `summary.json` — the soak driver's own printout (`passes`, `stale_passes`,
`feed_windows_requested`/`answered`, and the note that our net position was `0.001` while the venue
showed `0.0019775`) — is likewise not copied: it describes the session rather than the rows the
comparison reads, so it is cited as a source and never asserted on.
