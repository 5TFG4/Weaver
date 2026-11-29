"""Loader policy for ``symbols.items.enum`` (D4-proposal v3, v2-delta row 1).

Truth for the symbol list lives in ``src/veda/ingest/canonical.py``; the loader
injects it **after** ``ast.literal_eval`` so discovery never imports the
strategy module.  These tests pin the four injection rules and — the property an
earlier draft would have destroyed — that a strategy whose imports are broken is
still discovered.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from src.marvin.exceptions import StrategyNotFoundError, SymbolDomainViolation
from src.marvin.strategy_loader import PluginStrategyLoader
from src.marvin.strategy_meta import StrategyMeta
from src.veda.ingest.canonical import CANONICAL_SYMBOLS


def write_plugin(
    plugin_dir: Path,
    *,
    strategy_id: str,
    cls: str,
    symbols_schema: str,
    prelude: str = "",
    postlude: str = "",
) -> Path:
    """Write a strategy file whose STRATEGY_META stays a literal (as the loader requires)."""
    plugin_dir.mkdir(parents=True, exist_ok=True)
    path = plugin_dir / f"{strategy_id}.py"
    path.write_text(
        f"""{prelude}
STRATEGY_META = {{
    "id": "{strategy_id}",
    "class": "{cls}",
    "config_schema": {{
        "type": "object",
        "properties": {{
            "symbols": {{"type": "array", "items": {{ "type": "string", {symbols_schema} }}}},
        }},
        "required": ["symbols"],
    }},
}}

from src.marvin.base_strategy import BaseStrategy
{postlude}

class {cls}(BaseStrategy):
    async def on_tick(self, tick):
        return []

    async def on_data(self, data):
        return []
"""
    )
    return path


def loader_for(plugin_dir: Path) -> PluginStrategyLoader:
    return PluginStrategyLoader(plugin_dir=plugin_dir)


class TestEnumInjection:
    def test_missing_enum_gets_the_full_table(self, tmp_path: Path) -> None:
        write_plugin(tmp_path, strategy_id="no-enum", cls="NoEnum", symbols_schema="")

        meta = loader_for(tmp_path).get_meta("no-enum")

        assert isinstance(meta, StrategyMeta)
        enum = meta.config_schema["properties"]["symbols"]["items"]["enum"]
        assert enum == list(CANONICAL_SYMBOLS)

    def test_declared_subset_is_preserved_and_never_widened(self, tmp_path: Path) -> None:
        write_plugin(
            tmp_path,
            strategy_id="subset",
            cls="Subset",
            symbols_schema='"enum": ["ETH/USD", "BTC/USD"]',
        )

        meta = loader_for(tmp_path).get_meta("subset")

        assert meta is not None
        enum = meta.config_schema["properties"]["symbols"]["items"]["enum"]
        assert enum == ["ETH/USD", "BTC/USD"], "declared order must survive untouched"

    def test_empty_enum_is_a_declared_subset_and_is_rejected(self, tmp_path: Path) -> None:
        """ "enum": [] declares "no symbols" — it is not the same as omitting the key."""
        write_plugin(tmp_path, strategy_id="empty", cls="Empty", symbols_schema='"enum": []')

        loader = loader_for(tmp_path)

        assert loader.get_meta("empty") is None
        assert [r.strategy_id for r in loader.list_rejected()] == ["empty"]

    def test_subset_outside_the_table_is_rejected(self, tmp_path: Path) -> None:
        write_plugin(
            tmp_path,
            strategy_id="stocks",
            cls="Stocks",
            symbols_schema='"enum": ["BTC/USD", "SPY"]',
        )

        loader = loader_for(tmp_path)

        assert loader.get_meta("stocks") is None
        assert [r.strategy_id for r in loader.list_rejected()] == ["stocks"]

    def test_non_list_enum_is_rejected(self, tmp_path: Path) -> None:
        write_plugin(
            tmp_path, strategy_id="scalar", cls="Scalar", symbols_schema='"enum": "BTC/USD"'
        )

        loader = loader_for(tmp_path)

        assert loader.get_meta("scalar") is None
        assert [r.strategy_id for r in loader.list_rejected()] == ["scalar"]

    def test_a_rejected_strategy_does_not_take_its_neighbours_down(self, tmp_path: Path) -> None:
        write_plugin(tmp_path, strategy_id="bad", cls="Bad", symbols_schema='"enum": []')
        write_plugin(tmp_path, strategy_id="good", cls="Good", symbols_schema="")

        loader = loader_for(tmp_path)

        assert loader.get_meta("bad") is None
        assert loader.get_meta("good") is not None
        assert [r.strategy_id for r in loader.list_rejected()] == ["bad"]

    def test_strategy_without_a_symbols_property_is_untouched(self, tmp_path: Path) -> None:
        path = tmp_path / "no_symbols.py"
        path.write_text(
            """
STRATEGY_META = {
    "id": "no-symbols",
    "class": "NoSymbols",
    "config_schema": {"type": "object", "properties": {"period": {"type": "integer"}}},
}

from src.marvin.base_strategy import BaseStrategy

class NoSymbols(BaseStrategy):
    async def on_tick(self, tick):
        return []

    async def on_data(self, data):
        return []
"""
        )

        meta = loader_for(tmp_path).get_meta("no-symbols")

        assert meta is not None
        assert "symbols" not in meta.config_schema["properties"]


class TestDiscoveryWithoutImport:
    """The property the AST read exists for: broken imports must not hide a strategy."""

    def test_broken_import_is_still_discovered(self, tmp_path: Path) -> None:
        write_plugin(
            tmp_path,
            strategy_id="broken",
            cls="Broken",
            symbols_schema="",
            prelude="import definitely_not_a_real_module_xyz\n",
        )

        loader = loader_for(tmp_path)
        meta = loader.get_meta("broken")

        assert meta is not None, "a broken import must not remove a strategy from discovery"
        enum = meta.config_schema["properties"]["symbols"]["items"]["enum"]
        assert enum == list(CANONICAL_SYMBOLS)

    def test_broken_import_fails_only_on_load(self, tmp_path: Path) -> None:
        write_plugin(
            tmp_path,
            strategy_id="broken",
            cls="Broken",
            symbols_schema="",
            prelude="import definitely_not_a_real_module_xyz\n",
        )

        loader = loader_for(tmp_path)

        assert loader.get_meta("broken") is not None
        with pytest.raises(StrategyNotFoundError, match="definitely_not_a_real_module_xyz"):
            loader.load("broken")

    def test_literal_metadata_is_never_rebuilt_by_importing(self, tmp_path: Path) -> None:
        """STRATEGY_META must stay a literal; an imported value is not discovery-visible."""
        path = tmp_path / "imported_meta.py"
        path.write_text(
            """
from src.veda.ingest.canonical import CANONICAL_SYMBOLS

STRATEGY_META = {
    "id": "imported-meta",
    "class": "ImportedMeta",
    "config_schema": {
        "type": "object",
        "properties": {
            "symbols": {"type": "array", "items": {"type": "string", "enum": CANONICAL_SYMBOLS}},
        },
    },
}

from src.marvin.base_strategy import BaseStrategy

class ImportedMeta(BaseStrategy):
    async def on_tick(self, tick):
        return []

    async def on_data(self, data):
        return []
"""
        )

        assert loader_for(tmp_path).get_meta("imported-meta") is None


class TestShippedStrategies:
    """The strategies that ship with the repo must stay discoverable under the policy."""

    @pytest.fixture(scope="class")
    def real_loader(self) -> PluginStrategyLoader:
        return PluginStrategyLoader()

    @pytest.mark.parametrize("strategy_id", ["sma-crossover", "sample"])
    def test_discovered(self, real_loader: PluginStrategyLoader, strategy_id: str) -> None:
        assert real_loader.get_meta(strategy_id) is not None

    @pytest.mark.parametrize("strategy_id", ["sma-crossover", "sample"])
    def test_declared_symbols_are_inside_the_table(
        self, real_loader: PluginStrategyLoader, strategy_id: str
    ) -> None:
        meta = real_loader.get_meta(strategy_id)
        assert meta is not None
        enum = meta.config_schema["properties"]["symbols"]["items"]["enum"]
        assert len(enum) >= 3
        assert set(enum) <= set(CANONICAL_SYMBOLS)


class TestRejectionIsVisible:
    """A refusal has to be observable, not just an absent row (F-24's failure shape).

    The scan loop swallows every exception with a warning and moves on, so a
    canonical violation raised there would look exactly like "this strategy does not
    exist" — which is the one thing D4's new gate must not do with its own failures.
    """

    def test_out_of_table_strategy_is_recorded_with_its_reason(self, tmp_path: Path) -> None:
        write_plugin(
            tmp_path,
            strategy_id="stocks",
            cls="Stocks",
            symbols_schema='"enum": ["BTC/USD", "SPY"]',
        )

        loader = loader_for(tmp_path)

        assert [meta.id for meta in loader.list_available()] == []
        rejected = loader.list_rejected()
        assert [(r.strategy_id, r.path.name) for r in rejected] == [("stocks", "stocks.py")]
        assert "SPY" in rejected[0].reason
        assert "canonical" in rejected[0].reason

    def test_rejection_is_logged_at_error_level(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        write_plugin(tmp_path, strategy_id="stocks", cls="Stocks", symbols_schema='"enum": ["SPY"]')

        with caplog.at_level(logging.WARNING, logger="src.marvin.strategy_loader"):
            loader_for(tmp_path)

        messages = [r.getMessage() for r in caplog.records]
        assert any(
            r.levelno >= logging.ERROR and "stocks.py" in r.getMessage() and "SPY" in r.getMessage()
            for r in caplog.records
        )
        assert not any("Failed to scan" in m for m in messages), (
            "the generic skip must not become the channel for a canonical violation"
        )

    def test_loading_a_rejected_strategy_raises_its_reason(self, tmp_path: Path) -> None:
        write_plugin(tmp_path, strategy_id="stocks", cls="Stocks", symbols_schema='"enum": ["SPY"]')

        loader = loader_for(tmp_path)

        with pytest.raises(SymbolDomainViolation, match="SPY"):
            loader.load("stocks")

    def test_only_canonical_violations_are_recorded_as_rejections(self, tmp_path: Path) -> None:
        """Broken files keep the old skip: the record is for refused config, not for any error."""
        (tmp_path / "broken_syntax.py").write_text("STRATEGY_META = { oops\n")
        write_plugin(tmp_path, strategy_id="fine", cls="Fine", symbols_schema="")

        loader = loader_for(tmp_path)

        assert [meta.id for meta in loader.list_available()] == ["fine"]
        assert loader.list_rejected() == []

    def test_a_rejected_strategy_does_not_take_its_neighbours_down(self, tmp_path: Path) -> None:
        write_plugin(tmp_path, strategy_id="bad", cls="Bad", symbols_schema='"enum": []')
        write_plugin(tmp_path, strategy_id="good", cls="Good", symbols_schema="")

        loader = loader_for(tmp_path)

        assert [meta.id for meta in loader.list_available()] == ["good"]
        assert [r.strategy_id for r in loader.list_rejected()] == ["bad"]
