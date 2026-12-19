#!/usr/bin/env bash
set -euo pipefail
# Run one command with the devkit venv on PATH. Thin on purpose: it starts nothing and invents nothing.
#   bash scripts/devkit/with-venv.sh alembic upgrade head
#   bash scripts/devkit/with-venv.sh python scripts/ci/paper_run.py
#
# It sets no ALPACA_* variable and knows no endpoints. A command that needs venue credentials loads a
# profile through scripts/devkit/credentials.py, which hands back the paper endpoint as a constant and
# refuses any account the owner has not marked "devkit_may_trade": true (CRED-1).
#
# The fake-venue stack this script used to join (up.sh, down.sh, lib.sh, soak.sh, replay_tape.py) is
# deleted, not fixed: no code in this repository reads a base-url variable, so a loopback endpoint was
# decorative and the process would have dialed the real host with dummy keys (F-8, and the old
# docs/devkit.md said so in its own words). Rebuilding "run the service against the real paper account"
# is the next increment and it goes through credentials.py, not through exported variables.

DEVKIT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEVKIT_RUN="${DEVKIT_RUN:-$DEVKIT_ROOT/.devkit}"
VENV="$DEVKIT_RUN/.venv"

if [[ ! -x "$VENV/bin/python" ]]; then
    echo "FAIL: no devkit venv at $VENV." >&2
    echo "      create it with the project's own dependency install, then re-run." >&2
    exit 2
fi

if [[ -f "$DEVKIT_RUN/db_url" ]]; then
    export DB_URL="${DB_URL:-$(cat "$DEVKIT_RUN/db_url")}"
fi

PATH="$VENV/bin:$PATH" exec "$@"
