from __future__ import annotations

import ast
import importlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.quant.factors.base import FUNCTIONS


PANEL_NAMES = {
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "vwap",
    "returns",
    "turnover_rate",
    "pe_ttm",
    "pb",
    "ps_ttm",
    "benchmark_close",
}
ALLOWED_NAMES = PANEL_NAMES | set(FUNCTIONS)
ZOO_ROOT = Path(__file__).with_name("zoo")
VIBE_TRADING_COMMIT = "c2195b2fb479a9292d2291886045a1f1fc9d4927"


@dataclass(frozen=True)
class FactorDefinition:
    id: str
    nickname: str
    zoo: str
    formula: str
    theme: tuple[str, ...]
    columns_required: tuple[str, ...]
    extras_required: tuple[str, ...]
    requires_sector: bool
    universe: tuple[str, ...]
    frequency: tuple[str, ...]
    decay_horizon: int
    min_warmup_bars: int
    guard_status: str
    license: str
    citation: str
    module_path: str

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        for key in ("theme", "columns_required", "extras_required", "universe", "frequency"):
            out[key] = list(out[key])
        out.pop("module_path", None)
        return out


class FactorRegistryError(ValueError):
    pass


def validate_formula(formula: str) -> None:
    """Validate legacy raw-expression strings without using them for execution."""
    try:
        tree = ast.parse(formula, mode="eval")
    except SyntaxError as exc:
        raise FactorRegistryError(f"invalid factor formula: {exc}") from exc
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Lambda, ast.ListComp, ast.DictComp, ast.GeneratorExp, ast.Subscript)):
            raise FactorRegistryError(f"unsupported expression node: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id not in ALLOWED_NAMES:
            raise FactorRegistryError(f"unknown factor symbol: {node.id}")
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                if node.func.attr == "shift" and node.args and _negative_or_zero_constant(node.args[0]):
                    raise FactorRegistryError("shift(-n) is rejected by lookahead guard")
                raise FactorRegistryError(f"method access is not allowed in factor formulas: {node.func.attr}")
            if not isinstance(node.func, ast.Name):
                raise FactorRegistryError("only registered function calls are allowed")
            name = node.func.id
            if name not in FUNCTIONS:
                raise FactorRegistryError(f"unregistered factor function: {name}")
            if name in {"delta", "delay", "ts_delta"} and len(node.args) >= 2 and _negative_or_zero_constant(node.args[1]):
                raise FactorRegistryError("delta/delay lag must be >= 1")


def list_factors(*, zoo: str | None = None, guard_status: str | None = None) -> list[FactorDefinition]:
    rows = list(_REGISTRY.values())
    if zoo:
        rows = [row for row in rows if row.zoo == zoo]
    if guard_status:
        rows = [row for row in rows if row.guard_status == guard_status]
    return sorted(rows, key=lambda item: item.id)


def get_factor(factor_id: str) -> FactorDefinition:
    key = str(factor_id or "").strip().lower()
    if key not in _REGISTRY:
        raise FactorRegistryError(f"unknown factor: {factor_id}")
    return _REGISTRY[key]


def evaluate_factor(definition: FactorDefinition, panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
    canonical = _REGISTRY.get(str(definition.id).lower())
    if canonical is not definition:
        raise FactorRegistryError("factor definition must be loaded from registry")
    module = importlib.import_module(definition.module_path)
    compute = getattr(module, "compute", None)
    if not callable(compute):
        raise FactorRegistryError(f"factor {definition.id} does not define compute(panel)")
    result = compute(panel)
    if not isinstance(result, pd.DataFrame):
        raise FactorRegistryError(f"factor {definition.id} did not return a DataFrame")
    if _has_infinite(result):
        raise FactorRegistryError(f"factor {definition.id} returned infinite values")
    return result


class Registry:
    """Compatibility wrapper around the module-level registry."""

    def list(self) -> list[FactorDefinition]:
        return list_factors()

    def get(self, factor_id: str) -> FactorDefinition:
        return get_factor(factor_id)

    def compute(self, factor_id: str, panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
        return evaluate_factor(get_factor(factor_id), panel)


def _negative_or_zero_constant(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value <= 0
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        return True
    return False


def _build_registry() -> dict[str, FactorDefinition]:
    registry: dict[str, FactorDefinition] = {}
    for path in sorted(ZOO_ROOT.glob("*/*.py")):
        if path.name == "__init__.py":
            continue
        definition = _definition_from_module_path(path)
        key = definition.id.lower()
        if key in registry:
            raise FactorRegistryError(f"duplicate factor id: {definition.id}")
        registry[key] = definition
    return registry


def _definition_from_module_path(path: Path) -> FactorDefinition:
    meta = _read_alpha_meta(path)
    factor_id = str(meta.get("id") or "").strip().lower()
    if not factor_id:
        raise FactorRegistryError(f"{path} missing __alpha_meta__ id")
    zoo = path.parent.name
    module_path = f"src.quant.factors.zoo.{zoo}.{path.stem}"
    license_name, citation = _source_attribution(zoo)
    return FactorDefinition(
        id=factor_id,
        nickname=str(meta.get("nickname") or factor_id),
        zoo=zoo,
        formula=str(meta.get("formula_latex") or ""),
        theme=tuple(str(item) for item in meta.get("theme", ())),
        columns_required=tuple(str(item) for item in meta.get("columns_required", ())),
        extras_required=tuple(str(item) for item in meta.get("extras_required", ())),
        requires_sector=bool(meta.get("requires_sector", False)),
        universe=tuple(str(item) for item in meta.get("universe", ())),
        frequency=tuple(str(item) for item in meta.get("frequency", ())),
        decay_horizon=int(meta.get("decay_horizon") or 0),
        min_warmup_bars=int(meta.get("min_warmup_bars") or 1),
        guard_status="pass",
        license=license_name,
        citation=citation,
        module_path=module_path,
    )


def _read_alpha_meta(path: Path) -> dict[str, Any]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [target.id for target in node.targets if isinstance(target, ast.Name)]
            if "__alpha_meta__" in names:
                value = ast.literal_eval(node.value)
                if not isinstance(value, dict):
                    raise FactorRegistryError(f"{path} __alpha_meta__ must be a dict")
                return value
    raise FactorRegistryError(f"{path} missing __alpha_meta__")


def _source_attribution(zoo: str) -> tuple[str, str]:
    if zoo == "qlib158":
        return (
            "Apache-2.0",
            "microsoft/qlib Alpha158 d5379c520f66a39953bad76234a7019a72796fd0, vendored via HKUDS/Vibe-Trading "
            f"{VIBE_TRADING_COMMIT}",
        )
    return ("MIT", f"HKUDS/Vibe-Trading {VIBE_TRADING_COMMIT}")


def _has_infinite(frame: pd.DataFrame) -> bool:
    if frame.empty:
        return False
    values = frame.to_numpy(dtype=np.float64, na_value=np.nan)
    return bool(np.isinf(values).any())


_REGISTRY = _build_registry()
