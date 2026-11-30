"""F-34 — the Alpaca integration lane has to be able to fail.

Measured before this file existed (``alpaca-integration.yml:48-52`` with no paper
secrets, i.e. every fork PR and any repo where the secret is unset): the step ran
``pytest tests/integration/veda/``, collected **6 skips, executed 0 tests, and
exited 0** — a green that tested nothing, which is F-30's shape ("a check that
cannot fail is not a check").  The same file installed its dependencies from
``requirements.dev.txt``, unpinned (F-29's class), so even a run that did execute
tests was not a reproducible one.

The replacement is ``scripts/ci/alpaca-integration.sh``: it refuses to report
success when the credentials it needs are not configured, and the lane installs
from the repo's own lock file.  These tests pin both, and the first one runs the
real script as a subprocess so the exit code is observed rather than inferred.

Note on scope: these assert the *contract* of the lane — script exit code and the
text of the workflow file.  Whether GitHub itself runs it is a different claim; see
the plan's §5 record for what was and was not observed on a runner.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LANE_SCRIPT = REPO / "scripts" / "ci" / "alpaca-integration.sh"
LANE_WORKFLOW = REPO / ".github" / "workflows" / "alpaca-integration.yml"
LOCK_FILE = REPO / "docker" / "backend" / "requirements.lock.txt"

CRED_ENV_VARS = ("ALPACA_PAPER_API_KEY", "ALPACA_PAPER_API_SECRET")
NOT_EXECUTED = "NOT EXECUTED: paper credentials not configured"


@pytest.fixture
def workflow_text() -> str:
    return LANE_WORKFLOW.read_text()


class TestLaneCannotReportAFakeGreen:
    def test_script_exits_nonzero_when_credentials_are_missing(self) -> None:
        """No credentials => non-zero exit and the explicit NOT EXECUTED line."""
        env = {k: v for k, v in os.environ.items() if k not in CRED_ENV_VARS}

        result = subprocess.run(
            ["bash", str(LANE_SCRIPT)],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            check=False,
        )

        combined = result.stdout + result.stderr
        assert result.returncode != 0, (
            f"lane reported success with no credentials (exit {result.returncode}):\n{combined}"
        )
        assert NOT_EXECUTED in combined, f"no explicit NOT EXECUTED line:\n{combined}"

    def test_workflow_runs_the_script_instead_of_raw_pytest(self, workflow_text: str) -> None:
        """The fail-closed script is what CI runs; raw pytest would skip-and-pass again."""
        assert "scripts/ci/alpaca-integration.sh" in workflow_text
        assert "run: pytest tests/integration/veda/" not in workflow_text


class TestGateMatchesTheTestsSkipCondition:
    """The script's comment claims its placeholder set is the tests' set; this makes it true.

    Nothing enforced that claim.  Widening ``tests/alpaca_helpers._PLACEHOLDER_VALUES`` would
    make the tests skip a value the lane still treats as a real credential, and the fake green
    this stage exists to kill — 6 skips, 0 tests run, exit 0 — would return through exactly
    that gap.  Two copies of a rule need a check that they agree.
    """

    def test_every_non_empty_placeholder_is_also_refused_by_the_script(self) -> None:
        from tests.alpaca_helpers import _PLACEHOLDER_VALUES

        script = LANE_SCRIPT.read_text()
        for value in sorted(_PLACEHOLDER_VALUES):
            if not value:
                assert '-z "$KEY"' in script, "the empty value is refused by the -z test"
                continue
            assert f'"{value}"' in script, (
                f"{value!r} is treated as 'no credential' by the tests but as a configured "
                "credential by the lane gate"
            )

    def test_the_helper_still_owns_the_single_definition(self) -> None:
        """If this goes red, someone edited the set — decide in the open, not by accident."""
        from tests.alpaca_helpers import _PLACEHOLDER_VALUES

        assert {"your_paper_api_key", "your_paper_api_secret", ""} == _PLACEHOLDER_VALUES


class TestLaneInstallsPinnedDependencies:
    def test_workflow_installs_the_lock_file(self, workflow_text: str) -> None:
        """Deps come from the repo lock, and the cache key follows it.

        The cache-key assertion is not decoration: switching an install to the
        lock while the pip cache key still hashes the unpinned files lets a stale
        cache shadow the pin (this repo measured that during D1).
        """
        assert LOCK_FILE.exists(), f"no lock file at {LOCK_FILE}"
        assert "requirements.lock.txt" in workflow_text
        assert "pip install -r docker/backend/requirements.dev.txt" not in workflow_text
        assert "hashFiles('docker/backend/requirements.lock.txt')" in workflow_text
