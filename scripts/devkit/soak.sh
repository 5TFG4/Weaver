#!/usr/bin/env bash
set -euo pipefail
# Run the real CI soak driver against the devkit stack, unchanged. See docs/devkit.md.
#
#   bash scripts/devkit/soak.sh --minutes 6
#
# The driver is scripts/ci/paper_soak.py -- the same file CI runs. Nothing about its checks is
# relaxed here; what differs is only what is on the other end of the socket.
#
# --cut-seconds defaults to 0, which means the network-cut drill does not run at all (its guard is
# `if CUT_SECONDS > 0:` around both the cut and its sampling window). Opting in edits /etc/hosts
# with sudo on this machine -- it is a real machine, not a throwaway runner.

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$DIR/lib.sh"

MINUTES=6
CUT_SECONDS=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --minutes) MINUTES="$2"; shift 2 ;;
        --cut-seconds) CUT_SECONDS="$2"; shift 2 ;;
        *) echo "unknown argument: $1 (try --minutes N)" >&2; exit 2 ;;
    esac
done

if (( CUT_SECONDS > 0 )); then
    echo "NOTE: --cut-seconds $CUT_SECONDS runs the drill that rewrites /etc/hosts with sudo on THIS machine."
fi

for f in venue.pid service.pid; do
    devkit_pid_alive "$DEVKIT_RUN/$f" || { echo "FAIL: $f is not running. Run: bash scripts/devkit/up.sh" >&2; exit 2; }
done

export BASE_URL="http://127.0.0.1:$DEVKIT_SERVICE_PORT"
export API_TOKEN="$DEVKIT_TOKEN"
export SOAK_PORT="$DEVKIT_SERVICE_PORT"
export SOAK_MINUTES="$MINUTES"
export SOAK_CUT_SECONDS="$CUT_SECONDS"
export SOAK_PID_FILE="$DEVKIT_RUN/service.pid"
export SOAK_SERVICE_LOG="$DEVKIT_RUN/service.log"
export SOAK_RESTART_LOG="$DEVKIT_RUN/service.restart.log"
export SOAK_EVIDENCE_CSV="$DEVKIT_RUN/evidence"
mkdir -p "$SOAK_EVIDENCE_CSV"

echo "==> paper_soak.py against $BASE_URL for $MINUTES simulated minutes (venue: fake, keys: none)"
cd "$DEVKIT_ROOT"
exec "$DIR/with-venv.sh" python scripts/ci/paper_soak.py
