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
- **The live market-data feed.** The historical/streaming data client is constructed by the SDK, and unless the
  research note (`scratch/devkit-20261217/alpaca_surface.md`) proves its host is overridable, bars are supplied
  locally instead: the committed real one-minute tape (`tests/fixtures/real_tape/`) is replayed through the
  product's own ingest path, and a synthetic continuation keeps the newest bar advancing so the soak's liveness
  check is actually measured rather than stubbed. **A green soak here therefore says nothing about the data host,
  the websocket feed, or clock-skew against real timestamps.**
- **The three dead market-data methods are not served, on purpose.** `get_latest_bar`/`get_latest_quote`/
  `get_latest_trade` are already ruled in §6 item 4 of the plan -- **deleted, not repaired**, because nothing in
  `src/` calls them. Building a venue stand-in for an interface the plan has decided to remove would be
  stand-in machinery in service of a surface that should shrink.

**Dependency, stated as a fact and not a wish:** the fake venue needs the seam in `origin/base-url-seam`
(`base_url` threaded into `TradingClient(url_override=...)`). Until that lands, `ALPACA_PAPER_BASE_URL` is
decorative -- F-8's own words -- and `up.sh` pointing at a fake would still reach the real host.
- **Money.** There is no key to spend, by construction. It is not a safety feature we asserted; it is the absence
  of the thing.

## Commands

```sh
bash scripts/devkit/up.sh              # Postgres + alembic + fake venue + service, all on 127.0.0.1
bash scripts/devkit/replay_tape.sh     # load the committed real tape, then keep bars advancing
bash scripts/devkit/soak.sh --minutes 6  # the CI driver, unchanged, against the fake venue
bash scripts/devkit/down.sh            # stop what up.sh started, print what it saw
```

`up.sh` writes its pid/ports into `scratch/devkit-run/` (never `/tmp`) and refuses to start if
`ALPACA_PAPER_BASE_URL` does not point at a loopback address -- the fake is only a fake if nothing real can be
reached through it. Dummy key values exist only to get past client construction and are checked for being the
published dummy strings.

## Boundaries

- Loopback only; the fake venue never forwards a request anywhere.
- Nothing in `scripts/devkit/` is imported by `src/`, and no product code changes to make the devkit work --
  the seams are the ones production already has (`ALPACA_PAPER_BASE_URL`, adapter injection, `save_bars`).
- A devkit run is **not** release evidence and is not wired into any CI lane. It is for working, not for verdicts
  about the venue.
