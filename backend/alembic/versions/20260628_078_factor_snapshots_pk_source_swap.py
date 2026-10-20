"""ts_factor_snapshots 主键加 source(新表 swap;A/B/zoo 同名因子并存,互不覆盖)。

task#11:PK (ts_code,factor_date,factor_name) → (ts_code,factor_date,factor_name,source)。改 in-place PK
在**压缩超表**上被 Timescale 禁(压缩 chunk 不能改 PK/unique)→ 走**新表 swap**:从 old 拷到 v2(读 old
自动解压、无需 in-place decompress)→ 无损硬门校验 → 压缩 v2 → 短事务 rename swap → old 留 _bak(确认后才 drop)。

⚠️ 运维(Codex 真库 apply 前必读):
  1. **迁移期须暂停 ts_factor_snapshots 的所有写**(factor pipeline / B history / zoo 等):INSERT SELECT 是
     快照拷贝,迁移中并发写 old 不会进 v2 → swap 丢写。须在 maintenance window(写暂停)跑。
  2. compress_chunk / create_hypertable 在 alembic 事务内可能需 autocommit;若真库报"cannot run in
     transaction",Codex 拆出该步单独 autocommit 跑。
  3. 校验是 fail-closed 硬门(行数/分布/抽样 hash 不符即 raise 回滚,不 swap)。
  4. swap 后 old 存为 _bak;Codex 确认 v2 读写正常 + rebalance 读回 A composite 后,手动 drop _bak。
  5. 压缩 segment_by ts_code,factor_name —— 注:old 实为**无 segmentby 默认压缩**,此为改进(更优压缩比 +
     利好 source/ts_code 过滤读);数据无损(压缩是行数据无关的物理布局)。

Revision ID: 20260628_078
Revises: 20260626_077
Create Date: 2026-06-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260628_078"
down_revision = "20260626_077"
branch_labels = None
depends_on = None

_OLD = "ts_factor_snapshots"
_V2 = "ts_factor_snapshots_v2"
_BAK = "ts_factor_snapshots_bak"


def upgrade() -> None:
    conn = op.get_bind()

    # --- Stage 1:建 v2(PK 含 source、source NOT NULL)+ hypertable(factor_date 分区) -----------
    op.execute(
        f"""
        CREATE TABLE {_V2} (
            ts_code varchar(24) NOT NULL,
            factor_date date NOT NULL,
            factor_name varchar(80) NOT NULL,
            factor_value numeric(24, 8),
            source varchar(80) NOT NULL DEFAULT 'factor_service',
            metadata jsonb NOT NULL DEFAULT '{{}}'::jsonb,
            ingest_batch_id varchar(160),
            PRIMARY KEY (ts_code, factor_date, factor_name, source)
        )
        """
    )
    op.execute(f"SELECT create_hypertable('{_V2}', 'factor_date', if_not_exists => TRUE, migrate_data => TRUE)")

    # --- Stage 2:无损拷贝(NULL source → 'factor_service' 兜底,与 upsert COALESCE 一致) ----------
    op.execute(
        f"""
        INSERT INTO {_V2} (ts_code, factor_date, factor_name, factor_value, source, metadata, ingest_batch_id)
        SELECT ts_code, factor_date, factor_name, factor_value,
               COALESCE(source, 'factor_service'), metadata, ingest_batch_id
        FROM {_OLD}
        """
    )

    # --- Stage 3:无损硬门(fail-closed):行数 + per-source 分布 + 抽样 hash == old(COALESCE-aware) ---
    old_n = conn.execute(sa.text(f"SELECT COUNT(*) FROM {_OLD}")).scalar()
    new_n = conn.execute(sa.text(f"SELECT COUNT(*) FROM {_V2}")).scalar()
    if old_n != new_n:
        raise RuntimeError(f"[078] row count mismatch: old={old_n} v2={new_n}")

    dist_old = conn.execute(
        sa.text(f"SELECT COALESCE(source, 'factor_service') AS s, COUNT(*) FROM {_OLD} GROUP BY 1 ORDER BY 1")
    ).all()
    dist_new = conn.execute(sa.text(f"SELECT source AS s, COUNT(*) FROM {_V2} GROUP BY 1 ORDER BY 1")).all()
    if [tuple(r) for r in dist_old] != [tuple(r) for r in dist_new]:
        raise RuntimeError(f"[078] per-source distribution mismatch: old={dist_old} v2={dist_new}")

    # 抽样 ~5%（by hashtext(ts_code)）行的有序 md5;COALESCE-aware,old/v2 应逐字相等
    sample_old = conn.execute(
        sa.text(
            f"""
            SELECT md5(string_agg(r, ',' ORDER BY r)) FROM (
                SELECT ts_code || '|' || factor_date || '|' || factor_name || '|'
                       || COALESCE(source, 'factor_service') || '|' || COALESCE(factor_value::text, '') AS r
                FROM {_OLD} WHERE abs(hashtext(ts_code)) % 20 = 0
            ) t
            """
        )
    ).scalar()
    sample_new = conn.execute(
        sa.text(
            f"""
            SELECT md5(string_agg(r, ',' ORDER BY r)) FROM (
                SELECT ts_code || '|' || factor_date || '|' || factor_name || '|'
                       || source || '|' || COALESCE(factor_value::text, '') AS r
                FROM {_V2} WHERE abs(hashtext(ts_code)) % 20 = 0
            ) t
            """
        )
    ).scalar()
    if sample_old != sample_new:
        raise RuntimeError("[078] sample hash mismatch — copy not lossless; abort before swap")

    # --- Stage 4:索引(同 old 050 hot index + _composite_alpha source-aware 候选索引) -------------
    op.execute(
        f"""
        CREATE INDEX idx_{_V2}_source_date_name_value ON {_V2}(source, factor_date, factor_name)
        INCLUDE (factor_value) WHERE factor_value IS NOT NULL
        """
    )
    # _composite_alpha:WHERE source=:s AND factor_name='composite_score' AND ts_code=ANY ORDER BY ts_code,
    # factor_date DESC（DISTINCT ON ts_code 取最新）。候选索引;Codex EXPLAIN 定要不要保留/调整。
    op.execute(
        f"""
        CREATE INDEX idx_{_V2}_alpha_latest ON {_V2}(source, factor_name, ts_code, factor_date DESC)
        INCLUDE (factor_value) WHERE factor_value IS NOT NULL
        """
    )

    # --- Stage 5:压缩(7d policy 同 old;segment_by ts_code,factor_name 为改进、见 docstring) --------
    op.execute(f"ALTER TABLE {_V2} SET (timescaledb.compress, timescaledb.compress_segmentby = 'ts_code, factor_name')")
    op.execute(f"SELECT add_compression_policy('{_V2}', INTERVAL '7 days', if_not_exists => TRUE)")
    # 立即压缩历史 chunk(>7d)对齐 old 压缩态（若真库报 in-tx 限制,Codex 拆出 autocommit 跑）
    op.execute(
        f"""
        SELECT compress_chunk(c, if_not_compressed => TRUE)
        FROM show_chunks('{_V2}', older_than => INTERVAL '7 days') AS c
        """
    )

    # --- Stage 6:短事务 swap(old→_bak、v2→canonical);old 留 _bak,确认后手动 drop ----------------
    op.execute(f"ALTER TABLE {_OLD} RENAME TO {_BAK}")
    op.execute(f"ALTER TABLE {_V2} RENAME TO {_OLD}")


def downgrade() -> None:
    # 反 swap:canonical→v2、_bak→canonical、drop v2(回到 old 主键无 source)
    op.execute(f"ALTER TABLE {_OLD} RENAME TO {_V2}")
    op.execute(f"ALTER TABLE {_BAK} RENAME TO {_OLD}")
    op.execute(f"DROP TABLE IF EXISTS {_V2}")
