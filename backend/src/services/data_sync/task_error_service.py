"""Central public-error boundary for asynchronous task failures.

Full exception details belong in internal logs.  ``task_runs.error_summary`` is
user-visible and therefore only receives fixed messages produced here.
"""
from __future__ import annotations

import logging
import re
import secrets
from typing import Any, Final


TASK_ERROR_REFERENCE_PREFIX: Final = "TASK-ERR-"
_REFERENCE_RE: Final = re.compile(r"\bTASK-ERR-[A-F0-9]{32}\b")
_MAX_UNTRUSTED_SUMMARY_LENGTH: Final = 512
_MAX_PUBLIC_RESULT_DEPTH: Final = 32
TASK_RESULT_REDACTED_VALUE: Final = "[redacted]"

_SYSTEM_ERROR_MESSAGES: Final[dict[str, str]] = {
    "DISPATCH_FAILED": "Task dispatch failed. Please retry later.",
    "TASK_DEADLINE_EXCEEDED": "Task exceeded its execution deadline.",
    "UNKNOWN_TASK_TYPE": "The requested task type is not supported.",
}

# Only these exception classes may enter the user-input allowlist.  A matching
# exact/prefix rule always emits its fixed replacement; no original value is
# interpolated into the public summary.
_USER_INPUT_ERROR_CODES: Final = frozenset({"FileNotFoundError", "LookupError", "ValueError"})
_USER_INPUT_EXACT_MESSAGES: Final[dict[str, str]] = {
    "account_id is required when persist_reviews is true": (
        "An account is required when saving trade journal reviews."
    ),
    "file_path is required": "A trade journal upload is required.",
    "file_path must point to the authenticated user's trade journal upload directory": (
        "The uploaded trade journal is outside the permitted account directory."
    ),
    "import batch has no valid parsed trade rows": "The selected import contains no valid trade rows.",
    "import batch not found": "The selected import is unavailable.",
    "import_batch_id or file_path is required": "A trade import or trade journal upload is required.",
    "invalid base64 upload": "The uploaded file could not be decoded.",
    "no trade journal rows after filter": "No trade journal rows matched the requested filter.",
    "no valid trade journal rows for shadow account analysis": (
        "The uploaded trade journal contains no rows usable for shadow analysis."
    ),
    "no valid trade journal rows parsed": "The uploaded trade journal contains no valid rows.",
    "start_date and end_date are required": "Both start and end dates are required.",
    "ts_code is required": "A stock code is required for this task.",
    "unsupported analysis_type: expected full/profile/behavior": (
        "The requested trade journal analysis type is not supported."
    ),
    "unsupported file extension: expected .csv/.xlsx/.xls": (
        "The uploaded file type is not supported; use CSV or Excel."
    ),
    "user_id is required": "User context is required for this task.",
}
_USER_INPUT_PREFIX_MESSAGES: Final[tuple[tuple[str, str], ...]] = (
    ("invalid as_of date:", "The task contains an invalid as-of date."),
    ("invalid date:", "The task contains an invalid date."),
    ("trade journal file not found:", "The uploaded trade journal is unavailable; upload it again."),
    ("uploaded file is too large:", "The uploaded file exceeds the size limit."),
    ("unsupported data history dataset:", "The requested data-history dataset is not supported."),
    ("unsupported data quality dataset:", "The requested data-quality dataset is not supported."),
    ("unsupported Timescale export table:", "The requested export dataset is not supported."),
)
_USER_INPUT_CANONICAL_MESSAGES: Final[frozenset[str]] = frozenset(
    (*_USER_INPUT_EXACT_MESSAGES.values(), *(replacement for _, replacement in _USER_INPUT_PREFIX_MESSAGES))
)
_REFERENCE_SEPARATOR: Final = " Reference: "

_SENSITIVE_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"Traceback \(most recent call last\):", re.IGNORECASE),
    re.compile(r"\bFile\s+[\"'][^\"']+[\"']\s*,\s*line\s+\d+", re.IGNORECASE),
    re.compile(r"(?<![\w:])/(?:Users|Volumes|home|tmp|private|var|etc|opt|srv|mnt)(?:/|\b)"),
    re.compile(r"\b[A-Za-z]:\\"),
    re.compile(r"\\\\[^\\\s]+\\[^\\\s]+"),
    re.compile(r"\b(?:postgres(?:ql)?|redis|rediss|minio|mysql|mongodb(?:\+srv)?)://", re.IGNORECASE),
    re.compile(
        r"\b(?:SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|"
        r"DROP\s+TABLE|ALTER\s+TABLE|CREATE\s+TABLE|TRUNCATE\s+TABLE)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(?:password|passwd|token|secret|api[_-]?key|access[_-]?key|private[_-]?key)\b\s*[:=]",
        re.IGNORECASE,
    ),
)

_SENSITIVE_RESULT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "error",
        "errors",
        "error_message",
        "error_summary",
        "exception",
        "exceptions",
        "exception_message",
        "traceback",
        "stack",
        "stack_trace",
        "stacktrace",
        "path",
        "paths",
        "file_path",
        "filepath",
        "source_path",
        "target_path",
        "dsn",
        "database_dsn",
        "sql",
        "sql_text",
        "sql_query",
        "query_sql",
        "query",
        "statement",
        "stack_frames",
        "password",
        "passwd",
        "token",
        "secret",
        "api_key",
        "apikey",
        "access_key",
        "private_key",
    }
)
_SENSITIVE_RESULT_KEY_SUFFIXES: Final[tuple[str, ...]] = (
    "_path",
    "_dsn",
    "_password",
    "_passwd",
    "_token",
    "_secret",
    "_api_key",
    "_access_key",
    "_private_key",
)


class _TrustedTaskErrorReferenceCarrier:
    """Internal marker for exceptions whose correlation id is not user text."""

    @property
    def task_error_reference_id(self) -> str | None:
        return None


def new_task_error_reference() -> str:
    """Return a non-sequential 128-bit public/internal correlation id."""

    return f"{TASK_ERROR_REFERENCE_PREFIX}{secrets.token_hex(16).upper()}"


def sanitize_task_error_summary(
    error_code: str,
    error_summary: str | None,
    *,
    reference_id: str | None = None,
) -> str:
    """Map untrusted task errors to a safe, single-line public summary.

    Unknown text is never passed through, even when it is short and does not
    match a sensitive-data pattern.  The explicit detectors below are a final
    regression fence for the known leak classes, while the default-deny return
    protects future exception shapes.
    """

    code = str(error_code or "").strip()
    raw = str(error_summary or "")
    existing_reference = _reference_from(raw)

    system_message = _SYSTEM_ERROR_MESSAGES.get(code)
    if system_message is not None:
        return system_message

    known_user_message = _known_user_input_message(code, raw, reference_id=reference_id)
    if known_user_message is not None:
        return known_user_message

    # Evaluate every explicit fence before the default-deny fallback.  Both
    # branches intentionally return the same generic shape: no raw substring
    # is ever considered safe merely because it missed the current regex set.
    unsafe = len(raw) > _MAX_UNTRUSTED_SUMMARY_LENGTH or _contains_sensitive_content(raw)
    resolved_reference = _validated_reference(reference_id) or existing_reference or new_task_error_reference()
    if code == "RETRY_DISPATCH_FAILED":
        return f"Task retry dispatch failed. Reference: {resolved_reference}"
    if unsafe:
        return f"Task failed unexpectedly. Reference: {resolved_reference}"
    return f"Task failed unexpectedly. Reference: {resolved_reference}"


def capture_task_exception(
    logger: logging.Logger,
    exception: BaseException,
    *,
    task_id: int,
    task_type: str,
    phase: str,
    error_code: str | None = None,
) -> str:
    """Log a full active exception and return only its safe public summary."""

    reference_id = _trusted_exception_reference(exception) or new_task_error_reference()
    logger.exception(
        "task exception task_id=%s task_type=%s phase=%s reference_id=%s",
        int(task_id),
        str(task_type),
        str(phase),
        reference_id,
    )
    return sanitize_task_error_summary(
        error_code or type(exception).__name__,
        str(exception),
        reference_id=reference_id,
    )


def sanitize_task_result_for_public(result: Any) -> Any:
    """Return a non-mutating, bounded public copy of a failed task result."""

    return _sanitize_task_result_value(result, depth=0)


def _reference_from(value: str) -> str | None:
    match = _REFERENCE_RE.search(value)
    return match.group(0) if match is not None else None


def _validated_reference(value: str | None) -> str | None:
    normalized = str(value or "")
    return normalized if _REFERENCE_RE.fullmatch(normalized) is not None else None


def _trusted_exception_reference(exception: BaseException) -> str | None:
    if not isinstance(exception, _TrustedTaskErrorReferenceCarrier):
        return None
    return _validated_reference(exception.task_error_reference_id)


def _known_user_input_message(
    error_code: str,
    raw: str,
    *,
    reference_id: str | None,
) -> str | None:
    if error_code not in _USER_INPUT_ERROR_CODES:
        return None
    canonical = _validated_canonical_user_message(raw)
    if canonical is not None:
        canonical_message = canonical.partition(_REFERENCE_SEPARATOR)[0]
        valid_reference = _validated_reference(reference_id)
        if valid_reference is not None:
            return f"{canonical_message}{_REFERENCE_SEPARATOR}{valid_reference}"
        return canonical
    exact = _USER_INPUT_EXACT_MESSAGES.get(raw)
    if exact is not None:
        return _with_valid_reference(exact, reference_id)
    for prefix, replacement in _USER_INPUT_PREFIX_MESSAGES:
        if raw.startswith(prefix):
            return _with_valid_reference(replacement, reference_id)
    return None


def _validated_canonical_user_message(value: str) -> str | None:
    message, separator, reference = value.partition(_REFERENCE_SEPARATOR)
    if message not in _USER_INPUT_CANONICAL_MESSAGES:
        return None
    if not separator:
        return message
    valid_reference = _validated_reference(reference)
    if valid_reference is None:
        return None
    return f"{message}{_REFERENCE_SEPARATOR}{valid_reference}"


def _with_valid_reference(message: str, reference_id: str | None) -> str:
    valid_reference = _validated_reference(reference_id)
    if valid_reference is None:
        return message
    return f"{message}{_REFERENCE_SEPARATOR}{valid_reference}"


def _contains_sensitive_content(value: str) -> bool:
    if "\n" in value or "\r" in value:
        return True
    return any(pattern.search(value) is not None for pattern in _SENSITIVE_PATTERNS)


def _sanitize_task_result_value(value: Any, *, depth: int, sensitive_context: bool = False) -> Any:
    if depth >= _MAX_PUBLIC_RESULT_DEPTH:
        return TASK_RESULT_REDACTED_VALUE
    if isinstance(value, dict):
        return {
            key: _sanitize_task_result_value(
                item,
                depth=depth + 1,
                sensitive_context=sensitive_context or _is_sensitive_result_key(key),
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _sanitize_task_result_value(item, depth=depth + 1, sensitive_context=sensitive_context)
            for item in value
        ]
    if sensitive_context:
        return value if value is None or value == "" else TASK_RESULT_REDACTED_VALUE
    if isinstance(value, str) and _contains_sensitive_content(value):
        return TASK_RESULT_REDACTED_VALUE
    return value


def _is_sensitive_result_key(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    camel_split = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", value.strip())
    camel_split = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", camel_split)
    normalized = re.sub(r"[^a-z0-9]+", "_", camel_split.lower()).strip("_")
    return normalized in _SENSITIVE_RESULT_KEYS or normalized.endswith(_SENSITIVE_RESULT_KEY_SUFFIXES)
