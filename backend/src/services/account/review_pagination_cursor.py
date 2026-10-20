from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import date
from typing import Any

from src.config.settings import get_settings


REVIEW_CURSOR_VERSION = 1
_CURSOR_KEY_DOMAIN = b"a-stock/account-review-pagination/cursor-key/v1"
_CURSOR_TOKEN_DOMAIN = b"a-stock/account-review-pagination/cursor-token/v1\x00"
_SIGNATURE_BYTES = hashlib.sha256().digest_size
_SIGNATURE_SEGMENT_LENGTH = 43
_MAX_PAYLOAD_BYTES = 512
_MAX_PAYLOAD_SEGMENT_LENGTH = 684
_MAX_TOKEN_LENGTH = _MAX_PAYLOAD_SEGMENT_LENGTH + 1 + _SIGNATURE_SEGMENT_LENGTH
_BASE64URL_ALPHABET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)
_CURSOR_FIELDS = {
    "version",
    "user_id",
    "account_id",
    "snapshot_max_id",
    "snapshot_total",
    "last_review_date",
    "last_id",
}


def encode_review_cursor(
    *,
    user_id: int,
    account_id: int | None,
    snapshot_max_id: int,
    snapshot_total: int,
    last_review_date: Any,
    last_id: int,
) -> str:
    payload = {
        "version": REVIEW_CURSOR_VERSION,
        "user_id": int(user_id),
        "account_id": int(account_id) if account_id is not None else None,
        "snapshot_max_id": int(snapshot_max_id),
        "snapshot_total": int(snapshot_total),
        "last_review_date": _date_text(last_review_date),
        "last_id": int(last_id),
    }
    payload_bytes = _canonical_payload_bytes(payload)
    payload_segment = _base64url_encode(payload_bytes)
    signature_segment = _base64url_encode(_sign_payload(payload_bytes))
    return f"{payload_segment}.{signature_segment}"


def decode_review_cursor(
    cursor: str,
    *,
    user_id: int,
    account_id: int | None,
) -> dict[str, Any]:
    try:
        if not isinstance(cursor, str):
            raise ValueError
        raw_cursor = cursor
        if not raw_cursor or raw_cursor != raw_cursor.strip() or len(raw_cursor) > _MAX_TOKEN_LENGTH:
            raise ValueError
        segments = raw_cursor.split(".")
        if len(segments) != 2:
            raise ValueError
        payload_segment, signature_segment = segments
        if not payload_segment or len(payload_segment) > _MAX_PAYLOAD_SEGMENT_LENGTH:
            raise ValueError
        if len(signature_segment) != _SIGNATURE_SEGMENT_LENGTH:
            raise ValueError
        payload_bytes = _base64url_decode(payload_segment, max_bytes=_MAX_PAYLOAD_BYTES)
        signature = _base64url_decode(signature_segment, max_bytes=_SIGNATURE_BYTES)
        if len(signature) != _SIGNATURE_BYTES:
            raise ValueError
        expected_signature = _sign_payload(payload_bytes)
        if not hmac.compare_digest(signature, expected_signature):
            raise ValueError

        # Only a verified payload may be parsed or used to build SQL parameters.
        payload = json.loads(payload_bytes.decode("utf-8"))
        if not isinstance(payload, dict) or set(payload) != _CURSOR_FIELDS:
            raise ValueError
        if _canonical_payload_bytes(payload) != payload_bytes:
            raise ValueError
        if type(payload["version"]) is not int or payload["version"] != REVIEW_CURSOR_VERSION:
            raise ValueError
        if type(payload["user_id"]) is not int or payload["user_id"] != int(user_id):
            raise ValueError
        expected_account_id = int(account_id) if account_id is not None else None
        if payload["account_id"] != expected_account_id:
            raise ValueError
        snapshot_max_id = _positive_int(payload["snapshot_max_id"])
        snapshot_total = _positive_int(payload["snapshot_total"])
        last_id = _positive_int(payload["last_id"])
        if last_id > snapshot_max_id:
            raise ValueError
        last_review_date = _date_text(payload["last_review_date"])
    except (TypeError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid review cursor") from exc
    return {
        "version": REVIEW_CURSOR_VERSION,
        "user_id": int(user_id),
        "account_id": expected_account_id,
        "snapshot_max_id": snapshot_max_id,
        "snapshot_total": snapshot_total,
        "last_review_date": last_review_date,
        "last_id": last_id,
    }


def _sign_payload(payload_bytes: bytes) -> bytes:
    secret = get_settings().config_secret_key.encode("utf-8")
    # Production startup already requires CONFIG_SECRET_KEY. Derive a purpose-only
    # key so the application secret is never used directly as a cursor MAC key.
    purpose_key = hmac.new(secret, _CURSOR_KEY_DOMAIN, hashlib.sha256).digest()
    return hmac.new(purpose_key, _CURSOR_TOKEN_DOMAIN + payload_bytes, hashlib.sha256).digest()


def _canonical_payload_bytes(payload: dict[str, Any]) -> bytes:
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > _MAX_PAYLOAD_BYTES:
        raise ValueError
    return encoded


def _base64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _base64url_decode(segment: str, *, max_bytes: int) -> bytes:
    if not segment or any(character not in _BASE64URL_ALPHABET for character in segment):
        raise ValueError
    padding = "=" * (-len(segment) % 4)
    decoded = base64.b64decode(
        (segment + padding).encode("ascii"),
        altchars=b"-_",
        validate=True,
    )
    if len(decoded) > max_bytes or _base64url_encode(decoded) != segment:
        raise ValueError
    return decoded


def _positive_int(value: Any) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError
    return value


def _date_text(value: Any) -> str:
    raw = value.isoformat() if isinstance(value, date) else str(value or "")
    parsed = date.fromisoformat(raw)
    if raw != parsed.isoformat():
        raise ValueError
    return raw
