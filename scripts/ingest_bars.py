#!/usr/bin/env python
"""Fetch historical bars into the ``bars`` table and print the ingest report.

Argument parsing only — every rule (paging, the pre-insert asserts, the counters)
lives in ``src/veda/ingest/``.  A source that cannot answer exits non-zero; it is
never reported as "no data for this range".

    python scripts/ingest_bars.py --symbol BTC/USD --timeframe 1h \
        --start 2025-11-28T00:00:00Z --end 2026-11-28T00:00:00Z
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ingest historical bars into the bars table")
    parser.add_argument("--symbol", required=True, help="Canonical symbol, e.g. BTC/USD")
    parser.add_argument("--timeframe", required=True, help="Ingestible timeframe, e.g. 1h")
    parser.add_argument(
        "--start",
        required=True,
        help="ISO 8601 start of the range; naive input is read as UTC",
    )
    parser.add_argument("--end", required=True, help="ISO 8601 end of the range; naive read as UTC")
    parser.add_argument(
        "--db-url",
        default=None,
        help="SQLAlchemy URL (defaults to DB_URL / DB_ config, like the rest of the app)",
    )
    parser.add_argument(
        "--base-url",
        default="https://api.exchange.coinbase.com",
        help="Candle source base URL",
    )
    return parser.parse_args(argv)


def _aware(iso: str) -> datetime:
    """Parse a timestamp; a naive one is read as UTC rather than local time."""
    moment = datetime.fromisoformat(iso)
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


async def _run(args: argparse.Namespace) -> int:
    from src.config import DatabaseConfig
    from src.veda.exceptions import SourceUnavailable
    from src.veda.ingest import ingest
    from src.veda.ingest.canonical import CanonicalError
    from src.veda.ingest.sources.coinbase import CoinbaseCandleSource
    from src.walle.database import Database
    from src.walle.repositories.bar_repository import BarRepository

    db = Database(DatabaseConfig(url=args.db_url) if args.db_url else DatabaseConfig())
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            source = CoinbaseCandleSource(client=client, base_url=args.base_url)
            report = await ingest(
                BarRepository(db.session_factory),
                source,
                symbol=args.symbol,
                timeframe=args.timeframe,
                start=_aware(args.start),
                end=_aware(args.end),
            )
        print(json.dumps(report.as_dict(), indent=2))
        return 0
    except SourceUnavailable as exc:
        print(f"source unavailable, nothing stored: {exc}", file=sys.stderr)
        return 2
    except CanonicalError as exc:
        print(f"rejected before any request: {exc}", file=sys.stderr)
        return 3
    finally:
        await db.close()


def main(argv: list[str] | None = None) -> int:
    repo_root = str(Path(__file__).resolve().parents[1])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    return asyncio.run(_run(_parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
