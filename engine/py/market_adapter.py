"""Standalone Python market & fundamental data fetcher using public Eastmoney / Tencent / CNINFO APIs.

Produces receipts compatible with DSH stock-data contracts (register.js, research.js, financial-values.js).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
import json
import re
import ssl
import sys
import urllib.request

TZ_SH = timezone(timedelta(hours=8))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}


def now_iso() -> str:
    return datetime.now(TZ_SH).isoformat(timespec="seconds")


def today_sh() -> str:
    return datetime.now(TZ_SH).strftime("%Y-%m-%d")


def secid_for(symbol: str) -> str:
    return ("1." if symbol.startswith("6") else "0.") + symbol


def market_prefix(symbol: str) -> str:
    return ("sh" if symbol.startswith("6") else "sz") + symbol


def http_get_json(url: str, timeout: int = 18) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def http_get_text(url: str, timeout: int = 18, encoding: str = "utf-8") -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read().decode(encoding, errors="replace")


def fetch_quote(symbol: str) -> dict:
    code = market_prefix(symbol)
    url = f"https://qt.gtimg.cn/q={code}"
    text = http_get_text(url, encoding="gbk")
    parts = text.split("~")
    if len(parts) < 48:
        return {"ok": False, "kind": "quote", "symbol": symbol, "error": "行情接口返回字段不足", "source_url": url}
    def num(idx: int):
        try:
            v = float(parts[idx])
            return v
        except Exception:
            return None
    return {
        "ok": True,
        "kind": "quote",
        "symbol": symbol,
        "name": parts[1].strip(),
        "source": "腾讯财经行情快照",
        "source_url": url,
        "retrieved_at": now_iso(),
        "data": {
            "symbol": symbol,
            "name": parts[1].strip(),
            "price": num(3),
            "prev_close": num(4),
            "open": num(5),
            "high": num(33),
            "low": num(34),
            "volume_lots": num(6),
            "turnover_cny": (num(37) * 10000.0) if num(37) is not None else None,
            "turnover_rate_pct": num(38),
            "pe_ttm": num(39),
            "pb": num(46),
            "total_cap_cny": (num(45) * 1e8) if num(45) is not None else None,
            "quote_time": parts[30] if len(parts) > 30 else None,
        },
        "notice": "快照行情不含实时撮合保证，不用于回测。",
    }


def fetch_history(symbol: str, start: str | None = None, end: str | None = None) -> dict:
    sh_today = today_sh()
    end_d = end or (datetime.now(TZ_SH) - timedelta(days=1)).strftime("%Y-%m-%d")
    start_d = start or (datetime.now(TZ_SH) - timedelta(days=365 * 5)).strftime("%Y-%m-%d")
    if end_d >= sh_today:
        end_d = (datetime.now(TZ_SH) - timedelta(days=1)).strftime("%Y-%m-%d")
    query = urlencode({
        "secid": secid_for(symbol),
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f61",
        "klt": 101,
        "fqt": 0,  # unadjusted daily bars matching register.js contract
        "beg": start_d.replace("-", ""),
        "end": end_d.replace("-", ""),
    })
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?" + query
    rows = []
    name_out = symbol
    src_label = "东方财富日线"
    src_url = url
    try:
        payload = http_get_json(url, timeout=10)
        data = payload.get("data") or {}
        name_out = data.get("name") or symbol
        for line in (data.get("klines") or []):
            parts = line.split(",")
            if len(parts) < 8:
                continue
            d, o, c, h, l, vol, amt, tr = parts[:8]
            rows.append({
                "date": d,
                "open": float(o),
                "close": float(c),
                "high": float(h),
                "low": float(l),
                "volume_lots": float(vol),
                "turnover_cny": float(amt),
                "turnover_rate_pct": float(tr),
            })
    except Exception:
        # Fallback to Tencent daily bars when Eastmoney push2his resets connection
        pref = market_prefix(symbol)
        qq_url = f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={pref},day,{max(start_d, '2024-01-01')},{end_d},640,qfq"
        qq_payload = http_get_json(qq_url, timeout=12)
        node = (qq_payload.get("data") or {}).get(pref) or {}
        src_label = "腾讯财经前复权日线"
        src_url = qq_url
        for r in (node.get("qfqday") or node.get("day") or []):
            if not isinstance(r, list) or len(r) < 6:
                continue
            d, o, c, h, l, vol = r[:6]
            if not isinstance(d, str) or d > end_d:
                continue
            cf = float(c)
            vf = float(vol)
            amt_v = (float(r[8]) * 10000.0) if (len(r) >= 9 and r[8] not in (None, "")) else round(vf * 100.0 * cf, 2)
            rows.append({
                "date": d,
                "open": float(o),
                "close": cf,
                "high": float(h),
                "low": float(l),
                "volume_lots": vf,
                "turnover_cny": amt_v,
                "turnover_rate_pct": None,
            })
    if not rows:
        return {"ok": False, "kind": "history", "symbol": symbol, "error": "未获取到有效历史日线", "retrieved_at": now_iso()}
    return {
        "ok": True,
        "kind": "history",
        "symbol": symbol,
        "name": name_out,
        "adjustment": "none" if src_label == "东方财富日线" else "qfq",
        "source": src_label,
        "source_url": src_url,
        "source": "东方财富不复权日线",
        "source_url": url,
        "retrieved_at": now_iso(),
        "data_as_of": rows[-1]["date"] if rows else None,
        "data": rows,
    }


def fetch_catalog(kind: str) -> dict:
    if kind in ("catalog_sz", "catalog_sh", "catalog_kcb"):
        fs_map = {
            "catalog_sz": "m:0+t:6,m:0+t:80",
            "catalog_sh": "m:1+t:2",
            "catalog_kcb": "m:1+t:23",
        }
        market = "SZ" if kind == "catalog_sz" else "SH"
        rows = []
        url = ""
        for page in range(1, 10):
            query = urlencode({
                "pn": page, "pz": 500, "po": 1, "np": 1,
                "fltt": 2, "invt": 2, "fid": "f12",
                "fs": fs_map[kind],
                "fields": "f12,f14,f100",
            })
            url = "https://push2.eastmoney.com/api/qt/clist/get?" + query
            payload = http_get_json(url)
            diff = ((payload.get("data") or {}).get("diff")) or []
            if not diff:
                break
            for item in diff:
                sym = str(item.get("f12") or "")
                if not re.match(r"^(00|30|60|68)\d{4}$", sym):
                    continue
                rows.append({
                    "symbol": sym,
                    "name": str(item.get("f14") or sym).strip(),
                    "full_name": str(item.get("f14") or sym).strip(),
                    "industry": str(item.get("f100") or "").strip(),
                    "market": market,
                })
            if len(diff) < 500:
                break
        return {
            "ok": True,
            "kind": kind,
            "source": "东方财富沪深A股目录",
            "source_url": url,
            "retrieved_at": now_iso(),
            "data": rows,
        }

    idx_map = {
        "catalog_csi300": ("000300", "沪深300"),
        "catalog_csi500": ("000905", "中证500"),
        "catalog_csi1000": ("000852", "中证1000"),
    }
    code, label = idx_map[kind]
    url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_INDEX_TS_CONSTITUENT&columns=SECURITY_CODE,SECURITY_NAME_ABBR,TRADE_DATE&filter=(INDEX_CODE%3D%22{code}%22)&pageSize=1200&sortColumns=SECURITY_CODE&sortTypes=1"
    payload = http_get_json(url)
    items = ((payload.get("result") or {}).get("data")) or []
    as_of = today_sh()
    rows = []
    for item in items:
        sym = str(item.get("SECURITY_CODE") or "")
        if not re.match(r"^(00|30|60|68)\d{4}$", sym):
            continue
        td = str(item.get("TRADE_DATE") or "")[:10] or as_of
        as_of = td
        rows.append({
            "symbol": sym,
            "name": str(item.get("SECURITY_NAME_ABBR") or sym),
            "index_code": code,
            "constituent_as_of": td,
        })
    return {
        "ok": bool(rows),
        "kind": kind,
        "index_code": code,
        "index_name": label,
        "data_as_of": as_of,
        "source": "东方财富指数成分数据",
        "source_url": url,
        "retrieved_at": now_iso(),
        "data": rows,
    }


def fetch_profile(symbol: str) -> dict:
    code = ("SH" if symbol.startswith("6") else "SZ") + symbol
    url = f"https://emweb.securities.eastmoney.com/PC_HSF10/CompanySurvey/CompanySurveyAjax?code={code}"
    payload = http_get_json(url)
    jbzl = payload.get("jbzl") or {}
    fxxg = payload.get("fxxg") or {}
    return {
        "ok": bool(jbzl),
        "kind": "profile",
        "symbol": symbol,
        "source": "东方财富 F10 公司概况",
        "source_url": url,
        "retrieved_at": now_iso(),
        "data": {
            "symbol": symbol,
            "name": jbzl.get("agjc") or symbol,
            "full_name": jbzl.get("gsmc") or "",
            "industry": jbzl.get("sszjhhy") or jbzl.get("sshy") or "",
            "main_business": jbzl.get("zyyw") or "",
            "business_scope": jbzl.get("jyfw") or "",
            "listing_date": fxxg.get("ssrq") or "",
            "chairman": jbzl.get("frdb") or "",
            "province": jbzl.get("qy") or "",
        },
    }


def fetch_finance(symbol: str) -> dict:
    code = ("SH" if symbol.startswith("6") else "SZ") + symbol
    url = f"https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/ZYZBAjaxNew?type=0&code={code}"
    payload = http_get_json(url)
    rows = payload.get("data") or []
    if not rows:
        return {"ok": False, "kind": "finance", "symbol": symbol, "error": "未取得主要财务指标", "source_url": url, "retrieved_at": now_iso()}
    periods = []
    field_specs = [
        ("TOTALOPERATEREVE", "营业总收入", "元"),
        ("PARENTNETPROFIT", "归母净利润", "元"),
        ("KCFJCXSYJLR", "扣非净利润", "元"),
        ("ROEJQ", "净资产收益率(ROE)", "%"),
        ("XSMLL", "毛利率", "%"),
        ("XSJLL", "销售净利率", "%"),
        ("EPSJB", "基本每股收益", "元/股"),
        ("MGJYXJL", "每股经营现金流", "元/股"),
        ("ZCFZL", "资产负债率", "%"),
        ("LD", "流动比率", "倍"),
        ("SD", "速动比率", "倍"),
    ]
    metric_values: dict[str, dict] = {k: {} for k, _, _ in field_specs}
    for r in rows[:24]:
        p = str(r.get("REPORT_DATE") or "")[:10]
        if not p:
            continue
        pub = str(r.get("NOTICE_DATE") or "")[:10] or None
        periods.append({"period": p, "published_at": pub, "scope": "合并"})
        for key, _, _ in field_specs:
            val = r.get(key)
            if val is not None:
                try:
                    metric_values[key][p] = float(val)
                except Exception:
                    pass
    metrics = [
        {"key": k, "label": label, "unit": unit, "values": metric_values[k]}
        for k, label, unit in field_specs
    ]
    return {
        "ok": True,
        "kind": "finance",
        "symbol": symbol,
        "source": "东方财富 F10 主要指标",
        "source_url": url,
        "retrieved_at": now_iso(),
        "data_as_of": periods[0]["period"] if periods else None,
        "data": {"periods": periods, "metrics": metrics},
    }


def fetch_valuation(symbol: str, kind: str) -> dict:
    # Eastmoney datacenter valuation history or snapshot fallback
    field_map = {"valuation_pe": "PE_TTM", "valuation_pb": "PB_MRQ", "valuation_cap": "TOTAL_MARKET_CAP"}
    url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_VALUEANALYSIS_DET&columns=TRADE_DATE,PE_TTM,PB_MRQ,TOTAL_MARKET_CAP&filter=(SECURITY_CODE%3D%22{symbol}%22)&pageSize=250&sortColumns=TRADE_DATE&sortTypes=-1"
    try:
        payload = http_get_json(url)
        items = ((payload.get("result") or {}).get("data")) or []
    except Exception:
        items = []
    col = field_map[kind]
    rows = []
    for item in reversed(items):
        d = str(item.get("TRADE_DATE") or "")[:10]
        v = item.get(col)
        if d and v is not None:
            val = float(v)
            if kind == "valuation_cap":
                val = val / 1e8  # 亿元
            rows.append({"date": d, "value": val})
    if not rows:
        q = fetch_quote(symbol)
        if q.get("ok"):
            d = q["data"]
            v = d.get("pe_ttm") if kind == "valuation_pe" else d.get("pb") if kind == "valuation_pb" else (d.get("total_cap_cny") / 1e8 if d.get("total_cap_cny") else None)
            if v is not None:
                rows.append({"date": today_sh(), "value": v})
    return {
        "ok": bool(rows),
        "kind": kind,
        "symbol": symbol,
        "source": "东方财富估值数据",
        "source_url": url,
        "retrieved_at": now_iso(),
        "data_as_of": rows[-1]["date"] if rows else None,
        "data": {"unit": "亿元" if kind == "valuation_cap" else "倍", "rows": rows},
    }


def fetch_announcements(symbol: str) -> dict:
    url = f"https://np-anotice-stock.eastmoney.com/api/security/ann?sr=-1&page_size=20&page_index=1&ann_type=A&client_source=web&stock_list={symbol}&f_node=0&s_node=0"
    payload = http_get_json(url)
    items = ((payload.get("data") or {}).get("list")) or []
    rows = []
    for it in items:
        art = it.get("art_code") or ""
        rows.append({
            "title": it.get("title") or "",
            "published_at": str(it.get("notice_date") or "")[:10],
            "url": f"https://data.eastmoney.com/notices/detail/{symbol}/{art}.html" if art else "https://data.eastmoney.com/notices/",
            "publisher": "东方财富公告",
        })
    return {
        "ok": True,
        "kind": "announcements",
        "symbol": symbol,
        "source": "东方财富公司公告",
        "source_url": url,
        "retrieved_at": now_iso(),
        "data": rows,
    }


def fetch_dividends(symbol: str) -> dict:
    url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_SHAREBONUS_DET&columns=REPORT_DATE,EX_DIVIDEND_DATE,EQUITY_RECORD_DATE,IMPL_PLAN_PROFILE,PRETAX_BONUS_RMB,BONUS_IT_RATIO&filter=(SECURITY_CODE%3D%22{symbol}%22)&pageSize=30&sortColumns=REPORT_DATE&sortTypes=-1"
    payload = http_get_json(url)
    items = ((payload.get("result") or {}).get("data")) or []
    rows = [
        {
            "period": str(it.get("REPORT_DATE") or "")[:10],
            "plan": it.get("IMPL_PLAN_PROFILE") or "",
            "pretax_dividend_per_10": it.get("PRETAX_BONUS_RMB"),
            "bonus_shares_per_10": it.get("BONUS_IT_RATIO"),
            "record_date": str(it.get("EQUITY_RECORD_DATE") or "")[:10] or None,
            "ex_date": str(it.get("EX_DIVIDEND_DATE") or "")[:10] or None,
        }
        for it in items
    ]
    return {
        "ok": True,
        "kind": "dividends",
        "symbol": symbol,
        "source": "东方财富分红送转",
        "source_url": url,
        "retrieved_at": now_iso(),
        "data": rows,
    }


def dispatch(argv: list[str]) -> dict:
    if len(argv) < 2:
        return {"ok": False, "error": "缺少参数: <mode> <kind|op> [symbol]"}
    mode = argv[1]
    if mode == "market":
        op = argv[2]
        sym = argv[3]
        args = argv[4:]
        start = args[args.index("--start") + 1] if "--start" in args else None
        end = args[args.index("--end") + 1] if "--end" in args else None
        if op == "quote":
            return fetch_quote(sym)
        if op == "history":
            return fetch_history(sym, start, end)
        return {"ok": False, "error": f"不支持的 market 操作: {op}"}

    if mode == "research":
        kind = argv[2]
        sym = argv[3] if len(argv) > 3 else ""
        if kind.startswith("catalog_"):
            return fetch_catalog(kind)
        if kind == "profile":
            return fetch_profile(sym)
        if kind == "finance":
            return fetch_finance(sym)
        if kind in ("valuation_pe", "valuation_pb", "valuation_cap"):
            return fetch_valuation(sym, kind)
        if kind == "announcements":
            return fetch_announcements(sym)
        if kind == "dividends":
            return fetch_dividends(sym)
        return {
            "ok": False,
            "kind": kind,
            "symbol": sym,
            "retrieved_at": now_iso(),
            "error": f"独立适配器暂未覆盖 {kind}；如需完整三表/PDF/分钟线/资金流，请确保 DSH stock_team Python 环境可用。",
        }
    return {"ok": False, "error": f"未知模式: {mode}"}


if __name__ == "__main__":
    try:
        out = dispatch(sys.argv)
    except Exception as exc:
        out = {"ok": False, "error": str(exc), "retrieved_at": now_iso()}
    print(json.dumps(out, ensure_ascii=False))
