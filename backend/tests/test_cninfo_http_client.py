from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import src.services.providers.cninfo_client_service as service


class _FakeResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def text(self, encoding: str = "utf-8", errors: str = "replace") -> str:
        return self.content.decode(encoding, errors=errors)


def test_cninfo_pdf_download_uses_http_client(tmp_path, monkeypatch):
    calls = []

    class FakeClient:
        @contextmanager
        def stream(self, method, url, *, headers=None, timeout=None, **kwargs) -> Iterator[object]:
            calls.append({
                "method": method,
                "url": url,
                "headers": headers,
                "timeout": timeout,
                "kwargs": kwargs,
            })
            response = type(
                "StreamResponse",
                (),
                {
                    "headers": {},
                    "iter_bytes": lambda _self, _chunk_size: iter([b"%PDF-1.4\ncontent"]),
                    "iter_decoded_transport_bytes": lambda _self: iter([b"%PDF-1.4\ncontent"]),
                },
            )()
            yield response

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FakeClient())
    monkeypatch.setattr(
        service,
        "load_pdf_resource_singleflight",
        lambda _provider, _identity, _stage, producer: producer(),
    )

    saved = service.download_cninfo_pdf(
        "/finalpage/test.pdf",
        announcement_id="abc-123",
        dest_dir=tmp_path,
    )

    assert Path(saved).read_bytes() == b"%PDF-1.4\ncontent"
    assert calls == [
        {
            "method": "GET",
            "url": "http://static.cninfo.com.cn/finalpage/test.pdf",
            "headers": {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "http://www.cninfo.com.cn/new/disclosure",
                "Accept": "application/pdf,*/*",
                "Accept-Encoding": "identity",
            },
            "timeout": 30,
            "kwargs": {},
        }
    ]


def test_cninfo_post_uses_form_body_and_http_client(monkeypatch):
    calls = []

    class FakeClient:
        def request(self, method, url, *, data=None, headers=None, timeout=None, **kwargs):
            calls.append({
                "method": method,
                "url": url,
                "data": data,
                "headers": headers,
                "timeout": timeout,
                "kwargs": kwargs,
            })
            return _FakeResponse(json.dumps({"announcements": []}).encode("utf-8"))

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FakeClient())

    assert service._post_cninfo({"pageNum": "1", "searchkey": "平安"}) == {"announcements": []}
    assert calls == [
        {
            "method": "POST",
            "url": service.URL,
            "data": "pageNum=1&searchkey=%E5%B9%B3%E5%AE%89".encode("utf-8"),
            "headers": {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "http://www.cninfo.com.cn/new/disclosure",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Accept": "application/json,text/plain,*/*",
                "X-Requested-With": "XMLHttpRequest",
            },
            "timeout": 20,
            "kwargs": {},
        }
    ]
