"""C-0f 生命周期 · 破环三处+泄露堵(grep 全口) / 激活(≥3 validated·分母=有结论·insufficient 不进) /
补升(member-level) / 归档 A 90 天·B 180 天 / 调度 C-2 后 / 三栏统计。mocked·无真库。"""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

import src.services.ops.mapping_lifecycle_service as lc

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── ③ 激活口径(纯函数·分母命门) ───────────────
@pytest.mark.parametrize(
    "validated,not_significant,expected",
    [
        (3, 7, True),  # 3/10 = 30% 恰达标
        (3, 8, False),  # 3/11 ≈ 27% 不达标
        (2, 0, False),  # 100% 但 <3 绝对门槛(防 1/1 假阳性)
        (3, 0, True),  # 3/3 = 100%
        (0, 0, False),
        (4, 9, True),  # 4/13 ≈ 31%
    ],
)
def test_activation_ready_thresholds(validated, not_significant, expected):
    assert lc.activation_ready(validated, not_significant) is expected


def test_activation_denominator_excludes_insufficient():
    # ③ 命门:分母=有结论成员(validated+not_significant)——insufficient 不进分母。
    # 聚合 SQL 只 FILTER 这两类 → 12 个永 insufficient 成员不惩罚 topic(3/7 而非 3/19)
    src = inspect.getsource(lc._proposed_topic_verdict_counts)
    assert "FILTER (WHERE m.validation_stats->>'verdict_overall' = 'validated')" in src
    assert "FILTER (WHERE m.validation_stats->>'verdict_overall' = 'not_significant')" in src
    assert "insufficient" not in src  # 聚合根本不数 insufficient
    assert "m.status = 'PROPOSED'" in src and "t.status = 'PROPOSED'" in src
    assert lc.activation_ready(3, 4) is True  # 3/(3+4)≈43%(哪怕另有 12 个 insufficient)


# ─────────────── run 编排(mock fetch_all/execute·按 SQL 分流) ───────────────
def _wire_run(monkeypatch, *, aggregates, promote_ids=2, archive_a=1, archive_b=2, archive_topics=1):
    calls = {"execute": [], "fetch": []}

    def fake_fetch_all(sql, params):
        calls["fetch"].append((sql, params))
        if "GROUP BY t.topic" in sql:
            return aggregates
        if "RETURNING m.id" in sql and "FROM mapping_topics t" in sql:
            return [{"id": f"p{i}"} for i in range(promote_ids)]  # ② 补升(join ACTIVE topic)
        if "RETURNING id" in sql and "verdict_overall' = 'validated'" in sql and params.get("topic"):
            return [{"id": f"m{i}"} for i in range(3)]  # 该 topic validated 成员升 ACTIVE
        if "not_significant'" in sql and "make_interval" in sql:
            return [{"id": f"a{i}"} for i in range(archive_a)]  # ④ A 类
        if "insufficient" in sql and "make_interval" in sql:
            return [{"id": f"b{i}"} for i in range(archive_b)]  # ④ B 类
        if "NOT EXISTS" in sql and "RETURNING t.topic" in sql:
            return [{"topic": f"t{i}"} for i in range(archive_topics)]
        if "AS topics" in sql and "AS members" in sql:
            return [{"topics": 5, "members": 40}]  # 仍影子
        raise AssertionError(f"unexpected sql: {sql[:120]}")

    monkeypatch.setattr(lc, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(lc, "execute", lambda sql, params: calls["execute"].append((sql, params)))
    import src.services.ops.ashare_mapper_service as mapper

    invalidated = {"n": 0}
    monkeypatch.setattr(mapper, "invalidate_mapping_snapshot_cache", lambda: invalidated.__setitem__("n", invalidated["n"] + 1))
    return calls, invalidated


def test_run_lifecycle_three_columns(monkeypatch):
    aggregates = [
        {"topic": "商业航天", "validated": 3, "not_significant": 7},  # 30% ✓
        {"topic": "弱主题", "validated": 3, "not_significant": 8},  # 27% ✗ 仍影子
        {"topic": "单薄", "validated": 2, "not_significant": 0},  # <3 ✗
    ]
    calls, invalidated = _wire_run(monkeypatch, aggregates=aggregates)
    out = lc.run_mapping_lifecycle()
    assert out["activated"] == {"topics": 1, "topic_names": ["商业航天"], "members": 3}
    assert out["promoted_members"] == 2  # ② 补升(ACTIVE topic 下孤儿)
    assert out["archived"] == {"members_a": 1, "members_b": 2, "topics": 1}  # ④ A/B/topic 随成员
    assert out["shadow"] == {"topics": 5, "members": 40}  # 三栏之三(KICKOFF 定参基线)
    topic_updates = [p for s, p in calls["execute"] if "SET status = 'ACTIVE'" in s and "mapping_topics" in s]
    assert topic_updates == [{"topic": "商业航天"}]  # 幂等:UPDATE 带 status='PROPOSED' 条件·已 ACTIVE 不重激活
    assert all("status = 'PROPOSED'" in s for s, _ in calls["execute"])
    assert invalidated["n"] == 1  # 激活改变 ACTIVE 集 → 主动失效快照双档


def test_run_lifecycle_noop_keeps_cache(monkeypatch):
    calls, invalidated = _wire_run(monkeypatch, aggregates=[], promote_ids=0, archive_a=0, archive_b=0, archive_topics=0)
    out = lc.run_mapping_lifecycle()
    assert out["activated"]["topics"] == 0 and out["promoted_members"] == 0
    assert invalidated["n"] == 0  # 无变更不失效缓存


# ─────────────── ②/④ SQL 形状(补升/归档 A·B/topic 随成员) ───────────────
def test_promote_and_archive_sql_shapes():
    promote = inspect.getsource(lc._promote_validated_members)
    assert "t.status = 'ACTIVE'" in promote and "m.status = 'PROPOSED'" in promote
    assert "verdict_overall' = 'validated'" in promote  # member-level 补升(防永久孤儿)
    archive = inspect.getsource(lc._archive_members)
    assert "make_interval(days => CAST(:days_a AS integer))" in archive
    assert "make_interval(days => CAST(:days_b AS integer))" in archive
    assert "'not_significant'" in archive  # A 类:有样本市场证伪
    assert "validation_stats IS NULL" in archive and "'insufficient'" in archive  # B 类:含无 stats
    assert "NOT EXISTS" in archive  # topic 随成员归档(无 ACTIVE/PROPOSED 成员才归)
    assert lc.ARCHIVE_DAYS_NOT_SIGNIFICANT == 90 and lc.ARCHIVE_DAYS_INSUFFICIENT == 180


# ─────────────── ① 破环三处 + 泄露堵(grep 全口·shadow 安全线) ───────────────
def test_break_loop_three_sites():
    import src.services.event.event_extractor_service as ext
    import src.services.ops.ashare_mapper_service as mapper

    ext_src = inspect.getsource(ext)
    assert ext_src.count("get_mapping_snapshot(include_proposed=True)") == 3  # 打标点全传 True
    assert "include_proposed=True" in inspect.getsource(mapper.detect_topics)  # detect 默认打标档
    assert "AND status IN ('ACTIVE', 'PROPOSED')" in inspect.getsource(mapper.candidate_impacts_for_topics)  # 影响创建层
    # 快照默认档仍 ACTIVE-only(别处不破)
    sig = inspect.signature(mapper.get_mapping_snapshot)
    assert sig.parameters["include_proposed"].default is False


def test_event_hit_fanout_active_only():
    import src.services.event_query.impacts as impacts

    src = inspect.getsource(impacts.insert_event_impact)
    assert 'mapping_status != "ACTIVE"' in src and "return" in src  # 影子影响不扇出 EVENT_HIT
    wf_src = (_REPO_ROOT / "src/workflows/event_driven_news_workflow.py").read_text(encoding="utf-8")
    assert '"mapping_status": mapping_status' in wf_src  # workflow 候选路径带 status 进 metadata
    assert 'mapping_status=str(row.get("status") or "ACTIVE")' in wf_src


def test_event_hit_fanout_skip_behavior(monkeypatch):
    import src.services.action_queue_producers as producers
    import src.services.event_query.impacts as impacts

    monkeypatch.setattr(impacts, "fetch_one_returning", lambda sql, params: {"id": 5})
    fanouts: list = []
    monkeypatch.setattr(producers, "produce_event_hits", lambda **kw: fanouts.append(kw))
    base = {"event_id": "e1", "ts_code": "600519.SH", "market_validation": {}, "metadata": {"mapping_status": "PROPOSED"}}
    impacts.insert_event_impact(dict(base))
    assert fanouts == []  # PROPOSED 影子:落库但不告警不扇出
    impacts.insert_event_impact({**base, "metadata": {"mapping_status": "ACTIVE"}})
    impacts.insert_event_impact({**base, "metadata": {"source": "direct"}})  # direct 影响无 mapping_status → 恒可告警
    assert len(fanouts) == 2


def test_leak_block_user_read_sites():
    import src.services.alert_rule.evaluation as alert_eval
    import src.services.event.event_narrative_service as narrative
    import src.services.event_query.impacts as impacts

    shadow_filter = "(i.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED'"
    assert shadow_filter in inspect.getsource(impacts.list_event_impacts)  # 事件链/个股页 API
    assert shadow_filter in inspect.getsource(impacts.list_recent_event_impacts_for_report)  # 用户报告
    assert shadow_filter in inspect.getsource(narrative._load_targets)  # 用户事件叙事(impact 行级)
    assert "mapping.status = 'ACTIVE'" in inspect.getsource(narrative._load_targets)  # LATERAL 仍 ACTIVE-only
    assert shadow_filter in inspect.getsource(alert_eval._major_negative_event_rows)  # 用户告警
    # 验证链刻意不过滤(破环入口·market_validator → ts_event_returns → C-2 样本)
    assert shadow_filter not in inspect.getsource(impacts.load_candidate_event_impacts)


# C-0f-LEAK-FIX 强化:per-query 扫描(文件级清单抓不住「一文件两查询·堵一漏一」——narrative 教训)。
# 豁免 = (文件, 函数) → 理由;非豁免函数内每条 FROM/JOIN event_stock_impacts(含 f-string
# {impact_table} 形态)必须配一条 mapping_status 影子过滤,否则测试炸。
_LEAK_EXEMPT: dict[tuple[str, str], str] = {
    ("src/repositories/news_event_repository.py", "impacts_for_event"): "内部 repository·无用户端点 caller",
    ("src/repositories/news_event_repository.py", "impacts_for_ts_code"): "内部 repository·无用户端点 caller",
    ("src/services/data_sync/data_catchup_plan_service.py", "_canonical_pipeline_readiness"): "运维补数计划/验证链入口",
    ("src/services/event/event_study_snapshot_service.py", "_base_cte"): "事件研究(验证/研究链·吃全样本)",
    ("src/services/event_query/impacts.py", "list_event_impacts_for_factor_stats"): "因子统计(模型内部·非影响展示)",
    ("src/services/event_query/impacts.py", "load_candidate_event_impacts"): "验证链入口(破环·必须含 PROPOSED)",
    ("src/services/event_query/impacts.py", "event_impact_exists"): "工作流去重(须看见影子行防重插)",
    ("src/services/event_query/graph_lifecycle.py", "detach_news_source_and_cleanup_orphans"): "新闻撤回孤儿图清理(写·非读点)",
    ("src/services/factor/factor_parts/context_batch.py", "_batch_event_impacts"): "因子内部",
    ("src/services/factor/factor_science_prep_parts/financial.py", "_event_scores"): "因子内部",
    ("src/services/fundamental/fundamental_incremental_service.py", "_recent_event_codes"): "内部增量调度",
    ("src/services/mapping_validation_service.py", "_mapping_event_samples"): "C-2 验证链(须含 PROPOSED)",
    ("src/services/market/market_signal_coverage_service.py", "_priority_universe"): "运维覆盖统计",
    ("src/services/ops/ops_monitoring_service.py", "_fetch_events_bundle"): "运维监控(B-P0-4 打包后函数名·语义同旧 _event_validation_summary)",
    ("src/services/stock/stock_data_quality_service.py", "_coverage_item"): "数据质量探针(内部)",
    ("src/services/stock/stock_data_quality_service.py", "load_quality_prefetch_batch"): "数据质量探针批量形(DP-P0-1·同 _coverage_item 语义)",
}


def test_leak_block_per_query_all_read_sites():
    import ast
    import re

    pattern = re.compile(r"(?:FROM|JOIN)\s+(?:event_stock_impacts|\{impact_table\})")
    shadow_filter = "IS DISTINCT FROM 'PROPOSED'"
    violations: list[str] = []
    seen_exempt: set[tuple[str, str]] = set()
    for path in sorted((_REPO_ROOT / "src").rglob("*.py")):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        file_refs = len(pattern.findall(text))
        if not file_refs:
            continue
        rel = path.relative_to(_REPO_ROOT).as_posix()
        tree = ast.parse(text)
        lines = text.splitlines()
        top_functions: list[ast.AST] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                top_functions.append(node)
            elif isinstance(node, ast.ClassDef):
                top_functions.extend(n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        counted = 0
        for node in top_functions:
            seg = "\n".join(lines[node.lineno - 1 : node.end_lineno])
            refs = len(pattern.findall(seg))
            if not refs:
                continue
            counted += refs
            key = (rel, node.name)
            if key in _LEAK_EXEMPT:
                seen_exempt.add(key)
                continue
            if seg.count(shadow_filter) < refs:
                violations.append(f"{rel}:{node.name} refs={refs} filters={seg.count(shadow_filter)}")
        if counted != file_refs:
            violations.append(f"{rel} 有 {file_refs - counted} 处函数外(模块级)表引用——须人工过审后收编")
    assert violations == [], violations  # 每条面向用户读点必带影子过滤(或显式豁免带理由)
    assert seen_exempt == set(_LEAK_EXEMPT)  # 豁免不腐化:每条豁免必须仍真实存在


def test_list_event_chains_outer_query_filters_shadow(monkeypatch):
    # C-0f-LEAK-FIX 行为面:外层 event-chain 按票 EXISTS 也堵影子——PROPOSED impact 不再让事件行出现
    import src.services.event.event_narrative_service as narrative

    cap: dict = {}

    def fake_fetch_page(list_sql, count_sql, params, *, limit, offset, max_limit):
        cap.update(list_sql=list_sql, count_sql=count_sql, params=params)
        return {"rows": [], "total": 0, "limit": limit, "offset": offset}

    monkeypatch.setattr(narrative, "fetch_page", fake_fetch_page)
    out = narrative.list_event_chains(ts_code="600519.SH")
    assert out["rows"] == [] and cap["params"]["ts_code"] == "600519.SH"
    for sql in (cap["list_sql"], cap["count_sql"]):
        assert "JOIN event_stock_impacts i" in sql
        assert "(i.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED'" in sql  # :239 口已堵(list+count 同 WHERE)


# ─────────────── ⑤ 调度接线(C-2 后·周日 21:00·源断言) ───────────────
def test_job_wiring_after_c2():
    jobs_src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    assert 'name="mapping_lifecycle_scan"' in jobs_src
    block = jobs_src.split('name="mapping_lifecycle_scan"', 1)[1][:600]
    assert "cron_hour=21" in block and "cron_weekdays=(6,)" in block  # 周日 21:00(C-2 20:00 之后)
