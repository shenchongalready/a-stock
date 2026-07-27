from src.services.factor import factor_service
from src.services.news.models import NewsItem
from src.services.news.query import _attach_keyword_rule_inference


def test_df2_missing_factor_counts_as_neutral_score_in_composite() -> None:
    stats = factor_service._composite_from_factors(
        [
            {"key": "valuation", "score": 100},
            {"key": "quality", "score": None},
        ],
        {"valuation": 0.5, "quality": 0.5},
    )

    assert stats["score"] == 75.0
    assert stats["coverage"] == 0.5
    assert stats["covered_weight"] == 0.5
    assert stats["missing_weight"] == 0.5


def test_df2_missing_factor_neutral_anchor_is_visible_and_neutral() -> None:
    assert factor_service.anchors.MISSING_FACTOR_NEUTRAL_SCORE == 50.0


def test_df3_news_keyword_classification_item_is_marked_as_rule_based() -> None:
    item = NewsItem(
        title="公司业绩大增",
        summary=None,
        content=None,
        source="sina_roll",
        url=None,
        published_at=None,
        sentiment="POSITIVE",
        impact_level="HIGH",
    )

    assert item.inference_method == "keyword_rule"
    assert item.sentiment_inference_method == "keyword_rule"
    assert item.impact_level_inference_method == "keyword_rule"
    assert "启发式关键词规则" in (item.inference_evidence or "")


def test_df3_news_query_rows_expose_keyword_rule_inference() -> None:
    rows = _attach_keyword_rule_inference(
        [
            {
                "id": 1,
                "title": "重大重组进展",
                "sentiment": "POSITIVE",
                "impact_level": "HIGH",
            }
        ]
    )

    assert rows[0]["inference_method"] == "keyword_rule"
    assert rows[0]["sentiment_inference_method"] == "keyword_rule"
    assert rows[0]["impact_level_inference_method"] == "keyword_rule"
    assert "非模型判断" in rows[0]["inference_evidence"]
