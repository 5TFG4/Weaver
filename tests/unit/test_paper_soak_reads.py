"""An unread side is not a zero -- and that rule has to cover *our* side too.

Review caught the same defect twice in two days, once per side. Astra found it in the venue helper of
the resting-order press (#73); opus found the surviving instance here, in the place that matters most:
``our_orders`` returned ``[]`` when ``GET /api/v1/orders`` failed, and ``reconcile`` asked that list
whether any of our orders was still resting. A soak whose service never came back from the restart
drill, or whose token stopped authenticating, therefore answers **"nothing is resting"** and walks
toward ``VERDICT: PASS`` on the strength of a read that never happened.

That is F-30's shape -- a check that cannot fail -- and it survived the first review precisely because
the venue side had already been fixed and looked exemplary. These tests pin the local side to the same
three-state rule: a failed read, and a payload missing its ``items`` key, both answer ``None``, and
``None`` may only produce ``NOT COVERED``.
"""

from __future__ import annotations

import importlib.util
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ci" / "paper_soak.py"


def _load_soak(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Import the soak driver as a module. It reads API_TOKEN at import time, like the other presses."""
    monkeypatch.setenv("API_TOKEN", "test-token-that-is-not-a-secret")
    spec = importlib.util.spec_from_file_location("paper_soak", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestOurOrdersIsNotSilence:
    def test_a_non_200_reads_as_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_soak(monkeypatch)
        monkeypatch.setattr(
            module, "api", lambda *_a, **_k: (503, {"detail": "no trading service"})
        )
        assert module.our_orders() is None

    def test_a_non_dict_body_reads_as_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_soak(monkeypatch)
        monkeypatch.setattr(module, "api", lambda *_a, **_k: (200, "upstream html error page"))
        assert module.our_orders() is None

    def test_a_body_without_items_reads_as_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A shape change in the route is not an empty account: read as empty it would silence the
        # resting-order sweep forever rather than loudly.
        module = _load_soak(monkeypatch)
        monkeypatch.setattr(module, "api", lambda *_a, **_k: (200, {"total": 0, "page": 1}))
        assert module.our_orders() is None

    def test_a_successful_empty_list_is_the_only_empty(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_soak(monkeypatch)
        monkeypatch.setattr(module, "api", lambda *_a, **_k: (200, {"items": []}))
        assert module.our_orders() == []


class TestReconcileRefusesAnUnreadOwnSide:
    def test_an_unread_order_list_yields_not_covered_and_never_a_pass(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()
        module.FAILURES.clear()
        monkeypatch.setattr(module, "our_orders", lambda: None)
        # Both position sides agree at zero, so the only open question left in reconcile is the
        # resting-order sweep -- which is exactly the one that must not be answered by silence.
        monkeypatch.setattr(module, "our_net_position", lambda: 0.0)
        monkeypatch.setattr(module, "venue_snapshot", lambda: {"positions": [], "open_orders": []})

        module.reconcile()

        assert module.FAILURES == []
        assert any("could not be read" in line for line in module.NOT_COVERED), (
            "an unread own-side order list must be reported as not covered"
        )

    def test_a_read_resting_order_still_fails_the_soak(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()
        module.FAILURES.clear()
        monkeypatch.setattr(
            module, "our_orders", lambda: [{"client_order_id": "x-1", "status": "new"}]
        )
        monkeypatch.setattr(module, "our_net_position", lambda: 0.0)
        monkeypatch.setattr(module, "venue_snapshot", lambda: {"positions": [], "open_orders": []})

        module.reconcile()

        assert any("still working at the end" in line for line in module.FAILURES)
