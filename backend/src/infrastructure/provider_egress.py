from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit


PROXY_ENV = "ASTOCK_EGRESS_PROXY_URL"


class ProviderEgressError(RuntimeError):
    """Base class for fail-closed provider routing decisions."""

    code = "PROVIDER_EGRESS_ERROR"


class ProviderDisabledError(ProviderEgressError):
    code = "PROVIDER_DISABLED"

    def __init__(self, provider: str) -> None:
        self.provider = provider
        super().__init__(f"provider disabled: {provider}")


class ProviderProxyConfigurationError(ProviderEgressError):
    code = "PROVIDER_PROXY_NOT_CONFIGURED"

    def __init__(self, provider: str) -> None:
        self.provider = provider
        super().__init__(f"provider proxy is not configured: {provider}")


@dataclass(frozen=True)
class ProviderEgressPolicy:
    name: str
    domains: tuple[str, ...]
    egress: str
    enabled: bool = True


# The proxy allow-list is intentionally exact.  Anything not listed here takes
# the direct client, which has trust_env=False and therefore cannot inherit a
# process-wide HTTP(S)_PROXY by accident.
PROVIDER_EGRESS_POLICIES: tuple[ProviderEgressPolicy, ...] = (
    ProviderEgressPolicy("gdelt", ("api.gdeltproject.org",), "direct", enabled=False),
    ProviderEgressPolicy("llm_packy", ("www.packyapi.com",), "proxy"),
    ProviderEgressPolicy("llm_openai", ("api.openai.com",), "proxy", enabled=False),
    ProviderEgressPolicy("polymarket", ("gamma-api.polymarket.com",), "proxy", enabled=False),
    ProviderEgressPolicy("google_news", ("news.google.com",), "proxy"),
    ProviderEgressPolicy(
        "rss_overseas",
        (
            "www.marktechpost.com",
            "www.allaboutcircuits.com",
            "www.therobotreport.com",
            "robohub.org",
            "www.renewableenergyworld.com",
            "www.nasaspaceflight.com",
            "www.bleepingcomputer.com",
            "www.gsmarena.com",
        ),
        "proxy",
    ),
    ProviderEgressPolicy("tushare", ("tt.xiaodefa.cn", "api.tushare.pro"), "direct"),
    ProviderEgressPolicy("llm_deepseek", ("api.deepseek.com",), "direct"),
    ProviderEgressPolicy("llm_dashscope", ("dashscope.aliyuncs.com",), "direct"),
    ProviderEgressPolicy("llm_moonshot", ("api.moonshot.cn",), "direct"),
    ProviderEgressPolicy("llm_siliconflow", ("api.siliconflow.cn",), "direct"),
    ProviderEgressPolicy("eastmoney", ("eastmoney.com", "dfcfw.com"), "direct"),
    ProviderEgressPolicy("ths", ("10jqka.com.cn", "51ifind.com"), "direct"),
    ProviderEgressPolicy("tencent", ("gtimg.cn", "qq.com"), "direct"),
    ProviderEgressPolicy("cninfo", ("cninfo.com.cn",), "direct"),
    ProviderEgressPolicy("sina", ("sina.com.cn", "sina.cn"), "direct"),
    ProviderEgressPolicy("stockstar", ("stockstar.com",), "direct"),
    ProviderEgressPolicy("cls", ("cls.cn",), "direct"),
    ProviderEgressPolicy("notification", ("pushplus.plus", "ftqq.com"), "direct"),
)


UNREGISTERED_DIRECT = ProviderEgressPolicy("unregistered_direct", (), "direct")


def provider_policy(name: str) -> ProviderEgressPolicy:
    for policy in PROVIDER_EGRESS_POLICIES:
        if policy.name == name:
            return policy
    raise KeyError(name)


def policy_for_url(url: str) -> ProviderEgressPolicy:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    for policy in PROVIDER_EGRESS_POLICIES:
        if any(host == domain or host.endswith(f".{domain}") for domain in policy.domains):
            return policy
    return UNREGISTERED_DIRECT


def proxy_url_for(policy: ProviderEgressPolicy) -> str | None:
    if not policy.enabled:
        raise ProviderDisabledError(policy.name)
    if policy.egress == "direct":
        return None
    raw = os.getenv(PROXY_ENV, "").strip()
    parsed = urlsplit(raw)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ProviderProxyConfigurationError(policy.name) from exc
    if (
        parsed.scheme != "http"
        or not parsed.hostname
        or port is None
        or not parsed.username
        or parsed.password is None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ProviderProxyConfigurationError(policy.name)
    return raw


__all__ = [
    "PROVIDER_EGRESS_POLICIES",
    "PROXY_ENV",
    "ProviderDisabledError",
    "ProviderEgressError",
    "ProviderEgressPolicy",
    "ProviderProxyConfigurationError",
    "policy_for_url",
    "provider_policy",
    "proxy_url_for",
]
