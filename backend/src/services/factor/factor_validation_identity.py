from __future__ import annotations

from hashlib import sha256


CANONICAL_FACTOR_VALIDATION_QUERY_VERSION = "risk_neutralized_excess_v2"
_CANONICAL_FACTOR_CACHE_PREFIX = "canonical_neutralized_v2:"
_FACTOR_CACHE_KEY_MAX_LENGTH = 80


def canonical_factor_validation_cache_key(factor: str) -> str:
    """Return the physical cache identity for public neutralized IC evidence."""

    logical_factor = str(factor or "").strip().lower()
    if not logical_factor:
        raise ValueError("factor is required")
    candidate = f"{_CANONICAL_FACTOR_CACHE_PREFIX}{logical_factor}"
    if len(candidate) <= _FACTOR_CACHE_KEY_MAX_LENGTH:
        return candidate
    digest = sha256(logical_factor.encode("utf-8")).hexdigest()[:12]
    available = _FACTOR_CACHE_KEY_MAX_LENGTH - len(_CANONICAL_FACTOR_CACHE_PREFIX) - len(digest) - 1
    return f"{_CANONICAL_FACTOR_CACHE_PREFIX}{logical_factor[:available]}:{digest}"


__all__ = [
    "CANONICAL_FACTOR_VALIDATION_QUERY_VERSION",
    "canonical_factor_validation_cache_key",
]
