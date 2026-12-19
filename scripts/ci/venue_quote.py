#!/usr/bin/env python3
"""Read the venue's latest crypto quote for one symbol and print it. Read-only: no order, no state change.

Extracted 2026-12-19 from a `python3 - <<'PY'` heredoc inside ``.github/workflows/alpaca-integration.yml`` (that
step's comment still carries the reasoning about why this number exists and what it does not prove). The heredoc
was not an style problem: it carried both credentials through ``urllib.request.urlopen``, which follows a redirect
and re-sends headers, and no unit test could import a heredoc to prove otherwise. Here it goes through
``venue_http``, whose opener refuses a redirect and refuses any origin other than the one it is handed -- which
``tests/unit/test_venue_http.py`` demonstrates against two local servers.

Exit codes: 0 on a printed quote *or* an honest "no quote for that symbol"; non-zero when the read itself failed,
so the workflow's fallback line still speaks. Nothing here prints any fragment of a credential: the helper's
refusals name origins, not URLs, and the values are never interpolated.

The near-duplicate in ``scripts/ci/resting_order.py`` (``market_ask``) is left standing on purpose. Both read the
same endpoint, but they answer different questions -- one prices a press, one informs a log line -- and the tests
stub each file's door separately. Folding them together is a separate change with its own test, not a detail of
this one.

Usage: venue_quote.py <SYMBOL>     # e.g. venue_quote.py ETH/USD
"""

from __future__ import annotations

import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any

CI_DIR = Path(__file__).resolve().parent
if str(CI_DIR) not in sys.path:
    sys.path.insert(0, str(CI_DIR))

import venue_http  # noqa: E402

DATA_ORIGIN = venue_http.DATA_ORIGIN
QUOTE_PATH = "/v1beta3/crypto/us/latest/quotes"
KEY_ENV = "QUOTE_KEY"
SECRET_ENV = "QUOTE_SECRET"


def latest_quotes(symbol: str) -> dict[str, Any]:
    """Return the venue's quote map for ``symbol``, or raise. The pair travels only to ``DATA_ORIGIN``."""
    key, secret = os.environ.get(KEY_ENV, ""), os.environ.get(SECRET_ENV, "")
    if not key or not secret:
        raise RuntimeError(
            f"{KEY_ENV}/{SECRET_ENV} are unset; the quote read has no credentials to send"
        )

    # `safe="/"` is the default and is kept: the URL carries `symbols=ETH/USD` with a literal slash, which is how
    # the venue's own example writes it. An earlier commit message called this "encoded"; that was untrue.
    url = f"{DATA_ORIGIN}{QUOTE_PATH}?symbols={urllib.parse.quote(symbol)}"
    status, payload = venue_http.send(
        url,
        cleared=DATA_ORIGIN,
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
        timeout=30,
    )
    if status != 200:
        # A status, not an exception: a non-200 body must not become a number (the defect the review of #96 found).
        raise RuntimeError(f"quote read returned status {status}")
    if not isinstance(payload, dict):
        raise RuntimeError(f"quote read returned {type(payload).__name__}, not an object")
    return payload


def main(argv: list[str]) -> int:
    symbol = argv[1] if len(argv) > 1 else os.environ.get("PAPER_RUN_SYMBOL", "ETH/USD")
    payload = latest_quotes(symbol)
    quotes = payload.get("quotes") or {}
    quote = quotes.get(symbol)
    if quote is None:
        # An empty response and a missing symbol both have to speak; exit 0 on silence would be no observation.
        print(
            f"Venue quote: no quote returned for the requested symbol "
            f"({symbol}; keys returned: {sorted(quotes)}) -- the press verdict is unchanged"
        )
        return 0
    print(
        f"Venue quote (no order placed; no fill guaranteed, no acceptance guaranteed): "
        f"{symbol} ask={quote.get('ap')} bid={quote.get('bp')} time={quote.get('t')}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv))
    except Exception as exc:  # noqa: BLE001 - the workflow's fallback line is the honest outcome
        print(f"Venue quote: read unavailable ({type(exc).__name__}: {exc})")
        raise SystemExit(1) from exc
