"""news_articles.search_vector 表达式唯一真相(ST-3 案 B·2026-07-10 裁定)。

权重序 A(title)/ B(summary)/ C(content)/ D(source, news_type)= 搜索排序口径命门——
原三处(pg_writer 单条刷新 / postprocess 批量补 / search backfill)逐字复制,任一份漂移
即排序口径分叉。**禁本地复制 setweight 表达式,一律引用本模块**(闭集测钉)。
"""
from __future__ import annotations


def search_vector_expr(alias: str = "") -> str:
    """渲染 search_vector 赋值右值;alias 为表别名(批量 CTE 场景传 "a"·单条场景传 "")。"""
    p = f"{alias}." if alias else ""
    return (
        f"setweight(to_tsvector('simple', COALESCE({p}title, '')), 'A') ||\n"
        f"            setweight(to_tsvector('simple', COALESCE({p}summary, '')), 'B') ||\n"
        f"            setweight(to_tsvector('simple', COALESCE({p}content, '')), 'C') ||\n"
        f"            setweight(to_tsvector('simple', COALESCE({p}source, '')), 'D') ||\n"
        f"            setweight(to_tsvector('simple', COALESCE({p}news_type, '')), 'D')"
    )
