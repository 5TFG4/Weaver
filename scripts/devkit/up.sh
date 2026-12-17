#!/usr/bin/env bash
set -euo pipefail
# Bring up the local stack the paper drivers talk to: Postgres + a fake venue + the real service.
# Loopback only, dummy keys only, nothing reaches the internet. See docs/devkit.md.

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$DIR/lib.sh"

mkdir -p "$DEVKIT_RUN"

for var in ALPACA_PAPER_API_KEY ALPACA_PAPER_API_SECRET ALPACA_LIVE_API_KEY ALPACA_LIVE_API_SECRET; do
    value="${!var:-}"
    if [[ -n "$value" && "$value" != "$DEVKIT_DUMMY_KEY" && "$value" != "$DEVKIT_DUMMY_SECRET" ]]; then
        echo "REFUSE: $var holds something that is not the devkit dummy." >&2
        echo "        The devkit runs with no venue credentials at all. Unset it and re-run." >&2
        exit 3
    fi
done

devkit_require_cmd curl
devkit_require_cmd docker

if [[ ! -x "$DEVKIT_RUN/.venv/bin/python" ]]; then
    echo "==> creating $DEVKIT_RUN/.venv (first run only, it installs docker/backend/requirements.lock.txt)"
    python3 -m venv "$DEVKIT_RUN/.venv"
    "$DEVKIT_RUN/.venv/bin/pip" install -q --upgrade pip
    "$DEVKIT_RUN/.venv/bin/pip" install -q -r "$DEVKIT_ROOT/docker/backend/requirements.lock.txt"
fi
PY="$DEVKIT_RUN/.venv/bin/python"

export PGPASSWORD="${DEVKIT_PG_PASSWORD:-weaver}"
if "$PY" - "$DEVKIT_PG_PORT" <<'PYCHECK' >/dev/null 2>&1
import asyncio, sys, asyncpg
async def main():
    await asyncio.wait_for(asyncpg.connect(
        host="127.0.0.1", port=int(sys.argv[1]), user="weaver", password="weaver", database="postgres"
    ), timeout=4)
asyncio.run(main())
PYCHECK
then
    echo "==> reusing Postgres already listening on 127.0.0.1:$DEVKIT_PG_PORT"
else
    echo "==> starting Postgres on 127.0.0.1:$DEVKIT_PG_PORT"
    docker rm -f weaver_devkit_pg >/dev/null 2>&1 || true
    docker run -d --rm --name weaver_devkit_pg -p "127.0.0.1:$DEVKIT_PG_PORT:5432" \
        -e POSTGRES_USER=weaver -e POSTGRES_PASSWORD=weaver -e POSTGRES_DB=postgres \
        postgres:16 >/dev/null
    echo "$DEVKIT_PG_PORT" >"$DEVKIT_RUN/pg.port"
    for _ in $(seq 1 60); do
        if "$PY" - "$DEVKIT_PG_PORT" <<'PYCHECK' >/dev/null 2>&1
import asyncio, sys, asyncpg
async def main():
    await asyncio.wait_for(asyncpg.connect(
        host="127.0.0.1", port=int(sys.argv[1]), user="weaver", password="weaver", database="postgres"
    ), timeout=4)
asyncio.run(main())
PYCHECK
        then break; fi
        sleep 1
    done
fi

echo "==> ensuring database $DEVKIT_DB exists"
"$PY" - "$DEVKIT_PG_PORT" "$DEVKIT_DB" <<'PYCREATE'
import asyncio, sys, asyncpg
async def main():
    conn = await asyncpg.connect(
        host="127.0.0.1", port=int(sys.argv[1]), user="weaver", password="weaver", database="postgres"
    )
    exists = await conn.fetchval("select 1 from pg_database where datname = $1", sys.argv[2])
    if not exists:
        await conn.execute(f'CREATE DATABASE "{sys.argv[2]}"')
    await conn.close()
    print("   database ready")
asyncio.run(main())
PYCREATE

export DB_URL="postgresql+asyncpg://weaver:weaver@127.0.0.1:$DEVKIT_PG_PORT/$DEVKIT_DB"
export SECURITY_AUTH_REQUIRED=true SECURITY_API_TOKEN="$DEVKIT_TOKEN"
export ALPACA_PAPER_API_KEY="$DEVKIT_DUMMY_KEY" ALPACA_PAPER_API_SECRET="$DEVKIT_DUMMY_SECRET"
export ALPACA_PAPER_BASE_URL="http://127.0.0.1:$DEVKIT_VENUE_PORT"
echo "$DB_URL" >"$DEVKIT_RUN/db_url"

if ! devkit_pid_alive "$DEVKIT_RUN/venue.pid"; then
    echo "==> fake venue on 127.0.0.1:$DEVKIT_VENUE_PORT"
    nohup "$PY" "$DIR/fake_venue.py" --port "$DEVKIT_VENUE_PORT" --state "$DEVKIT_RUN/venue_state.json" \
        >"$DEVKIT_RUN/venue.log" 2>&1 &
    echo $! >"$DEVKIT_RUN/venue.pid"
fi
devkit_wait_http "http://127.0.0.1:$DEVKIT_VENUE_PORT/v2/account" 20 "fake venue"

echo "==> migrations (alembic upgrade head)"
(cd "$DEVKIT_ROOT" && "$DIR/with-venv.sh" alembic upgrade head)

if ! devkit_pid_alive "$DEVKIT_RUN/service.pid"; then
    echo "==> service on 127.0.0.1:$DEVKIT_SERVICE_PORT"
    (cd "$DEVKIT_ROOT" && nohup "$PY" -m uvicorn weaver:app --host 127.0.0.1 --port "$DEVKIT_SERVICE_PORT" \
        >"$DEVKIT_RUN/service.log" 2>&1 & echo $! >"$DEVKIT_RUN/service.pid")
fi
devkit_wait_http "http://127.0.0.1:$DEVKIT_SERVICE_PORT/healthz" 90 "service /healthz"

cat <<EOF
UP
  service   http://127.0.0.1:$DEVKIT_SERVICE_PORT   token $DEVKIT_TOKEN
  venue     http://127.0.0.1:$DEVKIT_VENUE_PORT     (fake; dummy key $DEVKIT_DUMMY_KEY)
  database  $DB_URL
  run dir   $DEVKIT_RUN
next: bash scripts/devkit/replay_tape.py --minutes 30 && bash scripts/devkit/soak.sh --minutes 6
EOF
