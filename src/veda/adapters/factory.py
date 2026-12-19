"""
Adapter Factory Functions

Factory functions for creating exchange adapters from configuration.
"""

from __future__ import annotations

from src.config import AlpacaCredentials
from src.veda.adapters.alpaca_adapter import AlpacaAdapter
from src.veda.adapters.mock_adapter import MockExchangeAdapter
from src.veda.interfaces import ExchangeAdapter


def create_alpaca_adapter(credentials: AlpacaCredentials) -> AlpacaAdapter:
    """
    Create AlpacaAdapter from AlpacaCredentials.

    This bridges the config layer (AlpacaCredentials) with the
    Veda layer (AlpacaAdapter).

    Args:
        credentials: AlpacaCredentials from config.alpaca.get_credentials()

    Returns:
        Configured AlpacaAdapter instance

    Example:
        config = get_config()
        creds = config.alpaca.get_credentials("paper")
        adapter = create_alpaca_adapter(creds)
    """
    return AlpacaAdapter(
        api_key=credentials.api_key,
        api_secret=credentials.api_secret,
        paper=credentials.is_paper,
        # The line F-8 named: this argument used to be dropped, which made the documented switch decorative. The
        # adapter normalises it and refuses anything outside the money class `paper` declares.
        base_url=credentials.base_url,
    )


def create_mock_adapter() -> MockExchangeAdapter:
    """
    Create MockExchangeAdapter for testing.

    Returns:
        Fresh MockExchangeAdapter instance
    """
    return MockExchangeAdapter()


def create_adapter_for_mode(
    credentials: AlpacaCredentials | None,
    use_mock: bool = False,
) -> ExchangeAdapter:
    """
    Create appropriate adapter based on configuration.

    Args:
        credentials: AlpacaCredentials (None if using mock)
        use_mock: Request the mock venue explicitly -- the only way to get it

    Returns:
        ExchangeAdapter instance
    """
    if use_mock:
        # A mock venue is allowed only when somebody says so. Declaring it is a configuration; inferring it from
        # missing keys is how invented orders and invented prices reach a money surface (F-43, one layer down).
        return create_mock_adapter()
    if credentials is None or not credentials.is_configured:
        raise ValueError(
            "Exchange credentials not configured: pass use_mock=True to run against a mock venue, "
            "otherwise refuse instead of inventing a broker."
        )
    return create_alpaca_adapter(credentials)
