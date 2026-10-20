import json
from datetime import date, datetime
from typing import Any


def to_float(value: Any) -> float | None:
    """Convert a scalar to float while treating empty or invalid values as missing."""
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


# --- GFS-R4 _to_float dedup（行为显式族；禁超集统一，每个对应一个 byte 等价簇）---
# 各变体逐字搬自其调用点原 `_to_float`，行为精确保留（差异轴：空值集 / 异常捕获集 /
# 输入类型 / "-" 哨兵）。调用点改为 `from src.utils.coercion import <变体> as _to_float`。
# 行为矩阵：
#   to_float            空(None,"")          except (TypeError,ValueError,OverflowError)
#   to_float_tv         空(None,"")          except (TypeError,ValueError)        ← 簇A
#   to_float_loose      空(None,"")          except Exception                     ← 簇B
#   to_float_loose_dash 空(None,"","-")      except Exception                     ← 簇C
#   to_float_field      str strip;空("","-")  except ValueError                    ← 簇D(provider 字段)

def to_float_tv(value: Any) -> float | None:
    """簇A：空 (None,"") -> None；float()；只捕 (TypeError, ValueError)（不含 OverflowError）。"""
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def to_float_loose(value: Any) -> float | None:
    """簇B：空 (None,"") -> None；float()；except Exception -> None。"""
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def to_float_loose_dash(value: Any) -> float | None:
    """簇C：空 (None,"","-") -> None（"-" 视为缺失）；float()；except Exception -> None。"""
    if value in (None, "", "-"):
        return None
    try:
        return float(value)
    except Exception:
        return None


def to_float_field(value: str) -> float | None:
    """簇D：provider 字符串字段——strip 后空或 "-" -> None；float()；except ValueError -> None。"""
    value = (value or "").strip()
    if not value or value == "-":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)[:10]
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def date_string(value: Any) -> str | None:
    parsed = parse_date(value)
    return parsed.isoformat() if parsed else None


def parse_json(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return fallback
    return fallback
