"""S4 item 3 — does a backtest of the real strategy make the decisions the paper run made?

This is a **measurement**, written against one real session, and it reports what it found rather
than what a green checkmark would prefer. Read the four notes below before changing an assertion.

The pair
--------
* **Paper side.** GitHub run ``49738988391``: a 4.5-hour ``sma-crossover`` paper run
  (``19aaee92-16a9-4dba-9442-4fddba0fe3fd``, config ``{"qty": 0.001, "symbols": ["BTC/USD"],
  "timeframe": "1m"}``) trading real 1-minute BTC/USD tape. Its own rows — 341 bars, 14 orders, 13
  fills — are the fixture in ``tests/fixtures/real_tape/`` (see that directory's ``README.md``).
  Nothing here calls a venue: the paper half is *read*, and the backtest half runs off stored bars.
* **Backtest side.** ``RunMode.BACKTEST`` through ``RunManager._start_backtest`` with the real
  ``SMAStrategy`` from ``src/marvin/strategies/sma_strategy.py`` loaded by the production
  ``PluginStrategyLoader`` (not ``MockStrategyLoader``), the same ``qty=0.001``, the cost defaults
  the paper run had (``slippage_bps``/``commission_bps`` default to 0), and the same
  ``DomainRouter`` subscription ``src/glados/app.py:265-272`` installs in production. Without that
  subscription ``strategy.FetchWindow`` reaches nobody and a real strategy decides nothing at all —
  which is exactly what the first draft of this file measured before the router was wired in.

What a "decision" is
--------------------
An order the strategy decided to place, as a triple ``(tick, side, qty)`` — *not* a log line and
*not* a fill price. Both sides are read through the runner's own idempotency key:
``src/marvin/strategy_runner.py:239-242`` mints ``client_order_id`` as
``uuid5(weaver:order:<run_id>:<tick>:<index>:<symbol>)``, so a row counts as "a decision the clock
made at tick T" only when that formula reproduces its ``client_order_id`` from T. The paper side is
therefore not a hand-picked list: 13 of its 14 order rows mint from a minute boundary and the 14th
mints from nothing (it is the closing request, ``fl-`` = ``_CLOSE_PREFIX``,
``src/veda/veda_service.py:48``).

The measured result (all of it reproducible from the fixture)
-------------------------------------------------------------
* Sequence shape agrees: **13 vs 13** decisions, sides equal **13/13**, quantities equal **13/13**
  (every one ``0.001``), same alternating buy/sell order starting with a buy.
* The instants do **not** agree: exact ``(tick, side, qty)`` matches are **0/13**. Every pair is
  offset by exactly **-60 seconds** — the backtest decides one bar earlier — and the first
  divergence is position 0: backtest ``07:23 buy``, paper ``07:24 buy``.
* **Why the gap is exactly one bar is a hypothesis, and this file does not get to say it is not the
  strategy.** Both window rules cut at ``bar.timestamp < as_of`` (``src/greta/greta_service.py:365``,
  ``src/glados/services/market_data_service.py:141``), so a plausible mechanism is: the backtest reads
  the just-closed bar out of a store that is already complete, while a forward run reads the store as it
  stood a moment earlier, one ingestion cycle behind. That mechanism would also explain why the simulated
  fill minutes match the paper order minutes **13/13** — acting a bar later on the same signal puts the
  order at the next bar's open. **Nothing here measures it.** The artifact holds the store's *final*
  state, not ingestion times, and the contiguity asserted below is a property of the tape as it stands
  now: **it cannot reach back and show that both sides were handed the same window at each tick.** So the
  size is stated as measured and the cause as a reading — of those two files, plus the soak's own
  stale-window counts (21 of 298 passes, from ``summary.json``, a soak printout not copied here). A run
  that recorded what each side read could turn this paragraph into a measurement; until then it is an
  explanation someone read out of code.
* Warm-up was tried both ways and neither direction hides a decision. Starting at the first stored
  bar (05:56) adds **2** decisions, at 06:46 and 06:49, that fall **before** the paper run started
  and cancel each other out (net zero at its first tick); starting at the paper run's first tick
  (06:56) leaves the shared part of the sequence identical to the warm variant.

NOT COMPARED, on purpose
------------------------
**"Did the venue's execution come back to our books?" is not judged here.** A backtest holds no
account, so it has no such leg; and on the paper side that leg is known-incomplete. The closing
request is still ``submitted`` with ``filled_qty = 0`` in ``orders_20261216.csv``, while the soak's
own printout of that session has the venue holding ``0.0019775`` where our fills net to ``0.001``
(``summary.json`` — a printout, not rows, and not copied into the fixture). The closing order's
execution is therefore unresolved in our own books. Scoring it as agreement or as disagreement
would be inventing either way, so
``test_the_closing_order_...`` states the shape of the gap and leaves it open. That is the
``NOT COVERED`` idiom of ``scripts/ci/paper_soak.py``: the half that cannot be judged is named,
never rounded up.

Prices are out of scope for the same reason. The simulated fills price at the next bar's open
(44293.22 on the first pair) where the venue filled at 44318.10 — a statement about the fill model,
not about which orders were decided.

What is constructed, and what is not
------------------------------------
* **Constructed.** The three fixture CSVs — byte-for-byte copies, ``md5sum`` in the fixture
  ``README.md`` — the seeding of those 341 bar rows into ``bars``, and the two config keys
  ``backtest_start``/``backtest_end``: the paper run named no window in its config because its clock
  was the wall clock, so the backtest's window is a choice this file makes.
* **Derived from the rows, not picked.** The tick each paper order was decided on (the mint formula
  above), and the backtest's tick grid (the ``as_of`` stamps of its own window requests).
* **Not constructed.** The 341 bar values, the 14 order rows, the 13 fill rows, the strategy, the
  fill model, the cost values, and the expected decision lists — those last are the counts recorded
  above, and the file's pinned numbers (``STRATEGY_DECISIONS``, ``DECISION_SHIFT``) are what make it
  go red when the measured relation moves.

Zero venue cost
---------------
This file constructs no broker client: ``RunManager`` is built with no ``veda_service``, it imports
nothing from ``src/veda``, and it never touches ``flatten``/``stop``. On this box the claim is
stronger than the design — ``env | grep -ci alpaca`` returns 0, so no venue credential exists to use.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pytest
import pytest_asyncio

from src.events.log import PostgresEventLog
from src.events.protocol import Envelope
from src.glados.schemas import RunCreate, RunMode, RunStatus
from src.glados.services.domain_router import DomainRouter
from src.glados.services.run_manager import RunManager
from src.marvin.strategy_loader import PluginStrategyLoader
from src.walle.database import Database
from src.walle.repositories.bar_repository import Bar, BarRepository
from src.walle.repositories.result_repository import ResultRepository

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "real_tape"

STRATEGY_ID = "sma-crossover"
SYMBOL = "BTC/USD"
TIMEFRAME = "1m"
QTY = Decimal("0.001")

#: The paper run these rows belong to (``runs.csv``).
PAPER_RUN_ID = "19aaee92-16a9-4dba-9442-4fddba0fe3fd"
#: ``runs.csv`` ``started_at``. ``RealtimeClock`` ticks on bar boundaries
#: (``src/glados/clock/realtime.py:5,32``), so the session's first possible tick is the next minute.
PAPER_STARTED_AT = datetime(2026, 12, 16, 6, 55, 46, 503_388, tzinfo=UTC)
PAPER_FIRST_TICK = datetime(2026, 12, 16, 6, 56, tzinfo=UTC)

#: The stored tape's ends (``bars_20261216.csv``); the backtest runs to the last bar.
TAPE_FIRST_BAR = datetime(2026, 12, 16, 5, 56, tzinfo=UTC)
TAPE_LAST_BAR = datetime(2026, 12, 16, 11, 36, tzinfo=UTC)

BAR_ROWS = 341
ORDER_ROWS = 14
#: Order rows the clock minted — that is, the strategy's decisions.
STRATEGY_DECISIONS = 13

#: The measured offset between the two runs' decision instants, backtest minus paper.
DECISION_SHIFT = timedelta(minutes=-1)

#: ``outbox`` paging: a 341-tick backtest writes roughly 1 000 events.
EVENT_PAGE = 500


@dataclass(frozen=True)
class Decision:
    """One order the strategy decided to place: on which tick, which way, how much."""

    tick: datetime
    side: str
    qty: Decimal

    def __str__(self) -> str:
        return f"{self.tick:%Y-%m-%d %H:%M} {self.side} {self.qty.normalize()}"


#: Decisions a backtest warmed from the first stored bar adds before the paper run existed.
WARM_UP_EXTRA = (
    Decision(datetime(2026, 12, 16, 6, 46, tzinfo=UTC), "buy", QTY),
    Decision(datetime(2026, 12, 16, 6, 49, tzinfo=UTC), "sell", QTY),
)


# ---------------------------------------------------------------------------------------------
# Reading the artifact
# ---------------------------------------------------------------------------------------------


def _rows(name: str) -> list[dict[str, str]]:
    """Rows of one exported CSV, exactly as exported."""
    with (FIXTURE_DIR / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def tape_bars() -> list[Bar]:
    """The 341 stored bars, as the ``Bar`` rows Greta preloads out of the store."""
    return [
        Bar(
            symbol=row["symbol"],
            timeframe=row["timeframe"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
            open=Decimal(row["open"]),
            high=Decimal(row["high"]),
            low=Decimal(row["low"]),
            close=Decimal(row["close"]),
            volume=Decimal(row["volume"]),
        )
        for row in _rows("bars_20261216.csv")
    ]


def mint_key(run_id: str, tick: datetime, index: int, symbol: str) -> str:
    """The ``client_order_id`` ``StrategyRunner`` mints for an order decided at ``tick``.

    Mirrors ``src/marvin/strategy_runner.py:239-242``. It is never fed to anything — it only answers
    "which tick minted this id", which is what makes it self-pinning: every decision this file
    counts has to be attributed by it, so a change to the runner's seed makes attribution fail
    instead of passing on a stale formula.
    """
    seed = f"weaver:order:{run_id}:{tick.isoformat()}:{index}:{symbol}"
    return str(uuid5(NAMESPACE_URL, seed))


def paper_decisions() -> tuple[list[Decision], list[dict[str, str]]]:
    """Split the exported orders into clock-minted decisions and everything else.

    The minute is not assumed to be the tick: it is accepted as the tick only when the runner's own
    mint formula reproduces the row's ``client_order_id`` from it. ``submitted_at`` sits 34.8-62.0 ms
    past the minute on all 13 (and 43.98 s past it on the 14th), which is the same measurement seen
    from the other side.
    """
    decisions: list[Decision] = []
    other: list[dict[str, str]] = []
    for row in _rows("orders_20261216.csv"):
        submitted = datetime.fromisoformat(row["submitted_at"])
        tick = submitted.replace(second=0, microsecond=0)
        minted = any(
            mint_key(PAPER_RUN_ID, tick, index, row["symbol"]) == row["client_order_id"]
            for index in (0, 1)
        )
        if minted:
            decisions.append(Decision(tick, row["side"], Decimal(row["qty"])))
        else:
            other.append(row)
    return decisions, other


# ---------------------------------------------------------------------------------------------
# Running the backtest on the production path
# ---------------------------------------------------------------------------------------------


async def _all_envelopes(event_log: PostgresEventLog) -> list[Envelope]:
    envelopes: list[Envelope] = []
    offset = 0
    while True:
        page = await event_log.read_from(offset=offset, limit=EVENT_PAGE)
        if not page:
            return envelopes
        envelopes.extend(envelope for _, envelope in page)
        offset = page[-1][0]


async def collect_decisions(
    event_log: PostgresEventLog, run_id: str
) -> tuple[list[Decision], list[datetime]]:
    """The run's own decisions, plus the tick grid it was decided on.

    The grid is the ``as_of`` stamps that run's ``strategy.FetchWindow`` events carry — one per
    clock tick — and every ``strategy.PlaceRequest`` is attributed to a grid entry by
    :func:`mint_key`, never by event ordering.
    """
    mine = [envelope for envelope in await _all_envelopes(event_log) if envelope.run_id == run_id]
    grid = sorted(
        {
            datetime.fromisoformat(envelope.payload["as_of"])
            for envelope in mine
            if envelope.type == "strategy.FetchWindow" and envelope.payload.get("as_of")
        }
    )

    decisions: list[Decision] = []
    unattributed: list[str] = []
    for envelope in mine:
        if envelope.type != "strategy.PlaceRequest":
            continue
        payload = envelope.payload
        symbol = str(payload["symbol"])
        tick = next(
            (
                candidate
                for candidate in grid
                for index in (0, 1)
                if mint_key(run_id, candidate, index, symbol) == payload["client_order_id"]
            ),
            None,
        )
        if tick is None:
            unattributed.append(
                f"{payload['client_order_id']} ({payload['side']} {payload['qty']})"
            )
            continue
        decisions.append(Decision(tick, str(payload["side"]), Decimal(str(payload["qty"]))))

    assert not unattributed, (
        f"{len(unattributed)} PlaceRequest(s) of run {run_id} were minted by no tick on the grid: "
        f"{unattributed}. Either the runner's seed (strategy_runner.py:239-242) changed, or an order "
        "entered the backtest through a path this file does not know about."
    )
    return decisions, grid


async def stored_fills(result_repository: ResultRepository, run_id: str) -> list[dict[str, object]]:
    """The run's simulated fills, read back out of ``backtest_results`` rather than from memory."""
    record = await result_repository.get_by_run_id(run_id)
    assert record is not None, f"run {run_id} persisted no backtest result"
    return list(record.fills or [])


async def run_backtest(
    event_log: PostgresEventLog,
    bar_repository: BarRepository,
    result_repository: ResultRepository,
    start: datetime,
    end: datetime,
) -> tuple[str, list[Decision], list[datetime], list[dict[str, object]]]:
    """A backtest of the real strategy over the stored tape, on the production wiring."""
    loader = PluginStrategyLoader()
    meta = loader.get_meta(STRATEGY_ID)
    assert meta is not None, f"{STRATEGY_ID} was not discovered by the production plugin loader"
    assert meta.class_name == "SMAStrategy", f"{STRATEGY_ID} resolved to {meta.class_name}"

    manager = RunManager(
        event_log=event_log,
        bar_repository=bar_repository,
        strategy_loader=loader,
        result_repository=result_repository,
    )
    # The wiring ``src/glados/app.py:265-272`` installs. A backtest with a real strategy decides
    # nothing without it: ``strategy.FetchWindow`` would have no subscriber, no window would ever
    # answer, and the comparison would quietly compare an empty sequence.
    router = DomainRouter(event_log=event_log, run_manager=manager)
    subscription = await event_log.subscribe_filtered(
        event_types=["strategy.FetchWindow", "strategy.PlaceRequest"],
        callback=router.route,
    )
    try:
        run = await manager.create(
            RunCreate(
                strategy_id=STRATEGY_ID,
                mode=RunMode.BACKTEST,
                config={
                    "symbols": [SYMBOL],
                    "timeframe": TIMEFRAME,
                    # A JSON number, as ``runs.csv`` recorded it; the strategy reads it back as
                    # Decimal("0.001"), so no precision is lost on this value.
                    "qty": float(QTY),
                    "backtest_start": start.isoformat(),
                    "backtest_end": end.isoformat(),
                },
            )
        )
        result = await manager.start(run.id)
        assert result.status is RunStatus.COMPLETED, f"backtest did not complete: {result.error}"
        decisions, grid = await collect_decisions(event_log, run.id)
        fills = await stored_fills(result_repository, run.id)
    finally:
        await event_log.unsubscribe_by_id(subscription)
    return run.id, decisions, grid, fills


async def paper_aligned_backtest(
    event_log: PostgresEventLog,
    bar_repository: BarRepository,
    result_repository: ResultRepository,
) -> tuple[list[Decision], list[datetime], list[dict[str, object]]]:
    """The backtest that shares the paper session's clock window (06:56 through 11:36)."""
    _, decisions, grid, fills = await run_backtest(
        event_log, bar_repository, result_repository, PAPER_FIRST_TICK, TAPE_LAST_BAR
    )
    return decisions, grid, fills


# ---------------------------------------------------------------------------------------------
# Comparing two decision sequences
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Diff:
    """Counts from walking two decision sequences side by side."""

    exact: int
    sides: int
    quantities: int
    offsets: tuple[timedelta, ...]
    first_divergence: str | None

    def line(self) -> str:
        offsets = ", ".join(f"{delta.total_seconds():+.0f}s" for delta in self.offsets) or "none"
        return (
            f"{self.exact}/{self.sides}/{self.quantities} exact-vs-side-vs-quantity matches, "
            f"tick offsets ({offsets}), first divergence: {self.first_divergence}"
        )


def compare(paper: list[Decision], other: list[Decision]) -> Diff:
    """Position-by-position counts. A length mismatch is a divergence, never a truncated pass."""
    exact = sides = quantities = 0
    offsets: set[timedelta] = set()
    first: str | None = None
    for position in range(min(len(paper), len(other))):
        expected, actual = paper[position], other[position]
        sides += expected.side == actual.side
        quantities += expected.qty == actual.qty
        offsets.add(actual.tick - expected.tick)
        if actual == expected:
            exact += 1
        elif first is None:
            fields = [
                name
                for name in ("tick", "side", "qty")
                if getattr(actual, name) != getattr(expected, name)
            ]
            first = f"position {position}: backtest [{actual}] vs paper [{expected}] differ in {', '.join(fields)}"
    if first is None and len(paper) != len(other):
        extra = other[len(paper) :] if len(other) > len(paper) else paper[len(other) :]
        first = f"length: {len(other)} backtest vs {len(paper)} paper, first unmatched {extra[0]}"
    return Diff(
        exact=exact,
        sides=sides,
        quantities=quantities,
        offsets=tuple(sorted(offsets)),
        first_divergence=first,
    )


def render(sequence: list[Decision]) -> str:
    return (
        "\n".join(f"    [{index}] {decision}" for index, decision in enumerate(sequence))
        or "    (empty)"
    )


# ---------------------------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def bar_repository(database: Database) -> BarRepository:
    return BarRepository(database.session_factory)


@pytest_asyncio.fixture
async def event_log(database: Database) -> PostgresEventLog:
    return PostgresEventLog(session_factory=database.session_factory)


@pytest_asyncio.fixture
async def result_repository(database: Database) -> ResultRepository:
    return ResultRepository(database.session_factory)


@pytest_asyncio.fixture
async def seeded_tape(bar_repository: BarRepository, clean_tables: None) -> list[Bar]:
    """The session's 341 bars, in the bar store, in the session's own rows."""
    bars = tape_bars()
    assert len(bars) == BAR_ROWS, f"the fixture lost rows: {len(bars)} != {BAR_ROWS}"
    inserted = await bar_repository.save_bars(bars)
    assert inserted == BAR_ROWS, f"only {inserted} of {BAR_ROWS} bars were inserted"
    return bars


# ---------------------------------------------------------------------------------------------
# The measurement
# ---------------------------------------------------------------------------------------------


@pytest.mark.integration
async def test_the_tape_is_contiguous_so_both_window_rules_see_the_same_bars(
    seeded_tape: list[Bar],
) -> None:
    """Fairness premise for the whole file: no gaps between the two window readers.

    ``market_data_service.load_latest_window`` looks back exactly ``lookback`` timeframes, while
    Greta's backtest window takes the last ``lookback`` bars across the whole cache. Those two
    answers are the same list only while the series is contiguous, so the property is checked here
    rather than assumed by the rest of the file.
    """
    step = timedelta(minutes=1)
    gaps = [
        (left.timestamp, right.timestamp)
        for left, right in zip(seeded_tape, seeded_tape[1:], strict=False)
        if right.timestamp - left.timestamp != step
    ]
    assert seeded_tape[0].timestamp == TAPE_FIRST_BAR, seeded_tape[0].timestamp
    assert seeded_tape[-1].timestamp == TAPE_LAST_BAR, seeded_tape[-1].timestamp
    assert gaps == [], (
        f"{len(gaps)} gap(s) in the tape; the two window rules would not agree: {gaps[:5]}"
    )


@pytest.mark.integration
async def test_the_backtest_replays_every_order_the_paper_run_placed(
    event_log: PostgresEventLog,
    bar_repository: BarRepository,
    result_repository: ResultRepository,
    seeded_tape: list[Bar],
) -> None:
    """Same strategy, same tape, same size: 13 decisions, sides and quantities all equal."""
    paper, unbuilt = paper_decisions()
    assert len(paper) == STRATEGY_DECISIONS, f"expected {STRATEGY_DECISIONS} clock-minted orders"
    assert len(unbuilt) == ORDER_ROWS - STRATEGY_DECISIONS, f"unexpected order rows: {unbuilt}"

    decisions, _, _ = await paper_aligned_backtest(event_log, bar_repository, result_repository)
    diff = compare(paper, decisions)

    assert len(decisions) == len(paper), (
        f"the backtest decided {len(decisions)} orders, the paper run {len(paper)}.\n"
        f"backtest:\n{render(decisions)}\npaper:\n{render(paper)}\n{diff.line()}"
    )
    assert diff.sides == len(paper), (
        f"the two runs disagree on which side to trade. {diff.line()}\n"
        f"backtest:\n{render(decisions)}\npaper:\n{render(paper)}"
    )
    assert diff.quantities == len(paper), f"the two runs disagree on size. {diff.line()}"
    assert all(decision.qty == QTY for decision in decisions), (
        "a decision was not the configured 0.001"
    )


@pytest.mark.integration
async def test_the_backtest_decides_one_bar_earlier_than_the_paper_run_did(
    event_log: PostgresEventLog,
    bar_repository: BarRepository,
    result_repository: ResultRepository,
    seeded_tape: list[Bar],
) -> None:
    """The divergence, pinned with counts. This is what ``decisions == paper`` failed with.

    The first version of this check asserted the two sequences were equal and it failed at position
    0 with every field equal but the tick. That failure is the finding, so it stays asserted instead
    of being smoothed away: **0 of 13** decisions were taken on the same tick, and the gap is one
    uniform bar across the whole sequence.

    **About the log**: the console output of that *first* run was not kept -- it scrolled past before
    anyone thought the failure was the finding. What is posted on the pull request is therefore an
    **after-the-fact negative control**: the same assertion re-inserted into a copy of this committed
    file, run once, the copy deleted. It demonstrates that the equality assertion fails and shows how,
    and it is not a record of the moment the divergence was first seen.

    If a later change closes the gap this test goes red on ``diff.exact``, and the right response is
    to re-measure and replace this file's numbers — not to delete the check.
    """
    paper, _ = paper_decisions()
    decisions, grid, _ = await paper_aligned_backtest(event_log, bar_repository, result_repository)
    diff = compare(paper, decisions)

    # Every paper decision falls inside the backtest's own tick grid, so the divergence is not a
    # grid artifact: the backtest ticked at 07:24 too, and decided nothing there.
    outside = [decision.tick for decision in paper if decision.tick not in set(grid)]
    assert not outside, f"paper ticks the backtest never ticked on: {outside}"

    assert diff.exact == 0, (
        "the two sequences now match tick for tick, so the one-bar divergence this file records is "
        f"gone — re-measure before trusting any number here. {diff.line()}"
    )
    assert diff.offsets == (DECISION_SHIFT,), (
        "the decision instants no longer differ by exactly one bar in one direction. "
        f"{diff.line()}\nbacktest:\n{render(decisions)}\npaper:\n{render(paper)}"
    )
    assert diff.first_divergence is not None and diff.first_divergence.startswith("position 0:"), (
        f"the first divergence moved off position 0: {diff.first_divergence}"
    )
    assert decisions[0] == Decision(datetime(2026, 12, 16, 7, 23, tzinfo=UTC), "buy", QTY), (
        f"the first backtest decision moved: {decisions[0]} (paper's first was {paper[0]})"
    )


@pytest.mark.integration
async def test_the_simulated_fills_land_on_the_minute_the_paper_orders_were_placed(
    event_log: PostgresEventLog,
    bar_repository: BarRepository,
    result_repository: ResultRepository,
    seeded_tape: list[Bar],
) -> None:
    """The positive half of the one-bar shift: the backtest fills where the paper run ordered.

    A market order decided at tick T fills at the next bar's open (``fill_at`` defaults to
    ``"open"``), so the fill minute is the decision minute plus one bar — which is exactly the
    paper run's order minute. That is how the shift disappears one step later in the pipeline.
    Prices are deliberately not compared: a simulated next-bar open is not a venue print, and a
    fill-price difference would say nothing about which orders were decided.
    """
    paper, _ = paper_decisions()
    _, _, fills = await paper_aligned_backtest(event_log, bar_repository, result_repository)
    fill_minutes = [
        Decision(
            datetime.fromisoformat(str(fill["timestamp"])).replace(second=0, microsecond=0),
            str(fill["side"]),
            Decimal(str(fill["qty"])),
        )
        for fill in fills
    ]

    assert len(fill_minutes) == STRATEGY_DECISIONS, (
        f"the backtest produced {len(fill_minutes)} simulated fills, the paper run {STRATEGY_DECISIONS}"
    )
    diff = compare(paper, fill_minutes)
    assert diff.exact == STRATEGY_DECISIONS, (
        "the simulated fill minutes no longer line up with the paper order minutes. "
        f"{diff.line()}\nfills:\n{render(fill_minutes)}\npaper:\n{render(paper)}"
    )


@pytest.mark.integration
async def test_warming_from_the_first_stored_bar_adds_two_decisions_the_paper_run_could_not_make(
    event_log: PostgresEventLog,
    bar_repository: BarRepository,
    result_repository: ResultRepository,
    seeded_tape: list[Bar],
) -> None:
    """Warm-up, the other direction — and it explains nothing away.

    The paper run started cold at 06:55:46 with a store already holding an hour of bars; a backtest
    that starts at the first stored bar (05:56) is warm at the paper run's start but empty at its
    own. Both variants are run so the choice is measured instead of assumed. The warm variant trades
    twice before the paper run existed (06:46 buy, 06:49 sell, net zero), and from the paper run's
    first tick onward it takes the same 13 decisions, one bar ahead, exactly as the cold variant does.
    """
    paper, _ = paper_decisions()
    _, warm_decisions, _, _ = await run_backtest(
        event_log, bar_repository, result_repository, TAPE_FIRST_BAR, TAPE_LAST_BAR
    )

    before = [decision for decision in warm_decisions if decision.tick < PAPER_FIRST_TICK]
    shared = [decision for decision in warm_decisions if decision.tick >= PAPER_FIRST_TICK]

    assert all(decision.tick < PAPER_STARTED_AT for decision in before), (
        f"a warm-up decision landed after the paper run started: {before}"
    )
    assert tuple(before) == WARM_UP_EXTRA, (
        f"the warm-up decisions changed: {before}. They are the only reason the warm variant places "
        "more orders than the paper run."
    )
    net = sum((d.qty if d.side == "buy" else -d.qty for d in before), Decimal(0))
    assert net == Decimal(0), (
        "the warm-up decisions leave a position open, so the shared part is not comparable"
    )
    assert len(shared) == STRATEGY_DECISIONS, (
        f"{len(shared)} shared-region decisions, expected {STRATEGY_DECISIONS}"
    )

    diff = compare(paper, shared)
    assert diff.sides == STRATEGY_DECISIONS and diff.quantities == STRATEGY_DECISIONS, diff.line()
    assert diff.offsets == (DECISION_SHIFT,), (
        f"warm and cold variants no longer agree on the shift: {diff.line()}\n"
        f"warm shared part:\n{render(shared)}\npaper:\n{render(paper)}"
    )


@pytest.mark.integration
async def test_the_closing_order_is_not_a_strategy_decision_and_its_execution_is_not_compared() -> (
    None
):
    """Name the half that cannot be judged; pass by keeping the gap visible, not by closing it.

    Of the 14 exported order rows, 13 are orders the clock minted. The 14th is the closing request
    (``fl-`` = ``_CLOSE_PREFIX``, ``src/veda/veda_service.py:48``): no tick reproduces its
    ``client_order_id``, its ``submitted_at`` sits 43.98 s past a minute boundary instead of on one,
    and it is still ``submitted`` with ``filled_qty = 0`` in our own table. Whether the venue's
    execution came back to our books is therefore **NOT COMPARED** — a backtest holds no account, and
    the paper record of that leg is known to be incomplete (the soak's printout of the same session
    has the venue holding ``0.0019775`` where our fills net to ``0.001``). Scoring it either way
    would be inventing it.
    """
    paper, closing = paper_decisions()
    assert len(paper) == STRATEGY_DECISIONS, (
        f"{len(paper)} clock-minted orders, expected {STRATEGY_DECISIONS}"
    )

    assert len(closing) == 1, f"expected one non-strategy order row, got {len(closing)}: {closing}"
    row = closing[0]
    assert row["client_order_id"].startswith("fl-"), (
        f"unexpected closing row id: {row['client_order_id']}"
    )
    assert row["status"] == "submitted", f"the closing row's status moved: {row['status']}"
    assert Decimal(row["filled_qty"]) == Decimal(0), (
        "the closing order now reports a fill: re-read this test"
    )
    submitted = datetime.fromisoformat(row["submitted_at"])
    assert submitted.microsecond != 0, (
        "a closing request minted on a clean tick — it is no longer a flatten"
    )

    # Counts, and nothing above counts: 13 venue fills for 13 filled orders, never 14.
    #
    # What the bag of prices does NOT say: there is no per-order correspondence here, and there cannot
    # be one from these files. ``fills.order_id`` is a key into ``veda_orders.id`` -- the soak's own
    # export SQL joins on exactly that (``scripts/ci/paper_soak.py:289``) -- and ``id`` is the one column
    # the orders export does not carry. Checked, not assumed: ``fills.order_id`` appears among
    # ``client_order_id`` **0 of 13** times and among ``exchange_order_id`` **0 of 13** times. So a bag
    # equality on prices is a statement about two multisets, not about 13 pairings; which fill belongs to
    # which order stays unopened, and the execution chain remains NOT COMPARED.
    fills = _rows("fills_20261216.csv")
    filled_orders = [order for order in _rows("orders_20261216.csv") if order["status"] == "filled"]
    assert len(fills) == STRATEGY_DECISIONS, (
        f"{len(fills)} venue fills for {STRATEGY_DECISIONS} filled orders"
    )
    assert len(filled_orders) == STRATEGY_DECISIONS, f"{len(filled_orders)} filled order rows"
    assert sorted(Decimal(fill["price"]) for fill in fills) == sorted(
        Decimal(order["filled_avg_price"]) for order in filled_orders
    ), (
        "the two price multisets no longer agree -- a statement about the two bags, still not about "
        "which fill belongs to which order"
    )
