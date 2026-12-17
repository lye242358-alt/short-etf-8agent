"""Official SSE & SZSE daily ETF share creation/redemption fetcher (pure Python, zero third-party deps).

- SSE (Shanghai Stock Exchange): 1 request per trading date returns ALL ~930 Shanghai ETFs' exact shares (万份).
  Fetches T (latest closed day), T-1, T-5, T-20 in 4 parallel calls (~0.5s).
- SZSE (Shenzhen Stock Exchange): `CATALOGID=fund_jjgm` returns trailing 20 trading days of exact daily shares (万份)
  for each target Shenzhen ETF (~2s parallelized for ~60 liquid representative ETFs).
- Persists daily cache under `${PLUGIN_DATA}/exchange_shares_{day}.json` so subsequent reads take <10ms.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import subprocess
import time

TZ_SH = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "exchange-shares"
CACHE_VERSION = 1


def _curl_json(url: str, referer: str, timeout: int = 10):
    cmd = ["curl", "-4", "-fsSL", "--noproxy", "*", "--max-time", str(timeout), "-A", UA, "-e", referer, url]
    for attempt in range(2):
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode == 0 and res.stdout:
            try:
                return json.loads(res.stdout.decode("utf-8", errors="replace"))
            except Exception:
                pass
        time.sleep(0.15 * (attempt + 1))
    return None


def _parse_num(val) -> float | None:
    if val is None:
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


def _fetch_sse_date(day_str: str) -> dict[str, float]:
    """Return {code6: shares_wan} for all Shanghai ETFs on `day_str`."""
    url = (
        "https://query.sse.com.cn/commonQuery.do?"
        "isPagination=true&pageHelp.pageSize=10000&pageHelp.pageNo=1"
        "&sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L"
        f"&STAT_DATE={day_str}"
    )
    j = _curl_json(url, "https://www.sse.com.cn/", timeout=10)
    if not isinstance(j, dict):
        return {}
    rows = j.get("result") or (j.get("pageHelp") or {}).get("data") or []
    out: dict[str, float] = {}
    for r in rows:
        code = str(r.get("SEC_CODE") or "").strip()
        vol = _parse_num(r.get("TOT_VOL"))
        if code and vol is not None and vol > 0:
            out[code] = vol  # 万份
    return out


def _fetch_szse_history(code6: str, start_str: str, end_str: str) -> list[tuple[str, float]]:
    """Return sorted [(date, shares_wan), ...] for one Shenzhen ETF."""
    url = (
        "https://fund.szse.cn/api/report/ShowReport/data?"
        f"SHOWTYPE=JSON&CATALOGID=fund_jjgm&TABKEY=tab1&PAGENO=1&PAGESIZE=30"
        f"&txtDm={code6}&txtStart={start_str}&txtEnd={end_str}"
    )
    j = _curl_json(url, "https://fund.szse.cn/marketdata/fundslist/index.html", timeout=8)
    if not isinstance(j, list) or not j:
        return []
    rows = (j[0] or {}).get("data") or []
    out: list[tuple[str, float]] = []
    for r in rows:
        dt = str(r.get("size_date") or "").strip()
        vol = _parse_num(r.get("current_size"))
        if dt and vol is not None and vol > 0:
            out.append((dt, vol))
    out.sort(key=lambda x: x[0])
    return out


def _trading_dates_from_bench(review_dir: Path | None, target_day: str) -> list[str]:
    """Read exact trading calendar dates from cached 510300.json if available, else weekday approximation."""
    if review_dir:
        bp = review_dir / "bars" / "510300.json"
        if bp.is_file():
            try:
                kl = (json.loads(bp.read_text(encoding="utf-8")).get("data") or {}).get("klines") or []
                ds = [x.split(",")[0] for x in kl if x.split(",")[0] <= target_day]
                if len(ds) >= 25:
                    return ds
            except Exception:
                pass
    # Fallback weekday sequence ending at target_day
    cur = date.fromisoformat(target_day)
    out = []
    while len(out) < 30:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur -= timedelta(days=1)
    out.reverse()
    return out


def classify_share_flow(ret20_pct: float | None, chg5_pct: float | None, chg20_pct: float | None) -> str:
    """Classify institutional creation/redemption behavior relative to 20d price trend."""
    c20 = chg20_pct if chg20_pct is not None else chg5_pct
    if c20 is None:
        return "份额待核"
    r20 = ret20_pct if ret20_pct is not None else 0.0
    if r20 <= -2.0 and c20 >= 8.0:
        return "机构越跌越买"
    if r20 > 0.0 and c20 >= 5.0:
        return "机构顺势加仓"
    if r20 >= 2.0 and c20 <= -5.0:
        return "机构逢高派发"
    if r20 <= -2.0 and c20 <= -5.0:
        return "机构持续撤离"
    if c20 >= 5.0:
        return "机构净申购"
    if c20 <= -5.0:
        return "机构净赎回"
    return "份额平稳"


def get_exchange_shares(
    target_day: str,
    sz_codes: list[str],
    price_map: dict[str, float] | None = None,
    review_dir: Path | None = None,
) -> dict:
    """Fetch & cache official SSE + SZSE 1d/5d/20d share creation/redemption for target_day."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / f"{target_day}.json"
    sz_need = sorted({c for c in sz_codes if len(c) == 6 and not c.startswith("5")})

    cached_items: dict[str, dict] = {}
    cached_checked_sz: set[str] = set()
    cached_ok = False
    if cache_path.is_file():
        try:
            cobj = json.loads(cache_path.read_text(encoding="utf-8"))
            if cobj.get("version") == CACHE_VERSION and cobj.get("day") == target_day:
                cached_items = cobj.get("items") or {}
                cached_checked_sz = set(cobj.get("checked_sz") or []) | {k for k in cached_items if not k.startswith("5")}
                missing_sz = [c for c in sz_need if c not in cached_checked_sz]
                if not missing_sz and cobj.get("sse_count", 0) > 100:
                    return cobj
                cached_ok = cobj.get("sse_count", 0) > 100
        except Exception:
            cached_items = {}
            cached_checked_sz = set()

    dates = _trading_dates_from_bench(review_dir, target_day)
    d0 = dates[-1]
    d1 = dates[-2] if len(dates) >= 2 else d0
    d5 = dates[-6] if len(dates) >= 6 else dates[0]
    d20 = dates[-21] if len(dates) >= 21 else dates[0]

    items = dict(cached_items)
    sse_count = sum(1 for k in items if k.startswith("5"))

    # 1) Fetch SSE across 4 exact trading dates (only if not yet cached)
    if not cached_ok:
        with ThreadPoolExecutor(max_workers=4) as pool:
            f0 = pool.submit(_fetch_sse_date, d0)
            f1 = pool.submit(_fetch_sse_date, d1)
            f5 = pool.submit(_fetch_sse_date, d5)
            f20 = pool.submit(_fetch_sse_date, d20)
            m0, m1, m5, m20 = f0.result(), f1.result(), f5.result(), f20.result()
        # If T isn't published yet (e.g., before T+1 morning), fall back one trading day
        actual_sse_day = d0
        if not m0 and m1:
            m0, actual_sse_day = m1, d1
        sse_count = len(m0)
        for code, v0 in m0.items():
            v1 = m1.get(code) if actual_sse_day == d0 else None
            v5 = m5.get(code)
            v20 = m20.get(code)
            items[code] = {
                "code": code,
                "exchange": "SSE",
                "stat_date": actual_sse_day,
                "shares_yi": round(v0 / 10000.0, 2),
                "chg_1d_yi": round((v0 - v1) / 10000.0, 2) if v1 else None,
                "chg_1d_pct": round((v0 / v1 - 1.0) * 100.0, 2) if v1 else None,
                "chg_5d_yi": round((v0 - v5) / 10000.0, 2) if v5 else None,
                "chg_5d_pct": round((v0 / v5 - 1.0) * 100.0, 2) if v5 else None,
                "chg_20d_yi": round((v0 - v20) / 10000.0, 2) if v20 else None,
                "chg_20d_pct": round((v0 / v20 - 1.0) * 100.0, 2) if v20 else None,
            }

    # 2) Fetch missing SZSE codes (parallel 8 workers)
    missing_sz = [c for c in sz_need if c not in cached_checked_sz]
    checked_sz = set(cached_checked_sz)
    if missing_sz:
        start_sz = (date.fromisoformat(d20) - timedelta(days=5)).isoformat()
        with ThreadPoolExecutor(max_workers=8) as pool:
            sz_results = list(pool.map(lambda c: (c, _fetch_szse_history(c, start_sz, d0)), missing_sz))
        for code, series in sz_results:
            checked_sz.add(code)
            if not series:
                continue
            dt_last, v0 = series[-1]
            v1 = series[-2][1] if len(series) >= 2 else None
            v5 = series[-6][1] if len(series) >= 6 else (series[0][1] if len(series) >= 2 else None)
            v20 = series[0][1] if len(series) >= 12 else None
            items[code] = {
                "code": code,
                "exchange": "SZSE",
                "stat_date": dt_last,
                "shares_yi": round(v0 / 10000.0, 2),
                "chg_1d_yi": round((v0 - v1) / 10000.0, 2) if v1 else None,
                "chg_1d_pct": round((v0 / v1 - 1.0) * 100.0, 2) if v1 else None,
                "chg_5d_yi": round((v0 - v5) / 10000.0, 2) if v5 else None,
                "chg_5d_pct": round((v0 / v5 - 1.0) * 100.0, 2) if v5 else None,
                "chg_20d_yi": round((v0 - v20) / 10000.0, 2) if v20 else None,
                "chg_20d_pct": round((v0 / v20 - 1.0) * 100.0, 2) if v20 else None,
            }

    # Enrich estimated net creation/redemption CNY (亿元) if price_map provided
    if price_map:
        for code, rec in items.items():
            px = price_map.get(code)
            if px and px > 0:
                if rec.get("chg_5d_yi") is not None:
                    rec["net_5d_cny_yi"] = round(rec["chg_5d_yi"] * px, 2)
                if rec.get("chg_20d_yi") is not None:
                    rec["net_20d_cny_yi"] = round(rec["chg_20d_yi"] * px, 2)

    out = {
        "version": CACHE_VERSION,
        "ok": sse_count > 0 or len(items) > 0,
        "day": target_day,
        "dates": {"t": d0, "t1": d1, "t5": d5, "t20": d20},
        "source": "上交所 + 深交所官方每日 ETF 份额",
        "updated_at": datetime.now(TZ_SH).isoformat(timespec="seconds"),
        "sse_count": sse_count,
        "szse_count": sum(1 for v in items.values() if v.get("exchange") == "SZSE"),
        "checked_sz": sorted(checked_sz),
        "items": items,
    }
    try:
        cache_path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return out


if __name__ == "__main__":
    import sys
    rev_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else (Path(__file__).resolve().parents[2] / ".cache" / "runs" / "sector-etf")
    rev = json.loads((rev_dir / "review.json").read_text())
    elig = [r for r in rev["results"] if not r.get("error") and r.get("index") and (r.get("turnover") or 0) >= 1e7]
    elig.sort(key=lambda r: (-r["turnover"], r["code"]))
    reps, seen = [], set()
    for r in elig:
        if r["index"] not in seen:
            seen.add(r["index"]); reps.append(r)
    sz_codes = ["159915"] + [r["code"] for r in reps if not r["code"].startswith("5")]
    pmap = {"510300": 3.959, "510500": 5.888, "588000": 1.233, "159915": 2.217}
    for r in reps:
        pmap[r["code"]] = r["close"]
    t0 = time.time()
    res = get_exchange_shares("2026-11-26", sz_codes, pmap, rev_dir)
    print(f"Done in {time.time()-t0:.2f}s! sse={res['sse_count']} szse={res['szse_count']}")
    for c in ["510300", "510500", "588000", "159915", "512480", "512800", "516650", "159887", "512070"]:
        print(" ", c, res["items"].get(c))
