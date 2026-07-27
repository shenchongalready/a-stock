"""task#17 第3批·factor/news — NewsPostprocessBackfillRequest schema **行为** test。

替 test_task_infra 的 Field 源串 golden(limit/object_limit/object_workers 的 default/ge/le 字面量),
强化:真实例化断默认 + 越界 ValidationError —— 证校验真生效(非源码字面量在,改 bound 即红)。
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.domain.schemas import NewsPostprocessBackfillRequest

pytestmark = pytest.mark.unit


def test_news_postprocess_request_defaults():
    r = NewsPostprocessBackfillRequest()
    assert (r.limit, r.object_limit, r.object_workers) == (20000, 5000, 32)
    assert r.run_until_empty is True and r.max_rounds == 200


@pytest.mark.parametrize(
    "kw",
    [
        {"limit": 50001},        # le=50000
        {"limit": 0},            # ge=1
        {"object_workers": 33},  # le=32
        {"object_limit": 10001},  # le=10000
    ],
)
def test_news_postprocess_request_bounds_rejected(kw):
    with pytest.raises(ValidationError):
        NewsPostprocessBackfillRequest(**kw)
