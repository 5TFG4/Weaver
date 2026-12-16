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
        # Nothing here may reach a real service or a real clock. Without these the segment after the
        # restore calls http://127.0.0.1:8000 on whatever happens to be listening on this box, and the
        # test's speed depends on someone else's process -- which is exactly what it did the first time.
        monkeypatch.setattr(module, "api", lambda *_a, **_k: (200, {"status": "ok"}))
        monkeypatch.setattr(module, "wait_for", lambda _desc, probe, *_a: probe())
        monkeypatch.setattr(module, "newest_bar", lambda: (5, "2026-01-01T00:00:00+00:00"))
        monkeypatch.setattr(module, "run_state", lambda *_a, **_k: {"status": "running"})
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
        assert not [line for line in module.NOT_COVERED if "post-cut recovery claim" in line], (
            module.NOT_COVERED
        )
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


class TestAnUnreadOrderListNeverPrintsAsZero:
    """The restart dump rendered "we could not read it" as ``0``, and that is the line people quote.

    Run 49707581708: after the restart the service had no token, the order-list read failed, and the log
    carries ``after restart = {"orders": 0, ...}`` -- which reads like "the restart lost our orders". The
    guard appended a NOT COVERED line, but that line only prints from the verdict, and the verdict never
    ran. A three-state read has to stay three-state all the way into what it prints.
    """

    def test_both_restart_dumps_report_an_unread_list_as_the_word_unread(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        tmp_path: Path,
    ) -> None:
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()
        module.FAILURES.clear()
        monkeypatch.setattr(module, "our_orders", lambda: None)
        monkeypatch.setattr(module, "venue_snapshot", lambda: None)

        def fake_api(method: str, path: str, *_a: object, **_k: object):
            # Health answers, everything else is refused: that is the shape run 49707581708 came back
            # with -- a service that restarted fine and had no token configured.
            if path.endswith("/healthz"):
                return 200, {"status": "ok"}
            return 503, {
                "detail": "Authentication is enabled but SECURITY_API_TOKEN is not configured"
            }

        monkeypatch.setattr(module, "api", fake_api)
        monkeypatch.setattr(module.subprocess, "Popen", lambda *_a, **_k: None)
        monkeypatch.setattr(module, "run_state", lambda *_a, **_k: {"status": "error"})
        # wait_for returns whatever the probe returns when it is true (run_state hands back a dict), so
        # the fake has to call the probe rather than answer yes -- a fake that returns True here is a bool
        # where the code expects the run's state.
        monkeypatch.setattr(module, "wait_for", lambda _desc, probe, *_a: probe())
        pid_file = tmp_path / "weaver.pid"
        pid_file.write_text("1", encoding="utf-8")
        module.PID_FILE = str(pid_file)
        monkeypatch.setattr(module.os, "kill", lambda *_a: None)
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)

        module.restart_service("run-under-test")

        printed = capsys.readouterr().out
        assert '"orders": "unread"' in printed, printed
        assert '"orders": 0' not in printed, printed


class TestTheNewestBarIsNotComparedAgainstAWord:
    """The empty case was a word, and the comparisons were string order.

    ``coalesce(max(timestamp)::text, 'none')`` looked harmless until it met a real timestamp: in Python,
    ``"2026-12-16 03:19:00+00" > "none"`` is False, because ``"2"`` sorts below ``"n"``. The first pass
    pinned ``newest_seen`` to ``none`` and nothing could ever beat it. Run 49707581708 therefore printed
    "11 of 12 passes saw no newer bar" while the same query's own row count climbed 0 -> 69, and the probe
    that decides whether the feed resumed after the network cut waited 300 seconds for a comparison that
    was false by construction -- then reported a product failure ("the feed did not resume") that we made.
    """

    @staticmethod
    def _feed(monkeypatch: pytest.MonkeyPatch, rows: list[str]) -> None:
        loads = list(rows)

        def fake_psql(_sql: str) -> list[str]:
            return [loads.pop(0)] if loads else [rows[-1]]

        monkeypatch.setattr(_load_soak(monkeypatch), "psql", fake_psql)

    def test_the_empty_table_reads_as_no_timestamp_not_as_a_word(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_soak(monkeypatch)
        monkeypatch.setattr(
            module, "psql", lambda _sql: ["35|2026-12-16 03:19:00+00"]
        )  # what the query returns once a bar exists
        count, newest = module.newest_bar()
        assert (count, newest) == (35, "2026-12-16 03:19:00+00")
        assert newest > "", "the resume probe compares against '' as 'nothing yet'"

    def test_the_sql_it_sends_has_no_sortable_placeholder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # What this guard does NOT hold: swap ``'none'`` for another word -- ``'zzz'``, ``'unread'`` -- and
        # it stays green. It pins the one property the defect violated (the empty case must not be a word
        # that sorts among timestamps), which is as far as a stubbed-``psql`` test can reach: feeding back
        # the historical row ``0|none`` passes on the old code and the new one alike, because ``newest_bar``
        # only splits on the pipe. The generalising check is in the next probe's own log: the line "N of M
        # passes saw no newer bar" must not appear while the row count is climbing.
        module = _load_soak(monkeypatch)
        seen: list[str] = []

        def capture(sql: str) -> list[str]:
            seen.append(sql)
            return ["0|"]

        monkeypatch.setattr(module, "psql", capture)
        count, newest = module.newest_bar()

        assert seen, "the driver never sent a query"
        assert "'none'" not in seen[0], seen[0]
        # The empty case is the empty string, so every comparison downstream is timestamp against timestamp
        # or timestamp against "nothing yet" -- never against a word.
        assert (count, newest) == (0, ""), (count, newest)

    def test_the_resume_probe_is_satisfied_by_a_real_newer_bar(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The exact expression the driver waits on after the cut, evaluated against what it now reads.
        module = _load_soak(monkeypatch)
        monkeypatch.setattr(module, "psql", lambda _sql: ["70|2026-12-16 03:19:00+00"])
        module.OBSERVED["bars_newest"] = "2026-12-16 03:18:00+00"

        resumed = (module.newest_bar() or (0, ""))[1] > module.OBSERVED.get("bars_newest", "")

        assert resumed, (
            "a newer bar must satisfy the probe; against the old sentinel it never could"
        )
