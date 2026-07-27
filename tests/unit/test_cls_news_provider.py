from __future__ import annotations

from datetime import datetime

import pytest

from src.infrastructure.http_client import HttpClientError
from src.services.news.models import DEFAULT_SOURCES, NewsItem


pytestmark = pytest.mark.unit


def test_cls_sign_matches_v340_golden() -> None:
    from src.services.news.cls_provider import build_cls_sign

    params = {
        "appName": "CailianpressWeb",
        "os": "web",
        "sv": "7.7.5",
        "last_time": "",
        "refresh_type": "1",
        "rn": "20",
    }

    assert build_cls_sign(params) == "d89fdd16805945016e0b9cb12e994a46"


def test_cls_fetch_builds_signed_request_and_parses_roll_data(monkeypatch) -> None:
    import src.services.news.cls_provider as cls

    captured: dict = {}

    class Response:
        def json(self):
            return {
                "errno": 0,
                "data": {
                    "roll_data": [
                        {
                            "id": 123,
                            "brief": "【测试】财联社滚动快讯",
                            "content": "财联社滚动快讯正文",
                            "ctime": 1_720_000_000,
                        }
                    ]
                },
            }

    class Client:
        def request(self, method, url, **kwargs):
            captured.update(method=method, url=url, kwargs=kwargs)
            return Response()

    monkeypatch.setattr(cls, "_cls_throttle", lambda: None)
    monkeypatch.setattr(cls, "get_shared_http_client", lambda: Client())

    rows = cls.fetch_cls_roll_news(limit=20)

    assert captured["method"] == "GET"
    assert "v1/roll/get_roll_list?" in captured["url"]
    assert "sign=d89fdd16805945016e0b9cb12e994a46" in captured["url"]
    assert captured["kwargs"]["retries"] == 0
    assert rows == [
        {
            "title": "【测试】财联社滚动快讯",
            "content": "财联社滚动快讯正文",
            "published_at": 1_720_000_000,
            "url": "https://www.cls.cn/detail/123",
        }
    ]


def test_cls_provider_maps_canonical_news_item(monkeypatch) -> None:
    import src.services.news.cls_provider as cls

    monkeypatch.setattr(
        cls,
        "fetch_cls_roll_news",
        lambda **_: [
            {
                "title": "<b>重大快讯</b>",
                "content": "上市公司发布重大合同",
                "published_at": "2026-07-15 10:30:00",
                "url": "https://www.cls.cn/detail/456",
            }
        ],
    )

    item = cls.ClsNewsProvider().fetch(limit=1)[0]

    assert item.title == "重大快讯"
    assert item.source == "cls"
    assert item.news_type == "telegraph"
    assert item.source_type == "global_telegraph"
    assert item.language == "zh" and item.country == "CN"
    assert item.published_at == datetime(2026, 7, 15, 10, 30)
    assert "cls" not in DEFAULT_SOURCES


def test_cls_throttle_obeys_configured_interval(monkeypatch) -> None:
    import src.services.news.cls_provider as cls

    monotonic_values = iter([110.0, 160.0])
    slept: list[float] = []
    cls._cls_last_call[0] = 100.0
    monkeypatch.setenv("CLS_MIN_INTERVAL_SECONDS", "60")
    monkeypatch.setattr(cls.time, "monotonic", lambda: next(monotonic_values))
    monkeypatch.setattr(cls.time, "sleep", lambda value: slept.append(value))

    cls._cls_throttle()

    assert slept == [50.0]
    assert cls._cls_last_call[0] == 160.0


def test_cls_throttle_interval_env_defaults_conservatively(monkeypatch) -> None:
    import src.services.news.cls_provider as cls

    monkeypatch.delenv("CLS_MIN_INTERVAL_SECONDS", raising=False)
    assert cls._cls_min_interval() == 60.0
    monkeypatch.setenv("CLS_MIN_INTERVAL_SECONDS", "15")
    assert cls._cls_min_interval() == 15.0
    monkeypatch.setenv("CLS_MIN_INTERVAL_SECONDS", "invalid")
    assert cls._cls_min_interval() == 60.0


def test_cls_failures_are_typed(monkeypatch) -> None:
    import src.services.news.cls_provider as cls

    class Client:
        def request(self, *_args, **_kwargs):
            raise HttpClientError("upstream timeout")

    monkeypatch.setattr(cls, "_cls_throttle", lambda: None)
    monkeypatch.setattr(cls, "get_shared_http_client", lambda: Client())

    with pytest.raises(cls.ClsNewsError, match="upstream timeout"):
        cls.fetch_cls_roll_news(limit=10)
    with pytest.raises(cls.ClsNewsError, match="errno=1001"):
        cls.parse_cls_roll_payload({"errno": 1001, "msg": "bad sign"}, limit=10)


def test_cls_item_uses_existing_store_dedup_pipeline(monkeypatch) -> None:
    import src.services.news.store as store

    rows_by_hash: dict[str, dict] = {}
    written_sources: list[str] = []

    def fake_upsert(item, *, url_hash, content_hash, write_mode="full"):
        written_sources.append(item.source)
        row = {
            "id": 42,
            "legacy_news_id": None,
            "source": item.source,
            "url": item.url,
            "content_hash": content_hash,
        }
        rows_by_hash[url_hash] = row
        return row

    monkeypatch.setattr(store, "enrich_news_entities", lambda item: item)
    monkeypatch.setattr(store, "_postgres_news_ready", lambda: True)
    monkeypatch.setattr(store, "_postgres_news_by_url_hash", rows_by_hash.get)
    monkeypatch.setattr(store, "_is_recent_exact_title_duplicate", lambda _title: False)
    monkeypatch.setattr(store, "_is_similar_to_existing_postgres", lambda _title: False)
    monkeypatch.setattr(store, "_upsert_postgres_news_item", fake_upsert)
    item = NewsItem(
        title="财联社去重样本",
        summary="同一条快讯",
        content="同一条快讯",
        source="cls",
        url="https://www.cls.cn/detail/789",
        published_at=None,
    )

    first = store.save_news_item(item, process_downstream=False)
    second = store.save_news_item(item, process_downstream=False)

    assert first["inserted"] is True
    assert second["inserted"] is False
    assert second["reason"] == "url_hash_duplicate"
    assert written_sources == ["cls"]


def test_cls_typed_failure_does_not_block_other_news_source(monkeypatch) -> None:
    import src.services.news.cls_provider as cls
    import src.services.news.sync as sync

    class FailingCls:
        def fetch(self, **_kwargs):
            raise cls.ClsNewsError("CLS unavailable")

    class HealthySource:
        def fetch(self, **_kwargs):
            return [
                NewsItem(
                    title="主源仍成功",
                    summary=None,
                    content="ok",
                    source="sina_roll",
                    url="https://example.test/healthy",
                    published_at=None,
                )
            ]

    providers = {"cls": FailingCls(), "sina_roll": HealthySource()}
    monkeypatch.setattr(sync, "_build_provider", providers.get)
    monkeypatch.setattr(sync, "prepare_news_batch_dedup", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(sync, "save_news_item", lambda *_args, **_kwargs: {"inserted": True, "news": {"id": 1}})

    result = sync.sync_news(
        sources=["cls", "sina_roll"],
        process_downstream=False,
        track_batch=False,
    )

    assert result["inserted"] == 1
    assert result["results"][0] == {"source": "cls", "ok": False, "error": "CLS unavailable"}
    assert result["results"][1]["source"] == "sina_roll"
    assert result["results"][1]["ok"] is True


def test_cls_backup_scheduler_is_independent_and_low_frequency(monkeypatch) -> None:
    import src.schedulers.jobs as jobs

    enqueued: dict = {}
    registered = []
    monkeypatch.setattr(jobs, "_is_intraday_window", lambda: True)
    monkeypatch.setattr(jobs, "_scheduler_slot", lambda minutes: f"slot-{minutes}")
    monkeypatch.setattr(jobs, "_enqueue_scheduler_task", lambda **kwargs: enqueued.update(kwargs) or kwargs)
    monkeypatch.setattr(jobs, "register_job", registered.append)

    jobs.job_cls_news_backup_sync({})
    names = jobs.register_default_jobs()

    assert enqueued["task_type"] == "news.incremental_sync"
    assert enqueued["payload"] == {"sources": ["cls"], "limit_per_source": 30, "days": 1}
    assert enqueued["idempotency_key"] == "scheduler:cls_news_backup_sync:slot-30"
    assert enqueued["max_retries"] == 0
    cls_job = next(job for job in registered if job.name == "cls_news_backup_sync")
    assert cls_job.interval_seconds == 30 * 60
    assert cls_job.enabled is True
    assert "cls_news_backup_sync" in names

    monkeypatch.setattr(jobs, "_is_intraday_window", lambda: False)
    assert jobs.job_cls_news_backup_sync({}) == {
        "skipped": True,
        "reason": "outside intraday window",
    }
