"""Fetch and map live China index valuations (PE/PB historical percentile & dividend yield)
from Danjuan (danjuanfunds.com) onto the 40 industry ETF groups & broad market indices.
Cached locally for 6 hours to keep latency near zero.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import subprocess
import time

TZ_SH = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
CACHE_PATH = Path(__file__).resolve().parents[2] / ".cache" / "danjuan_valuation_cache.json"

# Map our 40 ETF industry groups -> Danjuan index_code (exact official indices)
GROUP_TO_DANJUAN = {
    "银行": "SZ399986",
    "非银金融": "SZ399975",
    "金融地产": "SZ399393",
    "房地产": "SZ399393",
    "食品饮料": "SZ399997",
    "消费综合": "SH000932",
    "家电": "SH000989",
    "医药医疗": "SZ399989",
    "国防与航天": "SZ399967",
    "汽车": "SZ399417",
    "电池储能": "SZ399417",
    "电力设备与新能源": "SH000827",
    "环保低碳": "SH000827",
    "通信": "CSI931079",
    "电子": "CSI930652",
    "消费电子": "CSI930652",
    "半导体": "CSI930652",
    "信息科技": "SH000993",
    "软件及信创": "SH000993",
    "计算机及云服务": "SH000993",
    "人工智能": "CSI931087",
    "科技综合": "CSI931087",
    "互联网": "CSIH11136",
    "传媒娱乐": "SZ399971",
    "煤炭": "SZ399998",
    "能源综合": "SZ399998",
    "养老产业": "SZ399812",
}

BROAD_TO_DANJUAN = {
    "sh510300": "SH000300",
    "sh510500": "SH000905",
    "sh588000": "SH000688",
    "sz159915": "SZ399006",
    "sh510880": "SH000922",
}

EVA_ZH = {"low": "低估", "mid": "适中", "high": "偏高"}

# Composite valuation anchors for mixed-sector ETFs whose holdings span multiple indices.
# 例如「金融综合」(510230 上证180金融)底层约65%银行+保险、纯券商不足15%，不能直接挂证券公司(SZ399975)以免误判为地板低估。
COMPOSITE_GROUP_WEIGHTS: dict[str, tuple[str, list[tuple[str, float]]]] = {
    "金融综合": ("金融综合(银行65%+证券35%)", [("SZ399986", 0.65), ("SZ399975", 0.35)]),
}


def _build_composite_val(name: str, legs: list[tuple[str, float]], by_code: dict) -> dict | None:
    parts = [(by_code[ic], w) for ic, w in legs if ic in by_code and w > 0]
    if not parts:
        return None
    w_sum = sum(w for _, w in parts)
    norm = [(v, w / w_sum) for v, w in parts]

    def _harm(key: str) -> float | None:
        valid = [(float(v[key]), w) for v, w in norm if isinstance(v.get(key), (int, float)) and float(v[key]) > 0]
        if not valid:
            return None
        tw = sum(w for _, w in valid)
        denom = sum(w / val for val, w in valid)
        return round(tw / denom, 2) if denom > 0 else None

    def _wavg(key: str, digits: int = 1) -> float | None:
        valid = [(float(v[key]), w) for v, w in norm if isinstance(v.get(key), (int, float))]
        if not valid:
            return None
        tw = sum(w for _, w in valid)
        return round(sum(val * w for val, w in valid) / tw, digits) if tw > 0 else None

    pe_pct = _wavg("pe_pct", 1)
    pb_pct = _wavg("pb_pct", 1)
    dom_v, dom_w = max(norm, key=lambda item: item[1])
    if (pe_pct is not None and pe_pct >= 70.0) or (
        dom_w >= 0.6 and dom_v.get("eva_type") == "high" and pe_pct is not None and pe_pct >= 60.0
    ):
        eva = "high"
    elif pe_pct is not None and pe_pct <= 30.0 and (pb_pct is None or pb_pct <= 40.0):
        eva = "low"
    else:
        eva = "mid"

    codes_tag = "+".join(f"{ic}*{int(round(w * 100))}%" for ic, w in legs)
    return {
        "index_code": f"COMP:{codes_tag}",
        "index_name": name,
        "pe": _harm("pe"),
        "pb": _harm("pb"),
        "pe_pct": pe_pct,
        "pb_pct": pb_pct,
        "yield_pct": _wavg("yield_pct", 2),
        "eva_type": eva,
        "eva_label": EVA_ZH.get(eva, "—"),
    }


def _build_group_valuations(by_code: dict) -> dict:
    by_group = {g: by_code[ic] for g, ic in GROUP_TO_DANJUAN.items() if ic in by_code}
    for g, (cname, legs) in COMPOSITE_GROUP_WEIGHTS.items():
        comp = _build_composite_val(cname, legs, by_code)
        if comp:
            by_group[g] = comp
    return by_group


def _fetch_raw() -> list[dict]:
    cmd = ["curl", "-4", "-fsSL", "--noproxy", "*", "--max-time", "8", "-A", UA, "-e", "https://danjuanfunds.com/", "https://danjuanfunds.com/djapi/index_eva/dj"]
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0 or not res.stdout:
        raise OSError(res.stderr.decode("utf-8", errors="replace").strip() or "danjuan fetch failed")
    return (json.loads(res.stdout.decode("utf-8", errors="replace")).get("data") or {}).get("items") or []


def get_index_valuations(max_age_sec: int = 21600) -> dict:
    """Return {ok, updated_at, by_code, by_group, by_broad} with 6h disk cache."""
    if CACHE_PATH.is_file():
        try:
            age = time.time() - CACHE_PATH.stat().st_mtime
            if age < max_age_sec:
                cached = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
                if cached.get("ok") and cached.get("by_code"):
                    cached["by_group"] = _build_group_valuations(cached["by_code"])
                    cached["by_broad"] = {c: cached["by_code"][ic] for c, ic in BROAD_TO_DANJUAN.items() if ic in cached["by_code"]}
                    return cached
        except Exception:
            pass

    try:
        items = _fetch_raw()
        by_code = {}
        for x in items:
            ic = str(x.get("index_code") or "").strip()
            if not ic:
                continue
            pe = x.get("pe")
            pb = x.get("pb")
            pe_p = x.get("pe_percentile")
            pb_p = x.get("pb_percentile")
            yld = x.get("yeild")
            eva = str(x.get("eva_type") or "")
            by_code[ic] = {
                "index_code": ic,
                "index_name": str(x.get("name") or ""),
                "pe": round(float(pe), 2) if isinstance(pe, (int, float)) and pe > 0 else None,
                "pb": round(float(pb), 2) if isinstance(pb, (int, float)) and pb > 0 else None,
                "pe_pct": round(float(pe_p) * 100.0, 1) if isinstance(pe_p, (int, float)) and pe and pe > 0 else None,
                "pb_pct": round(float(pb_p) * 100.0, 1) if isinstance(pb_p, (int, float)) and pb and pb > 0 else None,
                "yield_pct": round(float(yld) * 100.0, 2) if isinstance(yld, (int, float)) else None,
                "eva_type": eva,
                "eva_label": EVA_ZH.get(eva, "—"),
            }
        by_group = _build_group_valuations(by_code)
        by_broad = {c: by_code[ic] for c, ic in BROAD_TO_DANJUAN.items() if ic in by_code}
        out = {
            "ok": bool(by_code),
            "source": "蛋卷指数估值(PE/PB历史分位与股息率)",
            "updated_at": datetime.now(TZ_SH).isoformat(timespec="seconds"),
            "count": len(by_code),
            "by_code": by_code,
            "by_group": by_group,
            "by_broad": by_broad,
        }
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        return out
    except Exception as exc:
        if CACHE_PATH.is_file():
            try:
                cached = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
                if cached.get("ok") and cached.get("by_code"):
                    cached["by_group"] = _build_group_valuations(cached["by_code"])
                    cached["by_broad"] = {c: cached["by_code"][ic] for c, ic in BROAD_TO_DANJUAN.items() if ic in cached["by_code"]}
                return cached
            except Exception:
                pass
        return {"ok": False, "error": str(exc), "by_code": {}, "by_group": {}, "by_broad": {}}


if __name__ == "__main__":
    v = get_index_valuations(0)
    print(f"ok={v['ok']} count={v.get('count')} groups_mapped={len(v.get('by_group', {}))}")
    for g in ["银行", "非银金融", "食品饮料", "医药医疗", "通信", "半导体", "汽车", "煤炭"]:
        print(" ", g, "->", v["by_group"].get(g))
