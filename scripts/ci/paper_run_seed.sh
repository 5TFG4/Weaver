#!/usr/bin/env bash
# Seed the bar store so one press reaches a verdict in minutes instead of an hour.
# The live/paper strategy window is read from the STORED bars (wiring measured at
# src/glados/app.py:289 and :315), so writing bars here is what makes a crossover
# reachable without waiting on an hour of real tape. This script does not touch the
# venue: orders, fills and the stop stay the real paper account. Bars are ours,
# money is the venue's, and the last line says which is on every single run.
#
# Shape: 50 one-minute bars, newest at the last COMPLETED minute, falling 10/bar
# then rising 240/bar for its last three. Measured against this database, not
# guessed: one bar before the newest, the 5-period mean sits 16.7 below the
# 15-period mean; at the newest it sits 50 above. That margin is the point -- a
# shallower shape (rise 60 or 120) crosses too but by 2 to 10, and the service's
# own refresh inserts a real bar now and then, which shifts the window.
#
# Seeding and verification are two statements. They were one CTE chain first, and
# the read-back reported "50 inserted, 0 in the store": in Postgres the rows a
# data-modifying CTE writes are invisible to the rest of the same statement, so a
# verification in that position cannot see what it is verifying -- a green that
# tested nothing. Two round trips is the fix.
set -uo pipefail

SYMBOL="${PAPER_RUN_SYMBOL:-BTC/USD}"
TIMEFRAME="${PAPER_RUN_TIMEFRAME:-1m}"
SLOW_PERIOD="${PAPER_RUN_SLOW:-15}"
read -r -a PSQL <<<"${PSQL_BIN:-psql}"  # split on purpose: a wrapper like `docker exec -i c psql` is several words

SEED_SQL="
INSERT INTO bars (symbol, timeframe, timestamp, open, high, low, close, volume)
SELECT :'sym', :'tf',
       date_trunc('minute', now()) - (50 - g) * interval '1 minute',
       p::numeric, (p + 10)::numeric, (p - 10)::numeric, p::numeric, 1::numeric
FROM generate_series(0, 49) AS g,
     LATERAL (SELECT 60000 + CASE WHEN g <= 47 THEN 10 * (47 - g)
                                  ELSE 240 * (g - 47) END AS p) AS s
ON CONFLICT (symbol, timeframe, timestamp) DO NOTHING
RETURNING 1"

CHECK_SQL="
WITH win AS (
  SELECT close, row_number() OVER (ORDER BY timestamp DESC) AS n
  FROM bars WHERE symbol = :'sym' AND timeframe = :'tf'
)
SELECT count(*),
       avg(close) FILTER (WHERE n BETWEEN 2 AND 6)  <= avg(close) FILTER (WHERE n BETWEEN 2 AND 16),
       avg(close) FILTER (WHERE n <= 5)             >  avg(close) FILTER (WHERE n <= 15),
       round(avg(close) FILTER (WHERE n <= 5), 1),  round(avg(close) FILTER (WHERE n <= 15), 1)
FROM win"

# Observation is unconditional: the numbers print whether or not anything is wrong.
# Count the rows THIS call actually wrote, not the rows the store happens to hold.
# Under ON CONFLICT DO NOTHING a colliding row is dropped silently, and a whole-store
# count would still read >= slow window with the shape booleans true -- because they
# would be describing the real tape, not our bars. RETURNING emits only what landed.
SEED_OUT="$("${PSQL[@]}" -At -v "sym=$SYMBOL" -v "tf=$TIMEFRAME" <<<"$SEED_SQL" 2>&1)"
if [ $? -ne 0 ]; then
  echo "REAL FAILURE: the seeding SQL did not execute at all (this is not \"no bars\"): $SEED_OUT"
  exit 1
fi
LANDED="$(printf '%s\n' "$SEED_OUT" | grep -c '^1$')"
if [ "$LANDED" -lt 50 ]; then
  echo "REAL FAILURE: only $LANDED/50 bars landed -- they collided with existing $(basename "$TIMEFRAME") bars and were dropped silently,"
  echo "REAL FAILURE: the shape checks below would describe someone else's tape, not bars we wrote; this press is not covered"
  exit 1
fi
IFS='|' read -r TOTAL WAS_BELOW ABOVE_NOW FAST SLOW < <(
  "${PSQL[@]}" -At -F '|' -v "sym=$SYMBOL" -v "tf=$TIMEFRAME" <<<"$CHECK_SQL"
)
echo "BARS: $LANDED/50 written by this run; the store holds ${TOTAL:-unreadable} rows of $SYMBOL/$TIMEFRAME (slow window $SLOW_PERIOD); previous bar fast<=slow ${WAS_BELOW:-?}, newest bar fast>slow ${ABOVE_NOW:-?} (fast ${FAST:-?} / slow ${SLOW:-?})"

if [ "${TOTAL:-0}" -lt "$SLOW_PERIOD" ]; then
  echo "REAL FAILURE: the seeded bars did not land (dropped by dedup) -- the store holds fewer rows than the slow window (${TOTAL:-0} < $SLOW_PERIOD), so the strategy window never fills"
  exit 1
fi
if [ "$WAS_BELOW" != "t" ] || [ "$ABOVE_NOW" != "t" ]; then
  echo "REAL FAILURE: the seeded shape produced no fresh cross (not \"already above\" -- the strategy acts only on a cross that just happened), so this press is not covered"
  exit 1
fi
echo "BARS were written by this press (synthetic; landing and cross verified); orders and fills come from the real venue"
