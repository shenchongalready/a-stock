# FD-2 Beta / Momentum 经济解释报告

日期: 2026-06-19  
范围: `FACTOR-DIRECTION-MONITOR-001` / FD-2  
口径: 只读消费已落库 `factor_returns`,主累计收益为算术和 `Σr`  
红线: 未改 RM 因子收益、暴露、协方差、中性化或正交化口径;未碰 `web/`;未为贴合先验改符号

## 1. 数据与方法

数据来源:

- 表: `factor_returns`
- 因子: `style:beta`, `style:momentum`
- 行数: 2574
- `style:beta`: 1298 个交易日,2021-02-02 .. 2026-06-16
- `style:momentum`: 1276 个交易日,2021-03-11 .. 2026-06-16

计算入口:

- `src/quant/risk_model/direction_monitor.py::factor_direction_report`
- `cumulative_return = Σr`,对齐 RM-6 `_cumulative_style_returns` 与 ATTR-2 可加贡献约定
- `compounded_cumulative_return = prod(1+r)-1`,仅作为显式复利参考
- `annualized_return = daily_mean * 252`
- PIT:仅使用 `trade_date <= window_end` 的已落库因子收益
- `top5_pos_pool_pct`:最大 5 个正收益日占所有正收益日收益池比例,用于判断是否被少数交易日支配

正交性前置证据:

- 参考 `docs/audits/rm6-confirm-2-weighted-orthogonality-and-seed-repair-20260618.md`
- 引擎标准化/正交化的决定性验收口径为市值加权 exposure correlation。
- 抽样日 2024-01-02、2024-08-13、2025-03-27、2025-11-05、2026-06-16 上,Beta x Size、ResidVol x Beta、ResidVol x Size、NLSize x Size、Liquidity x Size 的 cap-weighted correlation 均为数值零附近。
- 因此本报告将 Beta/Momentum 正收益视为当前样本的纯因子收益实证现象,不归因于 Size 等风格污染。等权相关只作诊断,不作为正交化失败证据。

## 2. 三窗口方向

| factor | window | obs | date range | Σr | annualized | t | IR | positive day % | top5 pos pool % |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|
| Beta | 1y | 252 | 2025-06-04 .. 2026-06-16 | 14.27% | 14.27% | 2.19 | 2.19 | 55.16% | 12.65% |
| Beta | 3y | 756 | 2023-05-04 .. 2026-06-16 | 24.60% | 8.20% | 1.87 | 1.08 | 51.85% | 8.56% |
| Beta | full | 1298 | 2021-02-02 .. 2026-06-16 | 31.96% | 6.21% | 2.18 | 0.96 | 52.47% | 5.85% |
| Momentum | 1y | 252 | 2025-06-04 .. 2026-06-16 | 7.71% | 7.71% | 2.04 | 2.04 | 55.95% | 12.31% |
| Momentum | 3y | 756 | 2023-05-04 .. 2026-06-16 | 20.02% | 6.67% | 2.78 | 1.61 | 56.22% | 4.40% |
| Momentum | full | 1276 | 2021-03-11 .. 2026-06-16 | 23.32% | 4.61% | 2.55 | 1.13 | 53.76% | 2.82% |

观察:

- Beta 三窗口均为正,full 样本 t=2.18,1y t=2.19。正收益不是单日尖峰:full 的 top5 正收益日仅占正收益池 5.85%。
- Momentum 三窗口也均为正,3y/full 的 t 值更清晰。full 的 top5 正收益日仅占 2.82%,说明不是少数交易日撑出来。
- Momentum 在 2021 较弱/略负,2024 后更强;Beta 也是 2024-2026 加速,但 2021/2022 也有弱正贡献。

## 3. 年度分段

| year | factor | obs | Σr | annualized | t | IR | positive day % | top5 pos pool % |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 2021 | Beta | 222 | 4.49% | 5.10% | 1.10 | 1.17 | 58.11% | 12.45% |
| 2021 | Momentum | 200 | -0.36% | -0.46% | -0.10 | -0.11 | 50.50% | 13.20% |
| 2022 | Beta | 242 | 3.83% | 3.99% | 0.80 | 0.82 | 51.24% | 12.61% |
| 2022 | Momentum | 242 | 1.56% | 1.63% | 0.40 | 0.41 | 50.00% | 10.20% |
| 2023 | Beta | 242 | 0.15% | 0.16% | 0.04 | 0.04 | 49.17% | 14.38% |
| 2023 | Momentum | 242 | 3.33% | 3.47% | 0.89 | 0.91 | 52.89% | 13.45% |
| 2024 | Beta | 242 | 6.94% | 7.22% | 0.74 | 0.76 | 50.00% | 19.57% |
| 2024 | Momentum | 242 | 8.47% | 8.82% | 1.80 | 1.84 | 58.68% | 10.65% |
| 2025 | Beta | 243 | 8.27% | 8.58% | 1.17 | 1.19 | 53.50% | 14.48% |
| 2025 | Momentum | 243 | 5.36% | 5.56% | 1.60 | 1.62 | 52.67% | 11.80% |
| 2026YTD | Beta | 107 | 8.28% | 19.49% | 1.64 | 2.52 | 54.21% | 23.99% |
| 2026YTD | Momentum | 107 | 4.96% | 11.67% | 1.74 | 2.67 | 61.68% | 22.37% |

观察:

- Beta: 2021/2022 弱正,2023 近零,2024-2026 明显转强。2026YTD 样本较短,top5 占比升高,不能单独外推。
- Momentum: 2021 负、2022/2023 弱正,2024-2026 连续正贡献。它的 full 正收益主要来自 2024 以后,更符合 regime 驱动特征。

## 4. Regime-like 分段

| segment | dates | factor | obs | Σr | annualized | t | IR | positive day % | top5 pos pool % |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 2022 bear | 2022-01-01 .. 2022-10-31 | Beta | 198 | 2.37% | 3.01% | 0.54 | 0.60 | 50.00% | 14.87% |
| 2022 bear | 2022-01-01 .. 2022-10-31 | Momentum | 198 | 3.98% | 5.07% | 1.12 | 1.26 | 51.52% | 11.47% |
| 2024 rebound | 2024-02-05 .. 2024-05-20 | Beta | 65 | 4.99% | 19.33% | 0.91 | 1.79 | 60.00% | 32.09% |
| 2024 rebound | 2024-02-05 .. 2024-05-20 | Momentum | 65 | 2.11% | 8.19% | 0.78 | 1.54 | 61.54% | 27.83% |
| 2024 policy rally | 2024-09-24 .. 2024-10-08 | Beta | 6 | 8.52% | 357.76% | 2.10 | 13.61 | 100.00% | 98.99% |
| 2024 policy rally | 2024-09-24 .. 2024-10-08 | Momentum | 6 | -1.27% | -53.44% | -0.91 | -5.87 | 16.67% | 100.00% |
| 2024-2026 positive regime | 2024-01-01 .. 2026-06-16 | Beta | 592 | 23.48% | 10.00% | 1.85 | 1.20 | 52.20% | 9.79% |
| 2024-2026 positive regime | 2024-01-01 .. 2026-06-16 | Momentum | 592 | 18.79% | 8.00% | 2.92 | 1.90 | 56.76% | 5.42% |

观察:

- 2024-09 政策反弹段对 Beta 正贡献极大,但 full 样本 top5 占比不高,说明 Beta 正号不是只由这 6 天造成。
- Momentum 在 2024-09 政策反弹段为负,但 2024-2026 整体显著为正。这说明 Momentum 的正号更像趋势/风险偏好阶段的连续累积,不是单一政策脉冲。

## 5. 公开研究口径对照

参考资料:

- MSCI CNE5 fact sheet: 官方 CNE5 资料展示 Size、Beta、Momentum 等 CNE5 风格因子的累计收益曲线,并把 CNE5 定位为中国 A 股风险/风格模型。
- Atlantis Press 2022 CNE5 stock-selection paper: 描述 CNE5 为 1 个 country、10 个 style、32 个 industry 的结构;style 包括 Beta、Momentum、Size、Earnings Yield、Residual Volatility、Growth、Book-to-Price、Leverage、Liquidity、Non-linear Size;该研究还把 Beta、Earnings Yield、Growth、Liquidity、Non-linear Size列为样本中较有解释力/有效性的因子。
- Emerging Markets Finance and Trade 2020 beta anomaly paper: A 股存在 beta anomaly 的证据,即高 beta 股票未来收益偏低,且异质信念与套利限制是解释变量。
- SSRN 2021 A-share anomalies paper: 价值、风险、交易类 anomalies 在 A 股有较多延续性;size、quality、past return 证据较弱,但 residual momentum / reversal 是例外。
- Research Affiliates/Rayliant 2019 China A-share anomalies deck: 对中国 A 股动量给出弱或反向证据,短期/长期 reversal 更强。
- S&P DJI 2015 A-share factor strategy paper: Momentum 组合在上涨市场中表现更好;其 momentum 定义为六个月风险调整价格收益,与 CNE5 RSTR 不同。

口径提醒:

- 本引擎的 Beta/Momentum 是 CNE5 风格因子收益,来自横截面回归后的纯因子收益,不是直接可投资的低 beta 或 momentum 指数组合收益。
- Momentum 的公开研究经常使用 6/12 个月价格动量、短期反转或指数化组合;CNE5 RSTR 的具体暴露定义、横截面回归、中性化和行业/country 控制会改变方向。
- Beta anomaly 文献通常问的是"低 beta 组合是否跑赢高 beta 组合";本报告观察的是 CNE5 `style:beta` 因子收益在 2021-2026 样本内的横截面价格,二者不是完全同义。

## 6. 判定

### Beta

判定: **文献口径差异 + 本样本实证正溢价;不升级构造复查。**

依据:

- 三窗口均为正:full `Σr=31.96%`, `t=2.18`;3y `Σr=24.60%`, `t=1.87`;1y `Σr=14.27%`, `t=2.19`。
- 年度分段显示 2021/2022 弱正、2023 近零、2024-2026 转强。2024-09 政策反弹是强正段,但 full 样本 top5 正收益日占比仅 5.85%,不是单点伪像。
- cap-weighted 正交性已验收为数值零附近,因此当前证据不支持"Beta 正号来自 Size 污染"。
- 外部研究有两类口径并存:一类 A 股 beta anomaly 支持低 beta 溢价,另一类 CNE5 风格研究与官方 CNE5 曲线允许 Beta 因子在特定样本中为正。因此当前更像口径差异与 2024 后 regime 共同驱动,不是明确实现错误。

后续:

- 继续滚动监测;若 FD-3 后 cap-weighted 正交性仍统一干净,且后续窗口 Beta 正号延续,记录为样本实证而非 blocker。
- 只有在未来出现 cap-weighted 暴露相关异常、t 值爆表、或 Beta 因子收益与持久化暴露/回归口径不一致时,才升级构造复查。

### Momentum

判定: **regime 驱动 + 文献口径差异;不升级构造复查。**

依据:

- 三窗口均为正:full `Σr=23.32%`, `t=2.55`;3y `Σr=20.02%`, `t=2.78`;1y `Σr=7.71%`, `t=2.04`。
- 2021 轻微为负,2022/2023 弱正,2024-2026 明显转强;2024-2026 segment `Σr=18.79%`, `t=2.92`。
- 正贡献不由少数日支配:full top5 正收益日占比 2.82%,3y 为 4.40%。2024-09 政策反弹段 Momentum 为负,因此其正号不是单一政策反弹日造成。
- 公开资料对 A 股动量的结论分歧较大:传统 price momentum 可能弱或反转,但上涨市场/风险调整 momentum 也可能阶段性有效。CNE5 pure factor return 与常见动量组合定义不同,不能直接按"动量应为负"判实现错误。

后续:

- 继续按 FD-1 监测 1y/3y/full 与年度贡献集中度。
- 若后续正收益只集中于少数交易日、或与 cap-weighted 正交性/回归口径出现矛盾,再升级构造复查;当前先记为样本实证 + regime 驱动。

## 7. 结论

FD-2 不把 Beta/Momentum 的正号强行解释成长期稳态 anchor,也不把它直接判为构造 bug:

- **Beta**: 当前样本内为正且有统计强度;与低 beta anomaly 的先验存在口径差异,并受 2024-2026 regime 支撑。分类为 `文献口径差异 + 本样本实证正溢价`。
- **Momentum**: 当前样本内为正,主要由 2024 后连续贡献支撑;与 A 股传统动量弱/反转文献存在定义差异。分类为 `regime 驱动 + 文献口径差异`。
- **构造疑点**: 目前未触发。RM-002-B/CONFIRM-2 已证明重点正交对 cap-weighted correlation 数值零附近;本报告未发现需要立即改 RM 构造或重算因子收益的证据。

## 8. 参考链接

- MSCI, Barra China Equity Model (CNE5): https://www.msci.com/www/fact-sheet/barra-china-equity-model-cne5-/0161591697
- Cai, Research on MSCI Barra CNE5 Model and Stock Selection, Atlantis Press, 2022: https://www.atlantis-press.com/article/125973979.pdf
- Chen, Huang, Qiu, Heterogeneous Beliefs and the Beta Anomaly in the Chinese A-share Stock Market, Emerging Markets Finance and Trade, 2020: https://www.efdinitiative.org/publications/heterogeneous-beliefs-and-beta-anomaly-chinese-share-stock-market
- Jansen, Swinkels, Zhou, Anomalies in the China A-share Market, SSRN, 2021: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3810114
- Research Affiliates / Rayliant, Behavioural Finance Anomalies in China A Shares, 2019: https://www.researchaffiliates.com/content/dam/ra/events/2019/london-symposium/Hsu-Behavioural%20Finance%20Anomalies%20In%20China%20A%20Shares.pdf
- S&P DJI, Examining Factor Strategies in China's A-Share Market, 2015: https://www.spglobal.com/spdji/en/documents/research/research-examining-factor-strategies-in-china-a-share-market.pdf
- MSCI China A Momentum Index: https://www.msci.com/indexes/index/720356/msci-china-a-momentum-index
