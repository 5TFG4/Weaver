#!/usr/bin/env bash
set -euo pipefail
# Run one command with the devkit venv on PATH and the devkit environment loaded.
#   bash scripts/devkit/with-venv.sh alembic upgrade head
#   bash scripts/devkit/with-venv.sh python scripts/ci/paper_run.py

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$DIR/lib.sh"

if [[ ! -x "$DEVKIT_RUN/.venv/bin/python" ]]; then
    echo "FAIL: no devkit venv at $DEVKIT_RUN/.venv. Run: bash scripts/devkit/up.sh" >&2
    exit 2
fi

if [[ -f "$DEVKIT_RUN/db_url" ]]; then
    export DB_URL="$(cat "$DEVKIT_RUN/db_url")"
fi
export SECURITY_AUTH_REQUIRED="${SECURITY_AUTH_REQUIRED:-true}"
export SECURITY_API_TOKEN="${SECURITY_API_TOKEN:-$DEVKIT_TOKEN}"
export ALPACA_PAPER_API_KEY="$DEVKIT_DUMMY_KEY"
export ALPACA_PAPER_API_SECRET="$DEVKIT_DUMMY_SECRET"
export ALPACA_PAPER_BASE_URL="http://127.0.0.1:$DEVKIT_VENUE_PORT"

PATH="$DEVKIT_RUN/.venv/bin:$PATH" exec "$@"
