#!/usr/bin/env bash
set -euo pipefail
# Compose smoke test — single source of truth for compose-smoke.yml and local runs.
# Builds the production stack, starts it, health-checks, tears down.
# Auto-detects if running inside a container (dev container) and adapts health
# check strategy accordingly.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker/docker-compose.yml"
REAL_ENV_FILE="$ROOT_DIR/docker/.env"
EXAMPLE_ENV="$ROOT_DIR/docker/example.env"
TIMEOUT_SECONDS=120
: "${COMPOSE_PROJECT_NAME:=weaver_smoke}"

# Use a temporary env file so we never overwrite the real .env
SMOKE_ENV="$(mktemp)"
cp "$EXAMPLE_ENV" "$SMOKE_ENV"
COMPOSE=(docker compose -p "$COMPOSE_PROJECT_NAME" -f "$COMPOSE_FILE" --env-file "$SMOKE_ENV")

_in_container() { [[ -f /.dockerenv ]]; }

CONNECTED_NETWORK=""

teardown() {
    if [[ -n "$CONNECTED_NETWORK" ]]; then
        docker network disconnect "$CONNECTED_NETWORK" "$(hostname)" 2>/dev/null || true
    fi
    "${COMPOSE[@]}" down -v 2>/dev/null || true
    if [[ "${PRUNE_IMAGES:-0}" == "1" ]]; then
        docker image prune -f 2>/dev/null || true
    fi
    rm -f "$SMOKE_ENV"
}
trap teardown EXIT

# --- Prepare env ---
for key in ALPACA_LIVE_API_KEY ALPACA_LIVE_API_SECRET ALPACA_PAPER_API_KEY ALPACA_PAPER_API_SECRET; do
    sed -i "s|^${key}=.*|${key}=|" "$SMOKE_ENV"
done

# Use unique ports so smoke tests don't collide with running dev/prod stacks
sed -i "s|^HOST_PORT_PROD=.*|HOST_PORT_PROD=48919|"       "$SMOKE_ENV"
sed -i "s|^FRONTEND_PORT_PROD=.*|FRONTEND_PORT_PROD=43579|" "$SMOKE_ENV"
sed -i "s|^POSTGRES_PORT_PROD=.*|POSTGRES_PORT_PROD=45432|" "$SMOKE_ENV"
# example.env ships SECURITY_API_TOKEN empty, which would leave the money routes
# fail-closed and this lane unable to say anything about the gate.  A smoke-only value:
sed -i "s|^SECURITY_API_TOKEN=.*|SECURITY_API_TOKEN=smoke-not-a-real-secret|" "$SMOKE_ENV"

# --- Build & start ---
"${COMPOSE[@]}" config > /dev/null
"${COMPOSE[@]}" build backend frontend
"${COMPOSE[@]}" up -d db
"${COMPOSE[@]}" run --rm backend alembic upgrade head
"${COMPOSE[@]}" up -d backend frontend

# --- Determine health-check URLs ---
if _in_container; then
    # Inside a container: connect to the smoke network, use container names
    CONNECTED_NETWORK="${COMPOSE_PROJECT_NAME}_default"
    docker network connect "$CONNECTED_NETWORK" "$(hostname)" 2>/dev/null || true
    API_URL="http://${COMPOSE_PROJECT_NAME}-backend-1:8000/api/v1/healthz"
    FRONT_URL="http://${COMPOSE_PROJECT_NAME}-frontend-1:80/"
else
    # Bare host (GitHub Actions): use mapped ports on localhost
    raw_backend="$("${COMPOSE[@]}" port --index 1 backend 8000)"
    BACKEND_PORT="${raw_backend##*:}"
    raw_frontend="$("${COMPOSE[@]}" port --index 1 frontend 80)"
    FRONTEND_PORT="${raw_frontend##*:}"
    API_URL="http://127.0.0.1:${BACKEND_PORT}/api/v1/healthz"
    FRONT_URL="http://127.0.0.1:${FRONTEND_PORT}/"
fi

# --- Health checks ---
wait_200() {
    local name="$1" url="$2"
    local attempts=$((TIMEOUT_SECONDS / 2))
    for i in $(seq 1 "$attempts"); do
        code="$(curl -sS -o /dev/null -w "%{http_code}" "$url" 2>/dev/null || true)"
        if [[ "$code" == "200" ]]; then
            echo "$name healthy (try $i)"
            return 0
        fi
        sleep 2
    done
    echo "$name health check FAILED at $url"
    "${COMPOSE[@]}" logs --tail=100 backend db frontend
    return 1
}

wait_200 "API" "$API_URL"
wait_200 "Frontend" "$FRONT_URL"

# --- Does the injected key actually cross nginx? ---
# stop on a run that does not exists: 404 means the request got past the gate, which it
# can only do carrying the key the proxy injects (no key -> 401, no secret -> 503).  No
# DB read, no broker call, no order.
RUN_NOPE="/api/v1/runs/00000000-0000-0000-0000-000000000000/stop"
API_BASE="${API_URL%/api/v1/healthz}"
code="$(curl -sS -o /dev/null -w "%{http_code}" -X POST "${FRONT_URL%/}${RUN_NOPE}" 2>/dev/null || echo 000)"
if [ "$code" != "404" ]; then
    echo "SMOKE FAIL: stop through nginx returned $code, expected 404 — the proxy's "
    echo "  X-API-Key did not reach the gate (401 = no key injected, 503 = no secret set)."
    exit 1
fi
# Same request straight to the backend with nothing in its hands: the gate is the
# backend's, not nginx's manners.
code="$(curl -sS -o /dev/null -w "%{http_code}" -X POST "${API_BASE}${RUN_NOPE}" 2>/dev/null || echo 000)"
if [ "$code" != "401" ]; then
    echo "SMOKE FAIL: stop straight to the backend returned $code, expected 401 — the"
    echo "  money routes are not gated where the money decision is made."
    exit 1
fi
# --- The same gate on the flatten door (D-21) ---
# Flatten closes real positions at a real venue, so it is gated by construction: the proxy has to carry the
# key through to it, and the backend has to refuse a caller that arrives with nothing.
FLATTEN_NOPE="/api/v1/runs/00000000-0000-0000-0000-000000000000/flatten"
code="$(curl -sS -o /dev/null -w "%{http_code}" -X POST "${FRONT_URL%/}${FLATTEN_NOPE}")"
if [ "$code" != "404" ]; then
    echo "SMOKE FAIL: flatten through nginx returned $code, expected 404 — the proxy is not carrying"
    echo "  X-API-Key to the new money route (401 = no key injected, 503 = no secret configured)."
    exit 1
fi
code="$(curl -sS -o /dev/null -w "%{http_code}" -X POST "${API_BASE}${FLATTEN_NOPE}")"
if [ "$code" != "401" ]; then
    echo "SMOKE FAIL: flatten straight to the backend returned $code, expected 401 — closing positions"
    echo "  is not gated where the money decision is made."
    exit 1
fi

echo "SMOKE OK"
