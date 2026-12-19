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
import subprocess
import sys
import types
from datetime import UTC, datetime, timedelta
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
        monkeypatch.setattr(module, "our_net_position", lambda *_a: 0.0)
        monkeypatch.setattr(module, "venue_snapshot", lambda: {"positions": [], "open_orders": []})

        module.reconcile("run-under-test")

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
        monkeypatch.setattr(module, "our_net_position", lambda *_a: 0.0)
        monkeypatch.setattr(module, "venue_snapshot", lambda: {"positions": [], "open_orders": []})

        module.reconcile("run-under-test")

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
    carries ``after restart = {"in_process_orders": 0, ...}`` -- which reads like "the restart lost our orders". The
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
        assert '"in_process_orders": "unread"' in printed, printed
        assert '"in_process_orders": 0' not in printed, printed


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
        # The empty case is the empty string, so every comparison downstream is timestamp against timestamp
        # or timestamp against "nothing yet" -- never against a word.
        assert (count, newest) == (0, ""), (count, newest)

        assert seen, "the driver never sent a query"
        assert "'none'" not in seen[0], seen[0]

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


class TestTheRestartContractComesFromTheCode:
    """What a restart owes is written in ``recover()``, not in a paraphrase of the plan.

    ``run_manager.py:877-888`` marks a run that was running in the previous process ERROR ("unclean
    shutdown -- cannot resume execution context"), and ``:913-918`` appends ``run.Error`` as it does. Run
    49719773940 failed three checks because our driver demanded the opposite ("recovery did not bring it
    back (plan F-11 claims running/pending runs are reloaded)") -- F-11 is about completed runs 404ing. The
    product kept its own contract; we had invented a different one.
    """

    @staticmethod
    def _restart(
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        status: str,
        outbox_rows: list[str] | None,
    ):
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()
        module.FAILURES.clear()
        module.MUST_NOT_RUN_AFTER_RESTART = False
        monkeypatch.setattr(module, "our_orders", lambda: [])
        monkeypatch.setattr(module, "venue_snapshot", lambda: {"positions": []})
        monkeypatch.setattr(module.subprocess, "Popen", lambda *_a, **_k: None)
        monkeypatch.setattr(module, "wait_for", lambda _desc, probe, *_a: probe())
        monkeypatch.setattr(module, "run_state", lambda *_a, **_k: {"status": status})

        def fake_psql(sql: str) -> list[str] | None:
            return outbox_rows if "outbox" in sql else ["1"]

        monkeypatch.setattr(module, "psql", fake_psql)

        # The drill asks two questions of /healthz in order: did it go quiet after SIGTERM, then did it
        # come back. A fake that answers 200 to both stops the drill at the first one, which is how this
        # test briefly "proved" the restart segment had no failures -- it never reached the segment.
        healthz = {"calls": 0}

        def fake_api(method: str, path: str, *_a: object, **_k: object):
            if path.endswith("/healthz"):
                healthz["calls"] += 1
                if healthz["calls"] == 1:
                    return 502, {}  # down: the SIGTERM took
                return 200, {"status": "ok"}
            return 503, {}

        monkeypatch.setattr(module, "api", fake_api)
        pid_file = tmp_path / "weaver.pid"
        pid_file.write_text("1", encoding="utf-8")
        module.PID_FILE = str(pid_file)
        monkeypatch.setattr(module.os, "kill", lambda *_a: None)
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)
        module.restart_service("run-under-test")
        return module

    def test_error_is_the_promised_reading_not_a_failure(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        module = self._restart(monkeypatch, tmp_path, status="error", outbox_rows=["1"])
        assert module.MUST_NOT_RUN_AFTER_RESTART, "later windows must know the contract changed"
        assert not [f for f in module.FAILURES if "restart" in f.lower()], module.FAILURES

    def test_a_status_change_with_no_event_is_a_failure(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        module = self._restart(monkeypatch, tmp_path, status="error", outbox_rows=["0"])
        assert any("run.Error event" in f for f in module.FAILURES), module.FAILURES

    def test_an_unread_outbox_refuses_the_claim_instead_of_answering_no(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        module = self._restart(monkeypatch, tmp_path, status="error", outbox_rows=None)
        assert any("'not silent' claim" in f for f in module.NOT_COVERED), module.NOT_COVERED
        assert not any("run.Error event" in f for f in module.FAILURES), module.FAILURES

    def test_reading_running_again_breaks_the_contract(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        module = self._restart(monkeypatch, tmp_path, status="pending", outbox_rows=["1"])
        assert any("recovery marks a run" in f for f in module.FAILURES), module.FAILURES

        module.FAILURES.clear()
        module.NOT_COVERED.clear()
        module.MUST_NOT_RUN_AFTER_RESTART = True
        monkeypatch.setattr(module, "newest_bar", lambda: (1, "2026-01-01T00:00:00+00:00"))
        monkeypatch.setattr(module, "run_state", lambda *_a, **_k: {"status": "running"})
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)
        module.soak_window("run-under-test", 0.0002, label="post_restart")
        assert any("run_manager.py:877-888" in f for f in module.FAILURES), module.FAILURES


class TestAnEmptyFillTableIsZeroNotUnread:
    """The same placeholder word, the opposite fix: an empty sum *is* zero.

    ``our_net_position`` coalesced to ``'none'``, ``float`` raised, and the function returned ``None`` --
    so run 49719773940's ``ours_net: null`` was our own word, and the reconciliation refused a comparison
    it had already made unreadable. The timestamp case needed "nothing yet"; this one needed ``'0'``.
    """

    def test_the_query_sends_zero_not_a_word(self, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_soak(monkeypatch)
        seen: list[str] = []

        def capture(sql: str) -> list[str]:
            seen.append(sql)
            return ["0"]

        monkeypatch.setattr(module, "psql", capture)
        assert module.our_net_position("run-under-test") == 0.0
        assert "'none'" not in seen[0], seen[0]

    def test_the_sum_is_scoped_to_the_run_that_the_sentence_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The query used to read the whole ``fills`` table while the sentence said "this run".

        Harmless only while CI hands each dispatch a clean database. On a reused one -- D-25's six-hour
        session, a rerun, a shared store -- another run's fills become this run's position, and the flatten
        guard judges a FAILURE on that borrowed number. The sentence and the query must describe the same
        set; this pins the set.
        """
        module = _load_soak(monkeypatch)
        seen: list[str] = []

        def capture(sql: str) -> list[str]:
            seen.append(sql)
            return ["0"]

        monkeypatch.setattr(module, "psql", capture)
        module.our_net_position("run-under-test")
        assert "join veda_orders" in seen[0], seen[0]
        assert "o.run_id='run-under-test'" in seen[0], seen[0]


class TestTheArtifactSaysWhatTheRunDid:
    """The summary used to carry only the last window's numbers.

    Run 49719773940's log shows three windows (12 + 2 + 1 minutes, 15 passes) and its downloaded artifact
    said ``soak_passes: 1``. The artifact is what gets quoted.
    """

    def test_each_window_keeps_its_own_numbers_and_the_total(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_soak(monkeypatch)
        module.OBSERVED.clear()
        monkeypatch.setattr(module, "newest_bar", lambda: (7, "2026-01-01T00:00:00+00:00"))
        monkeypatch.setattr(module, "run_state", lambda *_a, **_k: {"status": "running"})
        monkeypatch.setattr(module, "venue_snapshot", lambda: {"positions": []})
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)

        module.soak_window("run-x", 0.0002, label="main")
        module.soak_window("run-x", 0.0002, label="post_cut")

        assert module.OBSERVED["passes_main"] >= 1
        assert module.OBSERVED["passes_post_cut"] >= 1
        assert (
            module.OBSERVED["soak_passes_total"]
            == module.OBSERVED["passes_main"] + module.OBSERVED["passes_post_cut"]
        ), module.OBSERVED


class TestThePostCutWindowStaysInsideTheCut:
    """A comment I inserted to explain a number silently moved the code out of its own ``if``.

    The lines that sample after the cut belong to ``if CUT_SECONDS > 0:``. When the explanation was added,
    the calls lost their indentation and became unconditional -- and neither ``ruff format`` nor ``ruff
    check`` nor the unit suite can see it: dedented comments are valid Python. This is the cheapest test
    that can, and it exists because the defect shipped to ``dev`` in ``289c0cb``.

    What this guard does NOT hold. It pins one literal line (``if CUT_SECONDS > 0:``) and two needles
    (``cut_network(run_id)``, ``label="post_cut"``), so renaming or extracting either call into a helper
    turns it red for a reason that is not a defect -- whoever makes that change updates it on purpose, not
    by deleting it. And it sees this block only: a call dedented out of any other ``if`` is the same family
    and invisible here. The general protection is the habit -- after inserting a comment, read the block
    again -- and one generalised check would be a linter, which was weighed and refused.

    Scope, so nobody over-reads it: only the post-cut sampling window jumped out of the guard.
    ``reconcile()`` and ``flatten()`` sit outside the ``if`` on purpose and always ran. And both probes ran
    with ``cut_seconds=90``, so the guard was true and the window ran where it belonged -- **the defect was
    real and no reading from either run was affected by it.**
    """

    def test_the_sampling_calls_are_indented_under_the_cut_guard(self) -> None:
        lines = SCRIPT.read_text(encoding="utf-8").split("\n")
        guard = next(i for i, line in enumerate(lines) if line.strip() == "if CUT_SECONDS > 0:")
        for needle in ("cut_network(run_id)", 'label="post_cut"'):
            call = next(
                (i for i, line in enumerate(lines[guard + 1 :], guard + 1) if needle in line),
                None,
            )
            assert call is not None, f"{needle} is gone from main()"
            assert lines[call].startswith("        "), (
                f"{needle} sits outside the cut guard -- with cut_seconds=0 it would sample after a cut "
                "that never happened"
            )

    def test_the_cut_runs_before_the_restart(self) -> None:
        """Order is a measurement decision: after the restart there is no live run left to cut from.

        ``recover()`` marks the run ERROR and ``liveness.py:78-95`` feeds only PENDING/RUNNING runs, so a cut
        that follows the restart can never show a feed resuming -- probe 49727259122 printed exactly that
        failure against a run that had been dead for three minutes. One dispatch, both drills measurable, in
        this order only.
        """
        lines = SCRIPT.read_text(encoding="utf-8").split("\n")
        body = lines[next(i for i, line in enumerate(lines) if line.startswith("def main(")) :]
        cut = next(i for i, line in enumerate(body) if "cut_network(run_id)" in line)
        restart = next(i for i, line in enumerate(body) if "restart_service(run_id)" in line)
        assert cut < restart, "the cut must be drilled while the run is still live"


class TestTheFlattenClaimStaysInsideThisRun:
    """The venue owes this run's flatten an answer, not an empty account.

    Run 49719773940 filled nothing (``close_requests: []``) and still failed with "the venue still shows a
    position 180s after our flatten" -- the 0.0009975 belonged to the earlier probe on the same disposable
    account. That FAILURE accused this run of a debt it never took on. What it *can* be held to: if it
    filled and its own flatten offered no close request, that is this run's own failure to be closable.
    """

    @staticmethod
    def _flatten(monkeypatch: pytest.MonkeyPatch, fill_rows: list[str] | None):
        module = _load_soak(monkeypatch)
        module.NOT_COVERED.clear()
        module.FAILURES.clear()
        monkeypatch.setattr(module, "wait_for", lambda _d, probe, *_a: probe())
        monkeypatch.setattr(
            module,
            "venue_snapshot",
            lambda: {"positions": [{"symbol": "BTCUSD", "qty": "0.0009975"}]},
        )
        monkeypatch.setattr(
            module, "api", lambda *_a, **_k: (200, {"close_requests": [], "refused": []})
        )

        def fake_psql(sql: str) -> list[str] | None:
            return fill_rows if "fills" in sql else ["1"]

        monkeypatch.setattr(module, "psql", fake_psql)
        module.flatten("run-under-test")
        return module

    def test_another_runs_position_is_recorded_as_not_covered(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = self._flatten(monkeypatch, fill_rows=["0"])
        assert any("shared account" in f for f in module.NOT_COVERED), module.NOT_COVERED
        assert not module.FAILURES, module.FAILURES

    def test_filling_and_being_offered_nothing_to_close_is_a_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = self._flatten(monkeypatch, fill_rows=["2"])
        assert any("must be closable" in f for f in module.FAILURES), module.FAILURES

    def test_an_unread_fill_count_refuses_the_verdict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = self._flatten(monkeypatch, fill_rows=None)
        assert any("unread side is not a zero" in f for f in module.NOT_COVERED), module.NOT_COVERED
        assert not module.FAILURES, module.FAILURES


def _venue_and_books(monkeypatch: pytest.MonkeyPatch, *, fills: str | None, net: str | None):
    """Route the mock by query shape, because fills-count and net-position ask different questions.

    ``our_run_fill_count`` joins ``fills`` to ``veda_orders``; ``our_net_position`` sums a signed ``case``
    over ``fills`` alone. Returning one number for both would make every test below pass either way -- which
    is exactly how the falsified predicate survived its own review.
    """

    def fake_psql(sql: str) -> list[str] | None:
        if "case when lower(f.side)" in sql:
            return None if net is None else [net]
        if "join veda_orders" in sql:
            return None if fills is None else [fills]
        return ["1"]

    monkeypatch.setattr(module_psql := _load_soak(monkeypatch), "psql", fake_psql)
    return module_psql


class TestWhatFlattenIsActuallyHeldTo:
    """Run 49727259122 falsified the predicate I had just shipped, and the venue quoted the reason.

    The guard said "filled at least once and got no close request => failure". The run filled twice and its
    own fills net to zero, so there was nothing to close. **What falsified the predicate is the printed set
    of numbers, not the explanatory sentence**: ``fills=2``, ``ours_net=0.0``, ``close_requests=[]``. The
    refusal text that came back with them -- *"this run's recorded exposure is 0, so nothing was asked of the
    venue"* -- is **our own endpoint explaining itself** (``src/veda/veda_service.py:476``), the tested code
    testifying for the tested code, so it is quoted as what the product said and never as independent
    evidence. Believing a system's own account of why it is right is the family this file keeps dismantling.
    """

    def test_filling_and_being_already_flat_is_not_this_runs_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _venue_and_books(monkeypatch, fills="2", net="0.0")
        module.FAILURES.clear()
        module.NOT_COVERED.clear()
        monkeypatch.setattr(module, "wait_for", lambda _d, probe, *_a: probe())
        monkeypatch.setattr(
            module,
            "venue_snapshot",
            lambda: {"positions": [{"symbol": "BTCUSD", "qty": "0.000995"}]},
        )
        monkeypatch.setattr(
            module,
            "api",
            lambda *_a, **_k: (
                200,
                {"close_requests": [], "refused": ["BTC/USD: this run's recorded exposure is 0"]},
            ),
        )
        module.flatten("run-under-test")
        assert any("shared account" in f for f in module.NOT_COVERED), module.NOT_COVERED
        assert not module.FAILURES, module.FAILURES

    def test_holding_something_and_being_refused_is_a_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _venue_and_books(monkeypatch, fills="2", net="0.001")
        module.FAILURES.clear()
        module.NOT_COVERED.clear()
        monkeypatch.setattr(module, "wait_for", lambda _d, probe, *_a: probe())
        monkeypatch.setattr(
            module,
            "venue_snapshot",
            lambda: {"positions": [{"symbol": "BTCUSD", "qty": "0.000995"}]},
        )
        monkeypatch.setattr(
            module,
            "api",
            lambda *_a, **_k: (200, {"close_requests": [], "refused": ["exposure is 0"]}),
        )
        module.flatten("run-under-test")
        failure = next((f for f in module.FAILURES if "must be closable" in f), None)
        assert failure is not None, module.FAILURES
        # The venue's own words travel with the finding, in the language it printed them.
        assert "exposure is 0" in failure, failure


class TestTheCutDrillNeedsALiveRun:
    """A cut measured against a run we had already killed cannot answer "did the feed resume?".

    ``liveness.py:78-95`` ingests for PENDING/RUNNING runs only. Probe 49727259122 cut the network three
    minutes after the restart had marked the run ERROR, then reported "the feed did not resume" and "the run
    is 'error', not running" -- two failures that were consequences of our own ordering.
    """

    def test_a_dead_run_makes_the_resume_claim_unmeasurable(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        module = _load_soak(monkeypatch)
        module.FAILURES.clear()
        module.NOT_COVERED.clear()
        module.OBSERVED["bars_newest"] = "2026-01-01T00:00:00+00:00"
        pid_file = tmp_path / "weaver.pid"
        pid_file.write_text("1", encoding="utf-8")
        module.PID_FILE = str(pid_file)
        monkeypatch.setattr(module.os, "kill", lambda *_a: None)

        # Every subprocess.run in the drill stands in for a clean one: the blackhole write, the restore
        # that writes the saved file back whole, and the grep -c that verifies it. The verification's
        # stdout is the whole point -- it must read "0" or the recovery claim is refused.
        def fake_run(*_a, **_k):
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="0\n", stderr="")

        monkeypatch.setattr(module.subprocess, "run", fake_run)
        monkeypatch.setattr(module, "api", lambda *_a, **_k: (200, {}))
        monkeypatch.setattr(module, "newest_bar", lambda: (71, "2026-01-01T00:00:00+00:00"))
        monkeypatch.setattr(module, "run_state", lambda *_a, **_k: {"status": "error"})
        monkeypatch.setattr(module, "wait_for", lambda _d, probe, *_a: probe())
        monkeypatch.setattr(module.time, "sleep", lambda _s: None)

        module.cut_network("run-under-test")

        assert any("nothing here to resume" in f for f in module.NOT_COVERED), module.NOT_COVERED
        assert not module.FAILURES, module.FAILURES


class TestTheReconciliationIsScopedToOurWindow:
    """A shared account's balance is not one run's ledger.

    The old claim was ``sum(our fills) == venue position``, which failed in two consecutive probes over
    ``0.0009975`` / ``0.000995`` that an earlier run had left there. What is attributable is the movement
    inside our own window, and on a shared account only one direction of that is unambiguous.
    """

    @staticmethod
    def _reconcile(monkeypatch: pytest.MonkeyPatch, *, start: float, now: str, ours: str):
        module = _venue_and_books(monkeypatch, fills="2", net=ours)
        module.FAILURES.clear()
        module.NOT_COVERED.clear()
        module.OBSERVED["venue_position_start"] = start
        monkeypatch.setattr(
            module, "venue_snapshot", lambda: {"positions": [{"symbol": "BTCUSD", "qty": now}]}
        )
        monkeypatch.setattr(module, "our_orders", lambda: [])
        return module

    def test_another_actors_movement_is_not_this_runs_disagreement(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = self._reconcile(monkeypatch, start=0.0009975, now="0.000995", ours="0.0")
        module.reconcile("run-under-test")
        assert any("shared" in f for f in module.NOT_COVERED), module.NOT_COVERED
        assert not module.FAILURES, module.FAILURES

    def test_our_books_holding_while_the_account_stayed_put_is_a_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = self._reconcile(monkeypatch, start=0.0, now="0.0", ours="0.001")
        module.reconcile("run-under-test")
        assert any("never took" in f for f in module.FAILURES), module.FAILURES

    def test_movement_that_matches_our_fills_is_the_pass(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = self._reconcile(monkeypatch, start=0.0, now="0.001", ours="0.001")
        module.reconcile("run-under-test")
        assert not module.FAILURES, module.FAILURES
        assert not module.NOT_COVERED, module.NOT_COVERED


class TestTheVerdictSaysHowLongItWatched:
    """A verdict line that omits its own sampling windows reads like everything was watched.

    The post-cut window is ``min(10, soak_minutes/12)``: a six-hour session samples ten minutes there while
    its main window is not capped. The driver carried a comment saying this had to be stated before a
    six-hour run could be credited -- this is that statement, on all three verdict lines, so a FAIL verdict
    reports its coverage as plainly as a PASS one does.
    """

    def test_all_three_verdict_lines_carry_the_window_lengths(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        module = _load_soak(monkeypatch)
        module.OBSERVED.clear()
        module.FAILURES.clear()
        module.NOT_COVERED.clear()
        module.OBSERVED.update(
            {
                "minutes_main": 300.0,
                "passes_main": 300,
                "minutes_post_cut": 10.0,
                "passes_post_cut": 10,
                "soak_passes_total": 310,
            }
        )

        # Each branch in turn: a failure, only gaps, and a clean run. The state has to change between
        # calls or all three lines come out PASS and the test proves nothing.
        codes = []
        module.FAILURES.append("something failed")
        codes.append(module._verdict())
        module.FAILURES.clear()
        module.NOT_COVERED.append("something untested")
        codes.append(module._verdict())
        module.NOT_COVERED.clear()
        codes.append(module._verdict())

        assert codes == [1, 2, 0], codes
        lines = [
            line for line in capsys.readouterr().out.split("\n") if line.startswith("VERDICT:")
        ]
        assert len(lines) == 3, lines
        for line in lines:
            assert "main=300.0min/300 passes" in line, line
            # The capped window has to be visible at the same ratio as the uncapped one, or a six-hour
            # session's ten minutes of post-cut watching disappears into a sentence about the whole day.
            assert "post_cut=10.0min/10 passes" in line, line


class TestEvidenceFlushesWhileTheWindowRuns:
    """A day run has to be readable while it is still running, not only after it finishes.

    The session the owner wants is longer than any CI job can host, so the evidence file is the only
    thing a later session can judge. Measured today: ``write_evidence`` is defined at
    ``scripts/ci/paper_soak.py:793`` and called from ``:885``, ``:894`` and ``:938`` -- the two early
    exits and the end of the run. **Nothing inside ``soak_window`` flushes**, so a driver killed two
    minutes into a window leaves no structured evidence of those two minutes at all.

    This pins the smallest contract that makes a death survivable: at least one export per ten passes,
    proportional to how much of the window actually ran. Not a watchdog, not a second writer -- one
    call on a loop that already exists.
    """

    def test_a_window_exports_as_it_goes(self, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
        module = _load_soak(monkeypatch)
        monkeypatch.setenv("SOAK_EVIDENCE_CSV", str(tmp_path / "summary.json"))
        module.EVIDENCE_CSV = str(tmp_path / "summary.json")
        module.POLL_SECONDS = 0.01

        exports = 0

        def record_export() -> None:
            nonlocal exports
            exports += 1

        state_reads = 0

        def run_state(_run_id: str) -> dict[str, str]:
            nonlocal state_reads
            state_reads += 1
            return {"status": "running"}

        ticks = 0

        def newest_bar() -> tuple[int, str]:
            nonlocal ticks
            ticks += 1
            # Strictly advancing, so the window does not also report "the newest bar never advanced" --
            # a failure this test is not about would bury the one it is about. Wrapping the seconds
            # field at :59 is what made an early draft of this test lie.
            stamp = datetime(2026, 12, 17, tzinfo=UTC) + timedelta(seconds=ticks)
            return (ticks, stamp.isoformat())

        monkeypatch.setattr(module, "write_evidence", record_export)
        monkeypatch.setattr(module, "run_state", run_state)
        monkeypatch.setattr(module, "newest_bar", newest_bar)
        monkeypatch.setattr(module, "venue_snapshot", lambda: {"positions": []})
        monkeypatch.setattr(module, "venue_position", lambda _snapshot: 0)

        module.soak_window("run-under-test", minutes=0.02, label="unit")

        assert state_reads >= 20, (
            f"the window ran {state_reads} passes; the test is too short to judge"
        )
        # Proportional, and therefore impossible to satisfy with a single export at the end.
        assert exports >= state_reads // 10, (
            f"{state_reads} passes produced {exports} evidence export(s); a run that exports only when "
            "it finishes is unreadable to anything that died mid-window"
        )


class TestAnExportNeverDestroysAGoodReading:
    """Exporting as it goes only helps if a bad export cannot eat the good one.

    The shape being replaced: ``open(target, "w")`` truncated the file and *then* ran ``psql``, whose
    timeout is 120 seconds. So either a non-zero read left an empty file in place of yesterday's real
    rows, or a kill inside that window did the same -- and a cold session reads an empty CSV as "there
    were no rows", which is quieter and worse than a missing file.
    """

    def _run(self, module, exit_code: int, stdout: str = "", stderr: str = "read failed"):
        def fake_run(_cmd, **_kwargs):
            return subprocess.CompletedProcess(
                args=["psql"], returncode=exit_code, stdout=stdout, stderr=stderr
            )

        monkeypatch_setattr = pytest.MonkeyPatch()
        monkeypatch_setattr.setattr(subprocess, "run", fake_run)
        try:
            module.write_evidence()
        finally:
            monkeypatch_setattr.undo()

    def test_a_failed_read_leaves_no_file_rather_than_an_empty_one(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_soak(monkeypatch)
        module.EVIDENCE_CSV = str(tmp_path / "summary.json")
        name = next(iter(module.EVIDENCE_QUERIES))

        self._run(module, exit_code=1)

        assert not (tmp_path / f"{name}.csv").exists(), (
            "a failed read wrote a file; a cold session reads a 0-byte CSV as 'no rows'"
        )

    def test_a_later_failed_read_keeps_the_earlier_reading_intact(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_soak(monkeypatch)
        module.EVIDENCE_CSV = str(tmp_path / "summary.json")
        name = next(iter(module.EVIDENCE_QUERIES))
        target = tmp_path / f"{name}.csv"
        good = "id\n42\n"

        self._run(module, exit_code=0, stdout=good)
        assert target.read_text() == good, "the successful export did not land its reading"

        self._run(module, exit_code=1)

        assert target.read_text() == good, (
            "a failed export overwrote a reading that was there -- exporting as it goes must not be a "
            "way to lose evidence"
        )
        assert not (tmp_path / f"{name}.csv.tmp").exists(), "the staging file was left behind"


# --------------------------------------------------------------------------------------
# The venue note (docs/ENDPOINT_OVERRIDE_PLAN.md §4.6). Two revisions of this line were wrong
# in two different directions: one printed the raw environment value, one reached for an adapter
# import that cannot resolve when this file runs as a script and so printed a fallback on every
# real run. These tests are the reason the third version can be trusted.
# --------------------------------------------------------------------------------------


def test_the_venue_note_prints_the_configured_origin_and_strips_the_version_suffix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_soak(monkeypatch)
    monkeypatch.setenv("ALPACA_PAPER_BASE_URL", "https://paper-api.alpaca.markets/v2")

    assert (
        module._venue_note() == "https://paper-api.alpaca.markets (configured origin, paper mode)"
    )


def test_the_venue_note_names_the_default_when_nothing_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_soak(monkeypatch)
    monkeypatch.delenv("ALPACA_PAPER_BASE_URL", raising=False)

    assert module._venue_note() == "https://paper-api.alpaca.markets (default origin, paper mode)"


@pytest.mark.parametrize(
    "value",
    [
        "https://weaver:hunter2sup3r@paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets?token=QUERY-SECRET-VALUE",
        "https://paper-api.alpaca.markets/SECRET-PATH",
        "https://paper-api.alpaca.markets:8443",
        "https://evil.example",
        "FAKE-SECRET-NOT-A-URL",
    ],
)
def test_the_venue_note_refuses_what_the_run_refuses_and_never_prints_it(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """A note more permissive than the code it describes is the decorative-field mistake one file over.

    The shapes below are the ones `resolve_trading_base_url` refuses, and this test fails if the note grows a
    softer rule of its own -- which is what the second revision of this line did while accepting a userinfo and a
    query. A run summary is a log, so nothing refused may be quoted back into it.
    """
    module = _load_soak(monkeypatch)
    monkeypatch.setenv("ALPACA_PAPER_BASE_URL", value)

    note = module._venue_note()
    for fragment in (
        "hunter2sup3r",
        "QUERY-SECRET-VALUE",
        "SECRET-PATH",
        "evil.example",
        "FAKE-SECRET",
    ):
        assert fragment not in note, f"the note quoted the value back: {note}"
    assert "R2" in note, "the note stopped saying which rule refused it"


def test_the_venue_note_resolves_without_being_told_the_repository_layout() -> None:
    """The bug the review found: run as a script, this file cannot ``import veda``.

    The workflow executes ``python scripts/ci/paper_soak.py``, where ``sys.path[0]`` is ``scripts/ci`` and neither
    ``veda`` nor ``src`` is importable from there. This spawns a real interpreter from that directory with a
    stripped environment and asks it the one question the note answers, so the assertion is about the file as
    deployed rather than about the module as pytest imports it.
    """
    probe = (
        "import importlib.util as u; "
        f"spec = u.spec_from_file_location('ps', {str(SCRIPT)!r}); "
        "m = u.module_from_spec(spec); spec.loader.exec_module(m); "
        "print(m._venue_note())"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(SCRIPT.parent),
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "API_TOKEN": "x"},
        check=False,
    )
    assert result.returncode == 0, result.stderr[-400:]
    assert "https://paper-api.alpaca.markets (default origin, paper mode)" in result.stdout, (
        result.stdout
    )
