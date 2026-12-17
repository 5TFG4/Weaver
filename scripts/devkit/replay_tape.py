#!/usr/bin/env python3
"""Load the committed real tape into the devkit database, then keep bars arriving.

Two phases, and the difference between them is the whole point of reading this header:

1. **The tape.** ``tests/fixtures/real_tape/bars_20261216.csv`` -- 341 one-minute bars that a real
   paper session really traded on 2026-12-16, byte-for-byte the exported rows. They are written
   through the product's own ``BarRepository.save_bars``, the same call the ingest path uses, so the
   rows the strategy reads are shaped by production code, not by a test helper.

2. **The continuation.** After the tape, a seeded random walk produces one bar per minute forever (or
   until ``--hold`` minutes elapse). Without it the devkit could not run the soak drivers at all: the
   soak's only liveness assertion is "the newest bar is still getting newer", and a frozen tape fails
   it after four minutes by design.

**What is real here and what is not.** The *sequence of prices* is real -- the shape the strategy's
indicators are exercised against happened in the market. The *timestamps are relocated*: the tape is
shifted so its last bar closes at the current minute, because the service judges freshness against the
wall clock and a 2026-12-16 tape would be ancient by the time a run started. So a devkit soak measures
how our code behaves over time on a real price path; it says nothing about the venue's clock, the data
host, or the websocket feed. ``--no-shift`` keeps the original timestamps if you want the stale case.

Usage:
    DB_URL=... python scripts/devkit/replay_tape.py --minutes 30 --hold 120
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.config import DatabaseConfig  # noqa: E402
from src.walle.database import Database  # noqa: E402
from src.walle.repositories.bar_repository import Bar, BarRepository  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "real_tape" / "bars_20261216.csv"
SEED = 20261216  # the continuation is reproducible; a flaky devkit is not a devkit


def read_tape(limit: int | None) -> list[Bar]:
    """The committed rows, as ``Bar`` values, oldest first."""
    import csv

    with FIXTURE.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    bars = [
        Bar(
            symbol=row["symbol"],
            timeframe=row["timeframe"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
            open=Decimal(row["open"]),
            high=Decimal(row["high"]),
            low=Decimal(row["low"]),
            close=Decimal(row["close"]),
            volume=Decimal(row["volume"]),
        )
        for row in rows
    ]
    bars.sort(key=lambda b: b.timestamp)
    return bars[-limit:] if limit else bars


def shift(bars: list[Bar]) -> list[Bar]:
    """Move the tape so the last bar closes at the current minute. Order and spacing are untouched."""
    now_minute = datetime.now(UTC).replace(second=0, microsecond=0)
    delta = now_minute - bars[-1].timestamp
    return [replace(b, timestamp=b.timestamp + delta) for b in bars]


def next_bar(prev: Bar, rng: random.Random) -> Bar:
    """One synthetic minute after ``prev``: a seeded walk that keeps high/low honest."""
    drift = Decimal(str(round(rng.gauss(0.0, 0.0004), 6)))
    close = (prev.close * (1 + drift)).quantize(Decimal("0.01"))
    open_ = prev.close
    return Bar(
        symbol=prev.symbol,
        timeframe=prev.timeframe,
        timestamp=prev.timestamp + timedelta(minutes=1),
        open=open_,
        high=max(open_, close) * Decimal("1.0004"),
        low=min(open_, close) * Decimal("0.9996"),
        close=close,
        volume=(prev.volume * Decimal("1.01")).quantize(Decimal("0.0001")),
    )


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--minutes", type=int, default=None, help="how many trailing tape bars to load")
    parser.add_argument("--hold", type=int, default=0, help="synthetic minutes to keep producing (0 = just the tape)")
    parser.add_argument("--speed", type=float, default=1.0, help="synthetic bars per real minute (1.0 = real time)")
    parser.add_argument("--no-shift", action="store_true", help="keep the tape's original timestamps")
    parser.add_argument("--symbol", default=None, help="rewrite the symbol (default: keep the tape's)")
    args = parser.parse_args(argv)

    url = os.environ.get("DB_URL")
    if not url:
        print("FAIL: DB_URL is not set. Run scripts/devkit/up.sh first.", file=sys.stderr)
        return 2

    bars = read_tape(args.minutes)
    if not args.no_shift:
        bars = shift(bars)
    if args.symbol:
        bars = [replace(b, symbol=args.symbol) for b in bars]

    db = Database(DatabaseConfig(url=url))
    try:
        async with db.session() as session:
            written = await BarRepository(session).save_bars(bars)
        print(f"tape: {written} bars, {bars[0]:%H:%M} -> {bars[-1]:%H:%M} UTC ({bars[0].symbol} {bars[0].timeframe})")

        rng = random.Random(SEED)
        prev, produced = bars[-1], 0
        deadline = datetime.now(UTC) + timedelta(minutes=args.hold / max(args.speed, 0.001))
        while produced < args.hold and datetime.now(UTC) < deadline:
            prev = next_bar(prev, rng)
            async with db.session() as session:
                await BarRepository(session).save_bars([prev])
            produced += 1
            if produced % 10 == 0 or produced == args.hold:
                print(f"continuation: {produced}/{args.hold} bars, newest {prev:%H:%M} UTC")
            await asyncio.sleep(60.0 / max(args.speed, 0.001))
        print(f"done: {written + produced} bars in the store")
    finally:
        await db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
