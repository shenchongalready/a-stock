from __future__ import annotations

import secrets
import string
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from src.config.settings import settings
from src.infrastructure.postgres import fetch_all, fetch_one, session_scope


pytestmark = pytest.mark.integration


STRICT_PRIVATE_TABLES = (
    "investment_accounts",
    "account_positions",
    "account_trades",
    "account_cash_flows",
    "account_trade_reviews",
    "account_import_batches",
    "research_portfolios",
    "research_portfolio_positions",
    "watchlist",
    "watchlist_groups",
    "trade_plans",
    "alert_rules",
    "action_queue",
    "shadow_accounts",
    "report_documents",
    "portfolio_risk_snapshots",
    # 删码车β(DC-5/6):portfolio_advisory_snapshots/attribution_report_snapshots 成对死表已 drop(迁移 096)
    # trade_reviews 先迁后 drop 车(2026-07-11):legacy 表 12 行已迁 account_trade_reviews(迁移 097)后 drop(迁移 098)
    "import_batches",
    "user_news_states",
)

SYSTEM_ROW_TABLES = (
    "reports",
    "themes",
    "system_recommendations",
    "llm_calls",
    "notification_logs",
    "external_call_audits",
    "llm_usage_records",
)

DERIVED_TABLES = (
    "account_import_rows",
    "alert_triggers",
    "theme_members",
    "research_portfolio_shares",
    "raw_import_records",
)

RLS_TABLES = STRICT_PRIVATE_TABLES + SYSTEM_ROW_TABLES + DERIVED_TABLES
TEST_SELECT_TABLES = (
    "watchlist",
    "reports",
    "account_import_batches",
    "account_import_rows",
    "alert_rules",
    "alert_triggers",
    "themes",
    "theme_members",
    "import_batches",
    "raw_import_records",
    "research_portfolios",
    "research_portfolio_shares",
    "llm_usage_records",
)


def _safe_ident(identifier: str) -> str:
    allowed = set(string.ascii_lowercase + string.digits + "_")
    if not identifier or identifier[0] not in string.ascii_lowercase or any(ch not in allowed for ch in identifier):
        raise ValueError(identifier)
    return f'"{identifier}"'


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _count(conn, sql: str, params: dict[str, object]) -> int:
    return int(conn.execute(text(sql), params).scalar_one())


def _set_tenant(conn, user_id: int | None) -> None:
    if user_id is None:
        conn.execute(text("SELECT set_config('app.current_user_id', '', false)"))
    else:
        conn.execute(text("SELECT set_config('app.current_user_id', :user_id, false)"), {"user_id": str(user_id)})


def _cleanup_seed(marker: str, user_ids: tuple[int, int, int, int]) -> None:
    with session_scope() as session:
        session.execute(
            text(
                """
                DELETE FROM alert_triggers
                WHERE rule_id IN (SELECT id FROM alert_rules WHERE stock_name = :marker)
                """
            ),
            {"marker": marker},
        )
        session.execute(text("DELETE FROM alert_rules WHERE stock_name = :marker"), {"marker": marker})
        session.execute(
            text(
                """
                DELETE FROM account_import_rows
                WHERE batch_id IN (SELECT id FROM account_import_batches WHERE file_name = :marker)
                """
            ),
            {"marker": marker},
        )
        session.execute(text("DELETE FROM account_import_batches WHERE file_name = :marker"), {"marker": marker})
        session.execute(
            text(
                """
                DELETE FROM raw_import_records
                WHERE batch_id IN (SELECT id FROM import_batches WHERE file_path = :marker)
                """
            ),
            {"marker": marker},
        )
        session.execute(text("DELETE FROM import_batches WHERE file_path = :marker"), {"marker": marker})
        session.execute(
            text(
                """
                DELETE FROM theme_members
                WHERE theme_id IN (SELECT id FROM themes WHERE slug LIKE :slug_like)
                """
            ),
            {"slug_like": f"{marker}%"},
        )
        session.execute(text("DELETE FROM themes WHERE slug LIKE :slug_like"), {"slug_like": f"{marker}%"})
        session.execute(text("DELETE FROM watchlist WHERE stock_name = :marker"), {"marker": marker})
        session.execute(text("DELETE FROM reports WHERE title = :marker"), {"marker": marker})
        session.execute(text("DELETE FROM research_portfolio_shares WHERE note = :marker"), {"marker": marker})
        session.execute(text("DELETE FROM research_portfolios WHERE name = :marker"), {"marker": marker})
        session.execute(text("DELETE FROM llm_usage_records WHERE feature = :marker"), {"marker": marker})
        session.execute(text("DELETE FROM app_users WHERE id = ANY(:user_ids)"), {"user_ids": list(user_ids)})


def _seed_rows(marker: str) -> tuple[int, int, int, int]:
    suffix = int(secrets.randbelow(900_000) + 100_000)
    user_a, user_b, user_c, user_d = (91_000_000 + suffix * 10 + i for i in range(4))
    _cleanup_seed(marker, (user_a, user_b, user_c, user_d))
    with session_scope() as session:
        for user_id, label in ((user_a, "a"), (user_b, "b"), (user_c, "c"), (user_d, "d")):
            session.execute(
                text(
                    """
                    INSERT INTO app_users (id, username, display_name, role, status)
                    VALUES (:id, :username, :display_name, 'USER', 'ACTIVE')
                    """
                ),
                {"id": user_id, "username": f"{marker}_{label}", "display_name": marker},
            )
        session.execute(
            text(
                """
                INSERT INTO watchlist (user_id, ts_code, stock_name, status)
                VALUES (:user_a, :code_a, :marker, 'ACTIVE'), (:user_b, :code_b, :marker, 'ACTIVE')
                """
            ),
            {"user_a": user_a, "user_b": user_b, "code_a": f"{suffix:06d}.A", "code_b": f"{suffix:06d}.B", "marker": marker},
        )
        session.execute(
            text(
                """
                INSERT INTO reports (user_id, report_type, title, content_markdown, status)
                VALUES
                  (:user_a, 'tenant_rls', :marker, '# user a', 'READY'),
                  (:user_b, 'tenant_rls', :marker, '# user b', 'READY'),
                  (NULL, 'tenant_rls', :marker, '# system', 'READY')
                """
            ),
            {"user_a": user_a, "user_b": user_b, "marker": marker},
        )
        batch_a = session.execute(
            text(
                """
                INSERT INTO account_import_batches (user_id, account_id, broker_template, file_name, file_hash)
                VALUES (:user_id, :account_id, 'tenant_rls', :marker, :hash)
                RETURNING id
                """
            ),
            {"user_id": user_a, "account_id": user_a, "marker": marker, "hash": f"{marker}_a"},
        ).scalar_one()
        batch_b = session.execute(
            text(
                """
                INSERT INTO account_import_batches (user_id, account_id, broker_template, file_name, file_hash)
                VALUES (:user_id, :account_id, 'tenant_rls', :marker, :hash)
                RETURNING id
                """
            ),
            {"user_id": user_b, "account_id": user_b, "marker": marker, "hash": f"{marker}_b"},
        ).scalar_one()
        session.execute(
            text(
                """
                INSERT INTO account_import_rows (batch_id, row_number, status)
                VALUES (:batch_a, 1, 'VALID'), (:batch_b, 1, 'VALID')
                """
            ),
            {"batch_a": batch_a, "batch_b": batch_b},
        )
        rule_a = session.execute(
            text(
                """
                INSERT INTO alert_rules (user_id, ts_code, stock_name, rule_type, status)
                VALUES (:user_id, :code, :marker, 'PRICE_REACH_BUY', 'ACTIVE')
                RETURNING id
                """
            ),
            {"user_id": user_a, "code": f"{suffix:06d}.A", "marker": marker},
        ).scalar_one()
        rule_b = session.execute(
            text(
                """
                INSERT INTO alert_rules (user_id, ts_code, stock_name, rule_type, status)
                VALUES (:user_id, :code, :marker, 'PRICE_REACH_BUY', 'ACTIVE')
                RETURNING id
                """
            ),
            {"user_id": user_b, "code": f"{suffix:06d}.B", "marker": marker},
        ).scalar_one()
        session.execute(
            text(
                """
                INSERT INTO alert_triggers (rule_id, ts_code)
                VALUES (:rule_a, :code_a), (:rule_b, :code_b)
                """
            ),
            {"rule_a": rule_a, "rule_b": rule_b, "code_a": f"{suffix:06d}.A", "code_b": f"{suffix:06d}.B"},
        )
        theme_user_a = session.execute(
            text(
                """
                INSERT INTO themes (user_id, slug, name, kind, status)
                VALUES (:user_id, :slug, :marker, 'USER', 'ACTIVE')
                RETURNING id
                """
            ),
            {"user_id": user_a, "slug": f"{marker}_user_a", "marker": marker},
        ).scalar_one()
        theme_user_b = session.execute(
            text(
                """
                INSERT INTO themes (user_id, slug, name, kind, status)
                VALUES (:user_id, :slug, :marker, 'USER', 'ACTIVE')
                RETURNING id
                """
            ),
            {"user_id": user_b, "slug": f"{marker}_user_b", "marker": marker},
        ).scalar_one()
        theme_system = session.execute(
            text(
                """
                INSERT INTO themes (user_id, slug, name, kind, status)
                VALUES (NULL, :slug, :marker, 'SYSTEM', 'ACTIVE')
                RETURNING id
                """
            ),
            {"slug": f"{marker}_system", "marker": marker},
        ).scalar_one()
        session.execute(
            text(
                """
                INSERT INTO theme_members (theme_id, ts_code, stock_name, note)
                VALUES
                  (:theme_a, :code_a, :marker, :marker),
                  (:theme_b, :code_b, :marker, :marker),
                  (:theme_system, :code_s, :marker, :marker)
                """
            ),
            {
                "theme_a": theme_user_a,
                "theme_b": theme_user_b,
                "theme_system": theme_system,
                "code_a": f"{suffix:06d}.A",
                "code_b": f"{suffix:06d}.B",
                "code_s": f"{suffix:06d}.S",
                "marker": marker,
            },
        )
        import_a = session.execute(
            text(
                """
                INSERT INTO import_batches (family_id, user_id, account_id, source_type, file_path)
                VALUES (1, :user_id, :account_id, 'tenant_rls', :marker)
                RETURNING id
                """
            ),
            {"user_id": user_a, "account_id": user_a, "marker": marker},
        ).scalar_one()
        import_b = session.execute(
            text(
                """
                INSERT INTO import_batches (family_id, user_id, account_id, source_type, file_path)
                VALUES (1, :user_id, :account_id, 'tenant_rls', :marker)
                RETURNING id
                """
            ),
            {"user_id": user_b, "account_id": user_b, "marker": marker},
        ).scalar_one()
        session.execute(
            text(
                """
                INSERT INTO raw_import_records (batch_id, row_number, raw_payload)
                VALUES (:import_a, 1, :marker), (:import_b, 1, :marker)
                """
            ),
            {"import_a": import_a, "import_b": import_b, "marker": marker},
        )
        portfolio_ab = session.execute(
            text(
                """
                INSERT INTO research_portfolios (user_id, name, portfolio_type, status)
                VALUES (:user_id, :marker, 'TARGET', 'ACTIVE')
                RETURNING id
                """
            ),
            {"user_id": user_a, "marker": marker},
        ).scalar_one()
        portfolio_cd = session.execute(
            text(
                """
                INSERT INTO research_portfolios (user_id, name, portfolio_type, status)
                VALUES (:user_id, :marker, 'TARGET', 'ACTIVE')
                RETURNING id
                """
            ),
            {"user_id": user_c, "marker": marker},
        ).scalar_one()
        session.execute(
            text(
                """
                INSERT INTO research_portfolio_shares
                    (portfolio_id, owner_user_id, shared_with_user_id, permission, status, note)
                VALUES
                    (:portfolio_ab, :user_a, :user_b, 'VIEW', 'ACTIVE', :marker),
                    (:portfolio_cd, :user_c, :user_d, 'VIEW', 'ACTIVE', :marker)
                """
            ),
            {
                "portfolio_ab": portfolio_ab,
                "portfolio_cd": portfolio_cd,
                "user_a": user_a,
                "user_b": user_b,
                "user_c": user_c,
                "user_d": user_d,
                "marker": marker,
            },
        )
        session.execute(
            text(
                """
                INSERT INTO llm_usage_records
                    (feature, token_status, cost_status, user_id, status)
                VALUES (:marker, 'unknown', 'unknown', NULL, 'SKIPPED')
                """
            ),
            {"marker": marker},
        )
    return user_a, user_b, user_c, user_d


def _create_test_role(role_name: str, password: str) -> None:
    role_ident = _safe_ident(role_name)
    with session_scope() as session:
        db_name = session.execute(text("SELECT current_database()")).scalar_one()
        session.execute(
            text(
                f"CREATE ROLE {role_ident} LOGIN PASSWORD {_sql_literal(password)} "
                "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"
            )
        )
        session.execute(text(f"GRANT CONNECT ON DATABASE {_safe_ident(str(db_name))} TO {role_ident}"))
        session.execute(text(f"GRANT USAGE ON SCHEMA public TO {role_ident}"))
        for table in TEST_SELECT_TABLES:
            session.execute(text(f"GRANT SELECT ON TABLE {_safe_ident(table)} TO {role_ident}"))


def _drop_test_role(role_name: str) -> None:
    role_ident = _safe_ident(role_name)
    with session_scope() as session:
        session.execute(text(f"DROP OWNED BY {role_ident}"))
        session.execute(text(f"DROP ROLE IF EXISTS {role_ident}"))


def _role_engine(role_name: str, password: str):
    url = make_url(settings.postgres_dsn).set(username=role_name, password=password)
    return create_engine(url, future=True)


@pytest.fixture()
def seeded_rls_case() -> Iterator[tuple[str, str, str, tuple[int, int, int, int]]]:
    marker = f"ti002_rls_{secrets.token_hex(8)}"
    role_name = f"ti002_rls_{secrets.token_hex(6)}"
    password = secrets.token_urlsafe(24)
    user_ids = _seed_rows(marker)
    _create_test_role(role_name, password)
    try:
        yield marker, role_name, password, user_ids
    finally:
        _drop_test_role(role_name)
        _cleanup_seed(marker, user_ids)


def test_tenant_rls_policy_catalog_covers_supported_tables() -> None:
    rows = fetch_all(
        """
        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, count(p.policyname) AS policies
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_policies p
          ON p.schemaname = n.nspname
         AND p.tablename = c.relname
         AND p.policyname = 'tenant_isolation_policy'
        WHERE n.nspname = 'public' AND c.relname = ANY(:tables)
        GROUP BY c.relname, c.relrowsecurity, c.relforcerowsecurity
        """,
        {"tables": list(RLS_TABLES)},
    )
    by_table = {row["relname"]: row for row in rows}
    assert set(by_table) == set(RLS_TABLES)
    assert all(row["relrowsecurity"] is True for row in by_table.values())
    assert all(row["relforcerowsecurity"] is False for row in by_table.values())
    assert all(int(row["policies"]) == 1 for row in by_table.values())

    llm_usage = fetch_one(
        """
        SELECT c.relrowsecurity,
               c.relforcerowsecurity,
               h.hypertable_name IS NOT NULL AS is_hypertable,
               COUNT(p.policyname) AS policies
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_policies p
          ON p.schemaname = n.nspname
         AND p.tablename = c.relname
         AND p.policyname = 'tenant_isolation_policy'
        LEFT JOIN timescaledb_information.hypertables h
          ON h.hypertable_schema = n.nspname AND h.hypertable_name = c.relname
        WHERE n.nspname = 'public' AND c.relname = 'llm_usage_records'
        GROUP BY c.relrowsecurity, c.relforcerowsecurity, h.hypertable_name
        """
    )
    assert llm_usage == {
        "relrowsecurity": True,
        "relforcerowsecurity": False,
        "is_hypertable": True,
        "policies": 1,
    }


def test_tenant_rls_non_owner_role_filters_private_system_and_derived_rows(seeded_rls_case) -> None:
    marker, role_name, password, user_ids = seeded_rls_case
    user_a, user_b, _user_c, _user_d = user_ids
    engine = _role_engine(role_name, password)
    try:
        with engine.begin() as conn:
            _set_tenant(conn, user_a)
            assert _count(conn, "SELECT COUNT(*) FROM watchlist WHERE stock_name = :marker", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM reports WHERE title = :marker", {"marker": marker}) == 2
            assert _count(conn, "SELECT COUNT(*) FROM llm_usage_records WHERE feature = :marker", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM account_import_rows WHERE batch_id IN (SELECT id FROM account_import_batches WHERE file_name = :marker)", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM alert_triggers WHERE rule_id IN (SELECT id FROM alert_rules WHERE stock_name = :marker)", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM theme_members WHERE note = :marker", {"marker": marker}) == 2
            assert _count(conn, "SELECT COUNT(*) FROM raw_import_records WHERE raw_payload = :marker", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM research_portfolio_shares WHERE note = :marker", {"marker": marker}) == 1

            _set_tenant(conn, user_b)
            assert _count(conn, "SELECT COUNT(*) FROM watchlist WHERE stock_name = :marker", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM reports WHERE title = :marker", {"marker": marker}) == 2
            assert _count(conn, "SELECT COUNT(*) FROM llm_usage_records WHERE feature = :marker", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM theme_members WHERE note = :marker", {"marker": marker}) == 2
            assert _count(conn, "SELECT COUNT(*) FROM research_portfolio_shares WHERE note = :marker", {"marker": marker}) == 1

            _set_tenant(conn, None)
            assert _count(conn, "SELECT COUNT(*) FROM watchlist WHERE stock_name = :marker", {"marker": marker}) == 0
            assert _count(conn, "SELECT COUNT(*) FROM account_import_rows WHERE batch_id IN (SELECT id FROM account_import_batches WHERE file_name = :marker)", {"marker": marker}) == 0
            assert _count(conn, "SELECT COUNT(*) FROM alert_triggers WHERE rule_id IN (SELECT id FROM alert_rules WHERE stock_name = :marker)", {"marker": marker}) == 0
            assert _count(conn, "SELECT COUNT(*) FROM raw_import_records WHERE raw_payload = :marker", {"marker": marker}) == 0
            assert _count(conn, "SELECT COUNT(*) FROM research_portfolio_shares WHERE note = :marker", {"marker": marker}) == 0
            assert _count(conn, "SELECT COUNT(*) FROM reports WHERE title = :marker", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM llm_usage_records WHERE feature = :marker", {"marker": marker}) == 1
            assert _count(conn, "SELECT COUNT(*) FROM theme_members WHERE note = :marker", {"marker": marker}) == 1
    finally:
        engine.dispose()

    engine = _role_engine(role_name, password)
    try:
        with engine.begin() as conn:
            _set_tenant(conn, user_a)
            with pytest.raises(Exception, match="row-level security|permission denied"):
                conn.execute(
                    text(
                        """
                        INSERT INTO watchlist (user_id, ts_code, stock_name, status)
                        VALUES (:user_b, '000003.SZ', :marker, 'ACTIVE')
                        """
                    ),
                    {"user_b": user_b, "marker": marker},
                )
        with engine.begin() as conn:
            _set_tenant(conn, user_a)
            with pytest.raises(Exception, match="row-level security|permission denied"):
                conn.execute(
                    text(
                        """
                        INSERT INTO llm_usage_records
                            (feature, token_status, cost_status, user_id, status)
                        VALUES (:marker, 'unknown', 'unknown', NULL, 'SKIPPED')
                        """
                    ),
                    {"marker": marker},
                )
    finally:
        engine.dispose()

    owner_counts = {
        "watchlist": fetch_one("SELECT COUNT(*) AS n FROM watchlist WHERE stock_name = :marker", {"marker": marker})["n"],
        "reports": fetch_one("SELECT COUNT(*) AS n FROM reports WHERE title = :marker", {"marker": marker})["n"],
        "account_import_rows": fetch_one(
            "SELECT COUNT(*) AS n FROM account_import_rows WHERE batch_id IN (SELECT id FROM account_import_batches WHERE file_name = :marker)",
            {"marker": marker},
        )["n"],
        "alert_triggers": fetch_one(
            "SELECT COUNT(*) AS n FROM alert_triggers WHERE rule_id IN (SELECT id FROM alert_rules WHERE stock_name = :marker)",
            {"marker": marker},
        )["n"],
        "theme_members": fetch_one("SELECT COUNT(*) AS n FROM theme_members WHERE note = :marker", {"marker": marker})["n"],
        "raw_import_records": fetch_one("SELECT COUNT(*) AS n FROM raw_import_records WHERE raw_payload = :marker", {"marker": marker})["n"],
        "research_portfolio_shares": fetch_one("SELECT COUNT(*) AS n FROM research_portfolio_shares WHERE note = :marker", {"marker": marker})["n"],
    }
    assert owner_counts == {
        "watchlist": 2,
        "reports": 3,
        "account_import_rows": 2,
        "alert_triggers": 2,
        "theme_members": 3,
        "raw_import_records": 2,
        "research_portfolio_shares": 2,
    }

    chunk_count = fetch_one(
        """
        SELECT COUNT(*) AS n
        FROM timescaledb_information.chunks
        WHERE hypertable_schema = 'public'
          AND hypertable_name = 'llm_usage_records'
        """
    )["n"]
    assert int(chunk_count) >= 1
