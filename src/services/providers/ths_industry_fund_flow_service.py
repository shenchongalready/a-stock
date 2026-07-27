"""同花顺行业资金流(hyzjl)——行业资金流备胎链一备(2026-07-15)。

链路裁定(台账「行业资金流备胎源探针」段·Codex-DB real-env 10/10·latency 13-81ms):
clist(主)→ ★本模块(一备)→ stockstar(末备)→ last-good cache(终兜底)。

请求构造(Codex-DB 重放成功·2026-07-15 三件交付):
- URL 全控制项在 path 无 query:.../funds/hyzjl/field/tradezdf/order/desc/page/{n}/ajax/1/free/1/
- 真分页由 span.page_info "1/2" 驱动(page1=50 数据行+1 表头·page2=40);
- 响应 text/html charset=gbk(+可能 gzip)→ GB18030 解码·table.m-table 跳 thead·11 列;
- ★单位命门:流入/流出/净额=亿元 → ×1e8 对齐 clist 径 items 数值口径。
- hexin-v token:node subprocess 软依赖(裁定)——vendor ths.js(akshare MIT·data/ths.js)
  经 `node -` stdin 执行取 60 位 token·每页重新生成·node 路径 THS_NODE_BIN env 可覆盖;
  生成失败(无 node/执行错)= typed error → 链层自动降 stockstar/cache(不硬拉 py JS 引擎·
  py_mini_racer ARM 坏勿用)。

★口径红线(Codex-DB 提·架构师认):同花顺「净额」≠东财「主力净额(f62)」——不可伪装
同口径:`main_net_pct=None` 不补造、`SOURCE="ths_hyzjl"`、响应级 source_quality=
"degraded_semantics"(由链层标注)。
"""
from __future__ import annotations

import gzip
import logging
import re
import subprocess
from html import unescape
from pathlib import Path
from typing import Any, Callable

from src.config.runtime_env import runtime_env_str
from src.infrastructure.http_client import get_shared_http_client
from src.utils.coercion import to_float_loose_dash as _to_float

logger = logging.getLogger(__name__)

SOURCE = "ths_hyzjl"
_URL_TEMPLATE = "https://data.10jqka.com.cn/funds/hyzjl/field/tradezdf/order/desc/page/{page}/ajax/1/free/1/"
_REFERER = "https://data.10jqka.com.cn/funds/hyzjl/"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/90.0.4430.212 Safari/537.36"
_THS_JS_PATH = Path(__file__).resolve().parent / "data" / "ths.js"
_MAX_PAGES = 5  # 探针实测 1/2·上限保险防 page_info 解析漂移失控
_TOKEN_LEN = 60  # 探针/本机复核:v() 恒 60 位
_YI = 1e8  # 亿 → 元(★单位命门:不换算前端错 8 个量级)


class ThsIndustryFundFlowError(RuntimeError):
    """Raised when the hyzjl surface cannot return usable rows."""


def _hexin_v_token() -> str:
    """动态 hexin-v:vendor ths.js 经 node subprocess 执行 v()(软依赖裁定·每页重新生成)。"""
    try:
        source = _THS_JS_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        raise ThsIndustryFundFlowError(f"ths.js vendor file unavailable: {exc}") from exc
    node_bin = runtime_env_str("THS_NODE_BIN") or "node"
    try:
        proc = subprocess.run(
            [node_bin, "-"],
            input=source + "\nconsole.log(v());",
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:  # 无 node/超时 → 链层降级
        raise ThsIndustryFundFlowError(f"hexin-v generation failed: {exc}") from exc
    token = (proc.stdout or "").strip().splitlines()[-1].strip() if (proc.stdout or "").strip() else ""
    if proc.returncode != 0 or len(token) != _TOKEN_LEN:
        raise ThsIndustryFundFlowError(
            f"hexin-v generation failed: rc={proc.returncode} token_len={len(token)} stderr={(proc.stderr or '')[:120]}"
        )
    return token


def _strip_tags(cell: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", "", unescape(cell))).strip()


def _pct(value: str) -> float | None:
    return _to_float(value.replace("%", "").strip())


def _parse_hyzjl_html(html: str) -> dict[str, Any]:
    """解析一页:table.m-table 跳 thead·列序=序号/行业/行业指数/涨跌幅/流入(亿)/流出(亿)/
    净额(亿)/公司家数/领涨股/领涨股涨跌幅/当前价;span.page_info "cur/total" 驱动分页。"""
    total_pages: int | None = None
    page_info = re.search(r'class="page_info"[^>]*>\s*(\d+)\s*/\s*(\d+)', html)
    if page_info:
        total_pages = int(page_info.group(2))
    table = re.search(r'<table[^>]*class="[^"]*m-table[^"]*"[^>]*>(.*?)</table>', html, flags=re.S)
    body = table.group(1) if table else ""
    body = re.sub(r"<thead>.*?</thead>", "", body, flags=re.S)  # 跳表头(探针「51」含表头的由来)
    rows: list[dict[str, Any]] = []
    for tr in re.finditer(r"<tr[^>]*>(.*?)</tr>", body, flags=re.S):
        cells = [_strip_tags(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", tr.group(1), flags=re.S)]
        if len(cells) < 10:
            continue
        inflow = _to_float(cells[4])
        outflow = _to_float(cells[5])
        net = _to_float(cells[6])
        rows.append(
            {
                "industry_name": cells[1],
                "pct_chg": _pct(cells[3]),
                "inflow": inflow * _YI if inflow is not None else None,
                "outflow": outflow * _YI if outflow is not None else None,
                "net_amount": net * _YI if net is not None else None,  # ★亿→元
                "company_count": _to_float(cells[7]),
                "leader_name": cells[8] or None,
                "leader_pct_chg": _pct(cells[9]),
            }
        )
    return {"rows": rows, "total_pages": total_pages}


def _fetch_page_rows(page: int) -> dict[str, Any]:
    """HTTP 层:拉取 hyzjl 第 page 页 → {"rows": 中间行, "total_pages": page_info 总页}。"""
    token = _hexin_v_token()  # 每页重新生成(裁定)
    raw = get_shared_http_client().get_bytes(
        _URL_TEMPLATE.format(page=int(page)),
        headers={
            "User-Agent": _UA,
            "Referer": _REFERER,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "text/html, */*; q=0.01",
            "Accept-Encoding": "gzip",
            # token 双带(header + Cookie·覆盖两种校验形·重放构造同源)
            "hexin-v": token,
            "Cookie": f"v={token}",
        },
        timeout=12,
        retries=0,
    )
    if raw.startswith(b"\x1f\x8b"):
        raw = gzip.decompress(raw)
    html = raw.decode("gb18030", errors="replace")  # charset=gbk → GB18030 超集解码
    return _parse_hyzjl_html(html)


def _map_row(raw: dict[str, Any], *, rank: int) -> dict[str, Any]:
    """中间行 → 现 items shape(七键 + additive leader_pct_chg)。
    ★main_net_pct/super_big_net 恒 None 不补造(hyzjl 无此口径·口径红线);
    net_amount 放 main_net_amt 键位(响应级 degraded_semantics 已声明非东财主力口径)。"""
    return {
        "code": str(raw.get("industry_code") or f"{SOURCE}-{rank}"),
        "name": str(raw.get("industry_name") or "").strip(),
        "pct_chg": _to_float(raw.get("pct_chg")),
        "main_net_amt": _to_float(raw.get("net_amount")),
        "main_net_pct": None,
        "super_big_net": None,
        "leader_name": (str(raw.get("leader_name")).strip() or None) if raw.get("leader_name") is not None else None,
        "leader_pct_chg": _to_float(raw.get("leader_pct_chg")),
    }


def fetch_ths_industry_fund_flow(
    *,
    page_size: int = 30,
    fetch_page: Callable[[int], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """按 page_info 驱动拉全部分页 → 映射 → 按净额降序取 page_size(field/tradezdf 排序可控
    但本地 sort 即可·裁定)。空名行丢弃(结构噪声);fetch_page 可注入(单测桩·默认真 HTTP 层)。"""
    fetcher = fetch_page or _fetch_page_rows
    raw_rows: list[dict[str, Any]] = []
    page = 1
    while page <= _MAX_PAGES:
        result = fetcher(page) or {}
        raw_rows.extend(result.get("rows") or [])
        total_pages = result.get("total_pages")
        if not total_pages or page >= int(total_pages):
            break
        page += 1
    items = [
        mapped
        for rank, raw in enumerate(raw_rows, start=1)
        if (mapped := _map_row(raw, rank=rank))["name"]
    ]
    items.sort(key=lambda r: r.get("main_net_amt") or 0, reverse=True)
    return items[: max(1, int(page_size))]
