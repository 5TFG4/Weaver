"""The resting-order press must not read "we could not see" as "it is gone".

Found in review, before any dispatch (Astra, 2026-12-15 UTC): ``venue_open_orders`` returned ``[]`` on
every failure path — the helper exiting non-zero, unparsable output, an exception — and the cancel
check asked ``not _venue_has(...)``. Those two together mean that on a runner where the venue read
breaks, the press cancels an order, cannot see the venue at all, concludes it is no longer listed,
and prints PASS. The failure it was written to detect and the thing it reports are the same shape,
which is the F-30 disease in a new host: a check that cannot fail is not a check.

So the read answers three ways now — ``present`` / ``absent`` / ``unread`` — and only ``absent`` may
carry the verdict. These tests pin that, because the bug was invisible to every check that existed:
the press's own smoke path (no venue credentials) stops long before the cancel, and the lane cannot
reach this file at all.

The third class pins the pricing read. The first dispatch of the press waited 300s for a row in our own
``bars`` table, got nothing, and stopped before the order path (run ``49623379959``); it now prices from
the venue's quote, and a quote that cannot be read must produce NOT COVERED rather than a crash or a
guessed number.

The second test pins the other thing review caught: a bare ``workflow_dispatch`` used to start both
manual presses at once, and both presses act on the same disposable account. One dispatch, one press.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ci" / "resting_order.py"
WORKFLOW = REPO / ".github" / "workflows" / "alpaca-integration.yml"


def _load_press(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Import the press as a module. It reads API_TOKEN at import time, like the other presses."""
    monkeypatch.setenv("API_TOKEN", "test-token-that-is-not-a-secret")
    spec = importlib.util.spec_from_file_location("resting_order", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stub_helper(
    monkeypatch: pytest.MonkeyPatch, module: types.ModuleType, completed: object
) -> None:
    """Replace the press's subprocess call so the venue helper answers exactly what we say."""

    def fake_run(_cmd: object, **_kwargs: object) -> object:
        return completed

    monkeypatch.setattr(module.subprocess, "run", fake_run)


def _completed(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr="")


class TestVenueReadIsNotSilence:
    def test_a_failing_helper_reads_as_unread_not_empty(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_press(monkeypatch)
        _stub_helper(monkeypatch, module, _completed("boom", returncode=1))
        assert module.venue_open_orders() is None, "a failed read must not become an empty list"
        assert module.venue_state("cid-1", "venue-1") == "unread"

    def test_an_exception_reads_as_unread(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_press(monkeypatch)

        def raise_run(_cmd: object, **_kwargs: object) -> object:
            raise OSError("helper missing")

        monkeypatch.setattr(module.subprocess, "run", raise_run)
        assert module.venue_state("cid-1", "venue-1") == "unread"

    def test_unparsable_output_reads_as_unread(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_press(monkeypatch)
        _stub_helper(monkeypatch, module, _completed("not json at all"))
        assert module.venue_state("cid-1", "venue-1") == "unread"

    def test_a_payload_without_the_key_reads_as_unread(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A shape change in the helper is not an empty account; treated as empty it would silently
        # turn every future cancel check into a pass.
        module = _load_press(monkeypatch)
        _stub_helper(monkeypatch, module, _completed(json.dumps({"positions": []})))
        assert module.venue_state("cid-1", "venue-1") == "unread"

    def test_a_successful_empty_read_is_the_only_absent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_press(monkeypatch)
        _stub_helper(monkeypatch, module, _completed(json.dumps({"open_orders": []})))
        assert module.venue_state("cid-1", "venue-1") == "absent"

    def test_the_order_present_by_either_id_reads_as_present(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_press(monkeypatch)
        by_venue_id = json.dumps({"open_orders": [{"id": "venue-1", "client_order_id": "other"}]})
        _stub_helper(monkeypatch, module, _completed(by_venue_id))
        assert module.venue_state("cid-1", "venue-1") == "present"
        by_client_id = json.dumps({"open_orders": [{"id": "venue-9", "client_order_id": "cid-1"}]})
        _stub_helper(monkeypatch, module, _completed(by_client_id))
        assert module.venue_state("cid-1", "venue-1") == "present"

    def test_the_cancel_verdict_is_built_from_absent_only(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The regression in one line: with the helper broken, the venue-side half must stay open.
        module = _load_press(monkeypatch)
        _stub_helper(monkeypatch, module, _completed("", returncode=1))
        assert module.venue_state("cid-1", "venue-1") != "absent", (
            "an unread venue may never satisfy the cancel check"
        )


class TestOneDispatchOnePress:
    def test_a_bare_dispatch_no_longer_starts_both_presses(self) -> None:
        text = WORKFLOW.read_text()
        assert "press:" in text, "the workflow must expose which press to run"
        assert "default: paper_run" in text, (
            "dispatching the way everyone already dispatches changes nothing"
        )
        assert "- both" not in text, (
            "needing both presses at once is the interference, not a convenience"
        )

    def test_each_press_job_is_gated_on_its_own_choice(self) -> None:
        text = WORKFLOW.read_text()
        for job, choice in (("paper-run", "paper_run"), ("resting-order", "resting_order")):
            block = text[text.index(f"  {job}:\n") :]
            gate = block.split("\n", 2)[1]
            assert "workflow_dispatch" in gate and f"inputs.press == '{choice}'" in gate, (
                f"{job} must run only when its own press is chosen"
            )


class TestPricingComesFromTheVenue:
    """A quote that cannot be read is reported; it is never guessed at."""

    def _stub_ask(
        self, monkeypatch: pytest.MonkeyPatch, module, payload: dict, status: int = 200
    ) -> list[dict]:
        """Replace the one door the quote read goes through, and record that it was actually used.

        The seam here used to be ``urllib.request.urlopen``. When the read moved behind ``venue_http.send`` (rule R4
        of ``docs/ENDPOINT_OVERRIDE_PLAN.md``), stubbing the old name kept the two negative tests green **by
        accident** -- a real unauthenticated request went out to the venue, came back 401, and read as
        "unavailable" for a reason nothing in the test controlled. Recording the call is what stops that class of
        green, and the clearance the caller passes is asserted too, because that argument is now part of the rule.

        The URL and the two credential headers are recorded for the same reason. A fixture that always returns 200
        and checks nothing about the request cannot notice a read that quietly stopped authenticating -- which is
        how the review of this change found that none of these fixtures could notice it.
        """
        calls: list[dict] = []

        def fake_send(url, *, cleared, headers=None, **_kwargs):
            calls.append({"url": url, "cleared": cleared, "headers": dict(headers or {})})
            return status, payload

        monkeypatch.setattr(module.venue_http, "send", fake_send)
        return calls

    def test_missing_credentials_read_as_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_press(monkeypatch)
        monkeypatch.delenv("QUOTE_KEY", raising=False)
        monkeypatch.delenv("QUOTE_SECRET", raising=False)
        assert module.market_ask() is None

    def test_a_quote_object_without_the_symbol_reads_as_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_press(monkeypatch)
        monkeypatch.setenv("QUOTE_KEY", "k")
        monkeypatch.setenv("QUOTE_SECRET", "s")
        calls = self._stub_ask(monkeypatch, module, {"quotes": {"ETH/USD": {"ap": 1}}})
        assert module.market_ask() is None
        assert calls and calls[0]["cleared"] == module.venue_http.DATA_ORIGIN

    def test_a_non_positive_ask_is_not_a_price(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_press(monkeypatch)
        monkeypatch.setenv("QUOTE_KEY", "k")
        monkeypatch.setenv("QUOTE_SECRET", "s")
        calls = self._stub_ask(monkeypatch, module, {"quotes": {module.SYMBOL: {"ap": 0}}})
        assert module.market_ask() is None
        assert calls and calls[0]["cleared"] == module.venue_http.DATA_ORIGIN

    def test_a_real_ask_comes_back_as_a_number(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_press(monkeypatch)
        monkeypatch.setenv("QUOTE_KEY", "k")
        monkeypatch.setenv("QUOTE_SECRET", "s")
        calls = self._stub_ask(
            monkeypatch, module, {"quotes": {module.SYMBOL: {"ap": 60300.5, "t": 1}}}
        )
        assert module.market_ask() == 60300.5
        assert calls and calls[0]["cleared"] == module.venue_http.DATA_ORIGIN
        # The headers and the endpoint are part of the contract. Without them a read that lost its authentication
        # still returns a number here, and in production it would have returned 401.
        assert calls[0]["headers"]["APCA-API-KEY-ID"] == "k"
        assert calls[0]["headers"]["APCA-API-SECRET-KEY"] == "s"
        assert calls[0]["url"].startswith("https://data.alpaca.markets/")

    def test_a_server_error_is_never_a_price_even_when_the_body_looks_like_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The status regression the review caught, because the old read could not see a status at all.

        ``urlopen`` raised on a ``503`` and the broad ``except`` turned it into ``None``. Through the new door a 503
        comes back as ``(503, body)``, and a body shaped like a quote would have become a price -- a press that
        priced its order off an error page is worse than one that stopped.
        """
        module = _load_press(monkeypatch)
        monkeypatch.setenv("QUOTE_KEY", "k")
        monkeypatch.setenv("QUOTE_SECRET", "s")
        calls = self._stub_ask(
            monkeypatch, module, {"quotes": {module.SYMBOL: {"ap": 123.0, "t": 1}}}, status=503
        )
        assert module.market_ask() is None
        assert calls, "the read never happened, so this test is checking the wrong thing"


class TestTheTimeInForceIsOneTheVenueAccepts:
    """The second dispatch died here, and the venue was right.

    Alpaca's crypto venues accept ``gtc`` and ``ioc`` only
    (https://docs.alpaca.markets/us/reference/postorder); run 49626369024 sent ``day`` -- the request
    schema's default, which is equity vocabulary -- and the order was rejected with code 42210000.
    """

    def test_the_press_asks_for_a_crypto_valid_time_in_force(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_press(monkeypatch)
        assert module.TIME_IN_FORCE in {"gtc", "ioc"}, (
            f"{module.TIME_IN_FORCE!r} is equity vocabulary; a crypto venue rejects it before the order can rest"
        )


class TestTheWaitWaitsForTheAnswerItAsksFor:
    """The third dispatch found this: a comparison cannot be a polling predicate.

    ``wait_for`` returns whatever the probe returned, and the probes used to compare (``!= "unread"``), so the
    first non-``unread`` answer satisfied the wait and the caller went on to test a boolean against
    ``"present"``. Run 49694615509 gave up in 0.8s on an order the venue had accepted, and printed a venue
    reading it had never taken.
    """

    def test_a_probe_that_answers_absent_first_is_kept_polling(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_press(monkeypatch)
        answers = ["absent", "absent", "present"]
        calls: list[str] = []

        def probe() -> str:
            value = answers[min(len(calls), len(answers) - 1)]
            calls.append(value)
            return value

        monkeypatch.setattr(module.time, "sleep", lambda _s: None)
        assert module.wait_for_state("venue to list it", probe, "present", 60) == "present"
        assert calls[:2] == ["absent", "absent"], "an early absent answer must not end the wait"

    def test_the_answer_handed_back_is_a_state_and_never_a_boolean(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_press(monkeypatch)
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)
        got = module.wait_for_state("venue to answer absent", lambda: "absent", "absent", 60)
        assert got == "absent"
        assert isinstance(got, str) and got not in {True, False}, (
            "a boolean handed back reads as a satisfied wait and then as any state the caller tests for"
        )

    def test_a_timeout_reports_the_last_real_state(
        self, monkeypatch: pytest.MonkeyPatch, capsys
    ) -> None:
        module = _load_press(monkeypatch)
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)
        got = module.wait_for_state("venue to list it", lambda: "unread", "present", 1)
        assert got == "unread", "the caller must be able to tell an unread venue from an absent one"
        assert "last answer: unread" in capsys.readouterr().out
