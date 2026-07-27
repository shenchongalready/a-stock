import gzip

from src.services.providers import eastmoney_client_service as client


class _FakeHttpClient:
    def __init__(self, values) -> None:
        self._values = iter(values)

    def get_bytes(self, url, *, headers=None, timeout=None, retries=None):
        result = next(self._values)
        if isinstance(result, Exception):
            raise result
        return result


def test_eastmoney_json_supports_jsonp_and_gzip(monkeypatch) -> None:
    body = gzip.compress(b'callback({"data":{"value":7}})')
    monkeypatch.setattr(client, "get_shared_http_client", lambda: _FakeHttpClient([body]))
    monkeypatch.setattr(client, "raise_if_provider_cooling", lambda provider, scope: None)

    result = client.eastmoney_get_json("https://example.test/data", retries=0)

    assert result == {"data": {"value": 7}}


def test_eastmoney_bytes_retries_transient_failure(monkeypatch) -> None:
    fake_client = _FakeHttpClient([TimeoutError("slow"), b"ok"])
    monkeypatch.setattr(client, "get_shared_http_client", lambda: fake_client)
    monkeypatch.setattr(client, "raise_if_provider_cooling", lambda provider, scope: None)
    monkeypatch.setattr(client, "set_provider_cooldown", lambda *args, **kwargs: None)
    monkeypatch.setattr(client.time, "sleep", lambda seconds: None)

    assert client.eastmoney_get_bytes("https://example.test/file", retries=1) == b"ok"
