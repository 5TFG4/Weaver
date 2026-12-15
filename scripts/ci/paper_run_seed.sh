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
  echo "真实失败: 灌 K 线这条 SQL 没能执行（这不是没有 K 线）：$SEED_OUT"
  exit 1
fi
LANDED="$(printf '%s\n' "$SEED_OUT" | grep -c '^1$')"
if [ "$LANDED" -lt 50 ]; then
  echo "真实失败: 本次只落库 $LANDED/50 根 -- 撞上了已存在的 $(basename "$TIMEFRAME") K线并被静默丢弃，"
  echo "真实失败: 后面的形状检查描述的是别人的行情，不是我们写的，本次按压不算覆盖"
  exit 1
fi
IFS='|' read -r TOTAL WAS_BELOW ABOVE_NOW FAST SLOW < <(
  "${PSQL[@]}" -At -F '|' -v "sym=$SYMBOL" -v "tf=$TIMEFRAME" <<<"$CHECK_SQL"
)
echo "K线：本次写入 $LANDED/50 根；库里 $SYMBOL/$TIMEFRAME 共 ${TOTAL:-读不到} 根（慢窗口 $SLOW_PERIOD）；前一根 快<=慢 ${WAS_BELOW:-?}，最新一根 快>慢 ${ABOVE_NOW:-?}（快 ${FAST:-?} / 慢 ${SLOW:-?}）"

if [ "${TOTAL:-0}" -lt "$SLOW_PERIOD" ]; then
  echo "真实失败: 灌的 K 线没有落库（被去重丢弃），库里的少于慢窗口（${TOTAL:-0} < $SLOW_PERIOD），策略窗口根本填不满"
  exit 1
fi
if [ "$WAS_BELOW" != "t" ] || [ "$ABOVE_NOW" != "t" ]; then
  echo "真实失败: 灌出来的形状没有产生新交叉（不是已在上方便宜行事 -- 策略只对刚发生的交叉动手），本次按压不算覆盖"
  exit 1
fi
echo "K线由本次按压写入（合成，落库与交叉已核实）；下单与成交为真券商"
