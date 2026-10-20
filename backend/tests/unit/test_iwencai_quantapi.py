"""问财官方 QuantAPI · 列式解析/errorcode 三分支/空 tables/后缀兜底/切片/对外 shape。无网(沙箱打不到 51ifind)。"""
from __future__ import annotations

from pathlib import Path

import pytest

import src.services.providers.iwencai_nl_service as iw

pytestmark = pytest.mark.unit
_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


# 台账样例:「市值大于1000亿的食品饮料公司」→ 6 票·4 列(dataVol=24=6×4)
_SAMPLE = {
    "errorcode": 0,
    "errmsg": "",
    "dataVol": 24,
    "perf": 33,
    "tables": [
        {
            "table": {
                "股票代码": ["000568.SZ", "000858.SZ", "600519.SH", "600809.SH", "600887.SH", "603288.SH"],
                "股票简称": ["泸州老窖", "五粮液", "贵州茅台", "山西汾酒", "伊利股份", "海天味业"],
                "总市值[20260706]": [3000.0, 5000.0, 20000.0, 2500.0, 1800.0, 2200.0],
                "所属同花顺行业": ["白酒", "白酒", "白酒", "白酒", "乳品", "调味品"],
            }
        }
    ],
}


# ─────────────── 列式解析纯函数:zip 对·columns 齐·raw 全列 ───────────────
def test_parse_columnar_tables_zip():
    items, columns = iw.parse_quantapi_tables(_SAMPLE)
    assert len(items) == 6 and len(columns) == 4
    assert columns == ["股票代码", "股票简称", "总市值[20260706]", "所属同花顺行业"]
    assert items[2]["ts_code"] == "600519.SH" and items[2]["name"] == "贵州茅台"  # 按索引 zip 对位
    assert items[2]["raw"]["所属同花顺行业"] == "白酒" and items[2]["raw"]["总市值[20260706]"] == 20000.0  # raw 全列
    assert items[5]["ts_code"] == "603288.SH" and items[5]["name"] == "海天味业"


def test_parse_fallback_keys_and_suffix():
    payload = {"errorcode": 0, "tables": [{"table": {"code": ["600001", "000002"], "name": ["A", "B"]}}]}
    items, _ = iw.parse_quantapi_tables(payload)
    assert items[0]["ts_code"] == "600001.SH" and items[1]["ts_code"] == "000002.SZ"  # 缺失回退 code/name+后缀兜底


def test_parse_empty_tables():
    assert iw.parse_quantapi_tables({"errorcode": 0, "tables": []}) == ([], [])
    assert iw.parse_quantapi_tables({"errorcode": 0}) == ([], [])


# ─────────────── query:errorcode 三分支 + 空候选 OK + 切片 + shape ───────────────
def _wire(monkeypatch, payload, *, token="tok"):
    if token:
        monkeypatch.setenv(iw.TOKEN_ENV, token)
    else:
        monkeypatch.delenv(iw.TOKEN_ENV, raising=False)
    cap: list = []

    def fake_post(query):
        cap.append(query)
        return payload

    monkeypatch.setattr(iw, "_http_post", fake_post)
    return cap


def test_query_ok_shape(monkeypatch):
    _wire(monkeypatch, _SAMPLE)
    out = iw.query_iwencai("市值大于1000亿的食品饮料公司")
    assert out["status"] == "OK" and out["total"] == 6 and len(out["items"]) == 6
    assert out["x_claw_configured"] is True and out["columns"] and out["fetched_at"]  # 对外 shape 不变
    assert set(out) >= {"query", "items", "total", "columns", "status", "x_claw_configured", "fetched_at"}


def test_query_client_side_pagination(monkeypatch):
    _wire(monkeypatch, _SAMPLE)
    out = iw.query_iwencai("q", page=2, perpage=4)  # 全量 6 → 第 2 页=后 2
    assert out["total"] == 6 and [i["ts_code"] for i in out["items"]] == ["600887.SH", "603288.SH"]


def test_query_errorcode_fail(monkeypatch):
    _wire(monkeypatch, {"errorcode": -999, "errmsg": "quota exceeded"})
    out = iw.query_iwencai("q")
    assert out["status"] == "FAIL" and out["error"] == "quota exceeded"


def test_query_token_invalid_need_config(monkeypatch):
    # 问财-FIX 钉真实行为(替错层假绿):坏 token → QuantAPI 返 HTTP 401、http_client RAISE
    # HttpClientError(body 带 -1302)——原测 mock _http_post 正常返回 -1302 dict 绕过了 401-raise。
    from src.infrastructure.http_client import HttpClientError

    monkeypatch.setenv(iw.TOKEN_ENV, "bad-token")

    def raise_401(query):
        raise HttpClientError(
            "HTTP 401", status_code=401,
            body='{"errorcode":-1302,"errmsg":"Access_Token is expired or ilegal."}',
        )

    monkeypatch.setattr(iw, "_http_post", raise_401)
    out = iw.query_iwencai("q")
    assert out["status"] == "NEED_CONFIG"  # 401 body 里的 -1302 被解出 → 前端诚实提示 token 失效
    assert "Access_Token" in out["error"]


def test_query_body_errorcode_still_handled(monkeypatch):
    # 2xx body 带非零 errorcode(配额类)仍走原分支(保旧行为)
    _wire(monkeypatch, {"errorcode": -1302, "errmsg": "Access_Token is expired or ilegal"})
    out = iw.query_iwencai("q")
    assert out["status"] == "NEED_CONFIG"


def test_query_http_error_non_json_body_is_fail(monkeypatch):
    # HttpClientError 带非-json body(网络类/网关页)→ FAIL + HTTP 码(不猜 errorcode)
    from src.infrastructure.http_client import HttpClientError

    monkeypatch.setenv(iw.TOKEN_ENV, "tok")
    monkeypatch.setattr(iw, "_http_post", lambda q: (_ for _ in ()).throw(HttpClientError("HTTP 502", status_code=502, body="<html>Bad Gateway</html>")))
    out = iw.query_iwencai("q")
    assert out["status"] == "FAIL" and out["error"] == "HTTP 502"


def test_query_no_token_need_config_without_call(monkeypatch):
    cap = _wire(monkeypatch, _SAMPLE, token=None)
    out = iw.query_iwencai("q")
    assert out["status"] == "NEED_CONFIG" and out["x_claw_configured"] is False
    assert cap == []  # 未配 token 不打 API(额度铁律·不白耗)


def test_query_empty_candidates_is_ok(monkeypatch):
    _wire(monkeypatch, {"errorcode": 0, "errmsg": "", "tables": []})
    out = iw.query_iwencai("不存在的条件")
    assert out["status"] == "OK" and out["items"] == [] and out["total"] == 0  # 无候选≠错误


# ─────────────── 契约:x_claw_configured 读新键;老 web-scrape 全删;无定时调用 ───────────────
def test_configured_reads_new_env(monkeypatch):
    monkeypatch.setenv(iw.TOKEN_ENV, "tok")
    assert iw.x_claw_configured() is True
    monkeypatch.delenv(iw.TOKEN_ENV, raising=False)
    assert iw.x_claw_configured() is False


def test_legacy_scrape_removed_and_no_scheduled_callers():
    import inspect
    import subprocess

    src = inspect.getsource(iw)
    for legacy in ("www.iwencai.com", "hexin-v", "IWENCAI_X_CLAW_KEY", "gzip"):
        assert legacy not in src  # ⑤ 老路全删·纯 QuantAPI
    # ⑧ 额度铁律:provider 只被用户查询触发——jobs/task_handler 零引用(禁 cron/批量/预热)
    hits = subprocess.run(
        ["grep", "-rl", "iwencai", "src/schedulers/", "src/services/task_handler_parts/"],
        capture_output=True,
        text=True,
        cwd=_REPOSITORY_ROOT,
    )
    assert hits.stdout.strip() == ""
