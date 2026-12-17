#!/usr/bin/env bash
set -euo pipefail
# Stop what up.sh started and say what the run left behind. See docs/devkit.md.

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$DIR/lib.sh"

for name in service venue; do
    pidfile="$DEVKIT_RUN/$name.pid"
    if devkit_pid_alive "$pidfile"; then
        pid="$(cat "$pidfile")"
        echo "==> stopping $name (pid $pid)"
        kill -TERM "$pid" 2>/dev/null || true
    else
        echo "==> $name was not running"
    fi
    rm -f "$pidfile"
done

if [[ -f "$DEVKIT_RUN/pg.port" ]] && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx weaver_devkit_pg; then
    echo "==> stopping the Postgres container this devkit started (its data lives in the container, so it goes with it)"
    docker stop weaver_devkit_pg >/dev/null 2>&1 || true
    rm -f "$DEVKIT_RUN/pg.port"
fi

echo
echo "DOWN -- what the run left:"
for log in service.log service.restart.log venue.log; do
    [[ -f "$DEVKIT_RUN/$log" ]] && printf '  %-22s %s lines\n' "$log" "$(wc -l <"$DEVKIT_RUN/$log")"
done
if [[ -d "$DEVKIT_RUN/evidence" ]]; then
    printf '  %-22s %s files: %s\n' "evidence" "$(find "$DEVKIT_RUN/evidence" -type f | wc -l)" \
        "$(find "$DEVKIT_RUN/evidence" -maxdepth 1 -type f -printf '%f ' 2>/dev/null | cut -c1-70)"
fi
echo "  run dir kept at $DEVKIT_RUN (delete it when you want a clean slate)"
