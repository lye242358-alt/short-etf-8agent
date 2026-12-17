"""Automatic On-Exchange ETF -> Off-Exchange Mutual Fund (ETF 联接 C / 同指数场外 C) Matcher.

Designed for securities/finance practitioners who cannot trade on-exchange ETFs directly and
execute industry rotation via compliant off-exchange C-class index feeder funds:
- Zero-latency offline catalog matching via cached Eastmoney `funds.js` (30,000+ funds) & ETF `info/*.html`.
- 5-tier strict waterfall matching:
  1) exact_feeder_c      : Same fund manager + exact ETF full/short name -> ETF 联接 C (1-to-1)
  2) same_mgr_index_c    : Same fund manager + exact tracked index -> off-exchange index/LOF C
  3) same_index_feeder_c : Any manager + exact tracked index -> ETF 联接 C (prefers non-发起式 & veteran funds)
  4) same_index_fund_c   : Any manager + exact tracked index -> passive index fund C (non-enhanced preferred)
  5) group_alt_feeder_c  : Same 40-industry fallback feeder C (explicitly labeled as alternative index)
- Optional online F10 enrichment (7-day cached in plugin_data/feeder-c-meta/) for exact fund scale (亿元),
  annual sales service fee (销售服务费), and 0%-redemption holding days (满7天/30天免赎回费).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import re
import subprocess
import time

TZ_SH = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
META_CACHE_DIR = PROJECT_ROOT / ".cache" / "feeder-c-meta"
META_CACHE_TTL_SEC = 7 * 86400

MATCH_LABELS = {
    "exact_feeder_c": "原配场外联接C",
    "same_mgr_index_c": "同公司场外指数C",
    "same_index_feeder_c": "同指数联接C",
    "same_index_fund_c": "同指数场外C",
    "group_alt_feeder_c": "同行业替代联接C",
}

# Flagship conversion-pool fund companies covering 85%+ of all 40 industries (0-day T+0 switch via 同公司基金转换)
CORE_CONVERSION_MGRS = {"华夏", "国泰", "广发", "易方达", "富国", "华宝", "南方"}

# Known manager prefixes to cleanly detect fund company from fund names
KNOWN_MGRS = [
    "华泰柏瑞", "工银瑞信", "建信", "国联安", "汇添富", "易方达", "广发", "华夏", "国泰", "富国",
    "南方", "嘉实", "博时", "鹏华", "华宝", "银华", "天弘", "景顺长城", "景顺", "招商", "华安",
    "平安", "万家", "永赢", "中欧", "交银", "大成", "海富通", "国投瑞银", "兴业", "摩根", "申万菱信",
    "融通", "华富", "长盛", "诺安", "东方", "东财", "西藏东财", "前海开源", "国寿安保", "浦银安盛",
    "方正富邦", "西部利得", "中银", "民生加银", "创金合信", "泰康", "人保", "华商", "长城", "兴银",
    "泓德", "中金", "中信保诚", "信达澳亚", "国金", "光大保德信", "农银汇理", "财通", "英大", "金鹰",
    "太平", "中邮", "新华", "华润元大", "中融", "国联", "银河", "泰信", "鑫元", "红土创新", "汇安",
]
KNOWN_MGRS.sort(key=len, reverse=True)

# Clean index alias normalization for veteran abbreviated feeder names
INDEX_ALIASES = {
    "沪深300非银行金融": ["沪深300非银", "证券保险"],
    "沪深300医药卫生": ["沪深300医药", "300医药"],
    "中证全指半导体产品与设备": ["中证半导体", "中证全指半导体", "半导体"],
    "中证半导体材料设备主题": ["半导体设备", "中证半导体材料设备"],
    "中证全指家用电器": ["家用电器", "家电"],
    "中证全指信息技术": ["信息技术", "全指信息"],
    "中证全指医药卫生": ["医药卫生", "全指医药"],
    "中证全指房地产": ["中证房地产", "房地产"],
    "中证全指证券公司": ["证券公司", "券商"],
    "中证全指可选消费": ["可选消费"],
    "中证主要消费": ["主要消费", "消费"],
    "上证主要消费行业": ["上证主要消费", "上证消费", "主要消费"],
    "中证科技龙头": ["科技龙头", "科技"],
    "中证军工龙头": ["军工龙头", "中证军工"],
    "上证180金融股": ["上证180金融", "金融"],
    "中证800银行": ["中证银行", "银行"],
    "中证酒": ["中证酒", "酒"],
    "中证医药及医疗器械创新": ["医疗创新", "医疗器械创新"],
    "中证旅游主题": ["旅游主题", "旅游"],
    "中证影视主题": ["影视主题", "影视"],
    "中证能源": ["中证能源", "能源"],
}


def _norm_mgr(s: str) -> str:
    s = re.sub(r"(基金管理|资产管理|基金|证券|股份|有限|责任|公司)", "", s or "").strip()
    if s == "西藏东方财富":
        return "东财"
    if s == "景顺长城":
        return "景顺长城"
    return s


def _extract_mgr(fund_name: str) -> str:
    for m in KNOWN_MGRS:
        if fund_name.startswith(m):
            return m
    return fund_name[:2] if len(fund_name) >= 2 else ""


def _norm_idx(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"(价格|全收益|净收益)?(指数|主题指数|策略指数)$", "", s)
    return re.sub(r"\s+", "", s)


def _norm_etf_full_stem(full_name: str) -> str:
    s = (full_name or "").strip()
    s = re.sub(r"交易型开放式指数证券投资基金.*$", "", s)
    s = re.sub(r"交易型开放式证券投资基金.*$", "", s)
    s = re.sub(r"ETF.*$", "", s)
    return s.strip()


def _norm_feeder_stem(name: str) -> str:
    s = re.sub(r"(交易型开放式)?(ETF)?(发起式|发起)?联接(\(LOF\))?(发起式|发起)?C$", "", name)
    s = re.sub(r"(发起式|发起)$", "", s)
    return s.strip()


def _extract_etf_short_stem(short_name: str) -> str:
    # e.g. "半导体设备ETF国泰" -> "半导体设备", "家电ETF国泰" -> "家电"
    stem = (short_name or "").split("ETF")[0].strip()
    return stem


def _read_etf_info(info_dir: Path | None, code6: str) -> tuple[str, str]:
    if not info_dir:
        return "", ""
    p = info_dir / f"{code6}.html"
    if not p.is_file():
        return "", ""
    try:
        txt = p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return "", ""
    m1 = re.search(r"基金全称</th><td[^>]*>(.*?)</td>", txt, re.S)
    m2 = re.search(r"基金管理人</th><td[^>]*>(.*?)</td>", txt, re.S)
    fn = re.sub(r"<[^>]+>", "", m1.group(1)).strip() if m1 else ""
    mg = re.sub(r"<[^>]+>", "", m2.group(1)).strip() if m2 else ""
    return fn, _norm_mgr(mg)


def _mgr_match(fund_name: str, mgr: str) -> bool:
    if not mgr:
        return False
    if fund_name.startswith(mgr):
        return True
    # Handle 景顺 <-> 景顺长城, 东财 <-> 西藏东财
    if len(mgr) >= 2 and fund_name.startswith(mgr[:2]):
        return True
    if mgr == "东财" and fund_name.startswith("西藏东财"):
        return True
    return False


def _is_overseas_or_bond(name: str, kind: str) -> bool:
    if "固收" in kind or "债" in kind or "货币" in kind or "QDII" in kind:
        return True
    if re.search(r"港股|恒生|恒指|纳斯达克|纳指|标普|日经|海外|美国|全球|中概|债", name):
        return True
    return False


def _curl_html(url: str, timeout: int = 5) -> str:
    cmd = ["curl", "-4", "-fsSL", "--noproxy", "*", "--max-time", str(timeout), "-A", UA, "-e", "https://fundf10.eastmoney.com/", url]
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode == 0 and res.stdout:
        return res.stdout.decode("utf-8", errors="replace")
    return ""


def fetch_feeder_meta(code6: str, allow_network: bool = True) -> dict:
    """Fetch & 7-day cache scale (亿元), annual sales service fee (%), tiered 7-29d fee, and 0%-redemption days."""
    META_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cpath = META_CACHE_DIR / f"{code6}.json"
    if cpath.is_file():
        try:
            age = time.time() - cpath.stat().st_mtime
            obj = json.loads(cpath.read_text(encoding="utf-8"))
            if age < META_CACHE_TTL_SEC and obj.get("code") == code6 and obj.get("schema_v") == 2:
                return obj
        except Exception:
            pass
    if not allow_network:
        if cpath.is_file():
            try:
                return json.loads(cpath.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    meta = {
        "schema_v": 2,
        "code": code6,
        "scale_yi": None,
        "mini_fund_warning": False,
        "sales_fee_pct": None,
        "penalty_days": 7,
        "mid_tier_fee_pct": None,
        "free_redemption_days": None,
        "tracked_index_official": None,
        "fetched_at": datetime.now(TZ_SH).isoformat(timespec="seconds"),
    }
    try:
        jbgk = _curl_html(f"https://fundf10.eastmoney.com/jbgk_{code6}.html", timeout=5)
        if jbgk:
            m_sc = re.search(r"资产规模</th><td[^>]*>(.*?)</td>", jbgk, re.S)
            if m_sc:
                txt_sc = re.sub(r"<[^>]+>", "", m_sc.group(1))
                m_num = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*亿元", txt_sc)
                if m_num:
                    sc_val = round(float(m_num.group(1)), 2)
                    meta["scale_yi"] = sc_val
                    meta["mini_fund_warning"] = (sc_val < 0.50)
            m_ix = re.search(r"跟踪标的</th><td[^>]*>(.*?)</td>", jbgk, re.S)
            if m_ix:
                meta["tracked_index_official"] = re.sub(r"<[^>]+>", "", m_ix.group(1)).strip()

        jjfl = _curl_html(f"https://fundf10.eastmoney.com/jjfl_{code6}.html", timeout=5)
        if jjfl:
            m_sf = re.search(r"销售服务费率</td><td[^>]*>(.*?)</td>", jjfl, re.S)
            if m_sf:
                txt_sf = re.sub(r"<[^>]+>", "", m_sf.group(1))
                m_p = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*%", txt_sf)
                if m_p:
                    meta["sales_fee_pct"] = round(float(m_p.group(1)), 3)
            # Parse redemption table rows for intermediate 7-29d fee (e.g. 0.10%) and first 0.00% threshold
            m_red = re.search(r"赎回费率(.*?)</table>", jjfl, re.S)
            if m_red:
                rows_html = re.findall(r"<tr>(.*?)</tr>", m_red.group(1), re.S)
                mid_fees = []
                for rhtml in rows_html:
                    tds = [re.sub(r"<[^>]+>", "", td).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", rhtml, re.S)]
                    if len(tds) < 2:
                        continue
                    cond_txt, fee_txt = tds[0], tds[-1]
                    m_fee = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*%?", fee_txt)
                    if not m_fee:
                        continue
                    fee_v = round(float(m_fee.group(1)), 3)
                    if fee_v == 0.0 and meta["free_redemption_days"] is None:
                        m_d = re.search(r"(\d+)\s*天", cond_txt)
                        if m_d:
                            meta["free_redemption_days"] = int(m_d.group(1))
                    elif 0.0 < fee_v < 1.45:
                        mid_fees.append(fee_v)
                if (meta["free_redemption_days"] or 7) > 7 and mid_fees:
                    meta["mid_tier_fee_pct"] = min(mid_fees)
        if meta["scale_yi"] is not None or meta["sales_fee_pct"] is not None:
            cpath.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return meta


def fetch_feeder_nav_history(code6: str, limit: int = 35, allow_network: bool = True) -> dict:
    """Fetch official Eastmoney daily unit NAV history (lsjz) + live intraday valuation (fundgz), with 15-min disk cache."""
    META_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cpath = META_CACHE_DIR / f"nav_{code6}.json"
    cached_obj = None
    if cpath.is_file():
        try:
            cached_obj = json.loads(cpath.read_text(encoding="utf-8"))
            age = time.time() - cpath.stat().st_mtime
            if age < 900 and cached_obj.get("code") == code6 and cached_obj.get("nav_list"):
                return cached_obj
        except Exception:
            cached_obj = None
    if not allow_network:
        return cached_obj or {"code": code6, "nav_list": [], "fundgz": None}

    nav_rows: list[dict] = []
    try:
        lsjz_html = _curl_html(
            f"https://fundf10.eastmoney.com/F10DataApi.aspx?type=lsjz&code={code6}&page=1&per={int(limit)}",
            timeout=5,
        )
        if lsjz_html:
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", lsjz_html, re.S):
                tds = [re.sub(r"<[^>]+>", "", td).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                if len(tds) >= 4 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", tds[0]):
                    try:
                        dwjz = round(float(tds[1]), 4)
                    except Exception:
                        continue
                    try:
                        ljjz = round(float(tds[2]), 4) if tds[2] else dwjz
                    except Exception:
                        ljjz = dwjz
                    chg_pct = None
                    m_chg = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", tds[3])
                    if m_chg:
                        chg_pct = round(float(m_chg.group(1)), 2)
                    nav_rows.append({
                        "date": tds[0],
                        "unit_nav": dwjz,
                        "acc_nav": ljjz,
                        "daily_chg_pct": chg_pct,
                    })
    except Exception:
        pass

    if not nav_rows:
        try:
            api_raw = _curl_html(
                f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={code6}&pageIndex=1&pageSize={int(limit)}",
                timeout=5,
            )
            if api_raw:
                api_obj = json.loads(api_raw)
                for it in ((api_obj.get("Data") or {}).get("LSJZList") or []):
                    dt = str(it.get("FSRQ") or "").strip()
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", dt) and it.get("DWJZ"):
                        try:
                            dwjz = round(float(it["DWJZ"]), 4)
                        except Exception:
                            continue
                        ljjz = round(float(it.get("LJJZ") or dwjz), 4)
                        chg_v = round(float(it["JZZZL"]), 2) if it.get("JZZZL") not in (None, "") else None
                        nav_rows.append({"date": dt, "unit_nav": dwjz, "acc_nav": ljjz, "daily_chg_pct": chg_v})
        except Exception:
            pass

    nav_rows.sort(key=lambda r: r["date"])

    fundgz = None
    try:
        gz_raw = _curl_html(f"https://fundgz.1234567.com.cn/js/{code6}.js", timeout=4)
        m_gz = re.search(r"jsonpgz\((\{.*?\})\)", gz_raw or "", re.S)
        if m_gz:
            gz_obj = json.loads(m_gz.group(1))
            fundgz = {
                "nav_date": gz_obj.get("jzrq"),
                "unit_nav": round(float(gz_obj["dwjz"]), 4) if gz_obj.get("dwjz") else None,
                "est_nav": round(float(gz_obj["gsz"]), 4) if gz_obj.get("gsz") else None,
                "est_chg_pct": round(float(gz_obj["gszzl"]), 2) if gz_obj.get("gszzl") not in (None, "") else None,
                "gz_time": gz_obj.get("gztime"),
            }
    except Exception:
        fundgz = None

    if not nav_rows and cached_obj and cached_obj.get("nav_list"):
        nav_rows = cached_obj["nav_list"]

    out = {
        "code": code6,
        "nav_list": nav_rows,
        "fundgz": fundgz,
        "fetched_at": datetime.now(TZ_SH).isoformat(timespec="seconds"),
    }
    if nav_rows:
        try:
            cpath.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return out


def classify_feeder_scale(scale_yi: float | None, min_scale_yi: float = 1.0) -> dict:
    """Three-tier off-exchange scale risk classification (<0.5亿 liquidation warning, <1.0亿 small shell, >=1.0亿 solid)."""
    if scale_yi is None:
        return {
            "scale_tier": "unknown",
            "scale_label": "规模待核验",
            "mini_fund_warning": False,
            "small_scale_warning": False,
            "meets_scale_floor": min_scale_yi <= 0,
        }
    sc = float(scale_yi)
    if sc < 0.50:
        return {
            "scale_tier": "danger",
            "scale_label": f"清盘线({sc:.2f}亿<0.5亿)",
            "mini_fund_warning": True,
            "small_scale_warning": True,
            "meets_scale_floor": sc >= min_scale_yi,
        }
    if sc < 1.00:
        return {
            "scale_tier": "small",
            "scale_label": f"壳偏小({sc:.2f}亿<1亿)",
            "mini_fund_warning": False,
            "small_scale_warning": True,
            "meets_scale_floor": sc >= min_scale_yi,
        }
    if sc < 2.00:
        return {
            "scale_tier": "ok",
            "scale_label": f"规模达标({sc:.2f}亿)",
            "mini_fund_warning": False,
            "small_scale_warning": False,
            "meets_scale_floor": sc >= min_scale_yi,
        }
    return {
        "scale_tier": "large",
        "scale_label": f"大基充裕({sc:.2f}亿)",
        "mini_fund_warning": False,
        "small_scale_warning": False,
        "meets_scale_floor": sc >= min_scale_yi,
    }


def apply_feeder_meta(fobj: dict, meta: dict | None) -> None:
    """In-place enrich a feeder_c dict with cached/fetched F10 metadata."""
    if not fobj or not meta:
        return
    if meta.get("scale_yi") is not None:
        sc = float(meta["scale_yi"])
        fobj["scale_yi"] = sc
        cls_info = classify_feeder_scale(sc)
        fobj["scale_tier"] = cls_info["scale_tier"]
        fobj["scale_label"] = cls_info["scale_label"]
        fobj["mini_fund_warning"] = cls_info["mini_fund_warning"]
        fobj["small_scale_warning"] = cls_info["small_scale_warning"]
    if meta.get("sales_fee_pct") is not None:
        fobj["sales_fee_pct"] = meta["sales_fee_pct"]
        fobj["est_20d_fee_pct"] = round(float(meta["sales_fee_pct"]) * 30.0 / 365.0, 4)
    if meta.get("free_redemption_days") is not None:
        fobj["free_redemption_days"] = meta["free_redemption_days"]
        fobj["free_redemption_verified"] = True
    if meta.get("mid_tier_fee_pct") is not None:
        fobj["mid_tier_fee_pct"] = meta["mid_tier_fee_pct"]


def select_best_feeder_c(fc: dict | None, min_scale_yi: float = 1.0) -> dict | None:
    """Pick the best actionable off-exchange C fund across origin + same-index alternatives.

    Upgrades automatically when the exact-manager feeder is below `min_scale_yi` (e.g. 0.39亿 < 1.0亿)
    or outside the 6-flagship conversion pool while a solid same-index flagship C fund exists.
    """
    if not fc or not fc.get("code"):
        return None

    candidates = [
        {
            "code": fc["code"],
            "name": fc.get("name", ""),
            "manager": fc.get("manager", ""),
            "in_core_pool": bool(fc.get("in_core_pool")),
            "is_origin": True,
            "same_index": bool(fc.get("same_index", True)),
            "match_label": fc.get("match_label", "原配场外联接C"),
            "scale_yi": fc.get("scale_yi"),
            "sales_fee_pct": fc.get("sales_fee_pct"),
            "mid_tier_fee_pct": fc.get("mid_tier_fee_pct"),
            "free_redemption_days": fc.get("free_redemption_days", 7),
            "free_redemption_verified": bool(fc.get("free_redemption_verified")),
            "est_20d_fee_pct": fc.get("est_20d_fee_pct"),
        }
    ]
    for alt in (fc.get("alternatives") or []):
        if not alt.get("code"):
            continue
        candidates.append({
            "code": alt["code"],
            "name": alt.get("name", ""),
            "manager": alt.get("manager", ""),
            "in_core_pool": bool(alt.get("in_core_pool")),
            "is_origin": False,
            "same_index": True,
            "match_label": "同指优选联接C" if alt.get("in_core_pool") else "同指数联接C",
            "scale_yi": alt.get("scale_yi"),
            "sales_fee_pct": alt.get("sales_fee_pct"),
            "mid_tier_fee_pct": alt.get("mid_tier_fee_pct"),
            "free_redemption_days": alt.get("free_redemption_days", 7),
            "free_redemption_verified": bool(alt.get("free_redemption_verified")),
            "est_20d_fee_pct": alt.get("est_20d_fee_pct"),
        })

    def _cand_rank(c: dict) -> tuple:
        sc = c.get("scale_yi")
        # Tier 3: verified >= min_scale_yi; Tier 2: verified 0.5..min_scale; Tier 1: unknown scale; Tier 0: <0.5亿 liquidation risk
        if sc is not None and sc >= min_scale_yi:
            sc_tier = 3
        elif sc is not None and sc >= 0.50:
            sc_tier = 2
        elif sc is None:
            sc_tier = 1
        else:
            sc_tier = 0
        core_bonus = 1 if c["in_core_pool"] else 0
        free7_bonus = 1 if int(c.get("free_redemption_days") or 7) <= 7 else 0
        origin_keep = 1 if (c["is_origin"] and sc_tier == 3 and c["in_core_pool"]) else 0
        fee_score = -(float(c["sales_fee_pct"]) if c.get("sales_fee_pct") is not None else 0.30)
        sc_num = float(sc) if sc is not None else 0.45
        return (sc_tier, core_bonus, origin_keep, free7_bonus, fee_score, min(sc_num, 50.0))

    ranked = sorted(candidates, key=_cand_rank, reverse=True)
    best = ranked[0]
    cls_info = classify_feeder_scale(best.get("scale_yi"), min_scale_yi=min_scale_yi)
    sc_val = best.get("scale_yi")
    if sc_val is not None and sc_val < 0.50:
        verdict = "🚫 低于0.5亿清盘线·建议仅场内"
    elif sc_val is not None and sc_val < min_scale_yi:
        verdict = f"⚠️ 场外壳子<{min_scale_yi:g}亿·偏小慎入"
    elif sc_val is not None and sc_val >= 2.0:
        verdict = "✅ 大规模场外优选"
    elif sc_val is not None:
        verdict = "✅ 场外规模达标"
    else:
        verdict = "✅ 场外同指匹配"

    others = [c for c in ranked[1:] if not (c.get("scale_yi") is not None and c["scale_yi"] < 0.50)][:3]
    return {
        **best,
        **cls_info,
        "upgraded_from_origin": not best["is_origin"],
        "origin_code": fc["code"],
        "origin_name": fc.get("name", ""),
        "origin_scale_yi": fc.get("scale_yi"),
        "tracked_index": fc.get("tracked_index", ""),
        "etf_code": fc.get("etf_code", ""),
        "verdict_tag": verdict,
        "valid_alternatives": others,
    }


def format_off_exchange_guard(cal_days: int | None, fc: dict | None) -> str:
    """Accurate tiered off-exchange C-class redemption guard (distinguishes <7d 1.5% penalty vs 7-29d 0.1% mild fee)."""
    if cal_days is None:
        return "待核验持有自然日"
    if cal_days < 7:
        return f"未满7自然日(第{cal_days}天·赎回扣1.5%锁仓期)"
    free_d = int((fc or {}).get("free_redemption_days") or 7)
    if cal_days < free_d:
        mid_f = (fc or {}).get("mid_tier_fee_pct")
        f_txt = f"{mid_f}%" if mid_f is not None else "约0.10%"
        return f"已满7天免罚(7-{free_d-1}天赎回仅{f_txt}·满{free_d}天0费)"
    return f"已满{free_d}自然日(0赎回费·14:45-14:55可转换/赎回)"


def build_feeder_map(
    review_dir: Path | None,
    etf_rows: list[dict],
    enrich_codes: set[str] | None = None,
    allow_network: bool = False,
) -> dict[str, dict]:
    """Build {etf_code6: feeder_c_obj} for all ETFs in `etf_rows` using cached `funds.js` + `info/*.html`."""
    if not review_dir:
        return {}
    funds_js = review_dir / "funds.js"
    if not funds_js.is_file():
        # Fallback: locate latest funds.js in sibling runs
        parent = review_dir.parent
        if parent.is_dir():
            for sib in sorted(parent.iterdir(), key=lambda p: p.name, reverse=True):
                if (sib / "funds.js").is_file():
                    funds_js = sib / "funds.js"
                    break
    if not funds_js.is_file():
        return {}

    try:
        raw = funds_js.read_text(encoding="utf-8-sig").partition("=")[2].strip().rstrip(";")
        all_funds = json.loads(raw)
    except Exception:
        return {}

    info_dir = review_dir / "info"
    if not info_dir.is_dir():
        info_dir = None

    c_feeders: list[tuple[str, str, str, str]] = []     # (code, name, stem, mgr)
    c_index_funds: list[tuple[str, str, str]] = []       # (code, name, mgr)
    feeder_by_stem: dict[str, list[tuple[str, str]]] = {}

    for row in all_funds:
        if not isinstance(row, list) or len(row) < 4:
            continue
        code, _, name, kind = str(row[0]), row[1], str(row[2]), str(row[3])
        if not re.fullmatch(r"\d{6}", code):
            continue
        if _is_overseas_or_bond(name, kind):
            continue
        if kind not in ("指数型-股票", "指数型-其他", ""):
            continue
        if re.search(r"联接.*C$|联接C$", name):
            st = _norm_feeder_stem(name)
            mg = _extract_mgr(name)
            c_feeders.append((code, name, st, mg))
            feeder_by_stem.setdefault(st, []).append((code, name))
        elif name.endswith("C") and "ETF" not in name and "联接" not in name:
            mg = _extract_mgr(name)
            c_index_funds.append((code, name, mg))

    def _match_one(r: dict) -> dict | None:
        c6 = str(r.get("code") or "")
        short_name = str(r.get("name") or "")
        idx_raw = str(r.get("index") or "")
        idx_n = _norm_idx(idx_raw)
        idx_short = re.sub(r"^(中证全指|中证细分|中证|国证|上证科创板|上证|深证|沪深300|沪深)", "", idx_n)
        short_stem = _extract_etf_short_stem(short_name)
        fn, mg = _read_etf_info(info_dir, c6)
        fn_stem = _norm_etf_full_stem(fn)
        aliases = INDEX_ALIASES.get(idx_n, [])

        # Helper to format output & auto-attach cross-manager same-index alternatives (great for 同公司基金转换)
        def _same_index_alts(exclude_code: str) -> list[dict]:
            if not idx_n or len(idx_n) < 3:
                return []
            need_kc = ("科创" in idx_n)
            mkeys = [k for k in ([idx_n] + aliases) if k and len(k) >= 3]
            found = []
            seen_mgr = set()
            for c, nm, st, fmg in c_feeders:
                if c == exclude_code:
                    continue
                if need_kc and ("科创" not in nm):
                    continue
                body = st[len(fmg):] if st.startswith(fmg) else st
                if any(body == k or (len(k) >= 5 and k in body and len(body) <= len(k) + 2) for k in mkeys):
                    found.append((0 if fmg in CORE_CONVERSION_MGRS else 1, 1 if "发起" in nm else 0, c, nm, fmg))
            found.sort()
            out = []
            for _, _, c, nm, fmg in found:
                if fmg in seen_mgr:
                    continue
                seen_mgr.add(fmg)
                out.append({"code": c, "name": nm, "manager": fmg, "in_core_pool": fmg in CORE_CONVERSION_MGRS})
                if len(out) == 3:
                    break
            return out

        def make_res(mtype: str, picks: list[tuple[str, str]], same_idx: bool = True) -> dict:
            top_c, top_nm = picks[0]
            top_mgr = _extract_mgr(top_nm)
            alts = [{"code": c, "name": nm, "manager": _extract_mgr(nm), "in_core_pool": _extract_mgr(nm) in CORE_CONVERSION_MGRS} for c, nm in picks[1:4]]
            if same_idx and len(alts) < 3:
                seen_c = {top_c} | {a["code"] for a in alts}
                for a in _same_index_alts(top_c):
                    if a["code"] not in seen_c:
                        alts.append(a)
                        seen_c.add(a["code"])
                        if len(alts) == 3:
                            break
            return {
                "code": top_c,
                "name": top_nm,
                "manager": top_mgr,
                "in_core_pool": top_mgr in CORE_CONVERSION_MGRS,
                "match_type": mtype,
                "match_label": MATCH_LABELS.get(mtype, "场外C类"),
                "same_index": same_idx,
                "tracked_index": idx_raw,
                "etf_code": c6,
                "scale_yi": None,
                "mini_fund_warning": False,
                "sales_fee_pct": None,
                "mid_tier_fee_pct": None,
                "free_redemption_days": 7,  # Standard C-class rule, overwritten if F10 fetched
                "free_redemption_verified": False,
                "est_20d_fee_pct": 0.025,   # ~0.30%/yr * 30/365 default estimate until verified
                "alternatives": alts,
            }

        need_kc = ("科创" in idx_n)

        # Tier 1a: Exact full ETF stem match (e.g. 国泰中证全指家用电器 -> 008714)
        if fn_stem and fn_stem in feeder_by_stem:
            picks = sorted(feeder_by_stem[fn_stem], key=lambda t: (1 if "发起" in t[1] else 0, t[0]))
            return make_res("exact_feeder_c", picks)

        # Tier 1b: Same manager + exact short ETF stem or alias in feeder stem (e.g. 国泰 + 半导体设备 / 金融 / 易方达 + 证券保险 / 华宝 + 科技 / 广发 + 信息技术)
        if mg:
            exact_mgr_hits = []
            search_keys = [k for k in ([idx_n, short_stem] + aliases) if k and len(k) >= 2]
            for c, nm, st, fmg in c_feeders:
                if not _mgr_match(nm, mg):
                    continue
                if need_kc and ("科创" not in nm):
                    continue
                body = st[len(fmg):] if st.startswith(fmg) else st
                body_clean = re.sub(r"^(中证全指|中证|国证|上证|深证|沪深)", "", body)
                for k in search_keys:
                    k_clean = re.sub(r"^(中证全指|中证|国证|上证|深证|沪深)", "", k)
                    if body == k or (k_clean and body_clean == k_clean):
                        exact_mgr_hits.append((0 if "发起" not in nm else 1, abs(len(body) - len(k)), c, nm))
                        break
            if exact_mgr_hits:
                exact_mgr_hits.sort()
                return make_res("exact_feeder_c", [(c, nm) for _, _, c, nm in exact_mgr_hits])

        # Tier 2: Same manager + index/alias inside feeder C OR off-exchange index/LOF C (e.g. 012043 鹏华酒C, 013330 富国中证银行指数(LOF)C)
        if mg:
            mgr_feed = []
            for c, nm, st, _ in c_feeders:
                if not _mgr_match(nm, mg):
                    continue
                if need_kc and ("科创" not in nm):
                    continue
                if idx_n and len(idx_n) >= 3 and idx_n in st:
                    mgr_feed.append((1 if "发起" in nm else 0, len(st), c, nm))
            if mgr_feed:
                mgr_feed.sort()
                return make_res("exact_feeder_c", [(c, nm) for _, _, c, nm in mgr_feed])

            mgr_idx = []
            idx_keys = [k for k in ([idx_n, short_stem] + aliases) if k and len(k) >= 1]
            for c, nm, fmg in c_index_funds:
                if not _mgr_match(nm, mg):
                    continue
                if "增强" in nm or (need_kc and "科创" not in nm):
                    continue
                body = re.sub(r"(指数)?(\(LOF\))?C$", "", nm[len(fmg):] if nm.startswith(fmg) else nm)
                for k in idx_keys:
                    if body == k or (len(k) >= 2 and k in body and len(body) <= len(k) + 4):
                        mgr_idx.append((abs(len(body) - len(k)), c, nm))
                        break
            if mgr_idx:
                mgr_idx.sort()
                return make_res("same_mgr_index_c", [(c, nm) for _, c, nm in mgr_idx])

        # Tier 3: Cross-manager exact same index -> ETF 联接 C (prefer veteran non-发起式)
        cross_feed = []
        match_keys = [k for k in ([idx_n] + aliases) if k and len(k) >= 3]
        for c, nm, st, fmg in c_feeders:
            if need_kc and ("科创" not in nm):
                continue
            body = st[len(fmg):] if st.startswith(fmg) else st
            for k in match_keys:
                if body == k or (len(k) >= 5 and k in body and len(body) <= len(k) + 2):
                    cross_feed.append((1 if "发起" in nm else 0, abs(len(body) - len(k)), c, nm))
                    break
        if cross_feed:
            cross_feed.sort()
            return make_res("same_index_feeder_c", [(c, nm) for _, _, c, nm in cross_feed])

        # Tier 4: Cross-manager exact same index -> passive index fund C (non-enhanced first)
        cross_idx = []
        for c, nm, fmg in c_index_funds:
            if need_kc and ("科创" not in nm):
                continue
            body = re.sub(r"(指数)?(\(LOF\))?C$", "", nm[len(fmg):] if nm.startswith(fmg) else nm)
            for k in match_keys:
                if body == k or (len(k) >= 5 and k in body and len(body) <= len(k) + 2):
                    cross_idx.append((1 if "增强" in nm else 0, abs(len(body) - len(k)), c, nm))
                    break
        if cross_idx:
            cross_idx.sort()
            return make_res("same_index_fund_c", [(c, nm) for _, _, c, nm in cross_idx])

        return None

    # Pass 1: Direct matching for all ETFs
    result: dict[str, dict] = {}
    group_best: dict[str, tuple[float, dict]] = {}
    for r in etf_rows:
        c6 = str(r.get("code") or "")
        if not c6:
            continue
        matched = _match_one(r)
        if matched:
            result[c6] = matched
            g = str(r.get("group") or "")
            tov = float(r.get("turnover") or 0.0)
            if g and matched["match_type"] in ("exact_feeder_c", "same_index_feeder_c"):
                if g not in group_best or tov > group_best[g][0]:
                    group_best[g] = (tov, matched)

    # Pass 2: Tier 5 industry fallback for rare niche indexes with no off-exchange C fund
    for r in etf_rows:
        c6 = str(r.get("code") or "")
        if not c6 or c6 in result:
            continue
        g = str(r.get("group") or "")
        if g in group_best:
            base = group_best[g][1]
            result[c6] = {
                **base,
                "etf_code": c6,
                "match_type": "group_alt_feeder_c",
                "match_label": f"同行业({g})替代联接C",
                "same_index": False,
                "alternatives": [],
            }

    # Pass 3: Enrich scale/sales_fee/redemption-days from cache (and optionally Eastmoney F10 for key codes)
    targets = set(enrich_codes) if enrich_codes is not None else set(result.keys())
    to_fetch: list[tuple[dict, str]] = []
    seen_f_objs = set()
    for c6, fobj in result.items():
        if c6 in targets:
            to_fetch.append((fobj, fobj["code"]))
            for alt in (fobj.get("alternatives") or [])[:3]:
                if alt.get("code"):
                    to_fetch.append((alt, alt["code"]))

    if to_fetch:
        unique_fc = list({fc for _, fc in to_fetch})
        if allow_network and len(unique_fc) <= 30:
            with ThreadPoolExecutor(max_workers=6) as pool:
                meta_map = dict(zip(unique_fc, pool.map(lambda fc: fetch_feeder_meta(fc, allow_network=True), unique_fc)))
        else:
            meta_map = {fc: fetch_feeder_meta(fc, allow_network=False) for fc in unique_fc}
        for target_dict, fc in to_fetch:
            if id(target_dict) not in seen_f_objs:
                seen_f_objs.add(id(target_dict))
                apply_feeder_meta(target_dict, meta_map.get(fc))
        for c6 in targets:
            if c6 in result:
                result[c6]["best_c"] = select_best_feeder_c(result[c6])

    return result


def _locate_latest_review_dir() -> Path | None:
    roots = [
        PROJECT_ROOT / ".cache" / "runs" / "sector-etf",
        PROJECT_ROOT / "data" / "runs" / "sector-etf",
    ]
    best_day, best_dir = "", None
    for rt in roots:
        if not rt.is_dir():
            continue
        for child in rt.iterdir():
            if child.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", child.name) and (child / "review.json").is_file():
                if child.name > best_day:
                    best_day, best_dir = child.name, child
    return best_dir


def lookup_etf_feeders(codes: list[str], min_scale_yi: float = 1.0, allow_network: bool = True) -> dict:
    """Direct Task-2 API: Map any 6-digit on-exchange ETF codes (including broad ETFs) to best off-exchange C funds."""
    rev_dir = _locate_latest_review_dir()
    if not rev_dir:
        return {"ok": False, "error": "本地尚无行业 ETF 目录缓存，请先运行一次扫描"}

    rev_rows = {}
    try:
        rev = json.loads((rev_dir / "review.json").read_text(encoding="utf-8"))
        for r in (rev.get("results") or []):
            if r.get("code"):
                rev_rows[str(r["code"])] = r
    except Exception:
        pass

    funds_name_map = {}
    funds_js = rev_dir / "funds.js"
    if not funds_js.is_file():
        for sib in sorted(rev_dir.parent.iterdir(), key=lambda p: p.name, reverse=True):
            if (sib / "funds.js").is_file():
                funds_js = sib / "funds.js"
                break
    if funds_js.is_file():
        try:
            raw = funds_js.read_text(encoding="utf-8-sig").partition("=")[2].strip().rstrip(";")
            for row in json.loads(raw):
                if isinstance(row, list) and len(row) >= 3:
                    funds_name_map[str(row[0])] = str(row[2])
        except Exception:
            pass

    clean_codes = []
    for raw_c in codes:
        c6 = re.sub(r"^(sh|sz)", "", str(raw_c or "").strip().lower())
        if re.fullmatch(r"\d{6}", c6) and c6 not in clean_codes:
            clean_codes.append(c6)

    query_rows = []
    for c6 in clean_codes:
        if c6 in rev_rows and rev_rows[c6].get("index"):
            query_rows.append(rev_rows[c6])
        else:
            nm = (rev_rows.get(c6) or {}).get("name") or funds_name_map.get(c6, "")
            idx_live = ""
            if allow_network:
                jbgk = _curl_html(f"https://fundf10.eastmoney.com/jbgk_{c6}.html", timeout=5)
                if jbgk:
                    m_ix = re.search(r"跟踪标的</th><td[^>]*>(.*?)</td>", jbgk, re.S)
                    if m_ix:
                        idx_live = re.sub(r"<[^>]+>", "", m_ix.group(1)).strip()
                    if not nm:
                        m_nm = re.search(r"基金简称</th><td[^>]*>(.*?)</td>", jbgk, re.S)
                        if m_nm:
                            nm = re.sub(r"<[^>]+>", "", m_nm.group(1)).strip()
            query_rows.append({
                "code": c6,
                "name": nm or c6,
                "group": (rev_rows.get(c6) or {}).get("group") or "宽基/自定义",
                "index": idx_live or re.sub(r"ETF.*$", "", nm),
                "turnover": (rev_rows.get(c6) or {}).get("turnover") or 0,
            })

    fmap = build_feeder_map(rev_dir, query_rows, enrich_codes=set(clean_codes), allow_network=allow_network)
    items = []
    for r in query_rows:
        c6 = r["code"]
        fc = fmap.get(c6)
        best_c = select_best_feeder_c(fc, min_scale_yi=min_scale_yi) if fc else None
        items.append({
            "etf_code": c6,
            "etf_name": r.get("name", c6),
            "group": r.get("group", ""),
            "tracked_index": r.get("index", ""),
            "turnover_yi": round(float(r.get("turnover") or 0) / 1e8, 2) if r.get("turnover") else None,
            "matched": bool(fc),
            "best_feeder_c": best_c,
            "origin_feeder_c": fc,
        })
    return {
        "ok": True,
        "min_scale_yi": min_scale_yi,
        "count": len(items),
        "items": items,
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--lookup", nargs="+", help="6-digit ETF codes to map to off-exchange C funds")
    parser.add_argument("--min-scale", type=float, default=1.0)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.lookup:
        print(json.dumps(lookup_etf_feeders(args.lookup, min_scale_yi=args.min_scale, allow_network=not args.offline), ensure_ascii=False))
    else:
        rev_dir = _locate_latest_review_dir()
        rev = json.loads((rev_dir / "review.json").read_text())
        elig = [r for r in rev["results"] if not r.get("error") and r.get("index") and (r.get("turnover") or 0) >= 1e7 and (r.get("close") or 0) > 0]
        elig.sort(key=lambda r: (-float(r["turnover"]), r["code"]))
        reps, seen_i = [], set()
        for r in elig:
            if r["index"] not in seen_i:
                seen_i.add(r["index"]); reps.append(r)
        fmap = build_feeder_map(rev_dir, reps, allow_network=False)
        for c in ["159996", "159516", "588170", "588200", "159995"]:
            f = fmap.get(c)
            b = (f or {}).get("best_c") or {}
            print(f"  {c} -> origin={f['code'] if f else None}({f.get('scale_yi') if f else None}亿) | best={b.get('code')} {b.get('name')} [{b.get('verdict_tag')}]")
