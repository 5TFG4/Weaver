#!/usr/bin/env python3
"""Read the venue's own view of the account, read-only.

The checks in ``paper_run.py`` compare *our books* against *the venue's books*, and the only honest
source for the second one is the venue itself. This helper exists so the driver never has to guess:
it prints positions and open orders as JSON, and it never calls anything that changes state — not
``close_position``, not ``close_all_positions``, not a cancel. The account-wide cleanup belongs to
the adapter lane's teardown and that lane is not allowed to run alongside a paper run (D-13), so
this file must stay incapable of it.

Usage: venue_snapshot.py            # positions + open orders
       venue_snapshot.py <symbol>   # one symbol only
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from alpaca.trading.client import TradingClient  # type: ignore[import-untyped]

# R2's rule lives in the product (`alpaca_adapter.resolve_trading_base_url`), and this rig shares it: the pair it
# sends is the same pair, so where it may travel is not a thing a second script gets to decide for itself. Its
# deliberate independence is about *what it asks the venue* -- the queries below stay duplicated -- not about where
# its credentials go. Imported rather than copied, and importable two ways in this repo: installed as `veda`, or
# as `src.veda` from the repository root (the way `tests/unit` reaches it, and the way `paper_soak.py` already
# reaches `AlpacaAdapter` from this directory).
try:  # noqa: E402
    from veda.adapters.alpaca_adapter import resolve_trading_base_url  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - depends on how the checkout was prepared
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from src.veda.adapters.alpaca_adapter import resolve_trading_base_url  # type: ignore[import-not-found]


def _dump(value: Any) -> Any:
    """JSON-safe view of a SDK object: qty/price arrive as Decimal-ish."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return str(value)


def main() -> int:
    api_key = os.environ["ALPACA_PAPER_API_KEY"]
    api_secret = os.environ["ALPACA_PAPER_API_SECRET"]
    only = sys.argv[1] if len(sys.argv) > 1 else None

    # `paper=True` is hardcoded above and here: this rig reads a paper account and nothing else. An endpoint from
    # the environment is honoured only inside that class -- a `live` host is refused before a client exists.
    base_url = resolve_trading_base_url(
        paper=True, claimed=os.environ.get("ALPACA_PAPER_BASE_URL") or None
    )
    client = TradingClient(
        api_key=api_key, secret_key=api_secret, paper=True, url_override=base_url
    )
    positions = [_dump(p) for p in client.get_all_positions()]
    orders = [_dump(o) for o in client.get_orders()]
    # Kept before any filtering, and always emitted below. A filter that quietly drops an entry turns an
    # empty list into a claim about the venue that was never observed -- it only ever means "nothing
    # matched this spelling". `if only:` rather than `if only is not None` because the driver passes ""
    # for "no filter", and "" would otherwise match nothing and report an empty account.
    raw_position_symbols = [p.get("symbol") for p in positions]
    raw_order_symbols = [o.get("symbol") for o in orders]
    if only:
        # Written here on purpose, not imported from the product: the rig reads for itself, and that
        # independence is what the last two presses paid for. One line duplicated buys it.
        # Positions: the venue names crypto without the slash -- measured in press 46555282845, which
        # printed "unfiltered symbols": ["BTCUSD"] while the filter used "BTC/USD".
        positions = [p for p in positions if p.get("symbol") == only.replace("/", "")]
        # Orders: never observed in either spelling. Translating here could only move the rig in an
        # untested direction, so this filter stays as it is and the unfiltered list below keeps telling.
        orders = [o for o in orders if o.get("symbol") == only]

    print(
        json.dumps(
            {
                "positions": [
                    {
                        "symbol": p.get("symbol"),
                        "qty": str(p.get("qty")),
                        "side": p.get("side"),
                        "unrealized_pl": str(p.get("unrealized_pl")),
                    }
                    for p in positions
                ],
                # Emitted every time, filtered or not: the symbols the venue actually named, and whether
                # this run's own filter discarded anything from that list.
                "unfiltered": {
                    "filter": only or None,
                    "position_symbols": raw_position_symbols,
                    "order_symbols": raw_order_symbols,
                    "dropped_positions": len(raw_position_symbols) > len(positions),
                    "dropped_orders": len(raw_order_symbols) > len(orders),
                    # The two flags above say whether this run's filter discarded something; the raw lists
                    # beside them are printed whether or not it did. The flags are a detail, not the gate.
                },
                "open_orders": [
                    {
                        "id": str(o.get("id")),
                        "client_order_id": o.get("client_order_id"),
                        "symbol": o.get("symbol"),
                        "side": o.get("side"),
                        "status": o.get("status"),
                        "qty": str(o.get("qty")),
                    }
                    for o in orders
                    if o.get("status")
                    not in ("filled", "canceled", "cancelled", "expired", "rejected")
                ],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
