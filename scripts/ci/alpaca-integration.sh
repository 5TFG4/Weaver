#!/usr/bin/env bash
set -euo pipefail
# Alpaca paper integration lane (F-34).
#
# WHAT THIS REPLACED: the workflow step ran `pytest tests/integration/veda/`
# unconditionally.  Those 6 tests skip themselves at collection time when the paper
# credentials are not in the environment, so on any repo where the secret is unset —
# and on every fork PR — the step executed ZERO tests and exited 0.  Measured here on
# 2026-11-29: `6 skipped`, exit code 0.  That is F-30's shape (a check that cannot
# fail is not a check) and this repo spent a stage deleting those.
#
# So the decision is made here, where it is visible: no credentials means the lane
# says so and fails.  Not a skip, not a warning, not a green tick.
#
# WHAT THIS DOES *NOT* DO: it does not judge whether the credentials are valid or
# belong to a paper account — only whether they are present and not a template
# placeholder.  Present-but-wrong still fails, one step later, in the tests.
# Values are never printed (D-11): presence only, never the secret.
#
# Run locally from anywhere:  bash scripts/ci/alpaca-integration.sh

cd "$(dirname "${BASH_SOURCE[0]}")/../.."

# Same placeholder set tests/alpaca_helpers.py treats as "not a credential", so the
# lane's gate and the tests' skip condition cannot drift apart.
KEY="${ALPACA_PAPER_API_KEY:-}"
SECRET="${ALPACA_PAPER_API_SECRET:-}"

if [[ -z "$KEY" || -z "$SECRET" \
      || "$KEY" == "your_paper_api_key" || "$SECRET" == "your_paper_api_secret" ]]; then
    echo "NOT EXECUTED: paper credentials not configured"
    echo "  ALPACA_PAPER_API_KEY / ALPACA_PAPER_API_SECRET are (in CI these are fed from ALPACA_TEST_API_*) absent or placeholders."
    echo "  tests/integration/veda/ would collect 6 skips, run 0 tests, and report success."
    echo "  Set both (GitHub: repository secrets of the same names), then re-run this lane."
    exit 1
fi

echo "Paper credentials present (values not shown); running the Alpaca integration lane."
exec pytest tests/integration/veda/ -v --timeout=60
