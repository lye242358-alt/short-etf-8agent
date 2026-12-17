"""ETF Top-10 constituent look-through & weighted fundamental/valuation check (pure Python).

Bridges individual-stock research into ETF research:
- Fetches official quarterly Top-10 holdings (weights & report date) from fundf10.eastmoney.com (24h cached).
- Batch-fetches live quotes + PE(TTM) + PB + market cap + turnover for all 10 constituents via qt.gtimg.cn.
- Computes concentration (Top-10 weight sum), internal breadth (advancers vs decliners),
  weighted PE(TTM) / PB, loss-making constituent count, and risk warnings.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import re
import subprocess
import sys
import time

TZ_SH = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "etf-holdings"


def _curl_text(url: str, encoding: str = "utf-8", referer: str | None = None, timeout: int = 8) -> str:
    cmd = ["curl", "-4", "-fsSL", "--noproxy", "*", "--max-time", str(timeout), "-A", UA]
    if referer:
        cmd.extend(["-e", referer])
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0 or not res.stdout:
        raise OSError(res.stderr.decode("utf-8", errors="replace").strip() or f"curl exit {res.returncode}")
    return res.stdout.decode(encoding, errors="replace")


def _prefix_a_share(code6: str) -> str:
    if code6.startswith(("6", "9")):
        return "sh" + code6
    if code6.startswith(("4", "8")):
        return "bj" + code6
    return "sz" + code6


def _fetch_holdings_cached(etf_code: str, max_age_sec: int = 86400 * 7, allow_network: bool = True, timeout: int = 8) -> dict:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cpath = CACHE_DIR / f"{etf_code}.json"
    if cpath.is_file() and (time.time() - cpath.stat().st_mtime) < max_age_sec:
        try:
            d = json.loads(cpath.read_text(encoding="utf-8"))
            if d.get("holdings"):
                return d
        except Exception:
            pass
    if not allow_network:
        if cpath.is_file():
            try:
                return json.loads(cpath.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"code": etf_code, "report_date": "", "holdings": []}

    url = f"https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=jjcc&code={etf_code}&topline=10"
    txt = _curl_text(url, encoding="utf-8", referer="https://fundf10.eastmoney.com/", timeout=timeout)
    m_q = re.search(r"截止至：<font[^>]*>([^<]+)</font>", txt)
    report_date = m_q.group(1).strip() if m_q else ""
    m_tb = re.search(r"<tbody>(.*?)</tbody>", txt, re.S)
    holdings = []
    if m_tb:
        for tr in re.findall(r"<tr>(.*?)</tr>", m_tb.group(1), re.S):
            tds = [re.sub(r"<[^>]+>", "", td).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(tds) >= 7 and re.fullmatch(r"\d{6}", tds[1]):
                w_str = next((x for x in tds[4:] if "%" in x), "")
                try:
                    weight = float(w_str.replace("%", "").strip())
                except ValueError:
                    weight = None
                holdings.append({
                    "symbol": tds[1],
                    "name": tds[2],
                    "weight_pct": weight,
                })
    out = {"code": etf_code, "report_date": report_date, "holdings": holdings[:10]}
    if holdings:
        try:
            cpath.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return out


def _fetch_stock_quotes(symbols: list[str]) -> dict[str, dict]:
    if not symbols:
        return {}
    fulls = [_prefix_a_share(s) for s in symbols]
    raw = _curl_text("https://qt.gtimg.cn/q=" + ",".join(fulls), encoding="gbk", timeout=8)
    out = {}
    for line in raw.strip().splitlines():
        parts = line.split("~")
        if len(parts) < 48:
            continue
        sym = parts[2].strip()
        if not sym:
            continue
        def fnum(idx):
            try:
                v = float(parts[idx])
                return v
            except Exception:
                return None
        out[sym] = {
            "symbol": sym,
            "name": parts[1].strip(),
            "price": fnum(3),
            "change_pct": fnum(32),
            "turnover_yi": round((fnum(37) or 0.0) / 10000.0, 2),
            "pe_ttm": fnum(39),
            "pb": fnum(46),
            "mktcap_yi": fnum(45),  # 总市值(亿)
            "turnover_rate_pct": fnum(38),
        }
    return out


def get_holdings_weights_map(codes: list[str], allow_network: bool = True) -> dict[str, dict[str, dict]]:
    """Batch-load Top-10 constituent weights for multiple ETFs (7-day disk cache + parallel fast fallback).

    Returns {etf_code6: {stock_symbol: {"weight_pct": float, "name": str}}}.
    """
    clean_codes = []
    for c in codes:
        c6 = re.sub(r"^(sh|sz)", "", str(c or "").strip().lower())
        if re.fullmatch(r"\d{6}", c6) and c6 not in clean_codes:
            clean_codes.append(c6)
    if not clean_codes:
        return {}

    def _one(c6: str) -> tuple[str, dict[str, dict]]:
        try:
            obj = _fetch_holdings_cached(c6, max_age_sec=86400 * 7, allow_network=allow_network, timeout=4)
            wmap = {}
            for h in (obj.get("holdings") or []):
                sym = h.get("symbol")
                w = h.get("weight_pct")
                if sym and w is not None and float(w) > 0:
                    wmap[sym] = {"weight_pct": float(w), "name": h.get("name", sym)}
            return c6, wmap
        except Exception:
            return c6, {}

    if len(clean_codes) == 1 or not allow_network:
        return dict(_one(c) for c in clean_codes)
    with ThreadPoolExecutor(max_workers=min(6, len(clean_codes))) as pool:
        return dict(pool.map(_one, clean_codes))


def compute_holdings_overlap(w_a: dict[str, dict] | None, w_b: dict[str, dict] | None) -> dict:
    """Compute exact net-asset Top-10 constituent overlap between two ETFs: sum(min(w_a[i], w_b[i]))."""
    if not w_a or not w_b:
        return {"overlap_pct": 0.0, "shared_count": 0, "shared_names": []}
    shared_syms = sorted(set(w_a.keys()) & set(w_b.keys()))
    if not shared_syms:
        return {"overlap_pct": 0.0, "shared_count": 0, "shared_names": []}
    ov = sum(min(float(w_a[s]["weight_pct"]), float(w_b[s]["weight_pct"])) for s in shared_syms)
    names = [str(w_a[s].get("name") or s) for s in shared_syms]
    return {
        "overlap_pct": round(ov, 2),
        "shared_count": len(shared_syms),
        "shared_names": names,
    }


def lookthrough_etf(etf_code: str) -> dict:
    code6 = re.sub(r"^(sh|sz)", "", str(etf_code or "").strip().lower())
    if not re.fullmatch(r"\d{6}", code6):
        return {"ok": False, "error": "请提供六位 ETF 代码"}

    h_obj = _fetch_holdings_cached(code6)
    holdings = h_obj.get("holdings") or []
    if not holdings:
        return {"ok": False, "code": code6, "error": "未查询到该 ETF 的季报前十大重仓股（可能为新上市或货币/债券基金）"}

    quotes = _fetch_stock_quotes([x["symbol"] for x in holdings])
    enriched = []
    w_sum = 0.0
    adv, dec, flat = 0, 0, 0
    loss_cnt = 0
    pe_num, pe_den = 0.0, 0.0
    pb_num, pb_den = 0.0, 0.0
    w_chg_num, w_chg_den = 0.0, 0.0

    for h in holdings:
        sym = h["symbol"]
        q = quotes.get(sym) or {}
        w = h.get("weight_pct")
        if w is not None:
            w_sum += w
        chg = q.get("change_pct")
        if chg is not None:
            if chg > 0.05:
                adv += 1
            elif chg < -0.05:
                dec += 1
            else:
                flat += 1
            if w:
                w_chg_num += chg * w
                w_chg_den += w
        pe = q.get("pe_ttm")
        pb = q.get("pb")
        if pe is not None and pe < 0:
            loss_cnt += 1
        elif pe is not None and 0 < pe < 300 and w:
            # Harmonic weighted PE (standard institutional index PE method: sum(w) / sum(w/PE))
            pe_num += w
            pe_den += w / pe
        if pb is not None and 0 < pb < 50 and w:
            pb_num += w
            pb_den += w / pb

        enriched.append({
            "symbol": sym,
            "name": q.get("name") or h["name"],
            "weight_pct": w,
            "price": q.get("price"),
            "change_pct": chg,
            "pe_ttm": round(pe, 1) if pe is not None else None,
            "pb": round(pb, 2) if pb is not None else None,
            "mktcap_yi": round(q["mktcap_yi"], 1) if q.get("mktcap_yi") is not None else None,
            "turnover_yi": q.get("turnover_yi"),
        })

    w_pe = round(pe_num / pe_den, 1) if pe_den > 0 else None
    w_pb = round(pb_num / pb_den, 2) if pb_den > 0 else None
    w_chg = round(w_chg_num / w_chg_den, 2) if w_chg_den > 0 else None
    top3_w = round(sum((x["weight_pct"] or 0.0) for x in enriched[:3]), 2)

    # Generate concise stock-research-style diagnosis of the ETF's internals
    notes = []
    if w_sum >= 60:
        notes.append(f"高度集中（前十大占 {w_sum:.1f}%、前三大占 {top3_w:.1f}%），走势高度依赖头号龙头基本面")
    elif w_sum >= 40:
        notes.append(f"适度集中（前十大占 {w_sum:.1f}%），兼顾龙头驱动与板块分散")
    else:
        notes.append(f"持仓分散（前十大仅占 {w_sum:.1f}%），更偏行业整体 Beta")

    if adv >= 8:
        notes.append(f"今日内部普涨健康（前十大 {adv} 涨 {dec} 跌，加权 {w_chg:+.2f}%）")
    elif dec >= 8:
        notes.append(f"今日内部普跌承压（前十大 {adv} 涨 {dec} 跌，加权 {w_chg:+.2f}%）")
    else:
        notes.append(f"今日内部分化（前十大 {adv} 涨 {dec} 跌，加权 {w_chg:+.2f}%），注意是否为个别权重股独拉")

    if loss_cnt > 0:
        notes.append(f"盈利提示：前十大中有 {loss_cnt} 只当前 PE(TTM)<0（阶段性亏损），中长线需核查业绩拐点")
    elif w_pe is not None:
        notes.append(f"前十大均盈利，调和加权 PE(TTM) 约 {w_pe} 倍、加权 PB 约 {w_pb} 倍")

    return {
        "ok": True,
        "code": code6,
        "report_date": h_obj.get("report_date") or "最新季报",
        "as_of": datetime.now(TZ_SH).isoformat(timespec="seconds"),
        "summary": {
            "top10_weight_pct": round(w_sum, 2),
            "top3_weight_pct": top3_w,
            "advancers": adv,
            "decliners": dec,
            "flat": flat,
            "weighted_change_pct": w_chg,
            "weighted_pe_ttm": w_pe,
            "weighted_pb": w_pb,
            "loss_making_count": loss_cnt,
            "diagnosis": "；".join(notes) + "。",
        },
        "holdings": enriched,
    }


if __name__ == "__main__":
    code = sys.argv[1] if len(sys.argv) > 1 else "516650"
    print(json.dumps(lookthrough_etf(code), ensure_ascii=False, indent=2))
