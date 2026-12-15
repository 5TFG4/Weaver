"""
E2E Tests: Orders Page

Verifies the orders page renders mock order data correctly
and that order detail modal works.

Note: Without VedaService, GET /orders returns MockOrderService data
(2 hardcoded orders). These tests verify the rendering pipeline,
not real order generation.
"""

from __future__ import annotations

import pytest


@pytest.mark.e2e
class TestOrders:
    """Orders page rendering tests."""

    # (deleted) test_orders_page_renders_mock_data -- its premise was the fabricated order book, which F-43 removed. An unconfigured
    # deployment now answers 503, and what the orders page renders in that state has not been observed
    # (no artifacts on the failed lane run; no local compose run this round), so no assertion is invented
    # here. Recorded as a named gap: the orders page in an unconfigured deployment has no automated check.

    # (deleted) test_order_detail_modal -- its premise was the fabricated order book, which F-43 removed. An unconfigured
    # deployment now answers 503, and what the orders page renders in that state has not been observed
    # (no artifacts on the failed lane run; no local compose run this round), so no assertion is invented
    # here. Recorded as a named gap: the orders page in an unconfigured deployment has no automated check.
