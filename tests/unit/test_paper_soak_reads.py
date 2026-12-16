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


class TestTheDayIsActuallyWrittenOut:
    """Run 49707581708 never reached its verdict line: the export directory did not exist.

    ``soak-out/`` was named by the lane (``SOAK_EVIDENCE_CSV``) and created by nobody, so every CSV write
    logged "write unavailable" and the summary ``open`` raised two lines before ``_verdict()``. Over that
    run's own log, ``grep -c VERDICT`` is **0**: a soak that observed a great deal and concluded nothing.
    """

    def test_the_export_directory_exists_before_anything_is_written(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()
        module.EVIDENCE_CSV = str(tmp_path / "soak-out" / "summary.json")
        monkeypatch.setattr(
            module.subprocess,
            "run",
            lambda *_a, **_k: types.SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
        )

        module.write_evidence()

        assert (tmp_path / "soak-out" / "summary.json").exists()
        assert module.NOT_COVERED == [], module.NOT_COVERED

    def test_an_unwritable_export_costs_the_export_and_not_the_verdict(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()
        blocker = tmp_path / "not-a-directory"
        blocker.write_text("occupied", encoding="utf-8")
        module.EVIDENCE_CSV = str(blocker / "summary.json")

        module.write_evidence()  # must return, not raise: a verdict is owed either way

        assert any("could not be created" in line for line in module.NOT_COVERED), (
            module.NOT_COVERED
        )


class TestTheCutPutsTheFileBack:
    """The first dispatch's restore deleted nothing and the driver then waited on a blocked venue.

    Its ``sed`` script was three expressions joined by ``|``, which is not sed syntax: exit 1, no lines
    removed, and the driver's own check printed ``remaining matching lines: 3`` — then went on to report
    "timed out after 300s waiting for a bar newer than the last one seen before the cut" against hosts it
    had left blackholed. A restore counts as a restore only when the file is shown to be back; when it is
    not, the recovery sentence after the cut is not this run's to say.
    """

    @staticmethod
    def _run_cut(monkeypatch: pytest.MonkeyPatch, remaining: str, restore_exit: int = 0):
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()
        module.CUT_SECONDS = 0
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)

        class _Handle:
            def __enter__(self) -> _Handle:
                return self

            def __exit__(self, *_exc: object) -> bool:
                return False

            def read(self) -> bytes:
                return b"127.0.0.1 localhost\n"

        monkeypatch.setattr(module, "open", lambda *_a, **_k: _Handle(), raising=False)
        calls: list[list[str]] = []

        def fake_run(cmd, **_kw):
            calls.append(list(cmd))
            if cmd[0] == "grep":
                return types.SimpleNamespace(returncode=0, stdout=remaining, stderr=b"")
            if cmd[0] == "sudo" and "tee" in cmd and len(cmd) > 2 and cmd[2] == "/etc/hosts":
                return types.SimpleNamespace(returncode=restore_exit, stdout=b"", stderr=b"")
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        monkeypatch.setattr(module.subprocess, "run", fake_run)
        module.cut_network("run-under-test")
        return module, calls

    def test_a_restore_that_leaves_the_blackhole_refuses_the_recovery_claim(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module, _calls = self._run_cut(monkeypatch, remaining="3\n")
        refusal = [line for line in module.NOT_COVERED if "post-cut recovery claim" in line]
        assert refusal, module.NOT_COVERED
        assert "hosts file" in refusal[0], refusal[0]

    def test_a_restore_command_that_fails_is_refused_even_if_the_grep_looks_clean(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A verification reading "0" after a failed write would be the runner's own file, not ours: the
        # refusal keys on the restore's exit status first.
        module, _calls = self._run_cut(monkeypatch, remaining="0\n", restore_exit=1)
        assert any("post-cut recovery claim" in line for line in module.NOT_COVERED), (
            module.NOT_COVERED
        )

    def test_a_verified_clean_restore_says_nothing_about_recovery(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module, calls = self._run_cut(monkeypatch, remaining="0\n")
        assert module.NOT_COVERED == [], module.NOT_COVERED
        # Two writes in order: the cut appends, the restore overwrites. A "restore" that appended the
        # saved copy would leave /etc/hosts twice as long as it started.
        tees = [cmd for cmd in calls if cmd[0] == "sudo" and "tee" in cmd and "/etc/hosts" in cmd]
        assert len(tees) == 2, tees
        assert "-a" in tees[0], tees[0]
        assert "-a" not in tees[1], tees[1]

    def test_a_hosts_file_that_cannot_be_read_stops_the_drill_before_cutting(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()

        def refuse(*_a, **_k):
            raise OSError(13, "Permission denied")

        monkeypatch.setattr(module, "open", refuse, raising=False)
        cut_calls: list[list[str]] = []
        monkeypatch.setattr(
            module.subprocess,
            "run",
            lambda cmd, **_k: (
                cut_calls.append(list(cmd))
                or types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
            ),
        )

        module.cut_network("run-under-test")

        assert any("could not be read before cutting" in line for line in module.NOT_COVERED)
        assert cut_calls == [], "nothing may be appended to /etc/hosts we could not first save"
