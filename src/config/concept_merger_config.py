"""C-0c 概念板块 → topic 归并 · denylist 双层(exact-set + pattern)+ 归并阈值常量。

定参依据:台账「C-0c denylist 定参 · 657 板块 dump」(Codex real-env 2026-07-07)+ 架构师采纳口径:
- **hard-deny**:指数/互联互通/机构持股(exact)· 地域 `*板块` · 交易状态(昨日*/ST/次新/破净/
  百元/低价)· 财报年份(`\\d{4}(年报|中报|季报)…`)· 市值标签(大/中/小盘股·机构重仓)。
- **行业分级Ⅱ/Ⅲ 尾缀不硬删**:标 low_priority(可归并到行业·避免误杀真产业链节点)。
- **长尾 1-4 票不按票数硬删**(保 emerging·票数作 LLM feature)。
"""
from __future__ import annotations

import re

GENERATED_BY = "LLM_CONCEPT_MERGER_v1"
TASK_TYPE = "concept_topic_merge"          # LLM task_type = 预算 feature 键(LLM_COST_BUDGET_PER_FEATURE_DAY)
RELATION_TYPE = "concept_member"           # 裁定②:不做上中下游·成员一律 concept_member
RELATION_STRENGTH_INIT = 0.5               # 裁定⑥:概念板块证据层级中低初值(C-1 拿强证据再上调)
MAX_LLM_CALLS = 2000                       # 护栏 belt:call-count 硬停(串行·簇分批≈十几次·远低)
BATCH_CLUSTERS_PER_CALL = 40               # REARCH ③:顺序累积每批簇数(~30-50·串行·每批依赖前批 topic 集)
TOPIC_CONTEXT_MAX_WITH_BOARDS = 150        # 钉子三:上下文带代表板块的 topic 上限·超出截断摘要保名字
TOPIC_CONTEXT_BOARDS_PER_TOPIC = 5         # 钉子三:每 topic 代表板块数(前 3-5)
PREMERGE_JACCARD = 0.9                     # 洞二:成分集重叠预归并阈值(删失样本·放高只并铁案)
PREMERGE_MIN_MEMBERS = 5                   # 洞二:两簇均 ≥N 票才可预归并(1-2 票同成分≠铁案·留 LLM)
BOARD_URL_TEMPLATE = "https://quote.eastmoney.com/bk/90.{bk_code}.html"  # 成员 evidence url(bk_code 空→null)

# ── hard-deny 第一层:exact-set(指数/互联互通/机构持股·dump 实名) ──
HARD_DENY_EXACT: frozenset[str] = frozenset(
    {
        "融资融券",
        "融资标的",
        "融券标的",
        "富时罗素",
        "深股通",
        "沪股通",
        "MSCI中国",
        "标准普尔",
        "深成500",
        "HS300_",
        "中证500",
        "上证50_",
        "上证180_",
        "创业板综",
        "证金持股",
        "QFII重仓",
        "养老金",
        "基金重仓",
        "社保重仓",
        "央国企改革",
        # v3(第 2 轮抽审残余):龙头组合/风格指数——exact 最稳(不用 指数$ 怕误杀真链)
        "茅指数",
        "宁组合",
        # ── v4(reseed 抽审·8 junk topic 溯源 dump c0c-reseed-per-topic-board-dump-20260708) ──
        # 风格 topic 种子(周期股桶里的白酒/农林牧渔等真行业不 deny·下轮增量自重聚消费 topic)
        "趋势股",
        "权重股",
        "周期股",
        # 行情形态(v3 ^破.+价股$ 不覆盖「破发股」——无「价」字)
        "近期新高",
        "百日新高",
        "历史新高",
        "超跌股",
        "破发股",
        "微利股",
        "反转股",
        # 地域/政策(无变体的 exact;带变体的走 pattern 组 region_policy)
        "一带一路",
        "京津冀",
        "东北振兴",
        "滨海新区",
        "长江三角",
        # 地域板块(catch-all `.+板块$` 退役·裁定包 2026-07-09):显式 31 省级行政区全集
        # (dump 29 名的确定超集·exact 匹配不存在名零成本零误杀);非「X板块」形地域词由
        # region_policy patterns(自贸/特区$/大开发$/^雄安/^成渝)+ exact(一带一路/京津冀等)覆盖。
        # legit「半导体板块」类产业链名自此不再被误杀(有单测)。
        "安徽板块", "北京板块", "福建板块", "甘肃板块", "广东板块", "广西板块", "贵州板块",
        "海南板块", "河北板块", "河南板块", "黑龙江板块", "湖北板块", "湖南板块", "吉林板块",
        "江苏板块", "江西板块", "辽宁板块", "内蒙古板块", "宁夏板块", "青海板块", "山东板块",
        "山西板块", "陕西板块", "上海板块", "四川板块", "天津板块", "西藏板块", "新疆板块",
        "云南板块", "浙江板块", "重庆板块",
        # 一级市场/股权持股标签(非产业链;参股X 走 ^参股 pattern 组)
        "创投",
        "独角兽",
        "IPO受益",
        "北交所概念",
        "股权转让",
        # v4 回炉②:风格/指数/交易属性残余(权重股/趋势股桶·review 显式决策)
        "中字头",
        "中特估",
        "央视50_",  # 尾下划线=东财原文
        "长期破净",
        "红利股",
        "红利破净股",
        "转债标的",
        "AB股",
        "股权激励",
        # 行业Ⅱ/Ⅲ low_priority 规则的显式例外——综合/Ⅱ/Ⅲ 全系无共同 driver、是垃圾抽屉行业、
        # 留着只会让 C-2 烧样本走 90 天归档,前置拦(防未来拿 C-0c v1「行业Ⅱ/Ⅲ 不硬删」质疑)
        "综合",
        "综合Ⅱ",
        "综合Ⅲ",
    }
)

# ── hard-deny 第二层:pattern(类别级·地域/交易状态/财报年份/市值 + v2 六类·据全 657 dump 抽审定参) ──
HARD_DENY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^昨日"), "trade_status"),  # 昨日涨停/昨日高振幅/昨日连板…
    (re.compile(r"^\*?ST"), "trade_status"),
    (re.compile(r"^(次新股|破净股|百元股|低价股|高价股|活跃股)$"), "trade_status"),
    (re.compile(r"^破.+价股$"), "trade_status"),  # v3:破增发价股/破发价股
    (re.compile(r"\d{4}\S{0,2}(年报|中报|季报)(预增|预减|扭亏|预盈|预亏|续盈|续亏|大幅增长)?"), "report_year"),
    # v3:价值股/成长股(风格标签)补进市值 exact 组(同类单 token 标签·裁向)
    (re.compile(r"^(大盘股|中盘股|小盘股|微盘股|机构重仓|价值股|成长股)$"), "market_cap"),
    # ── v2(抽审漏杀补·只命中噪声不误杀真产业链) ──
    (re.compile(r"风格$"), "style"),  # 科技风格/先进制造风格/成长风格
    (re.compile(r"热股$"), "hotness"),  # 东方财富热股
    (re.compile(r"最近.{0,2}板$|连板$"), "hotness"),  # 最近多板/N连板(补 ^昨日 之外的热度标签)
    (re.compile(r"^(深证|上证|创业|科创|中证|沪深|北证)\d*R?(成份|成分)?股?$"), "index_constituent"),  # 深证100R/上证380/创业成份/科创50/中证500
    (re.compile(r"^[大中小微]盘(成长|价值)$"), "size_style"),  # 大盘成长/中盘价值…(规模×风格)
    (re.compile(r"^AH股$|^A\+H"), "listing_venue"),  # 上市地标签
    (re.compile(r"^(题材股|行业龙头|龙头股)$|专精特新"), "theme_label"),  # 主题标签(专精特新=政策标签非产业链)
    # ── v4(reseed 抽审·地域政策/一级市场变体) ──
    (re.compile(r"自贸"), "region_policy"),  # 粤港/海南/湖北/上海自贸(+自贸区/港变体)
    (re.compile(r"特区$"), "region_policy"),  # 深圳特区/成渝特区
    (re.compile(r"大开发$"), "region_policy"),  # 西部大开发
    (re.compile(r"^雄安"), "region_policy"),  # 雄安新区
    (re.compile(r"^成渝"), "region_policy"),  # 成渝特区/成渝双城(特区$ 双保险·派工点名)
    (re.compile(r"^科创板做市"), "primary_market"),  # 科创板做市商/科创板做市股(两桶两变体)
    (re.compile(r"^参股"), "primary_market"),  # v4 回炉①:参股新三板/期货/券商/银行/保险(持股标签非产业链·零误杀已核)
)

# ── 不硬删·标低优先(可归并到行业·防误杀真节点):行业分级Ⅱ/Ⅲ 尾缀 ──
LOW_PRIORITY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[ⅡⅢ]$"), "industry_tier"),
)


def classify_board(name: str) -> tuple[str, str | None]:
    """板块名 → ('deny', reason) / ('low_priority', reason) / ('keep', None)。双层判定·纯函数。"""
    cleaned = (name or "").strip()
    if not cleaned:
        return "deny", "empty"
    if cleaned in HARD_DENY_EXACT:
        return "deny", "exact"
    for pattern, reason in HARD_DENY_PATTERNS:
        if pattern.search(cleaned):
            return "deny", reason
    for pattern, reason in LOW_PRIORITY_PATTERNS:
        if pattern.search(cleaned):
            return "low_priority", reason
    return "keep", None
