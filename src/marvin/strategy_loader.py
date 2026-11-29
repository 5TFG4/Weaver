"""
Strategy Loader

Abstract interface and plugin-based implementation for loading strategies.
"""

from __future__ import annotations

import ast
import importlib.util
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from src.marvin.base_strategy import BaseStrategy
from src.marvin.exceptions import (
    CircularDependencyError,
    DependencyError,
    StrategyNotFoundError,
    SymbolDomainViolation,
)
from src.marvin.strategy_meta import StrategyMeta
from src.veda.ingest.canonical import CANONICAL_SYMBOLS

logger = logging.getLogger(__name__)


def apply_symbol_enum(meta_dict: dict, path: Path) -> dict:
    """Put the canonical symbol list into ``symbols.items.enum`` without importing anything.

    The metadata literal stays literal-only — ``ast.literal_eval`` never imports the
    module, and that is what keeps a strategy with a broken import discoverable — so
    the enum has to be injected *after* evaluation (D4-proposal v3, v2-delta row 1).

    Rules, in order:

    * no ``symbols.items`` at all → untouched;
    * no ``enum`` key → the full :data:`CANONICAL_SYMBOLS` is injected (F-17: one
      table for every strategy instead of five hard-coded tickers);
    * a declared subset → **kept exactly as declared, never widened**;
    * ``"enum": []``, a non-list, or anything outside the table → refused with
      :class:`~src.marvin.exceptions.SymbolDomainViolation`: it declares symbols this
      system cannot source, and the refusal is a visible one (see :class:`RejectedStrategy`).
    """
    schema = meta_dict.get("config_schema")
    if not isinstance(schema, dict):
        return meta_dict
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return meta_dict
    symbols = properties.get("symbols")
    if not isinstance(symbols, dict):
        return meta_dict
    items = symbols.get("items")
    if not isinstance(items, dict):
        return meta_dict

    if "enum" not in items:
        widened_items = {**items, "enum": list(CANONICAL_SYMBOLS)}
        widened_symbols = {**symbols, "items": widened_items}
        return {
            **meta_dict,
            "config_schema": {**schema, "properties": {**properties, "symbols": widened_symbols}},
        }

    declared = items["enum"]
    strategy_id = str(meta_dict.get("id", ""))
    if not isinstance(declared, list):
        raise SymbolDomainViolation(
            path,
            strategy_id,
            declared,
            f"symbols.items.enum must be a list, got {declared!r} — declare a non-empty "
            f"subset of the canonical symbols ({', '.join(CANONICAL_SYMBOLS)}) or omit the key",
        )
    if not declared:
        raise SymbolDomainViolation(
            path,
            strategy_id,
            declared,
            'symbols.items.enum is [] — an empty subset is a declared subset, not "missing"',
        )
    outside = [symbol for symbol in declared if symbol not in CANONICAL_SYMBOLS]
    if outside:
        raise SymbolDomainViolation(
            path,
            strategy_id,
            outside,
            f"symbols.items.enum declares {outside} outside the canonical symbols "
            f"({', '.join(CANONICAL_SYMBOLS)})",
        )
    return meta_dict


@dataclass(frozen=True)
class RejectedStrategy:
    """A plugin file the loader refused, with the reason its operator has to act on.

    Kept next to the registry rather than in a log line: a strategy that quietly
    disappears from ``list_available()`` is indistinguishable from one that was never
    written (F-24's shape), and a refused symbol table is the operator's own mistake.
    """

    path: Path
    strategy_id: str
    reason: str


class StrategyLoader(ABC):
    """Abstract strategy loader interface."""

    @abstractmethod
    def load(self, strategy_id: str) -> BaseStrategy:
        """Load a strategy by ID."""
        pass

    def get_meta(self, strategy_id: str) -> StrategyMeta | None:  # noqa: ARG002
        """Get strategy metadata by ID. Returns None if not found."""
        return None


class SimpleStrategyLoader(StrategyLoader):
    """Simple strategy loader from registry (for backwards compatibility)."""

    def __init__(self) -> None:
        self._strategies: dict[str, type[BaseStrategy]] = {}

    def register(self, strategy_id: str, strategy_class: type[BaseStrategy]) -> None:
        """Register a strategy class."""
        self._strategies[strategy_id] = strategy_class

    def load(self, strategy_id: str) -> BaseStrategy:
        """Load a strategy by ID."""
        if strategy_id not in self._strategies:
            available = ", ".join(self._strategies.keys()) or "(none)"
            raise StrategyNotFoundError(f"{strategy_id}. Available: {available}")
        return self._strategies[strategy_id]()


class PluginStrategyLoader(StrategyLoader):
    """
    Auto-discovering strategy loader.

    Scans a plugin directory for strategy files containing STRATEGY_META,
    extracts metadata using AST parsing (without importing), and loads
    strategies on demand with dependency resolution.

    Features:
    - Zero hardcoded imports
    - Lazy loading (import only when load() called)
    - Dependency resolution with cycle detection
    - Delete safety (missing files don't crash system)
    """

    def __init__(self, plugin_dir: Path | None = None) -> None:
        """
        Initialize the plugin loader.

        Args:
            plugin_dir: Directory to scan for strategy plugins.
                       Defaults to src/marvin/strategies/
        """
        if plugin_dir is None:
            plugin_dir = Path(__file__).parent / "strategies"
        self._plugin_dir = plugin_dir
        self._registry: dict[str, StrategyMeta] = {}
        self._loaded: dict[str, type[BaseStrategy]] = {}
        self._rejected: list[RejectedStrategy] = []
        self._scan_plugins()

    def _scan_plugins(self) -> None:
        """Scan plugin directory for strategy metadata (without importing)."""
        if not self._plugin_dir.exists():
            logger.warning(f"Plugin directory does not exist: {self._plugin_dir}")
            return

        for py_file in self._plugin_dir.rglob("*.py"):
            # Skip files starting with underscore
            if py_file.name.startswith("_"):
                continue

            try:
                meta = self._extract_metadata(py_file)
                if meta and meta.id:
                    self._registry[meta.id] = meta
                    logger.debug(f"Discovered strategy: {meta.id} from {py_file.name}")
            except SymbolDomainViolation as e:
                # Deliberately above the generic handler below.  A file that merely
                # fails to parse is skipped with a warning — that is the loader's
                # delete-safety contract — but a refused symbol table is a config
                # error the operator owns, and swallowing it here would present it as
                # "this strategy does not exist".  Recorded, so list_available()'s
                # consumers can see what was refused and why, and logged at error.
                self._rejected.append(
                    RejectedStrategy(path=e.path, strategy_id=e.strategy_id, reason=e.reason)
                )
                logger.error("Rejected strategy %s: %s", e.path, e.reason)
            except Exception as e:
                # Log warning but don't fail - plugin is skipped
                logger.warning(f"Failed to scan {py_file}: {e}")

    def _extract_metadata(self, path: Path) -> StrategyMeta | None:
        """
        Extract STRATEGY_META from file using AST parsing.

        This reads the metadata without importing the module,
        so broken imports don't prevent discovery.
        """
        try:
            source = path.read_text()
            tree = ast.parse(source)
        except SyntaxError as e:
            logger.warning(f"Syntax error in {path}: {e}")
            return None

        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "STRATEGY_META":
                        # Evaluate the dictionary literal, then inject the canonical
                        # symbol enum.  Nothing here imports the strategy module: that
                        # is what keeps a strategy with a broken import discoverable.
                        try:
                            meta_dict = ast.literal_eval(node.value)
                        except (ValueError, TypeError) as e:
                            logger.warning(f"Invalid STRATEGY_META in {path}: {e}")
                            return None
                        if isinstance(meta_dict, dict):
                            return StrategyMeta.from_dict(apply_symbol_enum(meta_dict, path), path)
        return None

    def list_available(self) -> list[StrategyMeta]:
        """List all discovered strategies."""
        return list(self._registry.values())

    def list_rejected(self) -> list[RejectedStrategy]:
        """List the files this scan refused, each with the reason it was refused.

        Read this beside :meth:`list_available`: absence from one without a matching
        entry here is a bug; absence with an entry here is a policy decision.
        """
        return list(self._rejected)

    def get_meta(self, strategy_id: str) -> StrategyMeta | None:
        """Get strategy metadata by ID."""
        return self._registry.get(strategy_id)

    def load(self, strategy_id: str) -> BaseStrategy:
        """
        Load a strategy by ID with dependency resolution.

        Args:
            strategy_id: The strategy ID to load

        Returns:
            Instantiated strategy

        Raises:
            StrategyNotFoundError: If strategy not found
            DependencyError: If a dependency is missing
            CircularDependencyError: If circular dependencies detected
            SymbolDomainViolation: If the strategy was refused during the scan — reported
                with its reason instead of the "not found" that would hide it
        """
        for rejected in self._rejected:
            if rejected.strategy_id == strategy_id:
                raise SymbolDomainViolation(rejected.path, strategy_id, None, rejected.reason)
        return self._load_with_cycle_detection(strategy_id, loading_stack=[])

    def _load_with_cycle_detection(
        self, strategy_id: str, loading_stack: list[str]
    ) -> BaseStrategy:
        """Internal load with cycle detection."""
        if strategy_id not in self._registry:
            raise StrategyNotFoundError(strategy_id)

        # Check for circular dependency
        if strategy_id in loading_stack:
            cycle = loading_stack + [strategy_id]
            raise CircularDependencyError(cycle)

        meta = self._registry[strategy_id]

        # Resolve dependencies first
        loading_stack.append(strategy_id)
        for dep_id in meta.dependencies:
            if dep_id not in self._registry:
                raise DependencyError(strategy_id, dep_id)
            if dep_id not in self._loaded:
                self._load_with_cycle_detection(dep_id, loading_stack)
        loading_stack.pop()

        # Now import and instantiate if not already loaded
        if strategy_id not in self._loaded:
            strategy_class = self._import_strategy(meta)
            self._loaded[strategy_id] = strategy_class

        return self._loaded[strategy_id]()

    def _import_strategy(self, meta: StrategyMeta) -> type[BaseStrategy]:
        """Import strategy class from module file."""
        if meta.module_path is None:
            raise StrategyNotFoundError(meta.id)

        # Load module from file path
        spec = importlib.util.spec_from_file_location(f"strategy_{meta.id}", meta.module_path)
        if spec is None or spec.loader is None:
            raise StrategyNotFoundError(meta.id)

        module: ModuleType = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception as e:
            raise StrategyNotFoundError(
                f"{meta.id}: Failed to import from {meta.module_path}: {e}"
            ) from e

        # Get the strategy class
        strategy_class = getattr(module, meta.class_name, None)
        if strategy_class is None:
            raise StrategyNotFoundError(f"{meta.id} (class {meta.class_name} not found)")

        return strategy_class  # type: ignore[no-any-return]
