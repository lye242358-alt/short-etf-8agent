"""Fast market structure, sector fund flow, multi-dimensional ETF technical analyzer,
and Today's High-Win-Rate ETF Radar (combining latest 40-industry review.json + live quotes).

Uses IPv4 direct curl (-4 --noproxy *) to avoid broken IPv6/proxy hangs:
- Live quotes: qt.gtimg.cn
- Historical daily bars: quotes.sina.cn + Tencent fallback
- Sector fund flows: push2.eastmoney.com (both inflow & outflow) with Sina MoneyFlow fallback
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from urllib.parse import urlencode
import json
import math
import os
import re
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]

def run_long_cycle_monitor(*_args, **_kwargs) -> dict:
    return {"ok": False, "note": "short-only standalone build"}

try:
    from multi_horizon import compute_multi_horizon
    from valuation_adapter import get_index_valuations
    from exchange_shares import get_exchange_shares, classify_share_flow
    from feeder_matcher import apply_feeder_meta, build_feeder_map, fetch_feeder_meta, fetch_feeder_nav_history, format_off_exchange_guard, select_best_feeder_c
    from etf_lookthrough import get_holdings_weights_map, compute_holdings_overlap
except Exception:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from multi_horizon import compute_multi_horizon
    from valuation_adapter import get_index_valuations
    from exchange_shares import get_exchange_shares, classify_share_flow
    from feeder_matcher import apply_feeder_meta, build_feeder_map, fetch_feeder_meta, fetch_feeder_nav_history, format_off_exchange_guard, select_best_feeder_c
    from etf_lookthrough import get_holdings_weights_map, compute_holdings_overlap

TZ_SH = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

DEFAULT_ETFS = [
    ("sh510300", "沪深300ETF", "宽基", []),
    ("sh510500", "中证500ETF", "宽基", []),
    ("sh588000", "科创50ETF", "宽基", []),
    ("sz159915", "创业板ETF", "宽基", []),
    ("sh512480", "半导体ETF", "科技成长", ["半导体", "电子器件", "电子"]),
    ("sh515980", "人工智能ETF", "科技成长", ["计算机", "软件开发", "互联网服务", "电子信息"]),
    ("sh515880", "通信ETF", "科技成长", ["通信设备", "通信服务", "通信"]),
    ("sh512660", "军工ETF", "高端制造", ["航天航空", "船舶制造", "飞机制造"]),
    ("sh512800", "银行ETF", "金融防御", ["银行", "金融行业"]),
    ("sh512880", "证券ETF", "金融周期", ["证券", "金融行业"]),
    ("sh510880", "红利ETF", "红利防御", ["银行", "电力行业", "煤炭行业"]),
    ("sh512690", "酒ETF", "消费", ["酿酒行业", "食品行业"]),
    ("sh512170", "医疗ETF", "医药", ["医疗器械", "医疗服务", "医药商业", "生物制药"]),
]

BAND_NAMES = ["低开超过0.5%", "前收盘价上下0.5%以内", "高开超过0.5%"]
BAND_SHORT = ["低开<-0.5%", "平开±0.5%", "高开>+0.5%"]

# Standardized 40-industry -> Eastmoney/Sina live sector money-flow board mapping
GROUP_TO_FLOW_SECTORS: dict[str, list[str]] = {
    "半导体": ["半导体", "数字芯片设计", "半导体设备", "集成电路制造"],
    "消费电子": ["消费电子", "消费电子零部件及组装"],
    "电子": ["电子", "元件", "印制电路板", "光学光电子"],
    "软件及信创": ["软件开发", "IT服务Ⅱ", "计算机"],
    "计算机及云服务": ["IT服务Ⅱ", "计算机", "互联网服务"],
    "人工智能": ["计算机", "软件开发", "自动化设备", "机器人"],
    "通信": ["通信", "通信设备", "通信网络设备及器件"],
    "互联网": ["互联网服务", "文化传媒", "软件开发"],
    "信息科技": ["电子", "半导体", "软件开发", "计算机"],
    "科技综合": ["电子", "通信", "计算机", "半导体"],
    "金融科技": ["软件开发", "IT服务Ⅱ", "多元金融"],
    "传媒娱乐": ["传媒", "文化传媒", "游戏"],
    "银行": ["银行"],
    "非银金融": ["非银金融", "证券", "保险"],
    "金融地产": ["银行", "非银金融", "房地产开发"],
    "金融综合": ["银行", "非银金融", "证券"],
    "房地产": ["房地产开发", "房地产服务"],
    "家电": ["家用电器", "家电行业", "白色家电", "小家电"],
    "食品饮料": ["食品饮料", "白酒Ⅱ", "酿酒行业", "饮料乳品"],
    "消费综合": ["食品饮料", "家用电器", "商业百货", "商贸零售"],
    "旅游": ["旅游酒店", "旅游及景区", "航空机场"],
    "农林牧渔": ["农林牧渔", "养殖业", "种植业与林业"],
    "医药医疗": ["医疗器械", "医疗服务", "化学制药", "生物制品", "中药"],
    "养老产业": ["医疗服务", "中药", "保险"],
    "国防与航天": ["国防军工", "航天航空", "航海装备Ⅱ", "航空装备Ⅱ"],
    "汽车": ["汽车整车", "汽车零部件", "乘用车"],
    "电池储能": ["电池", "能源金属", "电力设备"],
    "电力设备与新能源": ["电力设备", "光伏设备", "风电设备", "电网设备"],
    "机械设备": ["机械设备", "通用设备", "专用设备", "自动化设备", "工程机械"],
    "环保低碳": ["环保", "环境治理", "环保行业"],
    "有色与矿业": ["有色金属", "工业金属", "贵金属", "小金属"],
    "钢铁": ["钢铁", "钢铁行业", "普钢", "特钢Ⅱ"],
    "煤炭": ["煤炭", "煤炭行业", "煤炭开采"],
    "油气石化": ["石油石化", "油气开采Ⅱ", "炼化及贸易"],
    "能源综合": ["煤炭", "石油石化", "电力"],
    "化工材料": ["基础化工", "化学制品", "化学原料"],
    "资源综合": ["有色金属", "煤炭", "石油石化"],
    "建筑建材": ["建筑装饰", "建筑材料", "基础建设", "水泥"],
    "公用事业": ["公用事业", "电力", "电力行业", "燃气"],
    "交通运输": ["交通运输", "航运港口", "物流", "铁路公路", "航空机场"],
}


def summarize_group_live_flow(group: str, flow_by_name: dict | None) -> dict | None:
    """Map an ETF fine industry group to real-time sector main money flow (averaged across matched boards to avoid parent/child double counting)."""
    if not flow_by_name or not group:
        return None
    names = GROUP_TO_FLOW_SECTORS.get(group, [group])
    matched = [flow_by_name[n] for n in names if n in flow_by_name and flow_by_name[n].get("main_net_yi") is not None]
    if not matched:
        return None
    avg_net = round(sum(float(m["main_net_yi"]) for m in matched) / len(matched), 2)
    pcts = [float(m["main_pct"]) for m in matched if m.get("main_pct") is not None]
    avg_pct = round(sum(pcts) / len(pcts), 2) if pcts else None
    primary = matched[0]
    return {
        "primary_sector": primary.get("name"),
        "matched_sectors": [m.get("name") for m in matched[:3]],
        "avg_main_net_yi": avg_net,
        "primary_main_net_yi": round(float(primary["main_net_yi"]), 2),
        "avg_main_pct": avg_pct,
    }


def score_live_flow_divergence(
    live_sf: dict | None,
    today_chg: float | None,
    has_inst_dist: bool,
    has_strong_inst_buy: bool = False,
) -> tuple[float, str | None]:
    """Penalize intraday/daily main-force stealth outflow divergence; reward genuine main-force + institutional inflow resonance."""
    if not live_sf:
        return 0.0, None
    net_yi = float(live_sf.get("avg_main_net_yi") or 0.0)
    pri_yi = float(live_sf.get("primary_main_net_yi") or 0.0)
    eff_yi = min(net_yi, pri_yi) if (net_yi < 0 and pri_yi < 0) else net_yi
    pct = live_sf.get("avg_main_pct")
    chg = float(today_chg or 0.0)
    sec_lbl = str(live_sf.get("primary_sector") or "板块")

    # Stealth exodus / divergence: heavy main money outflow while price stagnates or slips
    if (eff_yi <= -15.0 or (eff_yi <= -8.0 and pct is not None and float(pct) <= -4.0)) and chg <= 1.0:
        if has_strong_inst_buy:
            return -2.5, f"主力短线流出({sec_lbl}{eff_yi:+.1f}亿·机构托底减罚)"
        return -7.0, f"盘中主力暗撤背离({sec_lbl}{eff_yi:+.1f}亿/-7)"
    if (eff_yi <= -8.0 or (pct is not None and float(pct) <= -3.0)) and chg <= 0.8:
        if has_strong_inst_buy:
            return 0.0, None
        return -4.5, f"盘中主力流出背离({sec_lbl}{eff_yi:+.1f}亿/-4.5)"
    # True dual-money resonance: strong main inflow AND no institutional ETF redemption/distribution
    if eff_yi >= 12.0 and (pct is None or float(pct) >= 1.2) and (not has_inst_dist):
        return 2.0, f"主力与机构资金共振({sec_lbl}{eff_yi:+.1f}亿/+2)"
    return 0.0, None


def _curl_get(url: str, timeout: int = 8, encoding: str = "utf-8", referer: str | None = None) -> str:
    cmd = ["curl", "-4", "-fsSL", "--noproxy", "*", "--max-time", str(timeout), "-A", UA]
    if referer:
        cmd.extend(["-e", referer])
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0 or not res.stdout:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise OSError(err or f"curl exit {res.returncode}")
    return res.stdout.decode(encoding, errors="replace")


def fetch_live_quotes(codes: list[str]) -> dict[str, dict]:
    """Batch-fetch live quotes from Tencent qt.gtimg.cn (auto-chunked by 80 codes)."""
    unique = list(dict.fromkeys(codes))
    out: dict[str, dict] = {}
    for i in range(0, len(unique), 80):
        chunk = unique[i:i + 80]
        if not chunk:
            continue
        raw = _curl_get("https://qt.gtimg.cn/q=" + ",".join(chunk), timeout=8, encoding="gbk")
        for line in raw.strip().splitlines():
            parts = line.split("~")
            if len(parts) < 40:
                continue
            code6 = parts[2].strip()
            if not code6:
                continue
            full = ("sh" if code6.startswith("5") else "sz") + code6
            try:
                out[full] = {
                    "code": full,
                    "code6": code6,
                    "name": parts[1].strip(),
                    "price": float(parts[3]),
                    "prev_close": float(parts[4]),
                    "open": float(parts[5]),
                    "high": float(parts[33]),
                    "low": float(parts[34]),
                    "change_pct": float(parts[32]),
                    "volume_lots": float(parts[6]),
                    "turnover_cny": float(parts[37]) * 10000.0,
                    "quote_time": parts[30],
                }
            except Exception:
                continue
    return out


def fetch_sina_bars(full_code: str) -> list[dict]:
    url = f"https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_x=/CN_MarketDataService.getKLineData?symbol={full_code}&scale=240&ma=no&datalen=120"
    raw = _curl_get(url, timeout=8)
    m = re.search(r"var\s+_x=\((.*)\);\s*$", raw.strip(), re.S)
    if not m:
        raise ValueError("Sina KLine JSONP parse failed")
    items = json.loads(m.group(1))
    return [
        {
            "date": str(it["day"]),
            "open": float(it["open"]),
            "close": float(it["close"]),
            "high": float(it["high"]),
            "low": float(it["low"]),
            "volume_lots": float(it["volume"]) / 100.0,
        }
        for it in items
    ]


def fetch_tencent_qfq_bars(full_code: str, day_today: str) -> list[dict]:
    start_d = (datetime.now(TZ_SH) - timedelta(days=150)).strftime("%Y-%m-%d")
    url = f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={full_code},day,{start_d},{day_today},120,qfq"
    payload = json.loads(_curl_get(url, timeout=8))
    node = (payload.get("data") or {}).get(full_code, {})
    rows = node.get("qfqday") or node.get("day") or []
    return [
        {
            "date": r[0],
            "open": float(r[1]),
            "close": float(r[2]),
            "high": float(r[3]),
            "low": float(r[4]),
            "volume_lots": float(r[5]),
        }
        for r in rows if isinstance(r, list) and len(r) >= 6
    ]


def fetch_bars(full_code: str, day_today: str) -> tuple[list[dict], str]:
    try:
        bars = fetch_sina_bars(full_code)
        if len(bars) >= 61:
            return bars, "sina"
    except Exception:
        pass
    try:
        bars = fetch_tencent_qfq_bars(full_code, day_today)
        if bars:
            return bars, "tencent-qfq"
    except Exception:
        pass
    return [], "unavailable"


def _fetch_em_flow_side(po: int) -> list[dict]:
    query = urlencode({
        "pn": 1, "pz": 100, "po": po, "np": 1,
        "ut": "b2884a393a59ad64002292a3e90d46a5",
        "fltt": 2, "invt": 2, "fid": "f62",
        "fs": "m:90+t:2+f:!50",
        "fields": "f12,f14,f2,f3,f62,f184,f66,f69,f72,f75,f78,f81,f84,f87,f204",
    })
    url = "https://push2.eastmoney.com/api/qt/clist/get?" + query
    try:
        payload = json.loads(_curl_get(url, timeout=3, referer="https://data.eastmoney.com/"))
        diff = (payload.get("data") or {}).get("diff")
        if diff:
            return diff
    except Exception:
        pass
    return []


def _fetch_sina_sector_flows() -> dict:
    """Reliable fallback using Sina industry money flow (both top inflow and top outflow)."""
    url_in = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_bkzj_bk?page=1&num=50&sort=netamount&asc=0&fenlei=0"
    url_out = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_bkzj_bk?page=1&num=50&sort=netamount&asc=1&fenlei=0"
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_in = pool.submit(_curl_get, url_in, 8)
        f_out = pool.submit(_curl_get, url_out, 8)
        raw_in = json.loads(f_in.result())
        raw_out = json.loads(f_out.result())

    merged: dict[str, dict] = {}
    for item in (raw_in or []) + (raw_out or []):
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            net_yi = round(float(item.get("netamount", 0)) / 1e8, 2)
            chg_pct = round(float(item.get("avg_changeratio", 0)) * 100.0, 2)
            ratio_pct = round(float(item.get("ratioamount", 0)) * 100.0, 2)
        except (TypeError, ValueError):
            continue
        merged[name] = {
            "code": str(item.get("category") or ""),
            "name": name,
            "change_pct": chg_pct,
            "main_net_yi": net_yi,
            "main_pct": ratio_pct,
            "super_net_yi": None,
            "large_net_yi": None,
            "net_5d_yi": None,
            "pct_5d": None,
            "leader_stock": str(item.get("ts_name") or ""),
        }
    rows = list(merged.values())
    inflow_sorted = sorted(rows, key=lambda r: r["main_net_yi"], reverse=True)
    outflow_sorted = sorted(rows, key=lambda r: r["main_net_yi"])
    return {
        "ok": bool(rows),
        "source": "新浪行业板块资金流（东财回退）",
        "count": len(rows),
        "top_inflow": inflow_sorted[:12],
        "top_outflow": outflow_sorted[:10],
        "by_name": merged,
    }


def fetch_sector_fund_flows() -> dict:
    """Fetch industry sector fund flows (Eastmoney both inflow+outflow, with Sina fallback)."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_hi = pool.submit(_fetch_em_flow_side, 1)
        f_lo = pool.submit(_fetch_em_flow_side, 0)
        diff_hi = f_hi.result()
        diff_lo = f_lo.result()

    if diff_hi and diff_lo:
        by_code: dict[str, dict] = {}
        for item in diff_hi + diff_lo:
            code = str(item.get("f12") or "").strip()
            name = str(item.get("f14") or "").strip()
            if not name:
                continue

            def num(k):
                v = item.get(k)
                return float(v) if isinstance(v, (int, float)) else None

            f62 = num("f62")
            if f62 is None:
                continue
            by_code[code or name] = {
                "code": code,
                "name": name,
                "change_pct": num("f3"),
                "main_net_yi": round(f62 / 1e8, 2),
                "main_pct": num("f184"),
                "super_net_yi": round(num("f66") / 1e8, 2) if num("f66") is not None else None,
                "large_net_yi": round(num("f72") / 1e8, 2) if num("f72") is not None else None,
                "net_5d_yi": None,
                "pct_5d": None,
                "leader_stock": str(item.get("f204") or ""),
            }
        rows = list(by_code.values())
        if rows:
            inflow_sorted = sorted(rows, key=lambda r: r["main_net_yi"], reverse=True)
            outflow_sorted = sorted(rows, key=lambda r: r["main_net_yi"])
            return {
                "ok": True,
                "source": "东方财富行业板块主力资金流",
                "count": len(rows),
                "top_inflow": inflow_sorted[:12],
                "top_outflow": outflow_sorted[:10],
                "by_name": {r["name"]: r for r in rows},
            }

    return _fetch_sina_sector_flows()


def _find_latest_review() -> tuple[dict | None, str | None, bool]:
    """Locate the newest complete review.json across plugin_data & legacy dirs."""
    candidates: list[Path] = []
    env_root = os.environ.get("ETF_DATA_ROOT")
    if env_root:
        candidates.append(Path(env_root) / "runs" / "sector-etf")
    candidates.extend([
        PROJECT_ROOT / ".cache" / "runs" / "sector-etf",
        PROJECT_ROOT / "data" / "runs" / "sector-etf",
    ])

    best_day = ""
    best_file: Path | None = None
    best_partial_day = ""
    best_partial_file: Path | None = None

    seen_dirs = set()
    for base in candidates:
        try:
            real = base.resolve()
        except Exception:
            continue
        if real in seen_dirs or not real.is_dir():
            continue
        seen_dirs.add(real)
        for sub in real.iterdir():
            if not sub.is_dir() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", sub.name):
                continue
            rev = sub / "review.json"
            if rev.is_file() and rev.stat().st_size > 1000 and sub.name > best_day:
                best_day = sub.name
                best_file = rev
            part = sub / "partial.json"
            if part.is_file() and part.stat().st_size > 1000 and sub.name > best_partial_day:
                best_partial_day = sub.name
                best_partial_file = part

    chosen = best_file or best_partial_file
    if not chosen:
        return None, None, False
    try:
        data = json.loads(chosen.read_text(encoding="utf-8"))
        return data, str(chosen), (best_file is None)
    except Exception:
        return None, None, False


def _entry_bounds(close_price: float) -> tuple[float, float]:
    ticks = round(close_price * 1000)
    low = math.ceil(ticks * 199 / 200) / 1000.0
    high = math.floor(ticks * 201 / 200) / 1000.0
    return low, high


def _slim_bucket(b: dict | None) -> dict:
    if not b or not b.get("n"):
        return {"n": 0, "wins": 0, "rate": None, "lo": None, "hi": None, "avg": None, "worst": None}
    return {
        "n": b.get("n", 0),
        "wins": b.get("wins", 0),
        "rate": round(b["rate"] * 100, 1) if b.get("rate") is not None else None,
        "lo": round(b["lo"] * 100, 1) if b.get("lo") is not None else None,
        "hi": round(b["hi"] * 100, 1) if b.get("hi") is not None else None,
        "avg": round(b["avg"] * 100, 2) if b.get("avg") is not None else None,
        "worst": round(b["worst"] * 100, 2) if b.get("worst") is not None else None,
    }


def _build_etf_analysis(x: dict) -> dict:
    """Generate deterministic, evidence-backed Chinese rationale explaining WHY an ETF scores high & its key risks."""
    reasons_20: list[str] = []
    reasons_60: list[str] = []
    reasons_120: list[str] = []
    risks: list[str] = []

    m20 = x.get("matched") or {}
    h60 = (x.get("h60") or {}).get("all") or {}
    h120 = (x.get("h120") or {}).get("all") or {}
    lz120 = (x.get("h120") or {}).get("low_zone") or {}
    pos250 = x.get("pos250_pct")
    dd120 = x.get("dd120_pct")
    rel20 = x.get("rel20_pp")
    rel60 = x.get("rel60_pp")
    rel120 = x.get("rel120_pp")

    # 20d rationale
    if x.get("up") and (rel20 or 0) > 0:
        reasons_20.append(f"逆势趋势强：收盘稳居 MA20({x['ma20']}) 与 MA60({x['ma60']}) 之上，近20日跑赢沪深300 {rel20:+.2f}pp")
    elif (rel20 or 0) > 0:
        reasons_20.append(f"相对抗跌：虽未完全多头，但近20日跑赢沪深300 {rel20:+.2f}pp")
    else:
        reasons_20.append("属超跌均值回归态：历史上在类似空头偏弱期，平开承接后20日易出现修复反弹")
    if m20.get("n"):
        reasons_20.append(
            f"今日实际开盘落入「{x.get('matched_bucket_name')}」，同状态历史 {m20['wins']}/{m20['n']} 笔盈利（胜率 {m20['rate']}%、95%下限 {m20['lo']}%），平均扣费净收益 {m20['avg']:+.2f}%"
        )

    # 60d rationale
    if x.get("mid_regime") == "季线多头主升":
        reasons_60.append(f"中期季线多头主升（收盘 > MA60 {x['ma60']}），趋势延续性强")
    elif pos250 is not None and pos250 <= 25:
        reasons_60.append(f"中期深跌至近一年 {pos250:.1f}% 极低分位，历史上一季度维度往往完成筹码出清并展开波段修复")
    else:
        reasons_60.append(f"中期处于「{x.get('mid_regime') or '震荡修复'}」阶段")
    if h60.get("n"):
        reasons_60.append(
            f"2023年中以来无重叠 60 交易日持有 {h60['wins']}/{h60['n']} 胜（胜率 {h60['rate']}%），平均收益 {h60['avg']:+.2f}%、跑赢沪深300 {h60['excess']:+.2f}pp，持有期平均最大浮亏 {h60['avg_mdd']:.2f}%"
        )

    # 120d rationale
    if pos250 is not None and pos250 <= 35:
        reasons_120.append(
            f"低位高赔率驱动：当前处于近一年 {pos250:.1f}% 低分位（距120日高点回撤 {dd120:.1f}%），中长线安全边际明显高于追高区间"
        )
    elif x.get("long_regime") == "半年线慢牛趋势":
        reasons_120.append(f"长期慢牛趋势：位于半年线 MA120({x.get('ma120')}) 之上，具备高股息/稳健盈利复利支撑")
    else:
        reasons_120.append(f"当前处于近一年 {pos250:.1f}% 分位（{x.get('long_regime') or '中位震荡'}）" if pos250 is not None else "中长期趋势观察")
    if h120.get("n"):
        txt = f"半年(120日)独立滚动持有 {h120['wins']}/{h120['n']} 胜（胜率 {h120['rate']}%），均收 {h120['avg']:+.2f}%、超额 {h120['excess']:+.2f}pp"
        if lz120.get("n"):
            txt += f"；其中低位区(分位≤40%)历史 {lz120['wins']}/{lz120['n']} 胜（{lz120['rate']}%）"
        reasons_120.append(txt)

    # Deep 4D technical rationale (Clenow + RRG + Volume Health + Crowding)
    rrg_q = x.get("rrg_quad") or "—"
    cl25 = x.get("clenow25")
    crowd = x.get("crowd_pct")
    vh = x.get("vol_health")
    deep_parts: list[str] = []
    if rrg_q in ("领涨期", "改善期"):
        deep_parts.append(f"RRG处于「{rrg_q}」(RS={x.get('rs_ratio')}, 动能={x.get('rs_mom')})，相对沪深300正在强化")
    elif rrg_q == "衰减期":
        deep_parts.append(f"RRG处于「衰减期」(RS={x.get('rs_ratio')}, 动能={x.get('rs_mom')})，前期领先但短期相对动能放缓")
    else:
        deep_parts.append(f"RRG处于「{rrg_q}」(RS={x.get('rs_ratio')}, 动能={x.get('rs_mom')})")
    if cl25 is not None:
        deep_parts.append(f"Clenow趋势质量(斜率×R²)为 {cl25:+.1f}% (R²={x.get('r2_25')})")
    if vh is not None:
        deep_parts.append(f"量价健康度(阳/阴均量) {vh:.2f}" + ("，上涨放量承接好" if vh >= 1.05 else "，量价中性" if vh >= 0.95 else "，阴线放量偏弱"))
    if crowd is not None:
        deep_parts.append(f"成交拥挤度处于近一年 {crowd:.0f}% 分位" + ("（>85%过热警示）" if crowd > 85 else "（未过热）"))

    # Valuation (non-price layer)
    val = x.get("valuation")
    if val:
        v_txt = f"估值锚({val['index_name']})为「{val['eva_label']}」"
        bits = []
        if val.get("pe_pct") is not None:
            bits.append(f"PE分位 {val['pe_pct']}%")
        if val.get("pb_pct") is not None:
            bits.append(f"PB分位 {val['pb_pct']}%")
        if val.get("yield_pct") is not None:
            bits.append(f"股息率 {val['yield_pct']}%")
        if bits:
            v_txt += f"（{' / '.join(bits)}）"
        deep_parts.append(v_txt)
        reasons_120.append(v_txt)
        if val.get("eva_type") == "high":
            risks.insert(0, f"非价格提示：{val['index_name']} 当前估值偏高，中长线追高赔率受限，更适合按趋势防守线持有")

    # Official SSE/SZSE share creation/redemption (smart money layer)
    sf = x.get("share_flow")
    if sf and sf.get("shares_yi") is not None:
        tag = sf.get("flow_tag") or "份额平稳"
        c5 = sf.get("net_5d_cny_yi")
        c20 = sf.get("net_20d_cny_yi")
        p20 = sf.get("chg_20d_pct")
        s_txt = f"交易所官方份额({sf.get('exchange')})表现为「{tag}」"
        s_bits = []
        if c5 is not None:
            s_bits.append(f"5日净申赎 {c5:+.2f}亿")
        if c20 is not None:
            s_bits.append(f"20日 {c20:+.2f}亿({p20:+.1f}%)" if p20 is not None else f"20日 {c20:+.2f}亿")
        if s_bits:
            s_txt += f"（{'，'.join(s_bits)}）"
        deep_parts.append(s_txt)
        reasons_120.append(s_txt)
        if tag in ("机构逢高派发", "机构持续撤离"):
            risks.insert(0, f"交易所份额预警：{s_txt}，一级市场机构正在净赎回")

    # Risks & invalidation triggers
    if crowd is not None and crowd > 85:
        risks.append(f"成交拥挤度达近一年 {crowd:.0f}% 高分位（>85% 熔断线），短期情绪过热，严防追高回撤")
    if not x.get("up"):
        risks.append(f"当前均线仍低于 MA20({x['ma20']})/MA60({x['ma60']})，右侧趋势尚未完全确认，忌一次性重仓追高")
    if pos250 is not None and pos250 >= 85:
        risks.append(f"已处近一年 {pos250:.0f}% 高位区，短中线趋势虽强但中长线赔率偏低，需盯紧 MA20({x['ma20']}) 防守线")
    if h60.get("avg_mdd") is not None and h60["avg_mdd"] <= -10:
        risks.append(f"波动较大：历史上 60 日持有期间平均最大浮亏达 {h60['avg_mdd']:.1f}%，中线参考 3×ATR 移动防守线 {x.get('chandelier_3')}")
    if h120.get("n") and h120["n"] <= 5:
        risks.append(f"120日独立窗口样本仅 {h120['n']} 笔，统计置信区间较宽（95%下限 {h120['lo']}%），不可将历史 100% 视为必胜")
    if m20.get("worst") is not None and m20["worst"] <= -10:
        risks.append(f"短线20日历史最差一笔曾回撤 {m20['worst']:.1f}%，需配合破 MA20 纪律控损")
    if not risks:
        risks.append(f"需持续跟踪大盘沪深300能否收复 MA60，若个基连续2日跌破 MA20({x['ma20']}) 且均线拐头向下则触发防守预警")

    return {
        "why_tech4d": "；".join(deep_parts) + "。",
        "why_20d": "；".join(reasons_20) + "。",
        "why_60d": "；".join(reasons_60) + "。",
        "why_120d": "；".join(reasons_120) + "。",
        "risk": "；".join(risks[:2]) + "。",
    }


def build_winrate_radar(is_intraday: bool, flow_future=None, flow_by_name: dict | None = None) -> dict:
    """Combine latest 40-industry review.json with live quotes & real-time sector money flows to surface today's highest-win-rate ETFs."""
    review, review_path, is_partial = _find_latest_review()
    if not review or not isinstance(review.get("results"), list):
        return {
            "ok": False,
            "error": "暂无 40 行业 ETF 扫描报告，请先在「40行业ETF精选」中运行扫描。",
        }

    review_day = str(review.get("day") or "")
    market = review.get("market") or {}
    market_up = bool(market.get("up"))
    mh_data = compute_multi_horizon(Path(review_path).parent, review) if review_path else {"ok": False, "items": {}}
    mh_items = mh_data.get("items") or {}
    val_data = get_index_valuations()
    val_by_group = val_data.get("by_group") or {}

    # Deduplicate by tracked index -> pick highest 20d turnover liquid representative (>= 1000w)
    eligible = [
        r for r in review["results"]
        if not r.get("error") and r.get("index") and (r.get("turnover") or 0) >= 1e7 and (r.get("close") or 0) > 0
    ]
    eligible.sort(key=lambda r: (-float(r.get("turnover") or 0), str(r.get("code") or "")))
    reps: list[dict] = []
    seen_idx = set()
    for r in eligible:
        idx = r["index"]
        if idx not in seen_idx:
            seen_idx.add(idx)
            reps.append(r)

    # Batch-fetch live quotes + official SSE/SZSE exchange shares
    full_codes = [(("sh" if r["code"].startswith("5") else "sz") + r["code"]) for r in reps]
    sz_codes = ["159915"] + [r["code"] for r in reps if not r["code"].startswith("5")]
    pmap = {"510300": float(market.get("close") or 0)}
    for r in reps:
        pmap[r["code"]] = float(r.get("close") or 0)

    live_map: dict[str, dict] = {}
    ex_shares = {"ok": False, "items": {}}
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_lv = pool.submit(fetch_live_quotes, full_codes)
        f_ex = pool.submit(get_exchange_shares, review_day, sz_codes, pmap, Path(review_path).parent if review_path else None)
        try:
            live_map = f_lv.result()
        except Exception:
            live_map = {}
        try:
            ex_shares = f_ex.result()
        except Exception:
            ex_shares = {"ok": False, "items": {}}
    ex_items = ex_shares.get("items") or {}

    # Offline 5-tier ETF -> Off-Exchange C-class feeder fund matching (<50ms from cached funds.js + info/*.html)
    feeder_map = build_feeder_map(Path(review_path).parent if review_path else None, reps, allow_network=False)

    today_str = datetime.now(TZ_SH).strftime("%Y-%m-%d")
    enriched: list[dict] = []
    live_session_matched = False

    for r in reps:
        code6 = r["code"]
        full = ("sh" if code6.startswith("5") else "sz") + code6
        lv = live_map.get(full)
        ref_close = float(r["close"])
        low, high = _entry_bounds(ref_close)

        today_open = None
        today_price = None
        today_change_pct = None
        today_date = None
        open_gap_pct = None
        ex_div_warning = False
        in_entry_band = None
        matched_bucket_idx = 1  # default: 平开±0.5%
        price_basis = "平开±0.5%基准档"

        if lv and lv.get("price", 0) > 0:
            qt = str(lv.get("quote_time") or "")
            today_date = f"{qt[:4]}-{qt[4:6]}-{qt[6:8]}" if len(qt) >= 8 else today_str
            today_price = round(lv["price"], 3)
            today_change_pct = round(lv["change_pct"], 2)
            # Only treat live open as "next-day entry open" when quote date > review_day
            if today_date > review_day and lv.get("open", 0) > 0:
                live_session_matched = True
                today_open = round(lv["open"], 3)
                lv_prev = lv.get("prev_close") or ref_close
                if lv_prev > 0 and abs(lv_prev / ref_close - 1.0) > 0.015:
                    ex_div_warning = True
                base_close = lv_prev if lv_prev > 0 else ref_close
                ratio = today_open / base_close
                open_gap_pct = round((ratio - 1.0) * 100.0, 2)
                matched_bucket_idx = 0 if ratio < 0.995 else (2 if ratio > 1.005 else 1)
                price_basis = "今日实际开盘"
                in_entry_band = (not ex_div_warning) and (low <= today_open <= high)

        ps = r.get("price_study") or {}
        buckets = ps.get("buckets") or []
        raw_matched = buckets[matched_bucket_idx] if len(buckets) > matched_bucket_idx else None
        raw_flat = buckets[1] if len(buckets) > 1 else None
        matched_b = _slim_bucket(raw_matched)
        flat_b = _slim_bucket(raw_flat)
        all_b = _slim_bucket(r.get("all"))
        early_b = _slim_bucket(r.get("early"))
        late_b = _slim_bucket(r.get("late"))

        up = bool(r.get("up"))
        rel_pp = round(float(r.get("rel") or 0) * 100.0, 2)
        ret20_pct = round(float(r.get("ret20") or 0) * 100.0, 2)
        turnover_yi = round(float(r.get("turnover") or 0) / 1e8, 2)

        if up and rel_pp > 0:
            state_label = "自身多头+跑赢300"
        elif up:
            state_label = "自身多头"
        elif rel_pp > 0:
            state_label = "偏弱但跑赢300"
        else:
            state_label = "空头弱势/超跌反抽态"

        if in_entry_band is True:
            entry_status = "今日开盘落入区间"
        elif in_entry_band is False:
            if ex_div_warning:
                entry_status = "疑似除权除息·跳过"
            elif today_open is not None and today_open > high:
                entry_status = "高开超区间·跳过"
            elif today_open is not None and today_open < low:
                entry_status = "低开破区间·跳过"
            else:
                entry_status = "区间外"
        else:
            entry_status = "待次日开盘核验"

        mh = mh_items.get(code6) or {}
        sf_raw = ex_items.get(code6)
        share_flow = None
        if sf_raw:
            share_flow = {
                **sf_raw,
                "flow_tag": classify_share_flow(ret20_pct, sf_raw.get("chg_5d_pct"), sf_raw.get("chg_20d_pct")),
            }
        enriched.append({
            "code": code6,
            "full_code": full,
            "name": r.get("name", ""),
            "group": r.get("group", ""),
            "index": r.get("index", ""),
            "close": round(ref_close, 3),
            "ma20": round(float(r.get("ma20") or 0), 3),
            "ma60": round(float(r.get("ma60") or 0), 3),
            "ma120": mh.get("ma120"),
            "atr14": round(float(r["atr14"]), 4) if r.get("atr14") is not None else None,
            "atr_pct": round(float(r["atr14"]) / ref_close * 100.0, 2) if (r.get("atr14") is not None and ref_close > 0) else None,
            "ma20_slope5_pct": round(float(r["ma_slope"]) * 100.0, 2) if r.get("ma_slope") is not None else None,
            "up": up,
            "signal": bool(r.get("signal")),
            "rel20_pp": rel_pp,
            "ret20_pct": ret20_pct,
            "ret60_pct": mh.get("ret60_pct"),
            "ret120_pct": mh.get("ret120_pct"),
            "rel60_pp": mh.get("rel60_pp"),
            "rel120_pp": mh.get("rel120_pp"),
            "pos250_pct": mh.get("pos250_pct"),
            "dd120_pct": mh.get("dd120_pct"),
            "clenow25": mh.get("clenow25"),
            "r2_25": mh.get("r2_25"),
            "clenow_r2": mh.get("r2_25"),
            "clenow60": mh.get("clenow60"),
            "er20": mh.get("er20"),
            "vol_health": mh.get("vol_health"),
            "crowd_pct": mh.get("crowd_pct"),
            "rs_ratio": mh.get("rs_ratio"),
            "rs_mom": mh.get("rs_mom"),
            "rrg_quad": mh.get("rrg_quad"),
            "atr_bias20": mh.get("atr_bias20"),
            "chandelier_3": mh.get("chandelier_3"),
            "tech4d_score": mh.get("tech4d_score"),
            "valuation": val_by_group.get(r.get("group", "")),
            "share_flow": share_flow,
            "feeder_c": feeder_map.get(code6),
            "mid_regime": mh.get("mid_regime", ""),
            "long_regime": mh.get("long_regime", ""),
            "fit_label": mh.get("fit_label", ""),
            "h60": mh.get("h60"),
            "h120": mh.get("h120"),
            "turnover_yi": turnover_yi,
            "entry_low": round(low, 3),
            "entry_high": round(high, 3),
            "today_date": today_date,
            "today_open": today_open,
            "today_price": today_price,
            "today_change_pct": today_change_pct,
            "open_gap_pct": open_gap_pct,
            "in_entry_band": in_entry_band,
            "entry_status": entry_status,
            "matched_bucket_idx": matched_bucket_idx,
            "matched_bucket_name": BAND_SHORT[matched_bucket_idx],
            "price_basis": price_basis,
            "state_label": state_label,
            "matched": matched_b,
            "flat": flat_b,
            "all": all_b,
            "early": early_b,
            "late": late_b,
            "missing_outcomes": r.get("missing_outcomes", 0),
            "ps_missing": ps.get("missing", 0),
        })

    # 1) Strict picks (exact original Harness rules)
    strict_candidates = []
    if market_up and not is_partial:
        for x in enriched:
            if (
                x["signal"]
                and x["early"]["n"] >= 6
                and (x["early"]["avg"] or 0) > 0
                and x["missing_outcomes"] == 0
                and x["ps_missing"] == 0
                and x["flat"]["n"] >= 10
                and (x["flat"]["rate"] or 0) > 50.0
                and (x["flat"]["avg"] or 0) > 0
                and x["flat"]["lo"] is not None
            ):
                strict_candidates.append(x)
        strict_candidates.sort(key=lambda x: (-(x["flat"]["lo"] or -1), -x["rel20_pp"], x["code"]))

    strict_picks = []
    seen_g = set()
    for x in strict_candidates:
        if x["group"] in seen_g:
            continue
        strict_picks.append(x)
        seen_g.add(x["group"])
        if len(strict_picks) == 5:
            break

    # 2) Trend-strong ETFs (own close > MA20 > MA60 & beat HS300) ranked by Wilson lo win rate
    def _trend_score(x: dict) -> tuple:
        # Prefer matched bucket if >= 5 samples, else flat bucket if >= 5, else bull-signal all
        if x["matched"]["n"] >= 5 and x["matched"]["lo"] is not None:
            return (2, x["matched"]["lo"], x["matched"]["avg"] or -99, x["rel20_pp"])
        if x["flat"]["n"] >= 5 and x["flat"]["lo"] is not None:
            return (1, x["flat"]["lo"], x["flat"]["avg"] or -99, x["rel20_pp"])
        if x["all"]["n"] >= 3 and x["all"]["lo"] is not None:
            return (0, x["all"]["lo"], x["all"]["avg"] or -99, x["rel20_pp"])
        return (-1, -1.0, -99.0, x["rel20_pp"])

    trend_pool = [x for x in enriched if x["up"] and x["rel20_pp"] > 0]
    trend_pool.sort(key=_trend_score, reverse=True)
    trend_high_winrate = []
    seen_g = set()
    for x in trend_pool:
        if x["group"] in seen_g:
            continue
        trend_high_winrate.append(x)
        seen_g.add(x["group"])
        if len(trend_high_winrate) == 10:
            break

    # 3) All-40-industry Today-Matched Same-State High Win Rate Top 15
    # Uses each ETF's matched bucket (actual today open gap if next trading day, else flat ±0.5%)
    regime_pool = [
        x for x in enriched
        if x["ps_missing"] == 0
        and x["matched"]["n"] >= 6
        and (x["matched"]["rate"] or 0) >= 55.0
        and (x["matched"]["avg"] or 0) > 0
        and x["matched"]["lo"] is not None
    ]
    regime_pool.sort(
        key=lambda x: (
            1 if (x["up"] and x["rel20_pp"] > 0) else 0,
            x["matched"]["lo"] or -1,
            x["matched"]["avg"] or -99,
            x["rel20_pp"],
        ),
        reverse=True,
    )
    # Also produce a pure Wilson-lo ranked list (regardless of up/down) so user sees overall highest historical same-state win rates
    regime_pure = sorted(
        regime_pool,
        key=lambda x: (x["matched"]["lo"] or -1, x["matched"]["avg"] or -99, x["rel20_pp"]),
        reverse=True,
    )
    today_winrate_leaders = []
    seen_g = set()
    for x in regime_pure:
        if x["group"] in seen_g:
            continue
        today_winrate_leaders.append(x)
        seen_g.add(x["group"])
        if len(today_winrate_leaders) == 15:
            break

    # Aggregate industry-level institutional share flow (scale-weighted across all rep ETFs in each industry)
    # Prevents small-scale ETFs (e.g., 5亿份) from bypassing industry-wide institutional distribution (e.g., -22亿)
    grp_buckets: dict[str, list[dict]] = {}
    for x in enriched:
        grp_buckets.setdefault(x.get("group") or "其他", []).append(x)

    group_sf_map: dict[str, dict] = {}
    for g, members in grp_buckets.items():
        net5_sum, net20_sum, aum_sum = 0.0, 0.0, 0.0
        has_5d, has_20d = False, False
        w_chg5_num, w_chg20_num, w_chg5_den, w_chg20_den = 0.0, 0.0, 0.0, 0.0
        ret20_vals = []
        for m in members:
            if m.get("ret20_pct") is not None:
                ret20_vals.append(float(m["ret20_pct"]))
            sf = m.get("share_flow") or {}
            sh_yi = float(sf.get("shares_yi") or 0.0)
            px_ref = float(m.get("today_price") or m.get("close") or 0.0)
            aum = sh_yi * px_ref
            if aum > 0:
                aum_sum += aum
            if sf.get("net_5d_cny_yi") is not None:
                net5_sum += float(sf["net_5d_cny_yi"])
                has_5d = True
            if sf.get("net_20d_cny_yi") is not None:
                net20_sum += float(sf["net_20d_cny_yi"])
                has_20d = True
            if sf.get("chg_5d_pct") is not None and aum > 0:
                w_chg5_num += float(sf["chg_5d_pct"]) * aum
                w_chg5_den += aum
            if sf.get("chg_20d_pct") is not None and aum > 0:
                w_chg20_num += float(sf["chg_20d_pct"]) * aum
                w_chg20_den += aum
        g_chg5 = round(w_chg5_num / w_chg5_den, 2) if w_chg5_den > 0 else None
        g_chg20 = round(w_chg20_num / w_chg20_den, 2) if w_chg20_den > 0 else None
        g_ret20 = round(sum(ret20_vals) / len(ret20_vals), 2) if ret20_vals else 0.0
        g_tag = "行业份额平稳"
        if has_20d:
            if (net20_sum <= -5.0 or (g_chg20 is not None and g_chg20 <= -5.0)) and g_ret20 >= 1.0:
                g_tag = "行业机构逢高派发"
            elif (net20_sum <= -5.0 or (g_chg20 is not None and g_chg20 <= -5.0)) and g_ret20 <= -2.0:
                g_tag = "行业机构持续撤离"
            elif (net20_sum >= 5.0 or (g_chg20 is not None and g_chg20 >= 5.0)) and g_ret20 > 0.0:
                g_tag = "行业机构顺势加仓"
            elif (net20_sum >= 5.0 or (g_chg20 is not None and g_chg20 >= 8.0)) and g_ret20 <= -2.0:
                g_tag = "行业机构越跌越买"
            elif g_chg20 is not None and g_chg20 <= -5.0:
                g_tag = "行业机构净赎回"
            elif g_chg20 is not None and g_chg20 >= 5.0:
                g_tag = "行业机构净申购"
        group_sf_map[g] = {
            "group": g,
            "etf_count": len(members),
            "aum_yi": round(aum_sum, 2),
            "net_5d_cny_yi": round(net5_sum, 2) if has_5d else None,
            "net_20d_cny_yi": round(net20_sum, 2) if has_20d else None,
            "chg_5d_pct": g_chg5,
            "chg_20d_pct": g_chg20,
            "flow_tag": g_tag,
        }
    for x in enriched:
        x["group_share_flow"] = group_sf_map.get(x.get("group") or "其他")

    if flow_by_name is None and flow_future is not None:
        try:
            flow_by_name = (flow_future.result() or {}).get("by_name")
        except Exception:
            flow_by_name = None
    elif flow_by_name is None:
        try:
            flow_by_name = (fetch_sector_fund_flows() or {}).get("by_name")
        except Exception:
            flow_by_name = None

    for x in enriched:
        x["live_sector_flow"] = summarize_group_live_flow(x.get("group") or "", flow_by_name)

    # Unified 0-100 daily buy scoring v4.3 (100% aligned with 三线阶梯加仓工具.py: PE>=80% independent block + live flow divergence)
    breadth_now = mh_data.get("breadth") or {}
    mkt_b20 = breadth_now.get("ma20_pct")

    def _lin_pts(val, lo, hi, max_pts, default_ratio=0.5):
        if val is None:
            return round(max_pts * default_ratio, 2)
        if hi == lo:
            return round(max_pts if float(val) >= hi else 0.0, 2)
        ratio = max(0.0, min(1.0, (float(val) - lo) / (hi - lo)))
        return round(ratio * max_pts, 2)

    mkt_env_pts = round(min(10.0, _lin_pts(mkt_b20, 20.0, 70.0, 7.0, 0.5) + (3.0 if market_up else 0.0)), 2)

    def _grade_lbl(s: float) -> str:
        return "S" if s >= 85.0 else ("A" if s >= 75.0 else ("B" if s >= 65.0 else "C"))

    def _sf_pts(x: dict) -> float:
        sf = x.get("share_flow") or {}
        gsf = x.get("group_share_flow") or {}
        chg5 = sf.get("chg_5d_pct")
        tag = str(sf.get("flow_tag") or "")
        gtag = str(gsf.get("flow_tag") or "")
        if chg5 is None and not tag and not gtag:
            return 7.5
        pts = 7.5 + (float(chg5) * 0.8 if chg5 is not None else 0.0)
        if ("派发" in tag) or ("持续撤离" in tag) or ("派发" in gtag) or ("持续撤离" in gtag):
            pts = min(pts, 3.0)
        elif ("越跌越买" in tag) or ("吸筹" in tag) or ("抢筹" in tag) or ("顺势加仓" in tag):
            pts += 2.5
        elif ("顺势加仓" in gtag) or ("越跌越买" in gtag):
            pts += 1.5
        return round(max(0.0, min(15.0, pts)), 2)

    for x in enriched:
        t4d = float(x.get("tech4d_score") or 0.0)
        crowd = x.get("crowd_pct")
        pos250 = x.get("pos250_pct")
        rrg = str(x.get("rrg_quad") or "")
        val = x.get("valuation") or {}
        eva = str(val.get("eva_label") or "")
        pe_pct = val.get("pe_pct")
        pb_pct = val.get("pb_pct")
        div_y = val.get("yield_pct") if val.get("yield_pct") is not None else val.get("div_yield")
        px_live = float(x.get("today_price") or x.get("close") or 0.0)
        ma20_ref = float(x.get("ma20") or 0.0)
        above_ma20 = (px_live > 0 and ma20_ref > 0 and px_live >= ma20_ref)
        sf_p = _sf_pts(x)

        # Short (100): 45 tech4d + 20 20d_wr(fallback flat/all when matched n<4) + 15 share_flow(ind+grp) + 10 crowd + 10 mkt_env + RRG/MA20/high-val guards
        m20 = x.get("matched") or {}
        n20 = int(m20.get("n") or 0)
        wr_disc = 1.0
        if n20 < 4:
            f20 = x.get("flat") or {}
            a20 = x.get("all") or {}
            if int(f20.get("n") or 0) >= 4:
                m20, n20, wr_disc = f20, int(f20.get("n") or 0), 0.9
            elif int(a20.get("n") or 0) >= 4:
                m20, n20, wr_disc = a20, int(a20.get("n") or 0), 0.85
        w20 = min(1.0, n20 / 6.0) if n20 > 0 else 0.0
        s_wr = _lin_pts(m20.get("lo"), 25.0, 75.0, 20.0, 0.3) * w20 * wr_disc
        s_cr = 10.0 if (crowd is not None and float(crowd) <= 50.0) else (_lin_pts(crowd, 85.0, 50.0, 8.0, 0.5) + (2.0 if crowd is not None and float(crowd) <= 85.0 else 0.0))
        s_adj = 4.0 if rrg == "领涨期" else (2.0 if rrg == "改善期" else (-6.0 if rrg == "衰减期" else (-12.0 if rrg == "落后期" else 0.0)))
        if ma20_ref > 0 and not above_ma20:
            s_adj -= 10.0
        # Independent high-PE historical percentile penalty (catches bank PE 96.5% even when PB<1)
        if pe_pct is not None and float(pe_pct) >= 80.0:
            s_adj -= 12.0
        elif pe_pct is not None and float(pe_pct) >= 70.0:
            s_adj -= 5.0
        elif eva == "偏高" and (
            (pos250 is not None and float(pos250) >= 75.0)
            or (pb_pct is not None and float(pb_pct) >= 85.0)
        ):
            s_adj -= 6.0
        # Intraday/daily sector main money-flow divergence penalty or resonance bonus
        sf_tag_s = str((x.get("share_flow") or {}).get("flow_tag") or "")
        gsf_o_s = x.get("group_share_flow") or {}
        gsf_tag_s = str(gsf_o_s.get("flow_tag") or "")
        has_dist_s = ("派发" in sf_tag_s) or ("持续撤离" in sf_tag_s) or ("派发" in gsf_tag_s) or ("持续撤离" in gsf_tag_s)
        strong_inst_s = bool((gsf_o_s.get("net_5d_cny_yi") or 0.0) >= 10.0 or ("顺势加仓" in sf_tag_s) or ("顺势加仓" in gsf_tag_s))
        fl_adj, fl_flag = score_live_flow_divergence(x.get("live_sector_flow"), x.get("today_change_pct"), has_dist_s, strong_inst_s)
        s_adj += fl_adj
        x["live_flow_flag"] = fl_flag
        s_tot = round(min(100.0, max(0.0, max(0.0, min(100.0, t4d)) * 0.45 + s_wr + sf_p + s_cr + mkt_env_pts + s_adj)), 1)
        x["short_buy_score"] = s_tot
        x["short_buy_grade"] = _grade_lbl(s_tot)

        # Long (100): 20 120d_wr/avg + 25 real_val(PE+PB+div+pos) + 25 trend_stab(tech4d+RRG+MA20) + 15 share_flow + 5 crowd + 10 mkt_env
        h120_all = (x.get("h120") or {}).get("all") or {}
        n120 = int(h120_all.get("n") or 0)
        w120 = min(1.0, n120 / 8.0) if n120 > 0 else 0.0
        l_wr = (_lin_pts(h120_all.get("lo"), 30.0, 75.0, 14.0, 0.3) + _lin_pts(h120_all.get("avg"), 0.0, 25.0, 6.0, 0.3)) * w120
        l_pos = 8.0 if (pos250 is not None and float(pos250) <= 25.0) else (_lin_pts(pos250, 70.0, 25.0, 7.0, 0.4) + (1.0 if pos250 is not None and float(pos250) <= 70.0 else 0.0))
        l_pe = _lin_pts(pe_pct, 80.0, 15.0, 6.5, 0.4)
        l_pb = _lin_pts(pb_pct, 80.0, 15.0, 6.5, 0.4)
        l_val_core = l_pe + l_pb
        if eva == "低估" and (pb_pct is None or float(pb_pct) <= 40.0):
            l_val_core = max(l_val_core, 10.0)
        if pb_pct is not None and float(pb_pct) >= 70.0:
            l_val_core *= 0.6  # High-PB growth illusion penalty
        l_div = 4.0 if (div_y is not None and float(div_y) >= 3.0) else (2.5 if (div_y is not None and float(div_y) >= 2.0) else (1.5 if (div_y is not None and float(div_y) >= 1.5) else 0.0))
        l_val = min(25.0, l_pos + l_val_core + l_div)
        l_rrg = 5.0 if rrg == "领涨期" else (4.0 if rrg == "改善期" else (1.0 if rrg == "衰减期" else 0.0))
        l_ma = 3.0 if above_ma20 else (0.0 if (ma20_ref > 0 and px_live >= ma20_ref * 0.99) else -5.0)
        l_tech = max(0.0, min(25.0, max(0.0, min(100.0, t4d)) * 0.17 + l_rrg + l_ma))
        l_cr = 5.0 if (crowd is not None and float(crowd) <= 45.0) else (_lin_pts(crowd, 85.0, 45.0, 4.0, 0.5) + (1.0 if crowd is not None and float(crowd) <= 85.0 else 0.0))
        l_tot = round(min(100.0, max(0.0, l_wr + l_val + l_tech + sf_p + l_cr + mkt_env_pts)), 1)
        x["long_buy_score"] = l_tot
        x["long_buy_grade"] = _grade_lbl(l_tot)

    # Off-Exchange Feeder C Dual-Engine Strategy v4.2 (L1 3-gear cap + 5 Hard Gates)
    b20_val = float(mkt_b20) if mkt_b20 is not None else 50.0
    if market_up or b20_val >= 50.0:
        c_gear, c_gear_label, c_max_slots, c_max_pct = "bull", "🟢 晴天进攻档", 4, 100
        c_rule_note = "允许开满 4/4 槽（100%上限），每周最多新进 1 槽阶梯建仓，优先四大厂同公司转换"
    elif b20_val < 25.0:
        c_gear, c_gear_label, c_max_slots, c_max_pct = "ice", "🔴 系统冰点档", 0, 0
        c_rule_note = "0 新开仓！空槽 100% 停泊四大厂货币基金，严禁抄底接飞刀，老仓按满7天破位纪律撤退"
    else:
        c_gear, c_gear_label, c_max_slots, c_max_pct = "weak", "🟡 弱市分化档", 2, 50
        c_rule_note = "最多开 2/4 槽（50%上限·每周限进1槽），仅放行「RRG领涨期 + 站稳MA20&MA60 + 拥挤≤65% + 无派发」逆势真主线"

    for x in enriched:
        px_c = float(x.get("today_price") or x.get("close") or 0.0)
        m20_c = float(x.get("ma20") or 0.0)
        m60_c = float(x.get("ma60") or 0.0)
        rrg_c = str(x.get("rrg_quad") or "")
        cr_c = x.get("crowd_pct")
        t4_c = float(x.get("tech4d_score") or 0.0)
        p250_c = x.get("pos250_pct")
        gtag_c = str((x.get("group_share_flow") or {}).get("flow_tag") or "")
        stag_c = str((x.get("share_flow") or {}).get("flow_tag") or "")
        fails_c = []
        seed_only_gap = True
        if c_gear == "ice":
            fails_c.append("大盘冰点禁开仓")
            seed_only_gap = False
        if not x.get("feeder_c"):
            fails_c.append("暂无场外C类")
            seed_only_gap = False
        if m20_c > 0 and px_c < m20_c:
            fails_c.append(f"破MA20({m20_c:.3f})")
            seed_only_gap = False
        if c_gear == "weak" and m60_c > 0 and px_c < m60_c:
            gap_p = (m60_c / px_c - 1.0) * 100.0 if px_c > 0 else 0.0
            fails_c.append(f"差MA60 {m60_c:.3f}({gap_p:.1f}%)")
        if c_gear == "weak" and rrg_c != "领涨期":
            fails_c.append(f"弱市需领涨期(现{rrg_c or '—'})")
            if rrg_c != "改善期":
                seed_only_gap = False
        elif c_gear == "bull" and rrg_c not in ("领涨期", "改善期"):
            fails_c.append(f"RRG{rrg_c or '偏弱'}")
            seed_only_gap = False
        max_cr_c = 65.0 if c_gear == "weak" else 75.0
        if cr_c is not None and float(cr_c) > max_cr_c:
            fails_c.append(f"拥挤偏高({float(cr_c):.0f}%)")
            seed_only_gap = False
        if ("派发" in gtag_c) or ("派发" in stag_c):
            fails_c.append("机构逢高派发")
            seed_only_gap = False
        val_c = x.get("valuation") or {}
        pe_c = val_c.get("pe_pct")
        pb_c = val_c.get("pb_pct")
        if pe_c is not None and float(pe_c) >= 80.0:
            fails_c.append(f"PE分位过高({float(pe_c):.0f}%≥80%)")
            seed_only_gap = False
        elif str(val_c.get("eva_label") or "") == "偏高" and (
            (p250_c is not None and float(p250_c) >= 75.0)
            or (pb_c is not None and float(pb_c) >= 85.0)
        ):
            fails_c.append("估值偏高+高位")
            seed_only_gap = False
        if t4_c < 65.0:
            fails_c.append(f"四维{t4_c:.0f}<65")
            seed_only_gap = False
        passed_c = (len(fails_c) == 0)
        fit_a = (t4_c >= 70.0 and (m60_c <= 0 or px_c >= m60_c))
        fit_b = (p250_c is None or float(p250_c) <= 60.0)
        eng_lbl = ("A+B双引擎通用" if (fit_a and fit_b) else ("A趋势截断槽" if fit_a else "B 60日宽波段槽")) if passed_c else None
        is_seed = (not passed_c) and seed_only_gap and (t4_c >= 70.0) and (m20_c > 0 and px_c >= m20_c) and (rrg_c in ("领涨期", "改善期"))
        x["c_strategy"] = {
            "passed": passed_c,
            "is_seed": is_seed,
            "fails": fails_c,
            "engine": eng_lbl,
            "badge": "✅ 场外放行" if passed_c else ("⏳ 右侧候补" if is_seed else f"❌ {fails_c[0]}" if fails_c else "观察"),
        }

    # 4) Long-term (120 trading days ~6 months) Top 15 deduped by industry (sorted by unified long_buy_score; mid-term removed)
    long_pool = []
    for x in enriched:
        val_l = x.get("valuation") or {}
        eva_lbl = val_l.get("eva_label")
        pe_l = val_l.get("pe_pct")
        pos250 = x.get("pos250_pct")
        t4d = x.get("tech4d_score")
        crowd = x.get("crowd_pct")
        rrg_q = str(x.get("rrg_quad") or "")
        px_live = float(x.get("today_price") or x.get("close") or 0.0)
        ma20_ref = float(x.get("ma20") or 0.0)
        gtag = str((x.get("group_share_flow") or {}).get("flow_tag") or "")
        h120_rate = ((x.get("h120") or {}).get("all") or {}).get("rate") or 0.0
        if eva_lbl == "偏高" or (pe_l is not None and float(pe_l) >= 80.0):
            continue
        if pos250 is not None and float(pos250) > 60.0:
            continue
        if crowd is not None and float(crowd) > 85.0:
            continue
        if rrg_q == "落后期":
            continue
        if "持续撤离" in gtag:
            continue
        if ma20_ref > 0 and px_live < ma20_ref * 0.99:
            continue
        if t4d is None or float(t4d) < 60.0:
            continue
        if not (h120_rate >= 60.0 or (float(t4d) >= 70.0 and (pos250 is None or float(pos250) <= 50.0))):
            continue
        long_pool.append(x)

    long_pool.sort(key=lambda x: (x.get("long_buy_score") or 0.0, float(x.get("tech4d_score") or 0.0)), reverse=True)
    long_term_leaders = []
    seen_g = set()
    for x in long_pool:
        if x["group"] in seen_g:
            continue
        long_term_leaders.append(x)
        seen_g.add(x["group"])
        if len(long_term_leaders) == 15:
            break

    # 5) Short & Long Dual-Horizon comparison matrix (best rep per industry across up to 25 industries)
    def _composite_score(x: dict) -> float:
        s20 = (x["matched"]["lo"] or 0) if x["matched"]["n"] >= 6 else 0
        s120 = (x["h120"]["all"]["lo"] or 0) if (x.get("h120") and x["h120"]["all"]["n"] >= 4) else 0
        return s20 * 0.45 + s120 * 0.55

    comp_sorted = sorted(enriched, key=_composite_score, reverse=True)
    all_horizon_matrix = []
    seen_g = set()
    for x in comp_sorted:
        if x["group"] in seen_g or not x.get("h60"):
            continue
        all_horizon_matrix.append(x)
        seen_g.add(x["group"])
        if len(all_horizon_matrix) == 25:
            break

    if is_partial:
        strict_verdict = "数据待补"
    elif not market_up:
        strict_verdict = "短线原版空仓防守（沪深300低于MA60）"
    elif strict_picks:
        strict_verdict = f"短线原版模拟入场候选（{len(strict_picks)} 只）"
    else:
        strict_verdict = "短线原版空仓（无同时满足门槛标的）"

    # 7) Unified Short-term Buy Score Leaders v4.3 (enforce above-MA20, non-lagging, non-distributing, PE<80% hard block)
    def _short_hard_blocked(x: dict) -> bool:
        val_s = x.get("valuation") or {}
        pe_s = val_s.get("pe_pct")
        pb_s = val_s.get("pb_pct")
        p250_s = x.get("pos250_pct")
        if pe_s is not None and float(pe_s) >= 80.0:
            return True
        if str(val_s.get("eva_label") or "") == "偏高" and (
            (p250_s is not None and float(p250_s) >= 75.0)
            or (pb_s is not None and float(pb_s) >= 85.0)
        ):
            return True
        return False

    tech4d_pool = [
        x for x in enriched
        if x.get("tech4d_score") is not None and float(x["tech4d_score"]) >= 70.0
        and (x.get("crowd_pct") is None or float(x["crowd_pct"]) <= 78.0)
        and str(x.get("rrg_quad") or "") != "落后期"
        and (float(x.get("today_price") or x.get("close") or 0) >= float(x.get("ma20") or 0))
        and not (str(x.get("rrg_quad") or "") == "衰减期" and x.get("crowd_pct") is not None and float(x["crowd_pct"]) > 75.0)
        and ("派发" not in str((x.get("share_flow") or {}).get("flow_tag") or ""))
        and ("派发" not in str((x.get("group_share_flow") or {}).get("flow_tag") or ""))
        and not _short_hard_blocked(x)
    ]
    tech4d_pool.sort(key=lambda x: (-(x.get("short_buy_score") or -1), -(x.get("tech4d_score") or -1)))
    tech4d_leaders = []
    seen_g = set()
    for x in tech4d_pool:
        if x["group"] in seen_g:
            continue
        tech4d_leaders.append(x)
        seen_g.add(x["group"])
        if len(tech4d_leaders) == 15:
            break

    # Build Off-Exchange C Dual-Engine approved & seed lists (deduped by fine industry)
    c_approved_raw = sorted([x for x in enriched if (x.get("c_strategy") or {}).get("passed")], key=lambda r: -(r.get("short_buy_score") or 0))
    c_approved, seen_cg = [], set()
    for x in c_approved_raw:
        if x["group"] in seen_cg:
            continue
        seen_cg.add(x["group"])
        c_approved.append(x)
        if len(c_approved) == 4:
            break

    c_seeds_raw = sorted([x for x in enriched if (x.get("c_strategy") or {}).get("is_seed")], key=lambda r: -(r.get("short_buy_score") or 0))
    c_seeds = []
    for x in c_seeds_raw:
        if x["group"] in seen_cg:
            continue
        seen_cg.add(x["group"])
        c_seeds.append(x)
        if len(c_seeds) == 4:
            break

    # Attach evidence-backed Chinese rationale & enrich top leaders' feeder_c F10 fee/scale metadata (7-day cached)
    seen_explained = set()
    enrich_items = []
    seen_fc_codes = set()
    touched_feeders = []
    for lst in (c_approved, c_seeds, strict_picks, trend_high_winrate, today_winrate_leaders, long_term_leaders, all_horizon_matrix, tech4d_leaders):
        for item in lst:
            if item["code"] not in seen_explained:
                item["analysis"] = _build_etf_analysis(item)
                seen_explained.add(item["code"])
            fc_main = item.get("feeder_c")
            if fc_main and fc_main.get("code"):
                touched_feeders.append(fc_main)
                if fc_main["code"] not in seen_fc_codes and len(enrich_items) < 32:
                    seen_fc_codes.add(fc_main["code"])
                    enrich_items.append(fc_main)
                if item in c_approved or item in c_seeds or item in tech4d_leaders[:6] or item in long_term_leaders[:6]:
                    for alt_fc in (fc_main.get("alternatives") or [])[:3]:
                        if alt_fc.get("code") and alt_fc["code"] not in seen_fc_codes and len(enrich_items) < 32:
                            seen_fc_codes.add(alt_fc["code"])
                            enrich_items.append(alt_fc)

    if enrich_items:
        try:
            with ThreadPoolExecutor(max_workers=6) as fpool:
                metas = list(fpool.map(lambda fc: (fc, fetch_feeder_meta(fc["code"], allow_network=True)), enrich_items))
            for fc, meta in metas:
                apply_feeder_meta(fc, meta)
        except Exception:
            pass
    for fc_m in touched_feeders:
        fc_m["best_c"] = select_best_feeder_c(fc_m, min_scale_yi=1.0)

    def _slim_c_pick(x: dict) -> dict:
        fc = x.get("feeder_c") or {}
        best_c = fc.get("best_c") or select_best_feeder_c(fc, min_scale_yi=1.0) or fc
        return {
            "etf_code": x["code"],
            "etf_name": x["name"],
            "group": x["group"],
            "price": x.get("today_price") or x.get("close"),
            "change_pct": x.get("today_change_pct"),
            "ma20": x.get("ma20"),
            "ma60": x.get("ma60"),
            "rrg_quad": x.get("rrg_quad"),
            "crowd_pct": x.get("crowd_pct"),
            "pos250_pct": x.get("pos250_pct"),
            "short_buy_score": x.get("short_buy_score"),
            "long_buy_score": x.get("long_buy_score"),
            "c_strategy": x.get("c_strategy"),
            "feeder_c": fc,
            "best_feeder_c": best_c,
            "preferred_bigger_alt": best_c if best_c.get("upgraded_from_origin") else None,
        }

    # Filter c_approved in off_exchange_c_plan so <0.5亿 liquidation-risk shells aren't blindly green-lit as off-exchange buys
    c_approved_safe = []
    c_small_shell_notes = []
    for x in c_approved:
        bc = ((x.get("feeder_c") or {}).get("best_c")) or select_best_feeder_c(x.get("feeder_c"), min_scale_yi=1.0) or {}
        if bc.get("scale_yi") is not None and float(bc["scale_yi"]) < 0.50:
            c_small_shell_notes.append(_slim_c_pick(x))
        else:
            c_approved_safe.append(x)

    off_exchange_c_plan = {
        "version": "4.4-sharpe-vol-feeder-c",
        "gear": c_gear,
        "gear_label": c_gear_label,
        "max_slots": c_max_slots,
        "total_slots": 4,
        "max_position_pct": c_max_pct,
        "max_new_slots_per_week": 1,
        "order_window": "交易日 14:45 - 14:55（按当日收盘净值确认）",
        "core_managers": ["华夏", "国泰", "广发", "华宝", "易方达", "富国"],
        "rule_note": c_rule_note,
        "approved_picks": [_slim_c_pick(x) for x in c_approved_safe],
        "small_shell_notes": c_small_shell_notes,
        "watchlist_seeds": [_slim_c_pick(x) for x in c_seeds],
    }

    # ==================== CORE TWO-TASK PIPELINE (Task 1: On-Exchange ETFs -> Task 2: Off-Exchange Feeder C) ====================
    is_bear_gate = bool((not market_up) and b20_val < 50.0)
    short_floor = 70.0 if is_bear_gate else 65.0
    long_floor = 52.0 if is_bear_gate else 50.0

    def _make_one_liner(x: dict, hz_tag: str) -> str:
        parts = []
        rrg_q = x.get("rrg_quad") or "观察"
        t4d = x.get("tech4d_score")
        px_v = float(x.get("today_price") or x.get("close") or 0)
        m20_v = float(x.get("ma20") or 0)
        m60_v = float(x.get("ma60") or 0)
        if m60_v > 0 and px_v >= m60_v and px_v >= m20_v:
            parts.append(f"站稳MA20/MA60右侧多头·RRG{rrg_q}")
        elif m20_v > 0 and px_v >= m20_v:
            parts.append(f"站上MA20企稳·RRG{rrg_q}")
        if t4d is not None:
            parts.append(f"四维技术{t4d:.1f}分")
        if x.get("pos250_pct") is not None and float(x["pos250_pct"]) <= 35.0:
            parts.append(f"近1年{float(x['pos250_pct']):.0f}%低位")
        val_o = x.get("valuation") or {}
        if val_o.get("eva_label") == "低估":
            parts.append(f"估值低估(PE分位{val_o.get('pe_pct') or '—'}%)")
        gsf_o = x.get("group_share_flow") or {}
        if gsf_o.get("net_20d_cny_yi") and float(gsf_o["net_20d_cny_yi"]) >= 5.0:
            parts.append(f"行业机构20日净申购+{float(gsf_o['net_20d_cny_yi']):.0f}亿")
        return "，".join(parts) or f"{hz_tag}量化评分居前"

    def _slim_on_exchange(x: dict, hz: str, passed: bool, gap_note: str = "") -> dict:
        sc_key = f"{hz}_buy_score"
        gr_key = f"{hz}_buy_grade"
        fc = x.get("feeder_c") or {}
        bc = fc.get("best_c") or select_best_feeder_c(fc, min_scale_yi=1.0)
        return {
            "code": x["code"],
            "name": x["name"],
            "group": x["group"],
            "tracked_index": x.get("index", ""),
            "horizon": hz,
            "passed": passed,
            "gap_note": gap_note,
            "price": x.get("today_price") or x.get("close"),
            "change_pct": x.get("today_change_pct"),
            "ma20": x.get("ma20"),
            "ma60": x.get("ma60"),
            "chandelier_3": x.get("chandelier_3"),
            "turnover_yi": x.get("turnover_yi"),
            "buy_score": x.get(sc_key),
            "buy_grade": x.get(gr_key),
            "tech4d_score": x.get("tech4d_score"),
            "rrg_quad": x.get("rrg_quad"),
            "pos250_pct": x.get("pos250_pct"),
            "crowd_pct": x.get("crowd_pct"),
            "valuation_label": (x.get("valuation") or {}).get("eva_label"),
            "share_flow_tag": (x.get("group_share_flow") or {}).get("flow_tag") or (x.get("share_flow") or {}).get("flow_tag"),
            "one_liner": _make_one_liner(x, hz),
            "best_feeder_c": bc,
            "origin_feeder_c": fc if fc else None,
        }

    # Short-term (20d) qualified vs runners-up (v4.3: true-leader + ice-reversal pioneer exemption + Top-10 constituent overlap dedup)
    top_cand_codes = [x["code"] for x in tech4d_leaders[:8]]
    cand_holdings_map = get_holdings_weights_map(top_cand_codes, allow_network=True) if top_cand_codes else {}

    short_qual, short_run = [], []
    short_qual_codes = []
    for x in tech4d_leaders:
        px_v = float(x.get("today_price") or x.get("close") or 0)
        m20_v = float(x.get("ma20") or 0)
        m60_v = float(x.get("ma60") or 0)
        val_v = x.get("valuation") or {}
        pe_v = val_v.get("pe_pct")
        p250_v = x.get("pos250_pct")
        cr_v = x.get("crowd_pct")
        vh_v = x.get("vol_health")
        t4_v = float(x.get("tech4d_score") or 0)
        sf_t = str((x.get("share_flow") or {}).get("flow_tag") or "")
        gsf_t = str((x.get("group_share_flow") or {}).get("flow_tag") or "")
        no_dist_or_exit = ("派发" not in sf_t) and ("派发" not in gsf_t) and ("撤离" not in sf_t) and ("撤离" not in gsf_t)
        true_leader = (
            x.get("rrg_quad") == "领涨期"
            and str(val_v.get("eva_label") or "") != "偏高"
            and (pe_v is None or float(pe_v) < 80.0)
            and m20_v > 0 and px_v >= m20_v
            and (m60_v <= 0 or px_v >= m60_v)
            and (cr_v is None or float(cr_v) <= 60.0)
            and no_dist_or_exit
        )
        reversal_pioneer = (
            x.get("rrg_quad") in ("领涨期", "改善期")
            and str(val_v.get("eva_label") or "") != "偏高"
            and (pe_v is None or float(pe_v) < 60.0)
            and (p250_v is not None and float(p250_v) <= 45.0)
            and m20_v > 0 and px_v >= m20_v
            and t4_v >= 85.0
            and (vh_v is not None and float(vh_v) >= 1.15)
            and (cr_v is None or float(cr_v) <= 70.0)
            and no_dist_or_exit
            and not (x.get("live_flow_flag") and "背离" in str(x.get("live_flow_flag")))
        )
        eff_floor = (60.0 if reversal_pioneer else (65.0 if true_leader else short_floor)) if is_bear_gate else short_floor
        sc_v = float(x.get("short_buy_score") or 0)
        if sc_v >= eff_floor:
            # Check Top-10 constituent overlap against already selected qualified picks
            ov_hit = None
            w_cur = cand_holdings_map.get(x["code"])
            for qc in short_qual_codes:
                ov_info = compute_holdings_overlap(w_cur, cand_holdings_map.get(qc))
                if ov_info["overlap_pct"] > 15.0 or ov_info["shared_count"] >= 4:
                    ov_hit = (qc, ov_info["overlap_pct"], ov_info["shared_count"])
                    break
            if ov_hit is not None:
                if len(short_run) < 3:
                    short_run.append(_slim_on_exchange(x, "short", False, f"与首选{ov_hit[0]}重仓重叠{ov_hit[1]:.1f}%({ov_hit[2]}只)·去重顺延"))
            elif len(short_qual) < 3:
                short_qual.append(_slim_on_exchange(x, "short", True))
                short_qual_codes.append(x["code"])
        elif len(short_run) < 3:
            need_what = f"差{eff_floor - sc_v:.1f}分过门禁"
            if x.get("live_flow_flag") and "背离" in str(x.get("live_flow_flag")):
                need_what += f"（{x['live_flow_flag']}）"
            elif m60_v > 0 and px_v < m60_v:
                need_what += f"（待站稳MA60 {m60_v:.3f}）"
            short_run.append(_slim_on_exchange(x, "short", False, need_what))

    # Old 120d ETF long-term retired here (handled by dedicated 102-stock Major Cycle Engine); mid-term removed
    long_qual, long_run = [], []

    # Build deduplicated Task-1 combined top on-exchange list (short-only qualified + top right-side runners-up)
    combined_map: dict[str, dict] = {}
    def _merge_cand(item: dict, tag: str, is_pass: bool):
        c = item["code"]
        if c not in combined_map:
            combined_map[c] = {
                **item,
                "AnyPassed": is_pass,
                "horizon_tags": [tag],
            }
        else:
            if tag not in combined_map[c]["horizon_tags"]:
                combined_map[c]["horizon_tags"].append(tag)
            if is_pass:
                combined_map[c]["AnyPassed"] = True
                combined_map[c]["passed"] = True

    for it in short_qual:
        _merge_cand(it, f"短线20日过线({it['buy_score']}分)", True)
    for it in short_run[:3]:
        _merge_cand(it, f"短线头号候补({it['buy_score']}分·{it['gap_note']})", False)

    combined_top = list(combined_map.values())[:6]

    # Task 2: Derive Off-Exchange Feeder C from Task 1 picks, explicitly separating solid (>=1.0亿) vs small shells (<1.0亿)
    solid_off_exchange = []
    small_shell_off_exchange = []
    for it in combined_top:
        bc = it.get("best_feeder_c")
        entry_row = {
            "etf_code": it["code"],
            "etf_name": it["name"],
            "group": it["group"],
            "on_exchange_status": "✅ 场内正式过线" if it["AnyPassed"] else "⏳ 场内右侧候补",
            "horizon_summary": " + ".join(it["horizon_tags"]),
            "etf_price": it["price"],
            "etf_change_pct": it["change_pct"],
            "etf_ma20": it["ma20"],
            "etf_ma60": it["ma60"],
            "etf_turnover_yi": it["turnover_yi"],
            "one_liner": it["one_liner"],
            "best_feeder_c": bc,
            "origin_feeder_c": it.get("origin_feeder_c"),
        }
        sc_yi = (bc or {}).get("scale_yi")
        if bc and (sc_yi is None or float(sc_yi) >= 1.0):
            solid_off_exchange.append(entry_row)
        else:
            small_shell_off_exchange.append(entry_row)

    dual_task_plan = {
        "as_of_day": review_day,
        "market_gate": {
            "gear": c_gear,
            "gear_label": c_gear_label,
            "hs300_close": round(float(market.get("close") or 0), 3),
            "hs300_ma60": round(float(market.get("ma60") or 0), 3),
            "hs300_above_ma60": market_up,
            "breadth_ma20_pct": b20_val,
            "max_slots": c_max_slots,
            "total_slots": 4,
            "max_position_pct": c_max_pct,
            "on_exchange_rule": "场内 ETF：确认现价守在 MA20 防守生命线之上，弱市总仓位不超过 50%（分批建仓）；连续 2 日收盘破 MA20 且斜率转负退出。",
            "off_exchange_rule": "场外联接 C：交易日 14:45 - 14:55 核验母 ETF 守住 MA20 再下单（按 15:00 收盘净值确认）；默认剔除 <1 亿小规模壳子，满 7 自然日免 1.5% 惩罚赎回费，优先六大厂同公司零空窗转换。",
        },
        "task1_on_exchange": {
            "summary_count": len([x for x in combined_top if x["AnyPassed"]]),
            "combined_top": combined_top,
            "by_horizon": {
                "short": {"label": "短线 (20日轮动)", "floor": short_floor, "qualified": short_qual, "runners_up": short_run},
            },
        },
        "task2_off_exchange": {
            "default_min_scale_yi": 1.0,
            "solid_mappings": solid_off_exchange,
            "small_shell_warnings": small_shell_off_exchange,
            "core_managers": ["华夏", "国泰", "广发", "华宝", "易方达", "富国"],
        },
    }

    breadth = mh_data.get("breadth") or {}
    dual_switch_on = bool(market_up or (breadth.get("ma20_pct", 0) >= 50.0))

    # Build official exchange creation/redemption radar (broad + top industry created/redeemed + contrarian buys)
    with_sf = [x for x in enriched if x.get("share_flow") and x["share_flow"].get("net_5d_cny_yi") is not None]
    def _slim_sf(x):
        sf = x["share_flow"]
        return {
            "code": x["code"], "name": x["name"], "group": x["group"],
            "exchange": sf.get("exchange"), "shares_yi": sf.get("shares_yi"),
            "chg_1d_pct": sf.get("chg_1d_pct"), "chg_5d_pct": sf.get("chg_5d_pct"), "chg_20d_pct": sf.get("chg_20d_pct"),
            "net_5d_cny_yi": sf.get("net_5d_cny_yi"), "net_20d_cny_yi": sf.get("net_20d_cny_yi"),
            "ret20_pct": x.get("ret20_pct"), "pos250_pct": x.get("pos250_pct"),
            "flow_tag": sf.get("flow_tag"), "eva_label": (x.get("valuation") or {}).get("eva_label"),
        }
    top_created_5d = [_slim_sf(x) for x in sorted(with_sf, key=lambda r: -(r["share_flow"]["net_5d_cny_yi"] or 0))[:8]]
    top_redeemed_5d = [_slim_sf(x) for x in sorted(with_sf, key=lambda r: (r["share_flow"]["net_5d_cny_yi"] or 0))[:8]]
    contrarian_pool = [
        x for x in enriched
        if x.get("share_flow") and x["share_flow"].get("flow_tag") == "机构越跌越买"
    ]
    contrarian_pool.sort(key=lambda r: -(r["share_flow"].get("net_20d_cny_yi") or 0))
    contrarian_buys = [_slim_sf(x) for x in contrarian_pool[:8]]

    broad_shares = []
    for bcode, bname in [("510300", "沪深300ETF"), ("510500", "中证500ETF"), ("588000", "科创50ETF"), ("159915", "创业板ETF")]:
        sf = ex_items.get(bcode)
        if sf:
            broad_shares.append({"code": bcode, "name": bname, **sf})

    exchange_share_radar = {
        "ok": bool(ex_shares.get("ok")),
        "source": ex_shares.get("source", "上交所 + 深交所官方每日 ETF 份额"),
        "stat_date": ex_shares.get("day") or review_day,
        "sse_count": ex_shares.get("sse_count", 0),
        "szse_count": ex_shares.get("szse_count", 0),
        "broad_shares": broad_shares,
        "broad_net_5d_cny_yi": round(sum((x.get("net_5d_cny_yi") or 0) for x in broad_shares), 2),
        "broad_net_20d_cny_yi": round(sum((x.get("net_20d_cny_yi") or 0) for x in broad_shares), 2),
        "top_created_5d": top_created_5d,
        "top_redeemed_5d": top_redeemed_5d,
        "contrarian_buys": contrarian_buys,
    }

    return {
        "ok": True,
        "review_day": review_day,
        "review_path": review_path,
        "is_partial": is_partial,
        "live_session_matched": live_session_matched,
        "market": {
            "close": round(float(market.get("close") or 0), 3),
            "ma60": round(float(market.get("ma60") or 0), 3),
            "up": market_up,
            "bench_ret60_pct": mh_data.get("bench_ret60_pct"),
            "bench_ret120_pct": mh_data.get("bench_ret120_pct"),
            "breadth": breadth,
            "dual_switch_on": dual_switch_on,
        },
        "universe_reps": len(reps),
        "strict_verdict": strict_verdict,
        "strict_picks": strict_picks,
        "trend_high_winrate": (trend_high_winrate or [])[:12],
        "today_winrate_leaders": (today_winrate_leaders or [])[:16],
        "long_term_leaders": [],
        "all_horizon_matrix": [
            {
                "code": x.get("code"),
                "name": x.get("name"),
                "group": x.get("group"),
                "today_price": x.get("today_price"),
                "close": x.get("close"),
                "ma20": x.get("ma20"),
                "ma60": x.get("ma60"),
                "ma120": x.get("ma120"),
                "feeder_c": x.get("feeder_c"),
            }
            for x in (all_horizon_matrix or [])
        ],
        "tech4d_leaders": (tech4d_leaders or [])[:22],
        "off_exchange_c_plan": off_exchange_c_plan,
        "dual_task_plan": None,
        "exchange_share_radar": exchange_share_radar,
        "methodology": "三层共振口径（经 2020–2026 七年牛熊及 4 份阶梯滚仓压力测试验证，双边扣 10bp）：① 深度四维技术面(Clenow斜率×R² + RRG象限 + 量价健康度 + 拥挤度熔断) ② 指数PE/PB估值分位与股息率 ③ 上交所+深交所官方每日ETF份额净申赎(一级市场真金白银流向)。",
    }


def analyze_etf(full_code: str, name: str, style: str, mapped_sectors: list[str], live: dict | None, bars: list[dict], bar_source: str, bench_ret20: float | None, flow_map: dict, is_intraday: bool) -> dict:
    merged = list(bars)
    today_d = datetime.now(TZ_SH).strftime("%Y-%m-%d")
    if live and live.get("price", 0) > 0:
        qt = str(live.get("quote_time", ""))
        live_date = f"{qt[:4]}-{qt[4:6]}-{qt[6:8]}" if len(qt) >= 8 else today_d
        live_bar = {
            "date": live_date,
            "open": live["open"] if live["open"] > 0 else live["price"],
            "close": live["price"],
            "high": live["high"] if live["high"] > 0 else live["price"],
            "low": live["low"] if live["low"] > 0 else live["price"],
            "volume_lots": live["volume_lots"],
        }
        if merged and merged[-1]["date"] == live_date:
            merged[-1] = live_bar
        elif not merged or live_date > merged[-1]["date"]:
            merged.append(live_bar)

    if len(merged) < 62:
        return {"code": full_code, "name": name, "style": style, "ok": False, "error": f"有效日线仅 {len(merged)} 条（需 >=62）"}

    recent = merged[-62:]
    closes = [b["close"] for b in recent]
    last = recent[-1]
    c = last["close"]
    ma5 = mean(closes[-5:])
    ma20 = mean(closes[-20:])
    ma20_prev1 = mean(closes[-21:-1])
    ma20_prev2 = mean(closes[-22:-2])
    ma60 = mean(closes[-60:])
    ma20_prev5 = mean(closes[-25:-5])
    ma20_prev6 = mean(closes[-26:-6])
    ma20_slope5 = (ma20 / ma20_prev5 - 1) * 100
    ma20_prev1_slope5 = (ma20_prev1 / ma20_prev6 - 1) * 100

    if is_intraday:
        closed_1, closed_ma_1 = closes[-2], ma20_prev1
        closed_2, closed_ma_2 = closes[-3], ma20_prev2
        closed_slope_down = ma20_prev1 < ma20_prev6 - 1e-10
        confirmed_exit = (closed_1 < closed_ma_1 - 1e-10) and (closed_2 < closed_ma_2 - 1e-10) and closed_slope_down
        intraday_breach = (closed_1 < closed_ma_1 - 1e-10) and (c < ma20 - 1e-10) and (ma20 < ma20_prev5 - 1e-10)
    else:
        confirmed_exit = (c < ma20 - 1e-10) and (closes[-2] < ma20_prev1 - 1e-10) and (ma20 < ma20_prev5 - 1e-10)
        intraday_breach = False

    if confirmed_exit:
        exit_watch_status = "触发提前退出"
        exit_watch_reason = "已连续2个收盘日低于MA20且MA20 5日斜率转负，符合破MA20提前防守退出条件"
    elif intraday_breach:
        exit_watch_status = "盘中破位预警"
        exit_watch_reason = "前1收盘已破MA20且当前盘中仍低于MA20、MA20走弱，若收盘不收回则触发退出"
    elif c < ma20 - 1e-10:
        exit_watch_status = "首日低于MA20"
        exit_watch_reason = "当前低于MA20（未满连续2日或MA20尚未转弱），继续观察"
    else:
        exit_watch_status = "均线支撑正常"
        exit_watch_reason = "收盘/现价位于MA20之上，未触发破MA20退出"

    ret5 = (c / closes[-6] - 1) * 100
    ret20 = (c / closes[-21] - 1) * 100
    ret60 = (c / closes[0] - 1) * 100
    ma20_bias = (c / ma20 - 1) * 100
    ma60_bias = (c / ma60 - 1) * 100
    dd60 = (c / max(closes[-60:]) - 1) * 100
    prior20 = recent[-21:-1]
    hi20 = max(b["high"] for b in prior20)
    lo20 = min(b["low"] for b in prior20)
    pos20 = ((c - lo20) / (hi20 - lo20) * 100) if hi20 > lo20 else 50.0
    vols = [b["volume_lots"] for b in prior20]
    avg_vol20 = mean(vols) if vols else 0
    vol_ratio = (last["volume_lots"] / avg_vol20) if avg_vol20 > 0 else None

    if c > ma20 > ma60:
        structure = "多头排列"
    elif c < ma20 < ma60:
        structure = "空头排列"
    elif c > ma20 and ma20 <= ma60:
        structure = "站上MA20修复"
    elif c <= ma20 and c > ma60:
        structure = "回踩MA60支撑"
    else:
        structure = "均线黏合震荡"

    sector_flows = [flow_map[s] for s in mapped_sectors if s in flow_map]
    main_net = round(sum(f["main_net_yi"] for f in sector_flows if f.get("main_net_yi") is not None), 2) if sector_flows else None
    net_5d = round(sum(f["net_5d_yi"] for f in sector_flows if f.get("net_5d_yi") is not None), 2) if sector_flows else None
    rel20 = (ret20 - bench_ret20) if bench_ret20 is not None else None

    if structure == "多头排列":
        if main_net is not None and main_net < -3.0:
            regime = "多头兑现回踩（关注MA20支撑）"
        else:
            regime = "右侧多头延续（回测不限乖离）"
    elif structure == "空头排列":
        if main_net is not None and main_net >= 15.0 and (live and live.get("change_pct", 0) >= 2.0):
            regime = "超跌主力回流反抽（待站稳MA20）"
        else:
            regime = "空头弱势寻底"
    elif structure == "站上MA20修复":
        regime = "底部突破MA20观察"
    else:
        regime = "震荡分化观察"

    return {
        "code": full_code,
        "name": name,
        "style": style,
        "ok": True,
        "bar_source": bar_source,
        "date": last["date"],
        "is_intraday": is_intraday,
        "close": round(c, 3),
        "change_pct": round(live["change_pct"], 2) if live else round((c / closes[-2] - 1) * 100, 2),
        "turnover_yi": round(live["turnover_cny"] / 1e8, 2) if live else None,
        "ma5": round(ma5, 3),
        "ma20": round(ma20, 3),
        "ma60": round(ma60, 3),
        "ma20_slope5_pct": round(ma20_slope5, 2),
        "ma20_prev1_slope5_pct": round(ma20_prev1_slope5, 2),
        "ma20_bias_pct": round(ma20_bias, 2),
        "ma60_bias_pct": round(ma60_bias, 2),
        "ret5_pct": round(ret5, 2),
        "ret20_pct": round(ret20, 2),
        "ret60_pct": round(ret60, 2),
        "rel20_vs_300_pp": round(rel20, 2) if rel20 is not None else None,
        "drawdown60_pct": round(dd60, 2),
        "pos20_pct": round(pos20, 1),
        "volume_ratio_20": round(vol_ratio, 2) if vol_ratio is not None else None,
        "structure": structure,
        "sector_flow_names": [f["name"] for f in sector_flows],
        "sector_main_net_yi": main_net,
        "sector_5d_net_yi": net_5d,
        "regime": regime,
        "exit_watch_signal": bool(confirmed_exit),
        "exit_watch_intraday": bool(intraday_breach),
        "exit_watch_status": exit_watch_status,
        "exit_watch_reason": exit_watch_reason,
    }


def _load_single_portfolio(ledger_path: Path, is_intraday: bool, live_cache: dict[str, dict] | None = None) -> dict | None:
    if not ledger_path.is_file():
        return None
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        codes = [ledger["benchmark"]["full_code"]]
        codes += [p["full_code"] for p in ledger.get("positions", [])]
        codes += [s["full_code"] for s in ledger.get("shadow_watch", [])]
        if live_cache is not None:
            missing = [c for c in codes if c not in live_cache]
            if missing:
                live_cache.update(fetch_live_quotes(missing))
            live = live_cache
        else:
            live = fetch_live_quotes(codes)
        now_sh = datetime.now(TZ_SH)

        bench = ledger["benchmark"]
        blv = live.get(bench["full_code"])
        bench_price = blv["price"] if blv and blv.get("price", 0) > 0 else bench["entry_price"]
        qt = str((blv or {}).get("quote_time") or "")
        qdate = f"{qt[:4]}-{qt[4:6]}-{qt[6:8]}" if len(qt) >= 8 else now_sh.strftime("%Y-%m-%d")
        bench_ret = round((bench_price / bench["entry_price"] - 1.0) * 100.0, 2)

        mv_total = 0.0
        pos_out = []
        price_map = {}
        for p in ledger.get("positions", []):
            if p.get("status", "open") != "open":
                continue
            lv = live.get(p["full_code"])
            px = lv["price"] if lv and lv.get("price", 0) > 0 else p["entry_price"]
            price_map[p["code"]] = round(px, 3)
            mv = round(px * p["shares"], 2)
            mv_total += mv
            pnl = round(mv - p["total_outlay"], 2)
            ret = round((mv / p["total_outlay"] - 1.0) * 100.0, 2)
            pos_out.append({
                "code": p["code"],
                "name": p["name"],
                "group": p.get("group", ""),
                "role": p.get("role", ""),
                "entry_date": p.get("entry_date", ledger.get("entry_date")),
                "shares": p["shares"],
                "entry_price": p["entry_price"],
                "peak_price": round(max(float(p.get("peak_price") or p["entry_price"]), px), 3),
                "current_price": round(px, 3),
                "today_change_pct": round(lv["change_pct"], 2) if lv else 0.0,
                "cost_outlay": p["total_outlay"],
                "market_value": mv,
                "pnl": pnl,
                "return_pct": ret,
                "buy_score": p.get("buy_score"),
                "buy_grade": p.get("buy_grade"),
                "score_source": p.get("score_source"),
            })

        shadow_out = []
        for s in ledger.get("shadow_watch", []):
            lv = live.get(s["full_code"])
            px = lv["price"] if lv and lv.get("price", 0) > 0 else s["entry_price"]
            price_map[s["code"]] = round(px, 3)
            shadow_out.append({
                "code": s["code"],
                "name": s["name"],
                "entry_price": s["entry_price"],
                "current_price": round(px, 3),
                "today_change_pct": round(lv["change_pct"], 2) if lv else 0.0,
                "return_pct": round((px / s["entry_price"] - 1.0) * 100.0, 2),
                "reason": s.get("reason", ""),
            })

        cash = float(ledger.get("cash", 0.0))
        contributed = float(ledger.get("total_contributed") or ledger.get("initial_capital", 10000.0))
        total_equity = round(cash + mv_total, 2)
        total_pnl = round(total_equity - contributed, 2)
        total_ret = round((total_equity / contributed - 1.0) * 100.0, 2) if contributed > 0 else 0.0
        excess = round(total_ret - bench_ret, 2)

        history = list(ledger.get("nav_history") or [])
        holding_days = 0
        if qdate > ledger.get("entry_date", qdate):
            holding_days = len([r for r in history if r["date"] > ledger["entry_date"] and r["date"] < qdate]) + 1

        snap = {
            "date": qdate,
            "updated_at": now_sh.isoformat(timespec="seconds"),
            "holding_days": holding_days,
            "total_contributed": contributed,
            "funded_days": int(ledger.get("funded_days", 1)),
            "cash": cash,
            "market_value": round(mv_total, 2),
            "total_equity": total_equity,
            "return_pct": total_ret,
            "bench_price": round(bench_price, 3),
            "bench_return_pct": bench_ret,
            "excess_pct": excess,
            "prices": price_map,
        }
        if history and history[-1]["date"] == qdate:
            history[-1] = snap
        elif not history or qdate > history[-1]["date"]:
            history.append(snap)
        ledger["nav_history"] = history
        try:
            ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

        # Compute live portfolio-level industry concentration & peak return for L2 Sell System card
        ind_mv = {}
        for p_item in pos_out:
            g = p_item.get("group") or "其他"
            ind_mv[g] = ind_mv.get(g, 0.0) + p_item["market_value"]
        top_ind_name, top_ind_pct = ("—", 0.0)
        if mv_total > 0 and ind_mv:
            top_ind_name, top_v = max(ind_mv.items(), key=lambda kv: kv[1])
            top_ind_pct = round(top_v / mv_total * 100.0, 1)
        rs_port = ledger.get("portfolio_risk_state") or {}
        peak_ret = max(float(rs_port.get("peak_return_pct", total_ret)), total_ret)
        pullback_peak = round(total_ret - peak_ret, 2)

        # Cross-date daily buy score comparison (by entry date & by S/A/B/C grade bucket)
        by_date_map = {}
        grade_buckets = {"S": [], "A": [], "B": [], "C": []}
        for p_item in pos_out:
            dt = p_item.get("entry_date") or ledger.get("entry_date") or "未知"
            ent = by_date_map.setdefault(dt, {"date": dt, "count": 0, "scores": [], "rets": [], "wins": 0, "picks": []})
            ent["count"] += 1
            ent["rets"].append(float(p_item["return_pct"]))
            ent["wins"] += (1 if float(p_item["return_pct"]) > 0 else 0)
            bs = p_item.get("buy_score")
            bg = p_item.get("buy_grade")
            tag_s = f"{bs}/{bg}" if bs is not None else "未评"
            ent["picks"].append(f"{p_item['name'][:5]}({tag_s})")
            if bs is not None:
                ent["scores"].append(float(bs))
                if bg in grade_buckets:
                    grade_buckets[bg].append(float(p_item["return_pct"]))
        score_by_date = []
        for dt in sorted(by_date_map.keys(), reverse=True):
            e = by_date_map[dt]
            avg_s = round(sum(e["scores"]) / len(e["scores"]), 1) if e["scores"] else None
            avg_r = round(sum(e["rets"]) / len(e["rets"]), 2) if e["rets"] else 0.0
            g_lbl = ("S" if avg_s >= 85 else "A" if avg_s >= 75 else "B" if avg_s >= 65 else "C") if avg_s is not None else "—"
            score_by_date.append({
                "date": dt, "count": e["count"], "avg_buy_score": avg_s, "buy_grade": g_lbl,
                "avg_return_pct": avg_r, "wins": e["wins"],
                "win_rate_pct": round(e["wins"] / e["count"] * 100.0, 1) if e["count"] else 0.0,
                "picks": e["picks"],
            })
        score_by_grade = []
        for g_k in ("S", "A", "B", "C"):
            rs = grade_buckets[g_k]
            if rs:
                w = sum(1 for r in rs if r > 0)
                score_by_grade.append({
                    "grade": g_k, "count": len(rs), "wins": w,
                    "win_rate_pct": round(w / len(rs) * 100.0, 1),
                    "avg_return_pct": round(sum(rs) / len(rs), 2),
                })

        return {
            "ok": True,
            "horizon": ledger.get("horizon", "short"),
            "name": ledger.get("name", "观察模拟舱"),
            "note": ledger.get("note", ""),
            "funding_mode": ledger.get("funding_mode", "fixed"),
            "daily_budget": float(ledger.get("daily_budget", 10000.0)),
            "total_contributed": contributed,
            "funded_days": int(ledger.get("funded_days", 1)),
            "fee_rule": ledger.get("fee_rule", ""),
            "tranche_plan": ledger.get("tranche_plan"),
            "sell_rules": ledger.get("sell_rules") or [],
            "score_comparison": {"by_date": score_by_date, "by_grade": score_by_grade},
            "portfolio_sell_monitor": {
                "peak_return_pct": peak_ret,
                "pullback_from_peak_pct": pullback_peak,
                "top_industry": top_ind_name,
                "top_industry_weight_pct": top_ind_pct,
                "open_lots": len(pos_out),
                "system_bear": bool(rs_port.get("layer1_system_bear", False)),
            },
            "closed_positions": (ledger.get("closed_positions") or [])[-20:],
            "realized_stats": ledger.get("realized_stats") or {"count": 0, "wins": 0, "win_rate_pct": None, "realized_pnl": 0.0},
            "entry_date": ledger.get("entry_date"),
            "created_at": ledger.get("created_at"),
            "updated_at": snap["updated_at"],
            "holding_days": holding_days,
            "planned_hold_trading_days": ledger.get("planned_hold_trading_days", 20),
            "initial_capital": contributed,
            "cash": cash,
            "market_value": round(mv_total, 2),
            "position_pct": round((mv_total / total_equity) * 100.0, 1) if total_equity > 0 else 0.0,
            "total_equity": total_equity,
            "total_pnl": total_pnl,
            "return_pct": total_ret,
            "benchmark": {
                "code": bench["code"],
                "name": bench["name"],
                "entry_price": bench["entry_price"],
                "current_price": round(bench_price, 3),
                "return_pct": bench_ret,
            },
            "excess_pct": excess,
            "positions": pos_out,
            "shadow_watch": shadow_out,
            "nav_history": history[-60:],
            "ledger_path": str(ledger_path),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def load_three_portfolios(is_intraday: bool) -> dict:
    """Load active short-term ETF paper portfolio."""
    paths = {
        "short": PROJECT_ROOT / "data" / "short_ledger.json",
    }
    live_cache: dict[str, dict] = {}
    all_codes = []
    for p in paths.values():
        if p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                all_codes.append(d["benchmark"]["full_code"])
                all_codes += [x["full_code"] for x in d.get("positions", [])]
                all_codes += [x["full_code"] for x in d.get("shadow_watch", [])]
            except Exception:
                pass
    if all_codes:
        try:
            live_cache = fetch_live_quotes(all_codes)
        except Exception:
            live_cache = {}
    return {k: _load_single_portfolio(p, is_intraday, live_cache) for k, p in paths.items()}


def load_paper_portfolio(is_intraday: bool) -> dict | None:
    return load_three_portfolios(is_intraday).get("short")


def load_tranched_portfolio() -> dict | None:
    """Optional 4-tranche paper portfolio snapshot (disabled in standalone build)."""
    return None


def _real_feeder_ledger_path() -> Path:
    return PROJECT_ROOT / ".cache" / "unused_real_feeder_ledger.json"


def load_real_feeder_portfolio(
    is_intraday: bool,
    radar: dict | None,
    bars_map: dict[str, tuple[list[dict], str]],
    live_map: dict[str, dict],
    flow_by_name: dict | None,
    now_sh: datetime | None = None,
    ledger_path: Path | None = None,
    allow_network: bool = True,
) -> dict | None:
    """Load user's real-money off-exchange feeder C holdings anchored at exact purchase dates,
    combining official Eastmoney unit NAVs, today's parent-ETF lookthrough estimate, 25d trend curve,
    7-day 0-fee redemption countdown, 3-light health check, and 4-tier exit lines.
    """
    lp = ledger_path or _real_feeder_ledger_path()
    if not lp.is_file():
        return None
    try:
        ledger = json.loads(lp.read_text(encoding="utf-8"))
        open_pos = [p for p in (ledger.get("positions") or []) if p.get("status", "open") == "open"]
        now_dt = now_sh or datetime.now(TZ_SH)
        today_str = now_dt.strftime("%Y-%m-%d")
        today_date = now_dt.date()

        # Lookup radar profiles for parent ETFs
        radar_map: dict[str, dict] = {}
        rad = radar or {}
        for lst_k in ("tech4d_leaders", "all_horizon_matrix", "today_winrate_leaders", "trend_high_winrate", "long_term_leaders"):
            for it in (rad.get(lst_k) or []):
                if it.get("code") and it["code"] not in radar_map:
                    radar_map[it["code"]] = it

        fund_codes = [str(p["fund_code"]) for p in open_pos if p.get("fund_code")]
        etf_codes = [str(p["etf_code"]) for p in open_pos if p.get("etf_code")]

        nav_map: dict[str, dict] = {}
        if fund_codes:
            if allow_network and len(fund_codes) > 1:
                with ThreadPoolExecutor(max_workers=min(4, len(fund_codes))) as pool:
                    nav_map = dict(pool.map(lambda fc: (fc, fetch_feeder_nav_history(fc, limit=40, allow_network=True)), fund_codes))
            else:
                nav_map = {fc: fetch_feeder_nav_history(fc, limit=40, allow_network=allow_network) for fc in fund_codes}

        weights_map = get_holdings_weights_map(etf_codes, allow_network=allow_network) if etf_codes else {}

        enriched_positions = []
        for pos in open_pos:
            fcode = str(pos["fund_code"])
            ecode = str(pos["etf_code"])
            efull = str(pos.get("etf_full_code") or (("sh" if ecode.startswith("5") else "sz") + ecode))
            order_d = str(pos["order_date"])
            confirm_d = str(pos.get("confirm_date") or order_d)
            free_d = str(pos.get("free_redeem_date") or "")
            free_days_req = int(pos.get("free_redemption_days") or 7)
            sales_fee = float(pos.get("sales_fee_pct") or 0.20)
            eq_ratio = float(pos.get("equity_ratio") or 0.95)

            # Merge historical ETF bars + live bar
            raw_bars, bar_src = bars_map.get(efull, ([], "unavailable"))
            merged_bars = [dict(b) for b in (raw_bars or [])]
            lv = live_map.get(efull)
            if lv and lv.get("price", 0) > 0:
                qt = str(lv.get("quote_time") or "")
                lv_date = f"{qt[:4]}-{qt[4:6]}-{qt[6:8]}" if len(qt) >= 8 else today_str
                lv_bar = {
                    "date": lv_date,
                    "open": lv["open"] if lv.get("open", 0) > 0 else lv["price"],
                    "close": lv["price"],
                    "high": lv["high"] if lv.get("high", 0) > 0 else lv["price"],
                    "low": lv["low"] if lv.get("low", 0) > 0 else lv["price"],
                    "volume_lots": lv.get("volume_lots", 0),
                }
                if merged_bars and merged_bars[-1]["date"] == lv_date:
                    merged_bars[-1] = lv_bar
                elif not merged_bars or lv_date > merged_bars[-1]["date"]:
                    merged_bars.append(lv_bar)

            # Compute rolling MA5 / MA20 / MA60 across merged_bars
            closes_all = [float(b["close"]) for b in merged_bars]
            for idx_b, b in enumerate(merged_bars):
                b["ma5"] = round(sum(closes_all[idx_b - 4 : idx_b + 1]) / 5.0, 4) if idx_b >= 4 else None
                b["ma20"] = round(sum(closes_all[idx_b - 19 : idx_b + 1]) / 20.0, 4) if idx_b >= 19 else None
                b["ma60"] = round(sum(closes_all[idx_b - 59 : idx_b + 1]) / 60.0, 4) if idx_b >= 59 else None
                b["chg_pct"] = round((closes_all[idx_b] / closes_all[idx_b - 1] - 1.0) * 100.0, 2) if idx_b >= 1 and closes_all[idx_b - 1] > 0 else 0.0

            bar_by_date = {b["date"]: b for b in merged_bars}
            last_bar = merged_bars[-1] if merged_bars else {}
            cur_etf_px = round(float(last_bar.get("close") or 0.0), 3) if last_bar else None
            cur_etf_date = str(last_bar.get("date") or today_str)
            cur_ma5 = round(float(last_bar["ma5"]), 3) if last_bar.get("ma5") else None
            cur_ma20 = round(float(last_bar["ma20"]), 3) if last_bar.get("ma20") else None
            cur_ma60 = round(float(last_bar["ma60"]), 3) if last_bar.get("ma60") else None
            ma20_prev5 = merged_bars[-6]["ma20"] if len(merged_bars) >= 6 else None
            ma20_slope5 = round((last_bar["ma20"] / ma20_prev5 - 1.0) * 100.0, 2) if (last_bar.get("ma20") and ma20_prev5) else None

            # Official Eastmoney NAV lookup
            nav_info = nav_map.get(fcode) or {}
            nav_list = nav_info.get("nav_list") or []
            nav_by_date = {r["date"]: r for r in nav_list}
            fundgz = nav_info.get("fundgz")

            entry_nav_row = nav_by_date.get(order_d)
            if not entry_nav_row and nav_list:
                # Fallback to closest <= order_d only if exact holiday offset
                prior = [r for r in nav_list if r["date"] <= order_d]
                if prior and prior[-1]["date"] == order_d:
                    entry_nav_row = prior[-1]
            entry_nav = entry_nav_row["unit_nav"] if entry_nav_row else None
            entry_nav_pending = entry_nav is None

            entry_bar = bar_by_date.get(order_d)
            if not entry_bar and merged_bars:
                prior_b = [b for b in merged_bars if b["date"] <= order_d]
                entry_bar = prior_b[-1] if prior_b else merged_bars[0]
            entry_etf_close = round(float(entry_bar["close"]), 3) if entry_bar else None

            latest_nav_row = nav_list[-1] if nav_list else None
            latest_nav_date = latest_nav_row["date"] if latest_nav_row else None
            latest_official_nav = latest_nav_row["unit_nav"] if latest_nav_row else None
            latest_official_chg_pct = latest_nav_row.get("daily_chg_pct") if latest_nav_row else None

            official_ret_pct = (
                round((latest_official_nav / entry_nav - 1.0) * 100.0, 2)
                if (entry_nav and latest_official_nav)
                else None
            )

            # Today / unrevealed day real-time lookthrough estimation
            est_today_chg_pct = None
            est_current_nav = latest_official_nav
            has_unrevealed_session = bool(latest_nav_date and cur_etf_date > latest_nav_date and cur_etf_px)
            if has_unrevealed_session:
                base_bar = bar_by_date.get(latest_nav_date)
                if base_bar and float(base_bar["close"]) > 0:
                    etf_gap_pct = (cur_etf_px / float(base_bar["close"]) - 1.0) * 100.0
                    est_today_chg_pct = round(etf_gap_pct * eq_ratio - (sales_fee / 365.0), 2)
                    if latest_official_nav:
                        est_current_nav = round(latest_official_nav * (1.0 + est_today_chg_pct / 100.0), 4)
                elif fundgz and fundgz.get("est_nav") and str(fundgz.get("gz_time") or "").startswith(cur_etf_date):
                    est_current_nav = fundgz["est_nav"]
                    est_today_chg_pct = fundgz.get("est_chg_pct")
            elif latest_nav_date == cur_etf_date:
                est_today_chg_pct = latest_official_chg_pct
                est_current_nav = latest_official_nav

            if entry_nav and est_current_nav:
                est_total_ret_pct = round((est_current_nav / entry_nav - 1.0) * 100.0, 2)
            elif entry_etf_close and cur_etf_px:
                est_total_ret_pct = round(((cur_etf_px / entry_etf_close - 1.0) * eq_ratio) * 100.0, 2)
            else:
                est_total_ret_pct = None

            etf_since_entry_pct = (
                round((cur_etf_px / entry_etf_close - 1.0) * 100.0, 2)
                if (entry_etf_close and cur_etf_px)
                else None
            )

            # 7-day fee-free redemption countdown (confirmation date -> free_redeem_date)
            try:
                conf_dt = datetime.strptime(confirm_d, "%Y-%m-%d").date()
                free_dt = datetime.strptime(free_d, "%Y-%m-%d").date() if free_d else (conf_dt + timedelta(days=free_days_req))
            except Exception:
                conf_dt = today_date
                free_dt = today_date + timedelta(days=free_days_req)
            days_held_cal = max(0, (today_date - conf_dt).days)
            days_to_unlock = max(0, (free_dt - today_date).days)
            unlocked = today_date >= free_dt
            lock_progress_pct = 100.0 if unlocked else round(min(100.0, max(0.0, days_held_cal / float(free_days_req) * 100.0)), 1)
            lock_badge = (
                f"✅ 已满{free_days_req}天 · 0赎回费自由卖出"
                if unlocked
                else f"🔒 锁仓期已持 {days_held_cal}/{free_days_req} 自然日 · {free_dt.strftime('%m-%d')} 解锁0费（提前赎扣1.5%）"
            )

            # Build 25-trading-day trend curve with exact real purchase marker
            window_bars = merged_bars[-25:] if len(merged_bars) >= 25 else merged_bars
            trend_series = []
            entry_idx_in_window = None
            post_entry_high_etf = entry_etf_close
            for idx_w, b in enumerate(window_bars):
                dt_b = b["date"]
                nrow = nav_by_date.get(dt_b)
                is_ent = (dt_b == order_d)
                if is_ent:
                    entry_idx_in_window = idx_w
                if dt_b >= order_d and post_entry_high_etf is not None:
                    post_entry_high_etf = max(post_entry_high_etf, float(b["close"]))
                nav_val = nrow["unit_nav"] if nrow else (est_current_nav if (dt_b == cur_etf_date and has_unrevealed_session) else None)
                trend_series.append({
                    "date": dt_b,
                    "etf_close": round(float(b["close"]), 3),
                    "etf_chg_pct": b.get("chg_pct", 0.0),
                    "ma20": round(float(b["ma20"]), 3) if b.get("ma20") else None,
                    "ma60": round(float(b["ma60"]), 3) if b.get("ma60") else None,
                    "unit_nav": nav_val,
                    "nav_daily_chg_pct": nrow.get("daily_chg_pct") if nrow else (est_today_chg_pct if dt_b == cur_etf_date else None),
                    "nav_is_est": bool(nrow is None and nav_val is not None),
                    "rel_entry_etf_pct": round((float(b["close"]) / entry_etf_close - 1.0) * 100.0, 2) if entry_etf_close else None,
                    "is_entry": is_ent,
                })

            # Radar & 3-light metrics + 4-tier exit lines anchored to real entry
            r_it = radar_map.get(ecode) or {}
            val_obj = r_it.get("valuation") or {}
            sf_obj = r_it.get("share_flow") or {}
            gsf_obj = r_it.get("group_share_flow") or {}
            chan3 = r_it.get("chandelier_3")
            live_sec = summarize_group_live_flow(pos.get("group") or r_it.get("group") or "", flow_by_name)

            pe_pct = val_obj.get("pe_pct")
            pb_pct = val_obj.get("pb_pct")
            crowd_pct = r_it.get("crowd_pct")
            flow_tag = gsf_obj.get("flow_tag") or sf_obj.get("flow_tag") or "份额平稳"
            light_pe = "green" if (pe_pct is not None and float(pe_pct) < 60) else ("yellow" if (pe_pct is not None and float(pe_pct) < 80) else "red")
            light_crowd = "green" if (crowd_pct is not None and float(crowd_pct) < 80) else ("yellow" if (crowd_pct is not None and float(crowd_pct) < 88) else "red")
            light_inst = "red" if ("派发" in flow_tag or "撤离" in flow_tag) else ("green" if "加仓" in flow_tag or "越跌越买" in flow_tag else "yellow")

            # Consecutive days below MA20 check
            below_ma20_days = 0
            for b_rev in reversed(merged_bars):
                if b_rev.get("ma20") and float(b_rev["close"]) < float(b_rev["ma20"]):
                    below_ma20_days += 1
                else:
                    break
            exit_break_triggered = bool(below_ma20_days >= 2 and ma20_slope5 is not None and ma20_slope5 < 0)

            tp_half_etf_10 = round(entry_etf_close * (1.0 + 0.10 / eq_ratio), 3) if entry_etf_close else None
            tp_half_etf_12 = round(entry_etf_close * (1.0 + 0.12 / eq_ratio), 3) if entry_etf_close else None
            tp_half_nav_10 = round(entry_nav * 1.10, 4) if entry_nav else None

            amount_cny = float(pos["amount_cny"]) if pos.get("amount_cny") is not None else None
            est_pnl_cny = round(amount_cny * (est_total_ret_pct / 100.0), 2) if (amount_cny is not None and est_total_ret_pct is not None) else None

            enriched_positions.append({
                "id": pos.get("id") or f"real_{fcode}_{order_d}",
                "fund_code": fcode,
                "fund_name": pos.get("fund_name") or fcode,
                "short_name": pos.get("short_name") or pos.get("fund_name") or fcode,
                "manager": pos.get("manager") or "",
                "etf_code": ecode,
                "etf_full_code": efull,
                "etf_name": pos.get("etf_name") or r_it.get("name") or ecode,
                "group": pos.get("group") or r_it.get("group") or "",
                "tracked_index": pos.get("tracked_index") or r_it.get("index") or "",
                "order_date": order_d,
                "order_weekday": pos.get("order_weekday") or "",
                "order_cutoff": pos.get("order_cutoff") or "15:00前",
                "confirm_date": confirm_d,
                "free_redeem_date": free_dt.strftime("%Y-%m-%d"),
                "free_redemption_days": free_days_req,
                "sales_fee_pct": sales_fee,
                "equity_ratio": eq_ratio,
                "amount_cny": amount_cny,
                "est_pnl_cny": est_pnl_cny,
                "entry_thesis": pos.get("entry_thesis") or "",
                "entry_nav": entry_nav,
                "entry_nav_pending": entry_nav_pending,
                "entry_etf_close": entry_etf_close,
                "latest_nav_date": latest_nav_date,
                "latest_official_nav": latest_official_nav,
                "latest_official_chg_pct": latest_official_chg_pct,
                "official_return_pct": official_ret_pct,
                "has_unrevealed_session": has_unrevealed_session,
                "est_current_nav": est_current_nav,
                "est_today_chg_pct": est_today_chg_pct,
                "est_total_return_pct": est_total_ret_pct,
                "fundgz": fundgz,
                "etf_current_price": cur_etf_px,
                "etf_current_date": cur_etf_date,
                "etf_today_chg_pct": round(float(lv["change_pct"]), 2) if lv and lv.get("change_pct") is not None else (last_bar.get("chg_pct") if last_bar else None),
                "etf_since_entry_pct": etf_since_entry_pct,
                "post_entry_high_etf": round(float(post_entry_high_etf), 3) if post_entry_high_etf else None,
                "ma5": cur_ma5,
                "ma20": cur_ma20,
                "ma20_slope5_pct": ma20_slope5,
                "ma20_bias_pct": round((cur_etf_px / cur_ma20 - 1.0) * 100.0, 2) if (cur_etf_px and cur_ma20) else None,
                "ma60": cur_ma60,
                "ma60_bias_pct": round((cur_etf_px / cur_ma60 - 1.0) * 100.0, 2) if (cur_etf_px and cur_ma60) else None,
                "chandelier_3": chan3,
                "below_ma20_days": below_ma20_days,
                "exit_break_triggered": exit_break_triggered,
                "days_held_calendar": days_held_cal,
                "days_to_unlock": days_to_unlock,
                "unlocked": unlocked,
                "lock_progress_pct": lock_progress_pct,
                "lock_badge": lock_badge,
                "three_lights": {
                    "pe_light": light_pe,
                    "pe_pct": pe_pct,
                    "pb_pct": pb_pct,
                    "eva_label": val_obj.get("eva_label"),
                    "crowd_light": light_crowd,
                    "crowd_pct": crowd_pct,
                    "inst_light": light_inst,
                    "flow_tag": flow_tag,
                    "single_5d_net_yi": sf_obj.get("net_5d_cny_yi"),
                    "single_5d_chg_pct": sf_obj.get("chg_5d_pct"),
                    "group_5d_net_yi": gsf_obj.get("net_5d_cny_yi"),
                    "group_20d_net_yi": gsf_obj.get("net_20d_cny_yi"),
                    "group_20d_chg_pct": gsf_obj.get("chg_20d_pct"),
                },
                "tech_profile": {
                    "rrg_quad": r_it.get("rrg_quad"),
                    "rs_ratio": r_it.get("rs_ratio"),
                    "rs_mom": r_it.get("rs_mom"),
                    "clenow25": r_it.get("clenow25"),
                    "r2_25": r_it.get("r2_25"),
                    "vol_health": r_it.get("vol_health"),
                    "pos250_pct": r_it.get("pos250_pct"),
                    "tech4d_score": r_it.get("tech4d_score"),
                    "short_buy_score": r_it.get("short_buy_score"),
                    "short_buy_grade": r_it.get("short_buy_grade"),
                    "scale_yi": ((r_it.get("feeder_c") or {}).get("scale_yi")),
                    "live_sector_flow": live_sec,
                },
                "action_lines": {
                    "breakout_ma60_etf": cur_ma60 if (cur_etf_px and cur_ma60 and cur_etf_px < cur_ma60) else None,
                    "tp_half_etf_10": tp_half_etf_10,
                    "tp_half_etf_12": tp_half_etf_12,
                    "tp_half_nav_10": tp_half_nav_10,
                    "tp_crowd_pct": 88,
                    "ma20_defense_etf": cur_ma20,
                    "atr3_floor_etf": chan3,
                },
                "entry_idx_in_window": entry_idx_in_window,
                "trend_series": trend_series,
                "bar_source": bar_src,
            })

        overlap_pairs = []
        for i in range(len(enriched_positions)):
            for j in range(i + 1, len(enriched_positions)):
                pa, pb = enriched_positions[i], enriched_positions[j]
                ov = compute_holdings_overlap(weights_map.get(pa["etf_code"]), weights_map.get(pb["etf_code"]))
                if ov["shared_count"] > 0:
                    overlap_pairs.append({
                        "pair": f"{pa['fund_code']}({pa['etf_code']}) × {pb['fund_code']}({pb['etf_code']})",
                        "overlap_pct": ov["overlap_pct"],
                        "shared_count": ov["shared_count"],
                        "shared_names": ov["shared_names"],
                    })

        valid_rets = [p["est_total_return_pct"] for p in enriched_positions if p.get("est_total_return_pct") is not None]
        avg_ret = round(sum(valid_rets) / len(valid_rets), 2) if valid_rets else None

        return {
            "ok": True,
            "portfolio_id": ledger.get("portfolio_id"),
            "name": ledger.get("name", "我的真金白银 · 场外联接 C 实盘追踪舱"),
            "rule_summary": ledger.get("rule_summary", ""),
            "ledger_path": str(lp),
            "as_of": now_dt.isoformat(timespec="seconds"),
            "count": len(enriched_positions),
            "equal_weight_est_return_pct": avg_ret,
            "overlap_pairs": overlap_pairs,
            "positions": enriched_positions,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def run_market_flow(extra_codes: list[str] | None = None) -> dict:
    now_sh = datetime.now(TZ_SH)
    today_d = now_sh.strftime("%Y-%m-%d")
    is_intraday = (9 <= now_sh.hour < 15)

    etf_specs = list(DEFAULT_ETFS)
    known = {x[0] for x in etf_specs}
    auto_extra = list(extra_codes or [])
    try:
        rf_p = _real_feeder_ledger_path()
        if rf_p.is_file():
            rf_d = json.loads(rf_p.read_text(encoding="utf-8"))
            for rp in (rf_d.get("positions") or []):
                if rp.get("status", "open") == "open":
                    auto_extra.append(str(rp.get("etf_full_code") or rp.get("etf_code") or ""))
    except Exception:
        pass
    for c in auto_extra:
        c = c.strip().lower()
        if len(c) == 6 and c.isdigit():
            c = ("sh" if c.startswith("5") else "sz") + c
        if c not in known and len(c) == 8:
            etf_specs.append((c, c.upper(), "自选", []))
            known.add(c)

    codes = [x[0] for x in etf_specs]
    live_map = {}
    live_error = None
    flow = {"ok": False, "source": "行业板块主力资金流", "count": 0, "top_inflow": [], "top_outflow": [], "by_name": {}, "error": None}
    radar = {"ok": False, "error": None}
    long_cycle = {"ok": False, "error": None}

    with ThreadPoolExecutor(max_workers=10) as pool:
        f_live = pool.submit(fetch_live_quotes, codes)
        f_flow = pool.submit(fetch_sector_fund_flows)
        f_radar = pool.submit(build_winrate_radar, is_intraday, f_flow)
        f_long = pool.submit(run_long_cycle_monitor, is_intraday)
        bar_futs = {c: pool.submit(fetch_bars, c, today_d) for c in codes}

        try:
            live_map = f_live.result()
        except Exception as exc:
            live_error = str(exc)

        try:
            flow = f_flow.result()
        except Exception as exc:
            flow["error"] = str(exc)

        try:
            radar = f_radar.result()
        except Exception as exc:
            radar = {"ok": False, "error": str(exc)}

        try:
            long_cycle = f_long.result()
        except Exception as exc:
            long_cycle = {"ok": False, "error": str(exc)}

        bars_map = {c: fut.result() for c, fut in bar_futs.items()}

    b_bars, b_src = bars_map.get("sh510300", ([], "unavailable"))
    bench_row = analyze_etf("sh510300", "沪深300ETF", "宽基", [], live_map.get("sh510300"), b_bars, b_src, None, flow.get("by_name", {}), is_intraday)
    bench_ret20 = bench_row.get("ret20_pct") if bench_row.get("ok") else None

    analyzed = [bench_row]
    for code, name, style, mapped in etf_specs[1:]:
        ebars, esrc = bars_map.get(code, ([], "unavailable"))
        analyzed.append(analyze_etf(code, name, style, mapped, live_map.get(code), ebars, esrc, bench_ret20, flow.get("by_name", {}), is_intraday))

    three_p = load_three_portfolios(is_intraday)
    # Attach off-exchange feeder_c & 7-day calendar lock status to every open holding across three_portfolios
    feeder_lookup = {}
    for lst_k in ("tech4d_leaders", "all_horizon_matrix", "long_term_leaders", "today_winrate_leaders", "trend_high_winrate"):
        for it in (radar.get(lst_k) or []):
            if it.get("code") and it.get("feeder_c"):
                feeder_lookup[it["code"]] = it["feeder_c"]
    missing_held = []
    for p_obj in (three_p or {}).values():
        for pos in (p_obj or {}).get("positions", []):
            if pos.get("code") and pos["code"] not in feeder_lookup:
                missing_held.append({"code": pos["code"], "name": pos.get("name", ""), "group": pos.get("group", ""), "index": ""})
    if missing_held and radar.get("review_path"):
        try:
            rev_dir = Path(radar["review_path"]).parent
            rev_obj = json.loads(Path(radar["review_path"]).read_text(encoding="utf-8"))
            rmap_all = {r["code"]: r for r in (rev_obj.get("results") or []) if not r.get("error")}
            extra_rows = [rmap_all[m["code"]] for m in missing_held if m["code"] in rmap_all]
            if extra_rows:
                feeder_lookup.update(build_feeder_map(rev_dir, extra_rows, allow_network=False))
        except Exception:
            pass
    today_dt = now_sh.date()
    for p_obj in (three_p or {}).values():
        for pos in (p_obj or {}).get("positions", []):
            fc_obj = feeder_lookup.get(pos.get("code"))
            pos["feeder_c"] = fc_obj
            ed = pos.get("entry_date")
            cal_days = None
            if ed:
                try:
                    cal_days = (today_dt - datetime.strptime(ed, "%Y-%m-%d").date()).days
                except Exception:
                    cal_days = None
            free_days = int((fc_obj or {}).get("free_redemption_days") or 7)
            pos["calendar_days_held"] = cal_days
            pos["off_exchange_free_redemption"] = (cal_days is not None and cal_days >= 7)
            pos["off_exchange_zero_fee"] = (cal_days is not None and cal_days >= free_days)
            pos["off_exchange_guard"] = format_off_exchange_guard(cal_days, fc_obj)
    real_feeder_p = load_real_feeder_portfolio(
        is_intraday=is_intraday,
        radar=radar,
        bars_map=bars_map,
        live_map=live_map,
        flow_by_name=flow.get("by_name", {}),
        now_sh=now_sh,
    )
    return {
        "ok": True,
        "as_of": now_sh.isoformat(timespec="seconds"),
        "is_intraday": is_intraday,
        "live_quote_error": live_error,
        "real_feeder_portfolio": real_feeder_p,
        "paper_portfolio": three_p.get("short"),
        "three_portfolios": three_p,
        "tranched_portfolio": load_tranched_portfolio(),
        "long_term_cycle": long_cycle,
        "winrate_radar": radar,
        "broad_market": [r for r in analyzed if r["style"] == "宽基"],
        "sector_etfs": [r for r in analyzed if r["style"] != "宽基"],
        "fund_flow": {
            "ok": flow["ok"],
            "source": flow.get("source", "行业板块主力资金流"),
            "error": flow.get("error"),
            "count": flow["count"],
            "top_inflow": flow["top_inflow"],
            "top_outflow": flow["top_outflow"],
        },
        "notice": "盘中成交量比为当日累计成交与前20日全天均量之比，收盘前会偏低；高胜率雷达与观察模拟舱基于历史回测与实时行情验证，仅供投研模拟记录，不构成投资建议。",
    }


if __name__ == "__main__":
    extra = sys.argv[1:] if len(sys.argv) > 1 else []
    print(json.dumps(run_market_flow(extra), ensure_ascii=False))
