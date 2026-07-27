"""问财智能选股 · 官方 QuantAPI(THS_WCQuery)——替换非官方 web 端点(契约见台账·Codex 探路+官方手册双核对)。

- 端点:POST https://quantapi.51ifind.com/api/v1/smart_stock_picking(host=quantapi.51ifind.com)。
- 鉴权:头 `access_token: <token>`(**非** Authorization: Bearer——Bearer 返 -1302)+ `ifindlang: cn`;
  token 读 env `IWENCAI_QUANTAPI_TOKEN`(real-env .env·不提交)。
- 响应(列式·Codex 实测为准):`tables[0].table = {列名: [值,...]}`,候选=`table["股票代码"]`(已带 .SZ/.SH)。
- **额度铁律(免费版·用户裁定)**:`dataVol` 每调用消耗、免费总额小 → 本 provider **只被用户查询触发**,
  禁任何定时/批量/预热调用(不写 cron、不写 warm-cache);批量数据仍走现有源、禁用 QuantAPI 其他端点。
- 对外契约不变:`/iwencai/query`(page/perpage 客户端切片·QuantAPI 无分页参)+ `/iwencai/status`;
  `IwencaiResponse/IwencaiStatus.x_claw_configured` 字段名保留(前端契约稳·现指 QuantAPI token 已配)。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from src.services.shared.ts_code import code_to_ts_code
from src.config.runtime_env import runtime_env_str
from src.infrastructure.http_client import HttpClientError, get_shared_http_client

logger = logging.getLogger(__name__)

QUANTAPI_URL = "https://quantapi.51ifind.com/api/v1/smart_stock_picking"
TOKEN_ENV = "IWENCAI_QUANTAPI_TOKEN"
_CODE_KEYS = ("股票代码", "code", "stock_code")  # 列名主键 + 回退
_NAME_KEYS = ("股票简称", "name", "stock_name")
_TOKEN_INVALID_ERRORCODE = -1302  # token 失效/非法 → NEED_CONFIG(前端诚实提示)


def x_claw_configured() -> bool:
    """函数名/响应字段名保留(market_routes.py import + 前端契约稳);现指 QuantAPI token 已配。"""
    return bool(runtime_env_str(TOKEN_ENV))  # ST-5 settings 收口


def _http_post(query: str) -> dict[str, Any]:
    response = get_shared_http_client().request(
        "POST",
        QUANTAPI_URL,
        data=json.dumps({"searchstring": query, "searchtype": "stock"}, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "access_token": runtime_env_str(TOKEN_ENV, ""),  # 头名即 access_token·非 Bearer(ST-5 统一读点)
            "ifindlang": "cn",
        },
        timeout=20,
    )
    return json.loads(response.content.decode("utf-8", errors="replace"))


def _parse_error_body(body: str | None) -> dict[str, Any] | None:
    """HttpClientError.body(response.text 前 500 字)→ 有 errorcode 的 dict 则返(复用 errorcode 分支);否则 None。"""
    if not body:
        return None
    try:
        parsed = json.loads(body)
    except (TypeError, ValueError):
        return None
    if isinstance(parsed, dict) and parsed.get("errorcode") is not None:
        return parsed
    return None


def _first(row_raw: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if row_raw.get(key) not in (None, ""):
            return row_raw[key]
    return None


def _with_suffix(ts_code: Any) -> Any:
    """QuantAPI 已带 .SZ/.SH;裸 6 位数字兜底走 shared(ST-2·修盲 9→SH+旧版缺 BJ);
    其余形状原样返(不 upper 不猜·与旧行为同)。"""
    if isinstance(ts_code, str) and "." not in ts_code and len(ts_code.strip()) == 6 and ts_code.strip().isdigit():
        return code_to_ts_code(ts_code)
    return ts_code


def parse_quantapi_tables(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """列式解析(纯函数):tables[0].table={列名:[值,...]} → 按索引 zip 成行 (items, columns)。"""
    tables = payload.get("tables") or []
    table = (tables[0] or {}).get("table") if tables and isinstance(tables[0], dict) else None
    if not isinstance(table, dict) or not table:
        return [], []
    columns = [str(col) for col in table.keys()]
    length = max((len(v) for v in table.values() if isinstance(v, list)), default=0)
    items: list[dict[str, Any]] = []
    for i in range(length):
        raw = {col: (table[col][i] if isinstance(table[col], list) and i < len(table[col]) else None) for col in columns}
        items.append(
            {
                "ts_code": _with_suffix(_first(raw, _CODE_KEYS)),
                "name": _first(raw, _NAME_KEYS),
                "raw": raw,
            }
        )
    return items, columns


def query_iwencai(query: str, *, page: int = 1, perpage: int = 30) -> dict[str, Any]:
    """自然语言选股(官方 WcQuery)。仅用户查询触发(额度铁律·禁定时/批量)。

    status: OK / NEED_CONFIG(token 未配或 -1302 失效) / FAIL。
    QuantAPI 无分页参 → 返全量后客户端切片(签名 page/perpage 保持)。
    """
    q = (query or "").strip()
    now = datetime.now().isoformat(timespec="seconds")
    if not q:
        return {"query": q, "items": [], "status": "FAIL", "error": "empty query", "x_claw_configured": x_claw_configured(), "fetched_at": now}
    if not x_claw_configured():
        return {"query": q, "items": [], "total": 0, "status": "NEED_CONFIG", "error": "IWENCAI_QUANTAPI_TOKEN 未配置", "x_claw_configured": False, "fetched_at": now}

    try:
        payload = _http_post(q)
    except HttpClientError as exc:
        # 问财-FIX(Codex 真 API gate):坏/过期 token → QuantAPI 返 HTTP 401、body 带
        # {"errorcode":-1302,...};http_client 非-2xx 即抛 → 解 exc.body 里的 errorcode、
        # 复用下方 payload 分支(-1302→NEED_CONFIG);body 不可解析/无 errorcode → FAIL+HTTP 码。
        payload = _parse_error_body(exc.body)
        if payload is None:
            error = f"HTTP {exc.status_code}" if exc.status_code else str(exc)[:200]  # 无状态码(纯网络类)回退原文
            return {"query": q, "items": [], "status": "FAIL", "error": error, "x_claw_configured": True, "fetched_at": now}
    except Exception as exc:  # noqa: BLE001 - 网络/超时等兜底
        return {"query": q, "items": [], "status": "FAIL", "error": str(exc)[:200], "x_claw_configured": True, "fetched_at": now}
    if not isinstance(payload, dict):
        return {"query": q, "items": [], "status": "FAIL", "error": "unexpected payload", "x_claw_configured": True, "fetched_at": now}

    errorcode = payload.get("errorcode")
    if errorcode not in (0, None):
        status = "NEED_CONFIG" if int(errorcode) == _TOKEN_INVALID_ERRORCODE else "FAIL"  # -1302=token 失效
        return {
            "query": q,
            "items": [],
            "status": status,
            "error": str(payload.get("errmsg") or f"errorcode={errorcode}")[:200],
            "x_claw_configured": True,
            "fetched_at": now,
        }

    all_items, columns = parse_quantapi_tables(payload)  # 空 tables/无候选 → OK 空 items(不当错误)
    start = max(0, (max(1, int(page)) - 1) * max(1, int(perpage)))
    return {
        "query": q,
        "items": all_items[start : start + max(1, int(perpage))],
        "total": len(all_items),
        "columns": columns,
        "status": "OK",
        "x_claw_configured": True,
        "raw_msg": payload.get("errmsg") or None,
        "fetched_at": now,
    }
