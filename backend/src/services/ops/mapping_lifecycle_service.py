"""C-0f 映射生命周期(激活/补升/归档·周级 job·人退出维护回路)。

前置:① 破环 shadow validation 已通——PROPOSED 打标进事件链(get_mapping_snapshot
include_proposed=True)→ candidate_impacts 生成影子 event_stock_impacts → market_validator 算
ts_event_returns → C-2 validate_all_mappings(无 status 过滤·现成)写 validation_stats。
本服务只**读** validation_stats、不改 C-2。

- **激活(③·topic 级·宽松起步一季收紧)**:PROPOSED topic 聚合成员 verdict_overall——
  ≥ACTIVATION_MIN_VALIDATED 个 validated 且 validated/(validated+not_significant) ≥
  ACTIVATION_RATIO(**分母=有结论成员·insufficient 不进分母**·命门:种子删失下按全体分母会被
  样本稀疏惩罚而非验证失败惩罚)→ topic→ACTIVE + validated 成员→ACTIVE;
  未 validated 成员留 PROPOSED(补升通道接手)。幂等:只扫 PROPOSED·已 ACTIVE 不重激活不降回。
- **补升(②·member-level·防永久孤儿)**:ACTIVE topic 下留 PROPOSED 的成员继续影子链攒样本,
  其 verdict_overall='validated' 后补升 PROPOSED→ACTIVE(含 C-0c 分给存量 ACTIVE topic 的成员)。
- **归档(④·拆 A/B 类·命门:别错杀慢热真主题)**:
  A 类(有样本·持续 not_significant·市场用脚投票映射不成立)→ 90 天归档;
  B 类(持续 insufficient/无 stats·driver 事件稀缺·非映射证伪)→ 180 天归档(政策/周期主题安静
  半年正常·一归档退出影子链·风口来了不在场=杀「发现视野外板块」初衷)。
  时钟=updated_at(写入即创建时间;C-2 回写不 bump updated_at·不会周周重置);不硬删留痕;
  ARCHIVED 复活通道在 concept_merger 写路径(重提议 ON CONFLICT 复活·anchor 放行 ARCHIVED)。
  topic 级:PROPOSED topic 下已无 ACTIVE/PROPOSED 成员且龄超 A 档 → 随成员归档。
- **调度**:周日 21:00(C-2 mapping_validation_scan 周日 20:00 之后·读到当周新鲜 verdict);
  job 返回**激活/归档/仍影子**三栏统计(KICKOFF 一季后收紧阈值的定参基线)。
"""
from __future__ import annotations

import logging
from typing import Any

from src.infrastructure.postgres import execute, fetch_all

logger = logging.getLogger(__name__)

ACTIVATION_MIN_VALIDATED = 3        # ③ 绝对门槛(防 1/1=100% 假阳性)
ACTIVATION_RATIO = 0.3              # ③ validated/(validated+not_significant) 比例门(宽松起步)
ARCHIVE_DAYS_NOT_SIGNIFICANT = 90   # ④ A 类:有样本持续不显著(市场证伪)
ARCHIVE_DAYS_INSUFFICIENT = 180     # ④ B 类:持续样本不足(事件稀缺·慢热主题延长观察)


def _proposed_topic_verdict_counts() -> list[dict[str, Any]]:
    """PROPOSED topic 聚合成员 verdict(仅 PROPOSED 成员·ARCHIVED/DEMOTED 不进聚合)。"""
    return fetch_all(
        # tenant-ok: 全局图谱聚合(生命周期扫描·非 user-scoped)。
        """
        SELECT t.topic,
               count(*) FILTER (WHERE m.validation_stats->>'verdict_overall' = 'validated') AS validated,
               count(*) FILTER (WHERE m.validation_stats->>'verdict_overall' = 'not_significant') AS not_significant
        FROM mapping_topics t
        JOIN a_share_mappings m ON m.topic = t.topic AND m.status = 'PROPOSED'
        WHERE t.status = 'PROPOSED'
        GROUP BY t.topic
        ORDER BY t.topic
        """,
        {},
    )


def activation_ready(validated: int, not_significant: int) -> bool:
    """③ 激活口径(纯函数):≥3 validated 且 validated/(validated+not_significant) ≥ 30%。

    分母=有结论成员(insufficient 不进分母·命门):topic 挂 20 成员 12 个永 insufficient,
    按全体分母 3/20=15% 永不达标——那是样本稀疏惩罚、不是验证失败惩罚。
    """
    if validated < ACTIVATION_MIN_VALIDATED:
        return False
    conclusive = validated + not_significant
    return conclusive > 0 and (validated / conclusive) >= ACTIVATION_RATIO


def _activate_topic(topic: str) -> int:
    execute(
        # tenant-ok: 全局 topic 表(激活·幂等:仅 PROPOSED→ACTIVE·不降回)。
        "UPDATE mapping_topics SET status = 'ACTIVE', updated_at = now() WHERE topic = :topic AND status = 'PROPOSED'",
        {"topic": topic},
    )
    rows = fetch_all(
        # tenant-ok: 全局图谱(validated 成员随 topic 升 ACTIVE;未 validated 留 PROPOSED→补升通道)。
        """
                -- 写口意图[a_share_mappings:C-0f-topic-激活升级]·status→ACTIVE·时钟:bump updated_at
        UPDATE a_share_mappings
        SET status = 'ACTIVE', updated_at = now()
        WHERE topic = :topic AND status = 'PROPOSED'
          AND validation_stats->>'verdict_overall' = 'validated'
        RETURNING id
        """,
        {"topic": topic},
    )
    return len(rows)


def _promote_validated_members() -> int:
    """② 补升通道(member-level·防永久孤儿):ACTIVE topic 下 PROPOSED 成员 validated → ACTIVE。"""
    rows = fetch_all(
        # tenant-ok: 全局图谱(补升·含 C-0c 分给存量 ACTIVE topic 的成员)。
        """
                -- 写口意图[a_share_mappings:C-0f-member-补升]·status→ACTIVE·时钟:bump updated_at
        UPDATE a_share_mappings m
        SET status = 'ACTIVE', updated_at = now()
        FROM mapping_topics t
        WHERE t.topic = m.topic AND t.status = 'ACTIVE'
          AND m.status = 'PROPOSED'
          AND m.validation_stats->>'verdict_overall' = 'validated'
        RETURNING m.id
        """,
        {},
    )
    return len(rows)


def _archive_members() -> dict[str, int]:
    """④ 归档拆 A/B 类(时钟=updated_at·C-2 回写不 bump → 不会周周重置)。"""
    archived_a = fetch_all(
        # tenant-ok: 全局图谱(A 类:有样本持续 not_significant=市场证伪·90 天)。
        """
                -- 写口意图[a_share_mappings:C-0f-归档A类]·status→ARCHIVED(not_significant 90 天)·时钟:bump updated_at(且谓词=updated_at 龄)
        UPDATE a_share_mappings
        SET status = 'ARCHIVED', updated_at = now()
        WHERE status = 'PROPOSED'
          AND validation_stats->>'verdict_overall' = 'not_significant'
          AND updated_at < now() - make_interval(days => CAST(:days_a AS integer))
        RETURNING id
        """,
        {"days_a": int(ARCHIVE_DAYS_NOT_SIGNIFICANT)},
    )
    archived_b = fetch_all(
        # tenant-ok: 全局图谱(B 类:持续 insufficient/无 stats=事件稀缺非证伪·延长观察 180 天)。
        """
                -- 写口意图[a_share_mappings:C-0f-归档B类]·status→ARCHIVED(insufficient 180 天)·时钟:bump updated_at(且谓词=updated_at 龄)
        UPDATE a_share_mappings
        SET status = 'ARCHIVED', updated_at = now()
        WHERE status = 'PROPOSED'
          AND (validation_stats IS NULL OR validation_stats->>'verdict_overall' IN ('insufficient', 'window_not_matured'))
          AND updated_at < now() - make_interval(days => CAST(:days_b AS integer))
        RETURNING id
        """,
        {"days_b": int(ARCHIVE_DAYS_INSUFFICIENT)},
    )
    archived_topics = fetch_all(
        # tenant-ok: 全局 topic 表(topic 随成员归档:已无 ACTIVE/PROPOSED 成员且龄超 A 档)。
        """
        UPDATE mapping_topics t
        SET status = 'ARCHIVED', updated_at = now()
        WHERE t.status = 'PROPOSED'
          AND t.updated_at < now() - make_interval(days => CAST(:days_t AS integer))
          AND NOT EXISTS (
              SELECT 1 FROM a_share_mappings m
              WHERE m.topic = t.topic AND m.status IN ('ACTIVE', 'PROPOSED')
          )
        RETURNING t.topic
        """,
        {"days_t": int(ARCHIVE_DAYS_NOT_SIGNIFICANT)},
    )
    return {
        "members_a": len(archived_a),
        "members_b": len(archived_b),
        "topics": len(archived_topics),
    }


def _shadow_counts() -> dict[str, int]:
    rows = fetch_all(
        # tenant-ok: 全局统计(仍影子=PROPOSED 存量·三栏之三)。
        """
        SELECT
            (SELECT count(*) FROM mapping_topics WHERE status = 'PROPOSED') AS topics,
            (SELECT count(*) FROM a_share_mappings WHERE status = 'PROPOSED') AS members
        """,
        {},
    )
    row = rows[0] if rows else {}
    return {"topics": int(row.get("topics") or 0), "members": int(row.get("members") or 0)}


def run_mapping_lifecycle() -> dict[str, Any]:
    """周级生命周期扫(C-2 之后跑):激活扫 + 补升 + 归档扫 → 三栏统计(激活/归档/仍影子)。"""
    activated_topics: list[str] = []
    activated_members = 0
    for row in _proposed_topic_verdict_counts():
        validated = int(row.get("validated") or 0)
        not_significant = int(row.get("not_significant") or 0)
        if activation_ready(validated, not_significant):
            activated_members += _activate_topic(str(row["topic"]))
            activated_topics.append(str(row["topic"]))
    promoted_members = _promote_validated_members()
    archived = _archive_members()
    shadow = _shadow_counts()
    result = {
        "activated": {"topics": len(activated_topics), "topic_names": activated_topics, "members": activated_members},
        "promoted_members": promoted_members,  # ② 补升通道(ACTIVE topic 下孤儿成员)
        "archived": archived,  # ④ A 类 90 天 / B 类 180 天 / topic 随成员
        "shadow": shadow,  # 仍影子(KICKOFF 收紧阈值定参基线)
    }
    if activated_topics or promoted_members or archived["members_a"] or archived["members_b"]:
        # 激活/归档改变 ACTIVE 集 → 快照(双档)最迟 TTL 内可见;主动失效让本进程即刻生效
        from src.services.ops.ashare_mapper_service import invalidate_mapping_snapshot_cache

        invalidate_mapping_snapshot_cache()
    logger.info("mapping lifecycle: %s", result)
    return result
