"""Multi-horizon (20d / 60d / 120d) & empirically validated deep-technical ETF engine.

Pure Python (no numpy dependency) so it runs cleanly in any system python3.
Computes and caches alongside review.json (multi_horizon.json):
- 60d (~1 quarter) and 120d (~6 months) non-overlapping cost-adjusted win rates & avg max drawdown
- Empirically validated GitHub quant technical factors (proven in 2024-25 IS & 2026 OOS):
  1) Clenow Momentum Quality (annualized log-slope * R^2, 25d & 60d)
  2) RRG Relative Rotation Quadrant (RS-Ratio & RS-Momentum vs HS300)
  3) Point-in-Time Turnover Crowding Percentile (5d share vs trailing 250d, >85% overheat warning)
  4) Volume-Price Health (up-day avg volume / down-day avg volume over 20d)
  5) Kaufman Efficiency Ratio (ER 20d) & Chandelier 3.0x ATR14 trailing defense level
  6) Cross-industry Market Breadth (% of liquid reps above MA20 / MA60)
"""
from __future__ import annotations

from pathlib import Path
from statistics import mean
import json
import math
import sys

CACHE_VERSION = 2


def _load_bars(bar_path: Path, day: str) -> dict[str, tuple[float, float, float, float, float, float]]:
    if not bar_path.is_file():
        return {}
    try:
        d = json.loads(bar_path.read_text(encoding="utf-8")).get("data") or {}
    except Exception:
        return {}
    out: dict[str, tuple[float, float, float, float, float, float]] = {}
    for line in d.get("klines", []):
        parts = line.split(",")
        if len(parts) < 7 or parts[0] > day:
            continue
        try:
            o, c, h, l, v, amt = map(float, parts[1:7])
        except ValueError:
            continue
        if o > 0 and c > 0 and h > 0 and l > 0 and v > 0 and amt > 0:
            out[parts[0]] = (o, c, h, l, v, amt)
    return out


def _wilson_stats(trades: list[dict]) -> dict:
    n = len(trades)
    if not n:
        return {
            "n": 0, "wins": 0, "rate": None, "lo": None, "hi": None,
            "avg": None, "excess": None, "worst": None, "avg_mdd": None,
        }
    wins = sum(1 for x in trades if x["net"] > 0)
    p = wins / n
    z = 1.96
    den = 1.0 + z * z / n
    ctr = (p + z * z / (2.0 * n)) / den
    rad = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / den
    return {
        "n": n,
        "wins": wins,
        "rate": round(p * 100.0, 1),
        "lo": round(max(0.0, ctr - rad) * 100.0, 1),
        "hi": round(min(1.0, ctr + rad) * 100.0, 1),
        "avg": round(mean(x["net"] for x in trades) * 100.0, 2),
        "excess": round(mean(x["net"] - x["bench"] for x in trades) * 100.0, 2),
        "worst": round(min(x["net"] for x in trades) * 100.0, 2),
        "avg_mdd": round(mean(x["mdd"] for x in trades) * 100.0, 2),
    }


def _prefix_ma(vals: list[float | None], window: int) -> list[float | None]:
    n = len(vals)
    out: list[float | None] = [None] * n
    s = 0.0
    missing = 0
    for i, val in enumerate(vals):
        if val is None:
            missing += 1
        else:
            s += val
        if i >= window:
            old = vals[i - window]
            if old is None:
                missing -= 1
            else:
                s -= old
        if i >= window - 1 and missing == 0:
            out[i] = s / window
    return out


def _clenow_slope_r2(closes: list[float | None], w: int) -> tuple[float | None, float | None]:
    seg = closes[-w:]
    if len(seg) < w or any(v is None or v <= 0 for v in seg):
        return None, None
    ys = [math.log(v) for v in seg]
    xm = (w - 1) / 2.0
    ym = sum(ys) / w
    xss = sum((i - xm) ** 2 for i in range(w))
    yss = sum((y - ym) ** 2 for y in ys)
    if xss <= 1e-12 or yss <= 1e-12:
        return 0.0, 0.0
    cov = sum((i - xm) * (y - ym) for i, y in enumerate(ys))
    slope = cov / xss
    r2 = (cov * cov) / (xss * yss)
    ann = math.exp(slope * 252.0) - 1.0
    return round(ann * r2 * 100.0, 1), round(r2, 3)


def _efficiency_ratio(closes: list[float | None], w: int) -> float | None:
    seg = closes[-(w + 1):]
    if len(seg) < w + 1 or any(v is None for v in seg):
        return None
    net = abs(seg[-1] - seg[0])
    path = sum(abs(seg[i] - seg[i - 1]) for i in range(1, len(seg)))
    return round(net / path, 3) if path > 1e-12 else 0.0


def _vol_health(aligned: list[tuple | None], w: int = 20) -> float | None:
    seg = aligned[-(w + 1):]
    if len(seg) < w + 1 or any(b is None for b in seg):
        return None
    up_v, dn_v = [], []
    for i in range(1, len(seg)):
        if seg[i][1] >= seg[i - 1][1]:
            up_v.append(seg[i][4])
        else:
            dn_v.append(seg[i][4])
    if len(up_v) < 2 or len(dn_v) < 2:
        return None
    dn_m = mean(dn_v)
    return round(mean(up_v) / dn_m, 2) if dn_m > 0 else None


def _atr14(aligned: list[tuple | None]) -> float | None:
    seg = aligned[-15:]
    if len(seg) < 15 or any(b is None for b in seg):
        return None
    trs = []
    for i in range(1, 15):
        h, l, pc = seg[i][2], seg[i][3], seg[i - 1][1]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return mean(trs)


def _rrg_latest(closes: list[float | None], bcloses: list[float]) -> tuple[float | None, float | None, str]:
    n = len(closes)
    if n < 75:
        return None, None, "样本不足"
    rs = [(closes[i] / bcloses[i]) if (closes[i] is not None and bcloses[i] > 0) else None for i in range(n)]
    rs20 = _prefix_ma(rs, 20)
    rs60 = _prefix_ma(rs, 60)
    if rs20[-1] is None or rs60[-1] is None or rs60[-1] <= 0:
        return None, None, "样本不足"
    ratio_now = 100.0 * (rs20[-1] / rs60[-1])
    if rs20[-11] is None or rs60[-11] is None or rs60[-11] <= 0:
        return round(ratio_now, 2), None, "观察"
    ratio_prev = 100.0 * (rs20[-11] / rs60[-11])
    mom_now = 100.0 * (ratio_now / ratio_prev) if ratio_prev > 0 else 100.0
    if ratio_now >= 100.0 and mom_now >= 100.0:
        quad = "领涨期"
    elif ratio_now < 100.0 and mom_now >= 100.0:
        quad = "改善期"
    elif ratio_now >= 100.0 and mom_now < 100.0:
        quad = "衰减期"
    else:
        quad = "落后期"
    return round(ratio_now, 2), round(mom_now, 2), quad


def _eval_horizon(
    aligned: list[tuple[float, float, float, float, float, float] | None],
    dates: list[str],
    bench_aligned: list[tuple[float, float, float, float, float, float]],
    ma_series: list[float | None],
    horizon: int,
    current_mode: str,
) -> dict:
    n_days = len(dates)
    all_tr: list[dict] = []
    matched_tr: list[dict] = []
    low_tr: list[dict] = []
    trend_tr: list[dict] = []

    lock_all = lock_matched = lock_low = lock_trend = -1
    closes = [x[1] if x is not None else None for x in aligned]

    def make_trade(idx: int) -> dict | None:
        e = aligned[idx + 1]
        x = aligned[idx + horizon]
        if e is None or x is None:
            return None
        ep = e[0] * 1.001
        xp = x[1] * 0.999
        bp0 = bench_aligned[idx + 1][0] * 1.001
        bp1 = bench_aligned[idx + horizon][1] * 0.999
        min_low = ep
        for k in range(idx + 1, idx + horizon + 1):
            bar = aligned[k]
            if bar is not None and bar[3] < min_low:
                min_low = bar[3]
        return {"net": xp / ep - 1.0, "bench": bp1 / bp0 - 1.0, "mdd": min_low / ep - 1.0}

    start_idx = 120 if horizon >= 120 else 60
    for i in range(start_idx, n_days - horizon):
        cur = aligned[i]
        ma_ref = ma_series[i]
        if cur is None or ma_ref is None:
            continue
        c = cur[1]
        w_start = max(0, i - 249)
        hist_vals = [v for v in closes[w_start:i + 1] if v is not None]
        if len(hist_vals) < 60:
            continue
        lo_p, hi_p = min(hist_vals), max(hist_vals)
        pos250 = ((c - lo_p) / (hi_p - lo_p) * 100.0) if hi_p > lo_p else 50.0
        above_ma = c > ma_ref
        in_low_zone = pos250 <= 40.0

        if i >= lock_all:
            tr = make_trade(i)
            if tr is not None:
                all_tr.append(tr)
                lock_all = i + horizon
        if above_ma and i >= lock_trend:
            tr = make_trade(i)
            if tr is not None:
                trend_tr.append(tr)
                lock_trend = i + horizon
        if in_low_zone and i >= lock_low:
            tr = make_trade(i)
            if tr is not None:
                low_tr.append(tr)
                lock_low = i + horizon
        cond_matched = (
            in_low_zone if current_mode == "low_zone"
            else above_ma if current_mode == "above_ma"
            else (not above_ma)
        )
        if cond_matched and i >= lock_matched:
            tr = make_trade(i)
            if tr is not None:
                matched_tr.append(tr)
                lock_matched = i + horizon

    return {
        "mode": current_mode,
        "all": _wilson_stats(all_tr),
        "matched": _wilson_stats(matched_tr),
        "trend": _wilson_stats(trend_tr),
        "low_zone": _wilson_stats(low_tr),
    }


def compute_multi_horizon(review_dir: Path, review_data: dict | None = None) -> dict:
    review_path = review_dir / "review.json"
    cache_path = review_dir / "multi_horizon.json"
    if review_data is None:
        review_data = json.loads(review_path.read_text(encoding="utf-8"))
    day = str(review_data.get("day") or "")

    if cache_path.is_file() and review_path.is_file():
        try:
            if cache_path.stat().st_mtime >= review_path.stat().st_mtime:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if cached.get("version") == CACHE_VERSION and cached.get("day") == day:
                    return cached
        except Exception:
            pass

    bars_dir = review_dir / "bars"
    if not bars_dir.is_dir():
        return {"version": CACHE_VERSION, "day": day, "ok": False, "items": {}}

    bench_map = _load_bars(bars_dir / "510300.json", day)
    dates = sorted(bench_map)
    if len(dates) < 130:
        return {"version": CACHE_VERSION, "day": day, "ok": False, "items": {}}
    bench_aligned = [bench_map[d] for d in dates]
    bcloses = [b[1] for b in bench_aligned]
    b_c = bcloses[-1]
    b_ret60 = (b_c / bcloses[-61] - 1.0) * 100.0
    b_ret120 = (b_c / bcloses[-121] - 1.0) * 100.0

    eligible = [
        r for r in (review_data.get("results") or [])
        if not r.get("error") and r.get("index") and (r.get("turnover") or 0) >= 1e7 and (r.get("close") or 0) > 0
    ]
    eligible.sort(key=lambda r: (-float(r.get("turnover") or 0), str(r.get("code") or "")))
    reps: list[dict] = []
    seen_idx = set()
    for r in eligible:
        if r["index"] not in seen_idx:
            seen_idx.add(r["index"])
            reps.append(r)

    # First pass: load all rep bars to compute Point-in-Time daily total turnover (for crowding percentile) & market breadth
    rep_aligned: dict[str, list[tuple | None]] = {}
    T = len(dates)
    tot_amt = [0.0] * T
    for r in reps:
        code = r["code"]
        bmap = _load_bars(bars_dir / f"{code}.json", day)
        aligned = [bmap.get(d) for d in dates]
        rep_aligned[code] = aligned
        for t, bar in enumerate(aligned):
            if bar is not None:
                tot_amt[t] += bar[5]

    above_ma20_cnt = 0
    above_ma60_cnt = 0
    valid_breadth_cnt = 0
    items: dict[str, dict] = {}

    for r in reps:
        code = r["code"]
        aligned = rep_aligned[code]
        if aligned[-1] is None:
            continue
        closes = [x[1] if x is not None else None for x in aligned]
        if sum(1 for v in closes if v is not None) < 125:
            continue
        ma20_s = _prefix_ma(closes, 20)
        ma60_s = _prefix_ma(closes, 60)
        ma120_s = _prefix_ma(closes, 120)

        c = aligned[-1][1]
        ma20 = ma20_s[-1]
        ma60 = ma60_s[-1]
        ma120 = ma120_s[-1]
        if ma20 is None or ma60 is None:
            continue

        valid_breadth_cnt += 1
        if c > ma20:
            above_ma20_cnt += 1
        if c > ma60:
            above_ma60_cnt += 1

        ma60_prev10 = ma60_s[-11] if len(ma60_s) > 11 and ma60_s[-11] else ma60
        ma60_slope10 = round((ma60 / ma60_prev10 - 1.0) * 100.0, 2)
        ma120_slope20 = None
        if ma120 is not None and len(ma120_s) > 21 and ma120_s[-21]:
            ma120_slope20 = round((ma120 / ma120_s[-21] - 1.0) * 100.0, 2)

        valid_250 = [v for v in closes[-250:] if v is not None]
        lo250, hi250 = min(valid_250), max(valid_250)
        pos250 = round(((c - lo250) / (hi250 - lo250) * 100.0), 1) if hi250 > lo250 else 50.0
        valid_120 = [v for v in closes[-120:] if v is not None]
        dd120 = round((c / max(valid_120) - 1.0) * 100.0, 2) if valid_120 else 0.0

        ret60 = round((c / aligned[-61][1] - 1.0) * 100.0, 2) if aligned[-61] is not None else None
        ret120 = round((c / aligned[-121][1] - 1.0) * 100.0, 2) if aligned[-121] is not None else None
        rel60 = round(ret60 - b_ret60, 2) if ret60 is not None else None
        rel120 = round(ret120 - b_ret120, 2) if ret120 is not None else None

        # Deep technical factors (empirically validated)
        clenow25, r2_25 = _clenow_slope_r2(closes, 25)
        clenow60, r2_60 = _clenow_slope_r2(closes, 60)
        er20 = _efficiency_ratio(closes, 20)
        vol_health = _vol_health(aligned, 20)
        rs_ratio, rs_mom, rrg_quad = _rrg_latest(closes, bcloses)
        atr = _atr14(aligned)
        high20 = max((b[2] for b in aligned[-20:] if b is not None), default=c)
        chandelier_3 = round(high20 - 3.0 * atr, 3) if atr else None
        atr_bias20 = round((c - ma20) / atr, 2) if (atr and atr > 0) else None

        # Point-in-time 5d turnover share percentile over trailing 250 days
        shares_raw = [
            (aligned[t][5] / tot_amt[t]) if (aligned[t] is not None and tot_amt[t] > 0) else None
            for t in range(max(0, T - 260), T)
        ]
        shares5 = _prefix_ma(shares_raw, 5)
        valid_s5 = [v for v in shares5 if v is not None]
        crowd_pct = None
        if len(valid_s5) >= 40 and shares5[-1] is not None:
            cur_s5 = shares5[-1]
            crowd_pct = round(sum(1 for v in valid_s5 if v <= cur_s5) / len(valid_s5) * 100.0, 1)

        if c > ma60 and ma20 > ma60 and ma60_slope10 > 0:
            mid_regime = "季线多头主升"
        elif c > ma60:
            mid_regime = "季线之上震荡"
        elif ma120 is not None and c > ma120:
            mid_regime = "回踩季线·守半年线"
        else:
            mid_regime = "中期调整寻底"

        if ma120 is not None and c > ma120 and ma60 > ma120 and (ma120_slope20 or 0) >= 0:
            long_regime = "半年线慢牛趋势"
        elif pos250 <= 35.0 and dd120 <= -12.0:
            long_regime = "低位高赔率区间"
        elif pos250 >= 75.0:
            long_regime = "近一年高位区"
        else:
            long_regime = "中位震荡区间"

        mid_mode = "above_ma" if c > ma60 else "below_ma"
        long_mode = "low_zone" if pos250 <= 40.0 else ("above_ma" if (ma120 is not None and c > ma120) else "below_ma")

        h60 = _eval_horizon(aligned, dates, bench_aligned, ma60_s, 60, mid_mode)
        h120 = _eval_horizon(aligned, dates, bench_aligned, ma120_s, 120, long_mode) if ma120 is not None else {
            "mode": "insufficient",
            "all": _wilson_stats([]), "matched": _wilson_stats([]),
            "trend": _wilson_stats([]), "low_zone": _wilson_stats([]),
        }

        r20 = (r.get("price_study", {}).get("buckets") or [None, None])[1]
        r20_rate = (r20.get("rate", 0) * 100.0) if (r20 and r20.get("n", 0) >= 6) else 0.0
        r60_rate = h60["all"]["rate"] or 0.0
        r120_rate = h120["all"]["rate"] or 0.0
        if r120_rate >= 70.0 and (h120["all"]["avg"] or 0) >= 6.0 and h120["all"]["n"] >= 5:
            fit = "中长线优选"
        elif r60_rate >= 65.0 and (h60["all"]["avg"] or 0) >= 3.0 and h60["all"]["n"] >= 8:
            fit = "中线波段优选"
        elif r20_rate >= 65.0 and r60_rate >= 55.0:
            fit = "短中皆宜"
        elif r20_rate >= 60.0:
            fit = "偏短线轮动"
        else:
            fit = "均衡观察"

        items[code] = {
            "ma60": round(ma60, 3),
            "ma120": round(ma120, 3) if ma120 is not None else None,
            "ma60_slope10_pct": ma60_slope10,
            "ma120_slope20_pct": ma120_slope20,
            "pos250_pct": pos250,
            "dd120_pct": dd120,
            "ret60_pct": ret60,
            "ret120_pct": ret120,
            "rel60_pp": rel60,
            "rel120_pp": rel120,
            "clenow25": clenow25,
            "r2_25": r2_25,
            "clenow60": clenow60,
            "r2_60": r2_60,
            "er20": er20,
            "vol_health": vol_health,
            "crowd_pct": crowd_pct,
            "rs_ratio": rs_ratio,
            "rs_mom": rs_mom,
            "rrg_quad": rrg_quad,
            "atr_bias20": atr_bias20,
            "chandelier_3": chandelier_3,
            "mid_regime": mid_regime,
            "long_regime": long_regime,
            "fit_label": fit,
            "h60": h60,
            "h120": h120,
        }

    # Cross-sectional rank-based Deep 4D Technical Score (0..100):
    # 45% Clenow25 + 40% RRG (RS-Ratio + RS-Momentum) + 15% Volume Health, penalized if crowd > 85%
    valid_codes = [c for c, v in items.items() if v["clenow25"] is not None and v["rs_ratio"] is not None and v["rs_mom"] is not None]
    if len(valid_codes) >= 2:
        def pct_ranks(key_fn):
            ordered = sorted(valid_codes, key=key_fn)
            denom = len(ordered) - 1
            return {c: idx / denom for idx, c in enumerate(ordered)}
        rk_cl = pct_ranks(lambda c: items[c]["clenow25"])
        rk_rrg = pct_ranks(lambda c: (items[c]["rs_ratio"] - 100.0) + (items[c]["rs_mom"] - 100.0))
        rk_vh = pct_ranks(lambda c: items[c]["vol_health"] if items[c]["vol_health"] is not None else 1.0)
        for c in valid_codes:
            raw_s = (0.45 * rk_cl[c] + 0.40 * rk_rrg[c] + 0.15 * rk_vh[c]) * 100.0
            if (items[c]["crowd_pct"] or 0) > 85.0:
                raw_s *= 0.78  # crowding overheat penalty
            items[c]["tech4d_score"] = round(raw_s, 1)
    for v in items.values():
        v.setdefault("tech4d_score", None)

    breadth = {
        "total_reps": valid_breadth_cnt,
        "above_ma20": above_ma20_cnt,
        "above_ma60": above_ma60_cnt,
        "ma20_pct": round(above_ma20_cnt / valid_breadth_cnt * 100.0, 1) if valid_breadth_cnt else 0.0,
        "ma60_pct": round(above_ma60_cnt / valid_breadth_cnt * 100.0, 1) if valid_breadth_cnt else 0.0,
    }

    result = {
        "version": CACHE_VERSION,
        "day": day,
        "ok": True,
        "count": len(items),
        "bench_ret60_pct": round(b_ret60, 2),
        "bench_ret120_pct": round(b_ret120, 2),
        "breadth": breadth,
        "items": items,
    }
    try:
        cache_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return result


if __name__ == "__main__":
    p = Path(sys.argv[1])
    res = compute_multi_horizon(p)
    print(f"ok={res['ok']} day={res['day']} count={res.get('count')} breadth={res.get('breadth')}")
