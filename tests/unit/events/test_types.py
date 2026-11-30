"""The surviving event vocabulary, and that it cannot drift from the validation set.

S1b/S2's measurement (``scratch/.../S2-event-inventory.md``) found 14 constants declared here and emitted
nowhere in ``src/``; this file was their only "coverage", in the sense that it asserted the names existed.
What is left asserts the names that code actually emits, and that the set used for validation matches
them — the drift check is the part worth keeping.
"""

from src.events.types import (
    ALL_EVENT_TYPES,
    BacktestEvents,
    DataEvents,
    LiveEvents,
    Namespace,
    OrderEvents,
    RunEvents,
    StrategyEvents,
)

SURVIVING_CLASSES = [
    StrategyEvents,
    LiveEvents,
    BacktestEvents,
    DataEvents,
    OrderEvents,
    RunEvents,
]


class TestNamespaces:
    """The namespaces that still have a type behind them."""

    def test_namespace_constants(self) -> None:
        assert Namespace.STRATEGY == "strategy"
        assert Namespace.LIVE == "live"
        assert Namespace.BACKTEST == "backtest"
        assert Namespace.DATA == "data"
        assert Namespace.ORDERS == "orders"
        assert Namespace.RUN == "run"


class TestEventTypes:
    """Every constant here is emitted by a call site in ``src/``; the naming pattern is the contract."""

    def test_strategy_events_follow_naming(self) -> None:
        assert StrategyEvents.FETCH_WINDOW == "strategy.FetchWindow"
        assert StrategyEvents.PLACE_REQUEST == "strategy.PlaceRequest"

    def test_live_events_follow_naming(self) -> None:
        assert LiveEvents.FETCH_WINDOW == "live.FetchWindow"
        assert LiveEvents.PLACE_ORDER == "live.PlaceOrder"

    def test_backtest_events_follow_naming(self) -> None:
        assert BacktestEvents.FETCH_WINDOW == "backtest.FetchWindow"
        assert BacktestEvents.PLACE_ORDER == "backtest.PlaceOrder"

    def test_data_events_follow_naming(self) -> None:
        assert DataEvents.WINDOW_READY == "data.WindowReady"

    def test_order_events_follow_naming(self) -> None:
        assert OrderEvents.CREATED == "orders.Created"
        assert OrderEvents.PLACED == "orders.Placed"
        assert OrderEvents.FILLED == "orders.Filled"
        assert OrderEvents.PARTIALLY_FILLED == "orders.PartiallyFilled"
        assert OrderEvents.CANCELLED == "orders.Cancelled"
        assert OrderEvents.REJECTED == "orders.Rejected"

    def test_run_events_follow_naming(self) -> None:
        assert RunEvents.CREATED == "run.Created"
        assert RunEvents.STARTED == "run.Started"
        assert RunEvents.STOP_REQUESTED == "run.StopRequested"
        assert RunEvents.STOPPED == "run.Stopped"
        assert RunEvents.COMPLETED == "run.Completed"
        assert RunEvents.ERROR == "run.Error"

    def test_all_event_types_is_complete(self) -> None:
        assert StrategyEvents.FETCH_WINDOW in ALL_EVENT_TYPES
        assert OrderEvents.PLACED in ALL_EVENT_TYPES
        assert RunEvents.STARTED in ALL_EVENT_TYPES
        assert RunEvents.STOP_REQUESTED in ALL_EVENT_TYPES

    def test_all_event_types_contains_every_defined_constant(self) -> None:
        """M8-P0 / M-01: prevents drift between the constants and the validation set."""
        missing: list[str] = []
        for cls in SURVIVING_CLASSES:
            for attr in dir(cls):
                if attr.startswith("_"):
                    continue
                value = getattr(cls, attr)
                if isinstance(value, str) and "." in value and value not in ALL_EVENT_TYPES:
                    missing.append(f"{cls.__name__}.{attr} = {value!r}")

        assert missing == [], f"Missing from ALL_EVENT_TYPES: {missing}"

    def test_event_types_are_unique(self) -> None:
        all_types = list(ALL_EVENT_TYPES)
        assert len(all_types) == len(set(all_types))

    def test_event_types_have_namespace_prefix(self) -> None:
        valid_namespaces = {"strategy", "live", "backtest", "data", "orders", "run"}
        for event_type in ALL_EVENT_TYPES:
            assert "." in event_type, f"{event_type} missing namespace prefix"
            namespace = event_type.split(".")[0]
            assert namespace in valid_namespaces, f"Unknown namespace: {namespace}"
