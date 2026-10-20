from __future__ import annotations

import pytest

from src.infrastructure.http_client import HttpClient, ProviderHttpClient
from src.infrastructure.provider_egress import (
    ProviderDisabledError,
    ProviderProxyConfigurationError,
    policy_for_url,
)

pytestmark = pytest.mark.unit


def test_http_client_constructs_direct_transport_without_environment_proxy(monkeypatch):
    import src.infrastructure.http_client as module

    captured = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def close(self):
            return None

    monkeypatch.setattr(module.httpx, "Client", FakeClient)
    monkeypatch.setattr(module, "_install_deadline_network_backends", lambda _client: None)

    HttpClient(trust_env=False)

    assert captured["trust_env"] is False
    assert "proxy" not in captured


def test_proxy_policy_uses_only_astock_proxy_and_direct_never_inherits_env(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://ambient.invalid:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://ambient.invalid:3128")
    monkeypatch.setenv(
        "ASTOCK_EGRESS_PROXY_URL",
        "http://proxy-user:proxy-pass@192.168.9.2:17893",
    )
    client = ProviderHttpClient()

    direct = client._client_for("https://tt.xiaodefa.cn")
    proxied = client._client_for("https://www.packyapi.com/v1/responses")

    assert direct.trust_env is False and direct.proxy_url is None
    assert proxied.trust_env is False
    assert proxied.proxy_url == "http://proxy-user:proxy-pass@192.168.9.2:17893"


def test_proxy_request_uses_the_proxy_bound_client(monkeypatch):
    import src.infrastructure.http_client as module

    constructed = []
    calls = []

    class FakeClient:
        def __init__(self, *, trust_env, proxy_url=None):
            self.trust_env = trust_env
            self.proxy_url = proxy_url
            constructed.append((trust_env, proxy_url))

        def request(self, method, url, **kwargs):
            calls.append((self.proxy_url, method, url, kwargs))
            return object()

        def close(self):
            return None

    monkeypatch.setattr(module, "HttpClient", FakeClient)
    monkeypatch.setenv(
        "ASTOCK_EGRESS_PROXY_URL",
        "http://proxy-user:proxy-pass@192.168.9.2:17893",
    )

    client = module.ProviderHttpClient()
    client.request("GET", "https://news.google.com/rss", retries=0)

    assert constructed == [
        (False, None),
        (False, "http://proxy-user:proxy-pass@192.168.9.2:17893"),
    ]
    assert calls == [
        (
            "http://proxy-user:proxy-pass@192.168.9.2:17893",
            "GET",
            "https://news.google.com/rss",
            {"retries": 0},
        )
    ]


def test_proxy_provider_without_astock_proxy_fails_closed(monkeypatch):
    monkeypatch.delenv("ASTOCK_EGRESS_PROXY_URL", raising=False)

    with pytest.raises(ProviderProxyConfigurationError) as exc_info:
        ProviderHttpClient()._client_for("https://news.google.com/rss")

    assert exc_info.value.code == "PROVIDER_PROXY_NOT_CONFIGURED"
    assert "news.google.com" not in str(exc_info.value)


def test_disabled_provider_fails_before_transport(monkeypatch):
    monkeypatch.setenv(
        "ASTOCK_EGRESS_PROXY_URL",
        "http://proxy-user:proxy-pass@192.168.9.2:17893",
    )

    with pytest.raises(ProviderDisabledError) as exc_info:
        ProviderHttpClient()._client_for("https://api.gdeltproject.org/api/v2/doc/doc")

    assert exc_info.value.code == "PROVIDER_DISABLED"
    assert policy_for_url("https://api.gdeltproject.org").enabled is False


def test_gdelt_disabled_path_is_recorded_as_typed_skip():
    from src.services.news.sync import sync_news

    result = sync_news(sources=["gdelt"], track_batch=False)

    assert result["results"] == [
        {
            "source": "gdelt",
            "ok": False,
            "status": "DISABLED",
            "code": "PROVIDER_DISABLED",
            "skipped": 1,
            "error": "provider disabled: gdelt",
        }
    ]
    assert result["skipped"] == 1


def test_gdelt_health_probe_is_disabled_without_transport(monkeypatch):
    from src.services.data_sync import data_source_health_service
    from src.services.providers import gdelt_client_service

    monkeypatch.setattr(
        gdelt_client_service,
        "fetch_gdelt_health_sample",
        lambda: pytest.fail("disabled provider must not perform transport"),
    )

    assert data_source_health_service._ping_gdelt() == {
        "status": "DISABLED",
        "error_message": "provider disabled: gdelt",
    }


@pytest.mark.parametrize(
    ("url", "policy", "egress", "enabled"),
    [
        ("https://www.packyapi.com/v1", "llm_packy", "proxy", True),
        ("https://news.google.com/rss", "google_news", "proxy", True),
        ("https://www.marktechpost.com/feed/", "rss_overseas", "proxy", True),
        ("https://api.openai.com/v1", "llm_openai", "proxy", False),
        ("https://gamma-api.polymarket.com/markets", "polymarket", "proxy", False),
        ("https://api.deepseek.com/v1", "llm_deepseek", "direct", True),
        ("https://push2.eastmoney.com/api", "eastmoney", "direct", True),
        ("https://qt.gtimg.cn/q=sh600000", "tencent", "direct", True),
    ],
)
def test_provider_registry_resolves_audited_domains(url, policy, egress, enabled):
    resolved = policy_for_url(url)
    assert (resolved.name, resolved.egress, resolved.enabled) == (policy, egress, enabled)
