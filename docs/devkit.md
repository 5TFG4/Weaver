# Local devkit -- run the real thing on your own machine, with no keys

**What this is.** One command brings up the real service against a **local fake venue** and a **local Postgres**,
with **no API keys anywhere and no external network**, and runs the same drivers CI runs (`scripts/ci/paper_run.py`,
`scripts/ci/paper_soak.py`) against it. It exists because the venue-touching checks used to be runnable only inside
a GitHub job, so anything that needed a longer window or a repeated experiment cost a dispatch to find out.

**What a green run here proves.** That *our* code -- the service, the run manager, the strategy, the ingest path,
the reconciliation, the drivers and their verdict lines -- behaves correctly end to end against a venue that
answers the way the client library asks it to. A full soak here produces the same artifact shapes CI produces
(bars, orders, fills, runs, summary), so a comparison made against a CI artifact is comparable.

**What it cannot prove, and no run here will ever prove it.**

- **Real venue behaviour.** The fake answers from our reading of the contract, not from the venue's. Every finding
  in the register about how the venue actually treats an order (a close that reaches the venue and is never
  written back to our own books -- `F-12`) came from the real venue and cannot be reproduced here. The venue lanes
  stay where they are for exactly that reason.
- **The live market-data feed.** The SDK's data clients do accept a host override -- `url_override` on
  `StockHistoricalDataClient.__init__` (`alpaca/data/historical/stock.py:32-41`); the inventory in
  `scratch/devkit-20261217/alpaca_surface.md` records that verdict as `OVERRIDABLE`. **We choose not to thread
  it**, because our adapter's market-data calls are the surface §6 item 4 rules out just below -- a fake data host
  would be stand-in machinery for an interface the plan wants removed. Bars therefore come from the committed real
  one-minute tape (`tests/fixtures/real_tape/`), replayed through the product's own `BarRepository.save_bars`,
  plus a seeded continuation so the soak's liveness assertion measures something. **A green soak here therefore says nothing about the data host,
  the websocket feed, or clock-skew against real timestamps.**
- **The three dead market-data methods are not served, on purpose.** `get_latest_bar`/`get_latest_quote`/
  `get_latest_trade` are already ruled in §6 item 4 of the plan -- **deleted, not repaired**, because nothing in
  `src/` calls them. Building a venue stand-in for an interface the plan has decided to remove would be
  stand-in machinery in service of a surface that should shrink.

**Dependency, stated as a fact and not a wish:** the fake venue needs the seam in `origin/base-url-seam`
(`base_url` threaded into `TradingClient(url_override=...)`). Until that lands, `ALPACA_PAPER_BASE_URL` is
decorative -- F-8's own words -- and `up.sh` pointing at a fake would still reach the real host.
- **Money.** There is no venue key in this stack: the environment gets dummy strings, and `up.sh` refuses to
  start when the environment already holds a venue credential that is not one of those dummies (`up.sh:14-19`).
  **That refusal runs -- it is a check, and it is documented as one.** It stays in `scripts/devkit/`: no
  "which host is safe" table goes into `src/`, where it would be a machine nobody asked for and would fail closed
  on every legitimate deploy.

## Commands

```sh
bash scripts/devkit/up.sh              # Postgres + alembic + fake venue + service, all on 127.0.0.1
bash scripts/devkit/with-venv.sh python scripts/devkit/replay_tape.py --hold 30  # tape, then bars keep arriving
bash scripts/devkit/soak.sh --minutes 6  # the CI driver, unchanged, against the fake venue
bash scripts/devkit/down.sh            # stop what up.sh started, print what it saw
```

`up.sh` writes pid files, logs and exported evidence into **`.devkit/` at the repository root** (`lib.sh:6`) --
gitignored, never `/tmp`, so two devkit runs on one box cannot read each other's leftovers. It always points the
service at the venue stand-in on `127.0.0.1:$DEVKIT_VENUE_PORT`; the dummy keys exist only to get past client
construction. It refuses to start on a real credential, and it stops at the venue step until the seam above
merges -- so a failure there is the expected state of this branch, not a broken devkit.

## Boundaries

- Everything binds loopback, and the scripts forward nothing: the venue stand-in is a local process that answers
  from its own state (`scripts/devkit/fake_venue.py`, pending -- see the dependency above; nothing here talks to
  the internet on its own).
- Nothing in `scripts/devkit/` is imported by `src/`. The product changes it depends on are not devkit-shaped
  workarounds: threading the already-published base URL is F-8's own half, and it stands on its own merits even
  if the devkit were deleted.
- A devkit run is **not** release evidence and is not wired into any CI lane. It is for working, not for verdicts
  about the venue.
