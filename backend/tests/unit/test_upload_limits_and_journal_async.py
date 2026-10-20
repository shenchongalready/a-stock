from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.api import shadow_routes, trade_journal_routes
from src.config.settings import Settings, _settings_values_from_env
from src.infrastructure.upload_body_limit import _RequestBodyTooLarge
from src.services.account import shadow_account_service, trade_journal_service
from src.utils import upload_limits


pytestmark = pytest.mark.unit


class _JsonRequest:
    headers = {"content-type": "application/json"}

    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    async def body(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


def test_upload_limit_defaults_to_20_mib_and_accepts_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings().upload_max_bytes == 20 * 1024 * 1024
    assert Settings().upload_transport_limit is None
    monkeypatch.setenv("UPLOAD_MAX_BYTES", "12345")
    monkeypatch.setenv("UPLOAD_TRANSPORT_LIMIT", "23456")
    assert _settings_values_from_env()["upload_max_bytes"] == "12345"
    assert _settings_values_from_env()["upload_transport_limit"] == "23456"
    assert Settings(upload_max_bytes=_settings_values_from_env()["upload_max_bytes"]).upload_max_bytes == 12345
    assert Settings(
        upload_transport_limit=_settings_values_from_env()["upload_transport_limit"]
    ).upload_transport_limit == 23456


def test_base64_oversize_is_rejected_before_decode_with_actual_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    encoded = base64.b64encode(b"12345").decode("ascii")

    def forbidden_decode(*_args, **_kwargs):
        raise AssertionError("oversized payload must be rejected before decode")

    monkeypatch.setattr(upload_limits.base64, "b64decode", forbidden_decode)
    with pytest.raises(upload_limits.UploadTooLargeError) as exc_info:
        upload_limits.decode_base64_upload(encoded, limit=4)

    assert exc_info.value.actual_size == 5
    assert exc_info.value.limit == 4
    assert "actual_size=5 bytes" in str(exc_info.value)


@pytest.mark.parametrize("content", [b"1234", b"ok"])
def test_base64_boundary_and_normal_payload_are_not_truncated(content: bytes) -> None:
    encoded = base64.b64encode(content).decode("ascii")

    assert upload_limits.decode_base64_upload(encoded, limit=4) == content


@pytest.mark.parametrize("size", [0, 1, 2, 3, 4, 31, 1024])
def test_base64_size_arithmetic_matches_real_decode_without_encoding_copy(size: int) -> None:
    content = bytes(index % 251 for index in range(size))

    class NoEncodeStr(str):
        def encode(self, *_args, **_kwargs):
            raise AssertionError("size guard must not allocate an encoded copy")

        def translate(self, *_args, **_kwargs):
            raise AssertionError("size guard must not allocate a translated copy")

    plain_encoded = base64.b64encode(content).decode("ascii")
    encoded = NoEncodeStr(plain_encoded)

    assert upload_limits._base64_decoded_size(encoded) == len(base64.b64decode(plain_encoded))


def test_base64_size_whitespace_slow_path_matches_real_decode() -> None:
    encoded = base64.b64encode(b"whitespace-compatible").decode("ascii")
    with_whitespace = f"{encoded[:4]} \n\t{encoded[4:]}"

    assert upload_limits._base64_decoded_size(with_whitespace) == len(
        base64.b64decode(with_whitespace)
    )


def test_trade_journal_rejects_urlencoded_form_before_body_read() -> None:
    class UnsupportedRequest:
        headers = {"content-type": "application/x-www-form-urlencoded"}

        async def body(self) -> bytes:
            raise AssertionError("unsupported form request must not read the body")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            trade_journal_routes.analyze_trade_journal_api(
                UnsupportedRequest(),
                SimpleNamespace(id=7),
            )
        )

    assert exc_info.value.status_code == 400
    assert "application/json" in str(exc_info.value.detail)


def test_trade_journal_wide_handler_does_not_swallow_transport_guard() -> None:
    error = _RequestBodyTooLarge(received_bytes=9, limit=8)

    class GuardedRequest:
        headers = {"content-type": "application/json"}

        async def body(self) -> bytes:
            raise error

    with pytest.raises(_RequestBodyTooLarge) as exc_info:
        asyncio.run(
            trade_journal_routes.analyze_trade_journal_api(
                GuardedRequest(),
                SimpleNamespace(id=7),
            )
        )

    assert exc_info.value is error


def test_both_upload_routes_translate_limit_to_413_with_real_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    too_large = upload_limits.UploadTooLargeError(actual_size=21, limit=20)

    def reject(_encoded: str) -> bytes:
        raise too_large

    monkeypatch.setattr(shadow_routes, "decode_base64_upload", reject)
    with pytest.raises(HTTPException) as shadow_exc:
        shadow_routes.analyze_shadow_account_api(
            shadow_routes.ShadowAccountAnalyzeRequest(
                file_content_base64="ignored",
                file_name="journal.csv",
            ),
            SimpleNamespace(id=7),
        )

    monkeypatch.setattr(trade_journal_routes, "decode_base64_upload", reject)
    with pytest.raises(HTTPException) as journal_exc:
        asyncio.run(
            trade_journal_routes.analyze_trade_journal_api(
                _JsonRequest({"file_content_base64": "ignored", "file_name": "journal.csv"}),
                SimpleNamespace(id=7),
            )
        )

    for exc in (shadow_exc.value, journal_exc.value):
        assert exc.status_code == 413
        assert exc.detail == "uploaded file is too large: actual_size=21 bytes, limit=20 bytes"


@pytest.mark.parametrize(
    "service",
    [trade_journal_service, shadow_account_service],
)
def test_existing_file_path_is_size_checked_before_parser(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    service,
) -> None:
    upload_root = tmp_path / "uploads"
    user_dir = upload_root / "7"
    user_dir.mkdir(parents=True)
    uploaded = user_dir / "journal.csv"
    uploaded.write_bytes(b"12345")
    monkeypatch.setattr(trade_journal_service, "TRADE_JOURNAL_UPLOAD_ROOT", upload_root)
    monkeypatch.setattr(
        service,
        "ensure_upload_path_size",
        lambda path: upload_limits.ensure_upload_path_size(path, limit=4),
    )

    with pytest.raises(upload_limits.UploadTooLargeError) as exc_info:
        service._analysis_payload({"user_id": 7, "file_path": str(uploaded)})

    assert exc_info.value.actual_size == 5


def test_trade_journal_async_save_does_not_block_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_started = threading.Event()

    def slow_save(**_kwargs) -> str:
        write_started.set()
        time.sleep(0.08)
        return "data/import_uploads/trade_journal/7/slow.csv"

    monkeypatch.setattr(trade_journal_routes, "_save_upload", slow_save)

    async def scenario() -> dict[str, object]:
        task = asyncio.create_task(
            trade_journal_routes._request_payload(
                _JsonRequest(
                    {
                        "file_content_base64": base64.b64encode(b"ok").decode("ascii"),
                        "file_name": "journal.csv",
                        "persist_reviews": False,
                    }
                ),
                SimpleNamespace(id=7),
            )
        )
        while not write_started.is_set():
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.01)
        assert task.done() is False
        return await task

    payload = asyncio.run(scenario())

    assert payload["file_path"].endswith("slow.csv")
