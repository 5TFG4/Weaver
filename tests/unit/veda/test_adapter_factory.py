"""The factory hands out a venue; it does not invent one (F-43, next layer)."""

from __future__ import annotations

import pytest

from src.veda.adapters.factory import create_adapter_for_mode, create_mock_adapter


class _Unconfigured:
    """An AlpacaCredentials-shaped object whose keys never arrived."""

    is_configured = False
    api_key = ""
    api_secret = ""
    base_url = ""


def test_unconfigured_credentials_refuse_instead_of_returning_a_mock_venue() -> None:
    """Silently handing out a mock venue is how fake orders and fake prices reach a money surface.

    Today ``create_adapter_for_mode(_Unconfigured())`` returns a MockAdapter, so a screen reading that adapter shows
    an invented book as if it were the broker's -- the same disease F-43 removed one layer up, supplied by a silent
    branch in the factory. Refusing is the honest remainder once the branch is gone.
    """
    with pytest.raises(ValueError, match="not configured"):
        create_adapter_for_mode(_Unconfigured())  # type: ignore[arg-type]


def test_missing_credentials_refuse_instead_of_returning_a_mock_venue() -> None:
    with pytest.raises(ValueError, match="not configured"):
        create_adapter_for_mode(None)


def test_use_mock_still_works_because_it_is_said_out_loud() -> None:
    """A declared mock is a configuration, not a fallback -- that distinction is the whole change."""
    # Compared by type rather than by name: the mock class is not the point, the hand-out is.
    assert type(create_adapter_for_mode(None, use_mock=True)) is type(create_mock_adapter())
