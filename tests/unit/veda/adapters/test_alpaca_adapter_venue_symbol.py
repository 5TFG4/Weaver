"""The venue names a crypto position ``BTCUSD``; we asked it ``BTC/USD`` and called its answer the truth.

Measured, not invented — press 46555282845, 2026-12-01, the raw print the rig was rebuilt to produce. It is quoted
as it actually printed, in the language it printed in: the rig's own output has been English since 2026-12-15, and an
archived line is not rewritten to look tidy. Earlier in this file's life the translation went the wrong way and this
line was rendered into English under the heading "the raw print" -- that is a fabricated observation, corrected here::

    券商侧未过滤 = {"过滤用的符号": "BTC/USD", "未过滤条数": 1, "未过滤符号": ["BTCUSD"]}

    (in English: venue side, unfiltered = {"symbol used to filter": "BTC/USD", "unfiltered row count": 1,
    "unfiltered symbols": ["BTCUSD"]})

The venue held the position the whole time under its own name. ``get_open_position("BTC/USD")`` found
nothing, ``get_position`` turned that "nothing" into ``None`` (before #37 it turned *every* failure into
``None``), and ``flatten_run`` rendered the ``None`` as ``the venue reports no position in it — nothing to
close``. A crypto position has therefore never been closed by this product: we asked the venue in a name it
does not use, then wrote down its answer as a fact about the account.

The fake below answers the way the venue was observed to answer — asked as ``BTCUSD`` it produces the
holding, asked as ``BTC/USD`` it answers 404 — and the press id above is the source of that behaviour.
Only the trading side is translated; the market-data side wants the slash and is not touched here.
"""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from alpaca.common.exceptions import APIError

from src.veda.adapters.alpaca_adapter import AlpacaAdapter

# What the venue actually reported in press 46555282845: 0.001 BTC, under this spelling.
VENUE_NAME = "BTCUSD"
OUR_NAME = "BTC/USD"


def _position(symbol: str) -> SimpleNamespace:
    """A venue position payload, shaped the way ``_map_alpaca_position`` reads it."""
    return SimpleNamespace(
        symbol=symbol,
        qty="0.001",
        side="long",
        avg_entry_price="59398.511",
        market_value="59.398511",
        unrealized_pl="0",
        unrealized_plpc="0",
    )


def _no_such_position(symbol: str) -> APIError:
    """The venue's own "nothing open here": a 404 with Alpaca's error body, as ``APIError`` carries it."""
    return APIError(
        f'{{"code": 40410000, "message": "position for {symbol} does not exist"}}',
        SimpleNamespace(response=SimpleNamespace(status_code=404)),
    )


class _VenueAsObserved:
    """Alpaca's trading side, answering the way press 46555282845 saw it answer.

    It holds one crypto position and knows it by one spelling. A question in the other spelling is not a
    politely empty answer — it is the venue saying "no such position" — which is exactly the shape that got
    mistaken for "the account is flat".
    """

    def __init__(self) -> None:
        self.held = {VENUE_NAME: _position(VENUE_NAME)}
        self.asked: list[str] = []
        self.closed: list[tuple[str, str]] = []

    def get_open_position(self, symbol: str):
        self.asked.append(symbol)
        if symbol in self.held:
            return self.held[symbol]
        raise _no_such_position(symbol)

    def close_position(self, symbol_or_symbols, request):
        self.asked.append(symbol_or_symbols)
        if symbol_or_symbols not in self.held:
            raise _no_such_position(symbol_or_symbols)
        self.closed.append((symbol_or_symbols, request.qty))
        return SimpleNamespace(id="close-order-1", symbol=symbol_or_symbols)


def _adapter() -> tuple[AlpacaAdapter, _VenueAsObserved]:
    adapter = AlpacaAdapter(api_key="key-not-needed", api_secret="secret-not-needed", paper=True)
    venue = _VenueAsObserved()
    adapter._trading_client = venue
    adapter._connected = True
    return adapter, venue


class TestAskTheVenueInTheNameTheVenueUses:
    @pytest.mark.asyncio
    async def test_the_position_our_strategy_holds_is_found_from_our_symbol(self) -> None:
        """Start from the symbol the strategy carries, not from the venue's own list.

        The existing venue test closes a position by the symbol the venue handed back, which is honest for
        what it pins (the endpoint's shape) and blind to what this pins: the name we carry. That is the
        second time this shape has hidden a bug — the first was the F-1 pair of tests that were each green
        about their own side.
        """
        adapter, venue = _adapter()

        position = await adapter.get_position(OUR_NAME)

        assert position is not None, (
            f"asked for {OUR_NAME!r} and got None while the venue holds "
            f"{venue.held[VENUE_NAME].qty} under {VENUE_NAME!r} (press 46555282845)"
        )
        assert str(position.qty) == "0.001"

    @pytest.mark.asyncio
    async def test_a_close_reaches_the_venue_under_the_name_it_will_honour(self) -> None:
        """Same boundary, other direction: the sized close has to name the position the venue can find."""
        adapter, venue = _adapter()

        await adapter.close_position(OUR_NAME, Decimal("0.001"))

        assert venue.closed == [(VENUE_NAME, "0.001")], f"the venue was handed {venue.closed}"

    @pytest.mark.asyncio
    async def test_a_name_the_venue_already_understands_is_handed_over_unchanged(self) -> None:
        """Stocks carry no slash. This is one venue's spelling, not a renaming of symbols."""
        adapter, venue = _adapter()
        venue.held["AAPL"] = _position("AAPL")

        position = await adapter.get_position("AAPL")

        assert position is not None and position.symbol == "AAPL"
        assert venue.asked == ["AAPL"], f"the venue was handed {venue.asked}"
