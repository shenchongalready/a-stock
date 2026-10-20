from __future__ import annotations

from pathlib import Path

from src.services.stock.stock_metadata_service import normalize_metadata_rows


def test_stock_metadata_prefers_concept_industry_and_counts_concepts() -> None:
    rows = normalize_metadata_rows(
        [
            {
                "ts_code": "000630.SZ",
                "symbol": "000630",
                "name": "铜陵有色",
                "area": "安徽",
                "industry": "有色",
                "market": "主板",
                "list_date": None,
                "status": "L",
                "sw_industry_l1": None,
                "sw_industry_l2": None,
                "sw_industry_l3": None,
                "aliases": None,
            }
        ],
        [
            {
                "ts_code": "000630.SZ",
                "stock_name": "铜陵有色",
                "industry": "ͭ",
                "concepts": '[{"name":"金属铜"},{"name":"黄金概念"}]',
                "leadership": '{"is_leader":true,"leader_concepts":["金属铜"],"popularity_tag":"热门"}',
                "source": "ths_F10_concept",
                "fetched_at": None,
            }
        ],
    )

    row = rows[0]
    assert row["industry"] == "ͭ"
    assert row["concept_count"] == 2
    assert row["is_leader"] is True
    assert row["leader_concepts"] == ["金属铜"]
    assert row["popularity_tag"] == "热门"


def test_account_workspace_positions_join_stock_metadata(monkeypatch) -> None:
    # 清预存红车(2026-07-11)改行为断言:原「读源文件全文 grep SQL 字符串」在 DM-4 P0 重构后
    # stale(concept_count 改读 stock_concept_attributions·COALESCE(jsonb_array_length(sca.concepts),0));
    # 改为 FakeSession 捕获 list_positions 运行时真下发的 SQL(不怕函数搬家/文件重排)+
    # 验 display_stock_name→stock_name 后处理行为。
    from contextlib import contextmanager

    from src.services.account import account_workspace_service as svc

    captured_sql: list[str] = []
    fed_rows = [
        {"ts_code": "000630.SZ", "stock_name": "旧持仓名", "display_stock_name": "铜陵有色", "concept_count": 2},
        {"ts_code": "000001.SZ", "stock_name": "平安银行", "display_stock_name": None, "concept_count": 0},
    ]

    class _FakeResult:
        def mappings(self):
            return self

        def all(self):
            return fed_rows

    class _FakeSession:
        def execute(self, clause, params=None):
            captured_sql.append(str(clause))
            return _FakeResult()

    @contextmanager
    def _fake_scope():
        yield _FakeSession()

    monkeypatch.setattr(svc, "session_scope", _fake_scope)
    monkeypatch.setattr(svc, "_position_row", lambda row: dict(row))

    rows = svc.list_positions(1, realtime=False)

    query = captured_sql[0]
    assert "LEFT JOIN stock_metadata m ON m.ts_code = p.ts_code" in query
    assert "COALESCE(jsonb_array_length(sca.concepts), 0) AS concept_count" in query
    assert "COALESCE(m.name, p.stock_name) AS display_stock_name" in query

    assert rows[0]["stock_name"] == "铜陵有色"
    assert "display_stock_name" not in rows[0]
    assert rows[0]["concept_count"] == 2
    assert rows[1]["stock_name"] == "平安银行"


def test_stock_routes_read_postgres_metadata_not_duckdb_stock_basic() -> None:
    source = Path("src/api/stock_routes.py").read_text(encoding="utf-8")

    assert "search_stock_metadata" in source
    assert "get_stock_metadata" in source
    assert "get_connection" not in source
    assert "FROM stock_basic" not in source


def test_watchlist_name_resolution_uses_stock_metadata_service() -> None:
    source = Path("src/services/ops/watchlist_service.py").read_text(encoding="utf-8")
    metadata_source = Path("src/services/stock/stock_metadata_service.py").read_text(encoding="utf-8")
    market_data_source = Path("src/services/market/market_data_service.py").read_text(encoding="utf-8")

    assert "from src.services.stock.stock_metadata_service import get_stock_name" in source
    assert "SELECT name FROM stock_basic" not in source
    assert "FROM stock_metadata" in metadata_source
    assert "return get_stock_metadata(ts_code)" in market_data_source


def test_stock_analysis_workflow_reads_metadata_from_postgres() -> None:
    source = Path("src/workflows/stock_analysis_workflow.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/workflows/stock_analysis").glob("*.py")))

    assert "resolve_stock_metadata" in source
    assert "get_stock_metadata" in source
    assert "list_stock_metadata_by_industry" in source
    assert "FROM stock_basic" not in source
    assert "JOIN stock_basic" not in source
    assert "INNER JOIN stock_basic" not in source
