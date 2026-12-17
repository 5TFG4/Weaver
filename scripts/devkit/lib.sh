#!/usr/bin/env bash
# Shared plumbing for the devkit scripts. Sourced, never run.
# Everything binds loopback; nothing here contacts the internet. See docs/devkit.md.

DEVKIT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEVKIT_RUN="$DEVKIT_ROOT/.devkit"

DEVKIT_VENUE_PORT="${DEVKIT_VENUE_PORT:-18081}"
DEVKIT_SERVICE_PORT="${DEVKIT_SERVICE_PORT:-18000}"
DEVKIT_PG_PORT="${DEVKIT_PG_PORT:-15732}"
DEVKIT_DB="${DEVKIT_DB:-weaver_devkit}"

# Dummy venue values. They exist only to get past client construction, and up.sh refuses
# to run if a real-looking credential is present -- the devkit has no key to spend.
DEVKIT_DUMMY_KEY="PKDEVKIT0000000000000000000000000"
DEVKIT_DUMMY_SECRET="devkit00000000000000000000000000000000"
DEVKIT_TOKEN="devkit-token-not-a-secret"

devkit_wait_http() { # url, timeout_seconds, [label]
    local url="$1" limit="$2" label="${3:-$1}" waited=0
    while (( waited < limit )); do
        if curl -fsS -m 2 -o /dev/null "$url" 2>/dev/null; then return 0; fi
        sleep 1; waited=$((waited + 1))
    done
    echo "FAIL: $label did not answer at $url within ${limit}s" >&2
    return 1
}

devkit_pid_alive() { [[ -f "$1" ]] && kill -0 "$(cat "$1")" 2>/dev/null; }

devkit_require_cmd() {
    command -v "$1" >/dev/null 2>&1 || { echo "FAIL: needs '$1' on PATH" >&2; return 1; }
}
