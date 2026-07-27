import pytest

from src.quant.factor_evaluation import evaluate_factor_panel


pytestmark = pytest.mark.unit


STYLE_FACTORS = (
    "size",
    "beta",
    "momentum",
    "residual_volatility",
    "nonlinear_size",
    "book_to_price",
    "liquidity",
    "earnings_yield",
    "growth",
    "leverage",
)


def _risk_exposures(industry: str, cap_bucket: int, day_index: int) -> dict[str, float]:
    return {
        factor: (
            (cap_bucket - 3) / 2
            if factor == "size"
            else (1.0 if industry == "银行" else -1.0)
            if factor == "beta"
            else (day_index - 3) / 2
            if factor == "momentum"
            else 0.1 * (idx + 1)
        )
        for idx, factor in enumerate(STYLE_FACTORS)
    }


def _golden_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    noise_scales = [0.001, 0.005, 0.004, 0.010, 0.008]
    for day_index, noise_scale in enumerate(noise_scales, start=1):
        trade_date = f"2026-06-{day_index:02d}"
        for industry in ["银行", "电子"]:
            industry_offset = 0 if industry == "银行" else 100_000
            for cap_bucket in range(1, 6):
                for member in range(4):
                    rows.append(
                        {
                            "trade_date": trade_date,
                            "ts_code": f"{day_index}{cap_bucket}{member:02d}.{industry}",
                            "industry": industry,
                            "total_mv": industry_offset + cap_bucket * 1000 + member,
                            "risk_exposures": _risk_exposures(industry, cap_bucket, day_index),
                            "factor_value": member + cap_bucket * 0.01,
                            "fwd_return": member * 0.01
                            + day_index * 0.001
                            + ((cap_bucket * member + day_index) % 3) * noise_scale,
                        }
                    )
    return rows


def test_factor_evaluation_bench_golden_metrics_are_deterministic() -> None:
    result = evaluate_factor_panel(
        _golden_rows(),
        factor="golden_alpha",
        higher_is_better=True,
        quantiles=5,
        min_samples_per_date=20,
    )

    assert result["samples"] == 200
    assert len(result["daily"]) == 5
    assert result["metrics"] == {
        "rank_ic": 0.916714,
        "raw_rank_ic": 0.918108,
        "icir": 22.492853,
        "t_stat": 50.295547,
        "decay_half_life_days": 0.6803,
        "quantile_monotonicity": 1.0,
        "long_short_spread": 0.03,
        "top_beats_bottom_ratio": 1.0,
    }
    assert result["summary"]["quantile_mean_returns"] == [0.01608, 0.006955, -0.00107, -0.008045, -0.01392]
    assert (
        result["coverage"]["neutralization"]["method"]
        == "winsorize_1_99_zscore_then_cap_weighted_risk_model_exposure_regression"
    )
    assert result["coverage"]["neutralization"]["neutralized_samples"] == 200
    assert result["coverage"]["neutralization"]["market_excess_return"] == "fwd_return_minus_same_day_market_mean"
    assert result["coverage"]["neutralization"]["preset"] == "full"
    assert result["coverage"]["neutralization"]["retained_style_factors"] == []
    assert result["coverage"]["neutralization"]["residual_exposure_check"]["risk_selected_max_abs"] == 0.0
