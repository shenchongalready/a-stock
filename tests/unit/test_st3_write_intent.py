"""ST-3 案 B(2026-07-10 裁定):①tsvector 唯一真相金标 ②lifecycle 两态合一等价
③C-2/evidence「不 bump updated_at」不变式钉死 ④两表 UPDATE 白名单闭集+意图注释齐备。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── ①:tsvector 金标(权重序 A/B/C/D + 列集·漂移即红) ───────────────

def test_search_vector_expr_golden():
    from src.services.news.search_vector_sql import search_vector_expr

    golden_bare = (
        "setweight(to_tsvector('simple', COALESCE(title, '')), 'A') ||\n"
        "            setweight(to_tsvector('simple', COALESCE(summary, '')), 'B') ||\n"
        "            setweight(to_tsvector('simple', COALESCE(content, '')), 'C') ||\n"
        "            setweight(to_tsvector('simple', COALESCE(source, '')), 'D') ||\n"
        "            setweight(to_tsvector('simple', COALESCE(news_type, '')), 'D')"
    )
    assert search_vector_expr() == golden_bare  # byte-equal 金标
    assert search_vector_expr("a") == golden_bare.replace("COALESCE(", "COALESCE(a.")


def test_three_sites_use_shared_expr_no_local_copies():
    sites = ("src/services/news/news_pg_writer_service.py",
             "src/services/news/news_postprocess_service.py",
             "src/services/news/news_search_service.py")
    for rel in sites:
        t = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "search_vector_expr(" in t, rel
        assert "setweight" not in t, f"{rel} 本地复制 setweight 复活"
    # 全库唯一 setweight 落点 = 共享模块
    hits = [str(p.relative_to(_REPO_ROOT)) for p in (_REPO_ROOT / "src").rglob("*.py")
            if "setweight" in p.read_text(encoding="utf-8", errors="replace")]
    assert hits == ["src/services/news/search_vector_sql.py"], hits


# ─────────────── ②:lifecycle 两态合一等价 ───────────────

class _FakeSession:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def execute(self, sql, params=None):
        self.calls.append((str(sql), params or {}))
        fake = self

        class _R:
            def mappings(self):
                return self

            def one_or_none(self):
                return {"id": 11, "source_status": "X"} if len(fake.calls) == 1 else None

        return _R()


def _run_lifecycle(monkeypatch, fn_name):
    from contextlib import contextmanager

    import src.services.news.news_lifecycle_service as nl
    import src.services.event_query.graph_lifecycle as graph_lifecycle

    s = _FakeSession()

    @contextmanager
    def fake_scope():
        yield s

    monkeypatch.setattr(nl, "session_scope", fake_scope)
    monkeypatch.setattr(
        graph_lifecycle,
        "detach_news_source_and_cleanup_orphans",
        lambda *args, **kwargs: {"events": 0, "links": 0, "entities": 0, "impacts": 0},
    )
    out = getattr(nl, fn_name)(11, reason="r")
    return s, out


def test_lifecycle_two_states_equivalent(monkeypatch):
    s, out = _run_lifecycle(monkeypatch, "mark_postgres_news_source_unavailable")
    main_sql, main_params = s.calls[0]
    assert "unavailable_at = now()" in main_sql and "updated_at = now()" in main_sql
    assert main_params["source_status"] == "SOURCE_UNAVAILABLE"
    links_sql, links_params = s.calls[1]
    assert "UPDATE news_source_links" in links_sql and links_params["source_status"] == "SOURCE_UNAVAILABLE"
    assert out["governance_reason"] == "r"

    s2, _ = _run_lifecycle(monkeypatch, "retract_postgres_news")
    sql2, p2 = s2.calls[0]
    assert "retracted_at = now()" in sql2 and p2["source_status"] == "RETRACTED"


def test_lifecycle_illegal_status_closed_set():
    import src.services.news.news_lifecycle_service as nl

    with pytest.raises(KeyError):
        nl._mark_source_status(1, source_status="MADE_UP", reason=None)  # 列名白名单闭集


# ─────────────── ③:C-0f 时钟不变式(不 bump)钉死 ───────────────

def test_c2_writeback_and_evidence_never_bump_updated_at():
    # 抹平此不变式 = C-2 周度回写重置归档时钟 → PROPOSED 永不归档(读码维已核「符合」·此测防回归)
    for rel in ("src/services/mapping_validation_service.py", "src/services/ops/mapping_evidence_service.py"):
        t = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "updated_at = now()" not in t, f"{rel} 出现 updated_at bump——C-0f 归档时钟被扰"
        assert "不 bump updated_at" in t  # 意图注释在位


# ─────────────── ④:两表 UPDATE 白名单闭集 + 意图注释齐备 ───────────────

_WHITELIST = {
    "UPDATE news_articles": {
        "src/services/news/news_pg_writer_service.py": 1,
        "src/services/news/news_postprocess_service.py": 1,
        "src/services/news/news_search_service.py": 1,
        "src/services/news/news_theme_service.py": 1,
        "src/services/news/news_lifecycle_service.py": 1,  # 两态合一后 1 处
    },
    "UPDATE a_share_mappings": {
        "src/services/mapping_validation_service.py": 1,
        "src/services/ops/concept_merger_service.py": 1,
        "src/services/ops/mapping_evidence_service.py": 1,  # MP-1:attached/upgraded 两语句并成单原子语句
        "src/services/ops/mapping_lifecycle_service.py": 4,
    },
}


@pytest.mark.parametrize("needle", sorted(_WHITELIST))
def test_update_sites_closed_set_with_intent_tags(needle):
    table = needle.split()[1]
    expected = _WHITELIST[needle]
    found: dict[str, int] = {}
    for p in (_REPO_ROOT / "src").rglob("*.py"):
        n = p.read_text(encoding="utf-8", errors="replace").count(needle)
        if n:
            found[str(p.relative_to(_REPO_ROOT))] = n
    assert found == expected, f"{needle} 落点漂移:{found}"
    for rel, n in expected.items():
        t = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        tags = t.count(f"写口意图[{table}")
        assert tags == n, f"{rel}:UPDATE {n} 处但意图注释 {tags} 处——新写口必带「写口意图[表·意图]·时钟」注释"


def test_intent_tags_bindparam_safe():
    # BUG-FACTORHIST-BINDPARAM 族防护:SQL 内标签禁「]:」(非词字符+冒号+字母=text() 当绑定参数)
    for files in _WHITELIST.values():
        for rel in files:
            for line in (_REPO_ROOT / rel).read_text(encoding="utf-8").splitlines():
                if "写口意图[" in line:
                    assert "]:" not in line, f"{rel}: {line.strip()[:80]}"
