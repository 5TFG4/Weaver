"""``get_position`` answers one question, and only one answer is allowed to be ``None``.

Press 46552654314 printed ``the venue reports no position in it`` for a run whose 0.001 BTC the venue had
never been successfully asked about: ``get_position`` wrapped *every* failure in ``return None``, and
``flatten_run`` renders ``None`` as a statement about the venue. "Asked and none" and "could not ask"
sounded identical, on the path that decides whether a position gets closed (F-9's family).

So the contract is pinned here, on both sides: the venue's own ``404`` is a ``None``; anything else is
raised, and the caller has to live with the difference.
"""

from types import SimpleNamespace

import pytest
from alpaca.common.exceptions import APIError

from src.veda.adapters.alpaca_adapter import AlpacaAdapter


def _adapter(get_open_position) -> AlpacaAdapter:
    """An adapter whose venue call is exactly the callable under test's."""
    adapter = AlpacaAdapter(api_key="key-not-needed", api_secret="secret-not-needed", paper=True)
    adapter._trading_client = SimpleNamespace(get_open_position=get_open_position)
    return adapter


def _api_error(status_code: int, code: int) -> APIError:
    """The shape alpaca-py raises: an error payload plus the transport response that carries the status."""
    http_error = SimpleNamespace(response=SimpleNamespace(status_code=status_code))
    return APIError(f'{{"code": {code}, "message": "simulated"}}', http_error)


class TestGetPositionKeepsTheTwoAnswersApart:
    @pytest.mark.asyncio
    async def test_the_venues_own_no_is_the_only_none(self) -> None:
        """The venue answered, and answered "nothing open in this symbol" — that, and only that, is None.

        Worth recording how this file first ran: the fake was written `async`, so it handed back a
        coroutine, and the blanket `except Exception` turned that programming mistake into a clean `None` —
        a passing test about a call that had never happened. The bug under test is what made the mistake
        invisible; the fake is synchronous now for the same reason the SDK call is.
        """

        def answered_no(symbol: str):  # sync, like the SDK method this stands in for
            raise _api_error(404, 40410000)

        assert await _adapter(answered_no).get_position("BTC/USD") is None

    @pytest.mark.asyncio
    async def test_a_failed_question_is_not_answered_with_a_none(self) -> None:
        """A 5xx never became a statement about holdings: the ask failed, and the caller must be able to
        tell. Returning None here is what let a press claim the venue holds nothing."""

        def ask_failed(symbol: str):  # sync, like the SDK method this stands in for
            raise _api_error(503, 50300000)

        with pytest.raises(APIError):
            await _adapter(ask_failed).get_position("BTC/USD")
