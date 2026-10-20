# Beneish A-share Validation Audit (PIT, Read-only)

Date: 2026-06-23  
Branch: `codex/fund-score-beneish-validation`  
Scope: read-only validation of Beneish M-Score predictive evidence in A-shares. No scorer/default/threshold/weight changes.

## Executive Summary

This audit does **not** find enough A-share evidence to treat the Beneish flag as a validated “manipulation” label.

- Fraud-proxy validation: the available structured labels are weak. Using PIT news-title proxies, `M > -2.22` did **not** show positive lift for restatement/correction, audit-opinion, penalty/investigation, ST/delist, or combined proxy events. Most odds ratios were below or near 1.0.
- Stricter threshold `M > -1.78` showed mild lift for ST/delist keyword proxies, but the confidence interval is wide and the proxy itself is noisy.
- Economic validation: higher M had negative forward-return Rank IC directionally, but style-neutralized IC was not statistically significant in this short validation window.
- Conclusion: keep Beneish as a continuous accounting-risk diagnostic with low-confidence caveat. Do not render its flag as a definitive A-share manipulation accusation.

## Data Availability Inventory

| Proxy axis | Current availability | PIT usability | Notes |
|---|---:|---|---|
| ST / *ST status | `stock_metadata.status` is current snapshot only; title keyword proxy available in `news_articles` | Weak | No historical ST regime table found. News proxy uses `published_at`. |
| Delisting | `instruments` has only 1 row; title keyword proxy available | Weak | No broad historical delisting table found. |
| Restatement/correction | `news_articles.title` and `announcement_insights.title` keyword matches | Medium-weak | `news_articles.published_at` usable. `announcement_insights.parsed_at` is ingest time and not used as event time. |
| Audit opinion | title keywords `非标` / `审计意见` | Weak | No structured audit-opinion table found. |
| CSRC penalty/reprimand | title keywords `处罚` / `立案` / `谴责` | Weak | No structured CSRC penalty table found. |
| Forward return | `ts_daily_quotes.close` | Usable proxy | Table has no adjusted close column in this branch; economic check uses close-based forward return, not a final qfq production factor result. |
| Risk exposures | `factor_exposures` persisted 10 style factors | Partial | Style-neutralized IC was computed. Full industry/country neutralization was not available from this table. |

Linked news proxy rows found through `news_articles` + `news_stock_links`: 4,779 rows.

| Proxy category | Linked rows |
|---|---:|
| Restatement/correction (`重述` / `更正` / `会计差错`) | 2,417 |
| Penalty/investigation (`处罚` / `立案` / `谴责`) | 1,004 |
| Audit opinion (`非标` / `审计意见`) | 514 |
| ST/delist keyword (`ST` / `*ST` / `退市`) | 746 |

## Methodology

PIT scoring:

- Beneish was computed from already-announced financial vintages only: `ann_date <= as_of`.
- Research period basis was forced to TTM for this validation, using the existing TTM code path. This is a validation choice, not a production default change.
- As-of snapshots: `2023-09-28`, `2023-12-29`, `2024-05-31`, `2024-08-30`, `2024-11-29`, `2025-05-30`, `2025-06-30`, `2025-12-18`.
- Thresholds tested: Beneish original `M > -2.22`; stricter `M > -1.78`.

Proxy outcomes:

- For each stock/as-of observation, the audit checked whether a linked proxy-news event occurred in `(as_of, as_of + horizon]`.
- Horizons: T+6m and T+12m. T+12m was only computed where the horizon was covered by available data through 2026-06-18.
- Odds ratios use a 0.5 Haldane-Anscombe correction and approximate 95% CI.

Economic axis:

- Market-excess Rank IC: Spearman correlation between M and close-based forward return minus same-snapshot equal-weight mean return.
- Style-neutralized Rank IC: both M and forward return were residualized on persisted 10 style exposures (`beta`, `book_to_price`, `earnings_yield`, `growth`, `leverage`, `liquidity`, `momentum`, `nonlinear_size`, `residual_volatility`, `size`) before Spearman IC.
- Because persisted industry/country exposures were not available in `factor_exposures`, this is style-neutralized evidence, not a full production RM-neutralized factor admission run.

## PIT Coverage

| as_of | rows with statement data | Beneish ok | insufficient | flag `>-2.22` | flag `>-1.78` | typical anchor |
|---|---:|---:|---:|---:|---:|---|
| 2023-09-28 | 6,325 | 2,686 | 3,639 | 895 | 387 | 2023H1 vs 2022H1 |
| 2023-12-29 | 6,361 | 2,686 | 3,675 | 895 | 387 | 2023H1 vs 2022H1 |
| 2024-05-31 | 6,383 | 2,947 | 3,436 | 915 | 392 | FY2023 vs FY2022 |
| 2024-08-30 | 6,421 | 2,790 | 3,631 | 847 | 352 | FY2023 / 2024H1 mixed by TTM completeness |
| 2024-11-29 | 6,466 | 2,788 | 3,678 | 860 | 350 | 2024H1 vs 2023H1 |
| 2025-05-30 | 6,540 | 4,251 | 2,289 | 1,315 | 492 | FY2024 vs FY2023 |
| 2025-06-30 | 6,546 | 4,252 | 2,294 | 1,314 | 492 | FY2024 vs FY2023 |
| 2025-12-18 | 6,869 | 4,198 | 2,671 | 1,177 | 451 | 2025H1 / FY2024 by completeness |

Coverage improves after the 2021-2023 fundamental backfill, but a large part of the universe remains insufficient because Beneish requires all eight components, especially strict depreciation coverage for DEPI.

## Fraud-proxy Lift

### T+6m

| outcome proxy | threshold | flagged n/event/rate | unflagged n/event/rate | odds ratio | 95% CI |
|---|---|---:|---:|---:|---:|
| restatement/correction | `M > -2.22` | 8,218 / 264 / 3.21% | 18,380 / 641 / 3.49% | 0.92 | [0.79, 1.06] |
| restatement/correction | `M > -1.78` | 3,303 / 130 / 3.94% | 23,295 / 775 / 3.33% | 1.19 | [0.99, 1.44] |
| audit opinion | `M > -2.22` | 8,218 / 40 / 0.49% | 18,380 / 170 / 0.92% | 0.53 | [0.38, 0.75] |
| audit opinion | `M > -1.78` | 3,303 / 21 / 0.64% | 23,295 / 189 / 0.81% | 0.80 | [0.51, 1.25] |
| penalty/investigation | `M > -2.22` | 8,218 / 209 / 2.54% | 18,380 / 516 / 2.81% | 0.90 | [0.77, 1.06] |
| penalty/investigation | `M > -1.78` | 3,303 / 103 / 3.12% | 23,295 / 622 / 2.67% | 1.18 | [0.95, 1.46] |
| ST/delist keyword | `M > -2.22` | 8,218 / 70 / 0.85% | 18,380 / 198 / 1.08% | 0.79 | [0.60, 1.04] |
| ST/delist keyword | `M > -1.78` | 3,303 / 44 / 1.33% | 23,295 / 224 / 0.96% | 1.40 | [1.02, 1.94] |
| any proxy | `M > -2.22` | 8,218 / 514 / 6.25% | 18,380 / 1,299 / 7.07% | 0.88 | [0.79, 0.98] |
| any proxy | `M > -1.78` | 3,303 / 251 / 7.60% | 23,295 / 1,562 / 6.71% | 1.15 | [1.00, 1.32] |

### T+12m

| outcome proxy | threshold | flagged n/event/rate | unflagged n/event/rate | odds ratio | 95% CI |
|---|---|---:|---:|---:|---:|
| restatement/correction | `M > -2.22` | 5,727 / 371 / 6.48% | 12,421 / 903 / 7.27% | 0.88 | [0.78, 1.00] |
| restatement/correction | `M > -1.78` | 2,360 / 168 / 7.12% | 15,788 / 1,106 / 7.01% | 1.02 | [0.86, 1.21] |
| audit opinion | `M > -2.22` | 5,727 / 79 / 1.38% | 12,421 / 331 / 2.66% | 0.51 | [0.40, 0.66] |
| audit opinion | `M > -1.78` | 2,360 / 44 / 1.86% | 15,788 / 366 / 2.32% | 0.81 | [0.59, 1.11] |
| penalty/investigation | `M > -2.22` | 5,727 / 264 / 4.61% | 12,421 / 694 / 5.59% | 0.82 | [0.71, 0.95] |
| penalty/investigation | `M > -1.78` | 2,360 / 129 / 5.47% | 15,788 / 829 / 5.25% | 1.05 | [0.87, 1.27] |
| ST/delist keyword | `M > -2.22` | 5,727 / 85 / 1.48% | 12,421 / 224 / 1.80% | 0.82 | [0.64, 1.06] |
| ST/delist keyword | `M > -1.78` | 2,360 / 50 / 2.12% | 15,788 / 259 / 1.64% | 1.31 | [0.96, 1.77] |
| any proxy | `M > -2.22` | 5,727 / 647 / 11.30% | 12,421 / 1,676 / 13.49% | 0.82 | [0.74, 0.90] |
| any proxy | `M > -1.78` | 2,360 / 296 / 12.54% | 15,788 / 2,027 / 12.84% | 0.97 | [0.86, 1.11] |

Interpretation: the original `-2.22` threshold does not lift the available proxy-event incidence. The stricter `-1.78` threshold has a mild ST/delist keyword signal at T+6m, but this is not enough to validate the flag as an A-share fraud classifier because the proxy is keyword-noisy and the 12m confidence interval crosses 1.

## Economic Validation

High M is expected to be bad; therefore a negative IC of M vs forward return is the expected direction.

| horizon | periods | market-excess Rank IC mean | ICIR | t-stat | one-factor BH q (normal approx) | positive periods |
|---|---:|---:|---:|---:|---:|---:|
| 6m | 7 | -0.0286 | -0.528 | -1.396 | 0.163 | 2 |
| 12m | 6 | -0.0462 | -0.795 | -1.947 | 0.051 | 2 |

Style-neutralized check:

| horizon | periods | style-neutral Rank IC mean | ICIR | t-stat | one-factor BH q (normal approx) | positive periods |
|---|---:|---:|---:|---:|---:|---:|
| 6m | 6 | -0.0247 | -0.516 | -1.265 | 0.206 | 2 |
| 12m | 5 | -0.0314 | -0.558 | -1.248 | 0.212 | 2 |

Per-period style-neutral ICs were mixed:

| horizon | as_of | n | exposure_date | style-neutral Rank IC |
|---|---:|---:|---:|---:|
| 6m | 2023-12-29 | 2,367 | 2023-12-29 | 0.0011 |
| 6m | 2024-05-31 | 2,597 | 2024-05-31 | -0.1196 |
| 6m | 2024-08-30 | 2,533 | 2024-08-30 | -0.0179 |
| 6m | 2024-11-29 | 2,530 | 2024-11-29 | -0.0062 |
| 6m | 2025-05-30 | 3,884 | 2025-05-30 | -0.0178 |
| 6m | 2025-06-30 | 3,891 | 2025-06-30 | 0.0120 |
| 12m | 2023-12-29 | 2,362 | 2023-12-29 | -0.1026 |
| 12m | 2024-05-31 | 2,590 | 2024-05-31 | -0.0794 |
| 12m | 2024-08-30 | 2,534 | 2024-08-30 | -0.0085 |
| 12m | 2024-11-29 | 2,531 | 2024-11-29 | 0.0249 |
| 12m | 2025-05-30 | 3,889 | 2025-05-30 | 0.0086 |

Interpretation: the economic axis points in the expected direction, but after style neutralization the sample is not significant enough to call Beneish validated for A-share return prediction. A proper production-grade factor admission should rerun this as a persisted factor through the full factor-evaluation harness with qfq returns and full RM industry/country neutralization.

## Honest Conclusion

Recommended wording for product/research surfaces:

- Use: “Beneish M-Score accounting-risk diagnostic; higher values may indicate higher earnings-quality risk. The published US threshold is shown as a low-confidence reference and is not A-share validated.”
- Avoid: “manipulation detected”, “fraud confirmed”, “validated A-share manipulation flag”.
- Current confidence: **low for binary fraud flag**, **low-to-medium as a continuous cautionary accounting-risk signal** because economic IC is directionally negative but not statistically conclusive in this sample.

Follow-up to make the validation stronger:

1. Add structured historical ST/*ST, delisting, audit opinion, restatement, and CSRC sanction tables with event dates.
2. Rerun economic validation using qfq forward returns and full RM industry/country/style neutralization.
3. Revisit the threshold only after structured labels exist; do not tune the threshold to noisy news-keyword proxies.

