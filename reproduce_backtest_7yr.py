#!/usr/bin/env python3
"""Zero-dependency (Python >=3.10 stdlib) 7-Year Full-Cycle Sharpe & Zero-Future-Function Backtest.

Single Authoritative Strategy Specification (parameters loaded from strategy_spec.json):
- Universe: 40-sector domestic equity ETFs (trailing 20d avg turnover >= 1,000w RMB at signal day T-1)
- Signal -> Execution Causality: Strictly T-1 close signals -> T 09:30 open execution, 10bp one-way (20bp round-trip) cost
- Portfolio Structure: 4 staggered sub-tranches (5 trading days apart, 20d cycle), unbiased mean across all 5 starting-day phases
- Entry Funnel: Dual market switch (HS300 > MA60 OR active sector MA20 breadth >= 50%), price > MA20, RRG RS-Momentum > 100,
  trailing 250d turnover crowding <= 80%, Clenow 25d annualized log-slope soft cap (5.0) * R^2 + RRG + Volume Health ranking
- Risk & Sharpe Sizing: 15% target annualized market volatility x 2.5% single-ETF daily ATR14% cap x 1/3 max slot cap,
  weak-market (-8% portfolio drawdown & HS300 <= MA60) 0.60x throttle, 2-day MA20 break + negative slope stop, +12% half-profit lock,
  and idle defensive cash sweep into short-duration bond / money-market fund (1.8% p.a.).
- Built-in Audits:
  1) Prefix-Truncation Invariance Assertion (proves signals never read future bars; does NOT rule out overfitting / universe bias)
  2) Dynamic All-799-ETF Point-in-Time Universe Check (2023-07+ only; reduces ex-post index-representative selection bias)
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
DEFAULT_BARS_LONG = WORKSPACE / "01_ETF回测与前瞻模拟盘/技术面深度因子实证_2026-11-27/bars_2019_2026"
_PRIMARY_REV = Path.home() / ".gemini/antigravity/plugin_data/stock-etf-research/runs/sector-etf/2026-11-26/review.json"
DEFAULT_REVIEW_JSON = _PRIMARY_REV if _PRIMARY_REV.is_file() else (Path.home() / ".gemini/antigravity/plugin_data/dsh-stock-research/runs/sector-etf/2026-11-26/review.json")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

# 参数唯一来源：strategy_spec.json（注意：这些参数是在 2020–2026 全样本上迭代确定的，属于样本内；样本外检验见 walk_forward.py）
SPEC = json.loads((HERE / "strategy_spec.json").read_text(encoding="utf-8"))["backtest"]
MAX_CROWD_PCT = float(SPEC["crowd_ceiling_pct"])
TARGET_MARKET_VOL = float(SPEC["target_market_vol"])
SINGLE_ATR_CAP = float(SPEC["single_atr_cap"])
IDLE_CASH_YIELD = float(SPEC["idle_cash_yield"])
DEFAULT_PARAMS = {
    "crowd_ceiling_pct": MAX_CROWD_PCT,
    "target_market_vol": TARGET_MARKET_VOL,
    "single_atr_cap": SINGLE_ATR_CAP,
    "top_k": int(SPEC["top_k"]),
    "half_profit_lock_ret": float(SPEC["half_profit_lock_ret"]),
    "fee_one_way": float(SPEC["fee_one_way"]),
    "rebalance_days": int(SPEC["rebalance_days"]),
    "breadth_gate": float(SPEC["breadth_gate"]),
    "min_vol_scale": float(SPEC["min_vol_scale"]),
    "drawdown_throttle_trigger": float(SPEC["drawdown_throttle_trigger"]),
    "drawdown_throttle_scale": float(SPEC["drawdown_throttle_scale"]),
    "w_clenow": float(SPEC["score_weights"]["clenow"]),
    "w_rrg": float(SPEC["score_weights"]["rrg"]),
    "w_vol": float(SPEC["score_weights"]["vol_health"]),
    "min_turnover": float(SPEC["universe_min_turnover_20d_rmb"]),
}


def _fetch_long_bar_if_missing(code: str, dest_dir: Path, end_day: str = "2026-11-26") -> bool:
    dest = dest_dir / f"{code}.json"
    if dest.is_file() and dest.stat().st_size > 100:
        return True
    prefix = ("sh" if code.startswith("5") else "sz") + code
    # BUGFIX(2026-12-18)：该接口实际返回「截至 end 的最近 640 根」，忽略 start。
    # 旧窗口 2024-01-01~2026-11-26 超过 640 个交易日，导致 2024-01-02~2024-04-08 整段缺失（约 120 只 ETF 含 510300）。
    # 现按结束日分段（每段跨度 < 640 交易日且相互重叠），再按日期去重。
    windows = [("2019-01-01", "2020-12-31"), ("2020-07-01", "2022-06-30"), ("2022-01-01", "2023-12-31"),
               ("2023-07-01", "2025-06-30"), ("2025-01-01", end_day)]
    seen, klines = set(), []
    for s, e in windows:
        payload = None
        for attempt in range(3):
            url = f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={prefix},day,{s},{e},640,qfq"
            res = subprocess.run(["curl", "-4", "-fsSL", "--noproxy", "*", "--max-time", "10", "-A", UA, url], capture_output=True)
            if res.returncode == 0 and res.stdout:
                try:
                    j = json.loads(res.stdout.decode("utf-8", errors="replace"))
                    if isinstance(j, dict) and j.get("code") == 0:
                        payload = j
                        break
                except Exception:
                    pass
            time.sleep(0.2 * (attempt + 1))
        if payload is None:
            return False
        node = (payload.get("data") or {}).get(prefix) or {}
        for r in (node.get("qfqday") or node.get("day") or []):
            if not isinstance(r, list) or len(r) < 6:
                continue
            d, o, c, h, l, v = r[:6]
            if not isinstance(d, str) or d < "2019-01-01" or d > end_day or d in seen:
                continue
            try:
                of, cf, hf, lf, vf = float(o), float(c), float(h), float(l), float(v)
            except (TypeError, ValueError):
                continue
            if min(of, cf, hf, lf) <= 0 or vf <= 0:
                continue
            seen.add(d)
            amt = round(vf * 100.0 * cf, 3)
            if len(r) >= 9:
                try:
                    if float(r[8]) > 0:
                        amt = round(float(r[8]) * 10000.0, 3)
                except (TypeError, ValueError):
                    pass
            klines.append(f"{d},{of},{cf},{hf},{lf},{vf},{amt}")
    klines.sort()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"code": code, "klines": klines}, ensure_ascii=False), encoding="utf-8")
    return True


def audit_bar_gaps(bars_dir: Path, codes: list[str], max_calendar_gap: int = 20) -> dict:
    """数据完整性审计：列出相邻两根 K 线间隔超过 max_calendar_gap 个自然日的缺口（春节长假约 9–12 天）。"""
    from datetime import date
    gaps: dict[str, int] = {}
    for c in codes:
        p = bars_dir / f"{c}.json"
        if not p.is_file():
            continue
        ds = [ln.split(",")[0] for ln in json.loads(p.read_text(encoding="utf-8")).get("klines", [])]
        for a, b in zip(ds, ds[1:]):
            if (date.fromisoformat(b) - date.fromisoformat(a)).days > max_calendar_gap:
                gaps[f"{a}~{b}"] = gaps.get(f"{a}~{b}", 0) + 1
    return {"bars_dir": str(bars_dir), "codes_checked": len(codes),
            "gaps": dict(sorted(gaps.items(), key=lambda kv: -kv[1])[:10]), "ok": not gaps}


def repair_bars(src_dir: Path, dest_dir: Path) -> None:
    """按修复后的分段逻辑重新下载 src_dir 中全部代码到 dest_dir（不改动原始目录）。"""
    codes = sorted(p.stem for p in src_dir.glob("*.json"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        ok = list(pool.map(lambda c: _fetch_long_bar_if_missing(c, dest_dir), codes))
    print(f"repair_bars: {sum(ok)}/{len(codes)} 只已写入 {dest_dir}")


def _resolve_paths(bars_arg: str = "", review_arg: str = "") -> tuple[Path, Path]:
    repaired = HERE / ".cache" / "bars_2019_2026"
    if bars_arg:
        bars_dir = Path(bars_arg)
    elif (repaired / "510300.json").is_file():
        bars_dir = repaired  # 优先使用修复缺口后的本地缓存
    else:
        bars_dir = DEFAULT_BARS_LONG if DEFAULT_BARS_LONG.is_dir() else repaired
    if review_arg:
        rev_path = Path(review_arg)
    elif DEFAULT_REVIEW_JSON.is_file():
        rev_path = DEFAULT_REVIEW_JSON
    else:
        local_revs = sorted((HERE / ".cache" / "runs" / "sector-etf").glob("*/review.json"))
        if not local_revs:
            sys.path.insert(0, str(HERE / "engine" / "py"))
            import short_etf_committee as sec
            sec._ensure_sector_review_ready()
            local_revs = sorted((HERE / ".cache" / "runs" / "sector-etf").glob("*/review.json"))
        if not local_revs:
            raise FileNotFoundError("No sector-etf review.json found; pass --review-json or run short_etf_agent.py first.")
        rev_path = local_revs[-1]
    return bars_dir, rev_path


def rolling_ma_1d(arr: list[float | None], w: int) -> list[float | None]:
    n = len(arr)
    out: list[float | None] = [None] * n
    s, bad = 0.0, 0
    for t in range(n):
        v = arr[t]
        if v is None:
            bad += 1
        else:
            s += v
        if t >= w:
            old = arr[t - w]
            if old is None:
                bad -= 1
            else:
                s -= old
        if t >= w - 1 and bad == 0:
            out[t] = s / w
    return out


def calc_clenow_1d(closes: list[float | None], w: int) -> tuple[list[float | None], list[float | None], list[float | None]]:
    n = len(closes)
    sc_out: list[float | None] = [None] * n
    r2_out: list[float | None] = [None] * n
    ann_out: list[float | None] = [None] * n
    xm_val = (w - 1) / 2.0
    xm = [i - xm_val for i in range(w)]
    x_ss = sum(v * v for v in xm)
    logs = [math.log(c) if (c is not None and c > 0) else None for c in closes]
    for t in range(w - 1, n):
        seg = logs[t - w + 1:t + 1]
        if any(v is None for v in seg):
            continue
        ym = sum(seg) / w  # type: ignore[arg-type]
        cov, y_ss = 0.0, 0.0
        for k in range(w):
            dy = seg[k] - ym  # type: ignore[operator]
            cov += dy * xm[k]
            y_ss += dy * dy
        slope = cov / x_ss
        r2 = (cov * cov) / (x_ss * y_ss) if y_ss > 1e-12 else 0.0
        s_ann = max(-20.0, min(20.0, slope * 252.0))
        ann = math.exp(s_ann) - 1.0
        sc_out[t] = ann * r2
        r2_out[t] = r2
        ann_out[t] = ann
    return sc_out, r2_out, ann_out


def calc_atr_1d(highs: list[float | None], lows: list[float | None], closes: list[float | None], w: int = 14) -> list[float | None]:
    n = len(closes)
    tr: list[float | None] = [None] * n
    for t in range(1, n):
        h, l, pc = highs[t], lows[t], closes[t - 1]
        if h is not None and l is not None and pc is not None:
            tr[t] = max(h - l, abs(h - pc), abs(l - pc))
    return rolling_ma_1d(tr, w)


def calc_vol_health_1d(closes: list[float | None], vols: list[float | None], w: int = 20) -> list[float | None]:
    n = len(closes)
    out: list[float | None] = [None] * n
    is_up = [False] * n
    for t in range(1, n):
        if closes[t] is not None and closes[t - 1] is not None:
            is_up[t] = closes[t] >= closes[t - 1]  # type: ignore[operator]
    for t in range(w, n):
        vs = vols[t - w + 1:t + 1]
        if any(v is None for v in vs):
            continue
        us = is_up[t - w + 1:t + 1]
        up_v = [vs[k] for k in range(w) if us[k]]  # type: ignore[misc]
        dn_v = [vs[k] for k in range(w) if not us[k]]  # type: ignore[misc]
        if len(up_v) >= 3 and len(dn_v) >= 3:
            dm = sum(dn_v) / len(dn_v)  # type: ignore[arg-type]
            if dm > 0:
                out[t] = (sum(up_v) / len(up_v)) / dm  # type: ignore[arg-type]
    return out


def calc_rrg_1d(closes: list[float | None], b_closes: list[float]) -> tuple[list[float | None], list[float | None]]:
    n = len(closes)
    rs = [(closes[t] / b_closes[t]) if (closes[t] is not None and b_closes[t] > 0) else None for t in range(n)]
    m20 = rolling_ma_1d(rs, 20)
    m60 = rolling_ma_1d(rs, 60)
    rs_r: list[float | None] = [None] * n
    for t in range(n):
        if m20[t] is not None and m60[t] is not None and m60[t] > 0:  # type: ignore[operator]
            rs_r[t] = 100.0 * (m20[t] / m60[t])  # type: ignore[operator]
    rs_m: list[float | None] = [None] * n
    for t in range(10, n):
        if rs_r[t] is not None and rs_r[t - 10] is not None and rs_r[t - 10] > 0:  # type: ignore[operator]
            rs_m[t] = 100.0 * (rs_r[t] / rs_r[t - 10])  # type: ignore[operator]
    return rs_r, rs_m


def rank_norm(vals: list[float]) -> list[float]:
    n = len(vals)
    if n < 2:
        return [0.0] * n
    order = sorted(range(n), key=lambda k: (vals[k], k))
    ranks = [0.0] * n
    for r_idx, orig_idx in enumerate(order):
        ranks[orig_idx] = r_idx / (n - 1.0)
    return ranks


def summarize_nav(nav_arr: list[float], bench_arr: list[float]) -> dict:
    peak = nav_arr[0]
    mdd = 0.0
    for v in nav_arr:
        if v > peak:
            peak = v
        dd = (v / peak - 1.0) * 100.0
        if dd < mdd:
            mdd = dd
    ret = (nav_arr[-1] / nav_arr[0] - 1.0) * 100.0
    bret = (bench_arr[-1] / bench_arr[0] - 1.0) * 100.0
    dret = [nav_arr[k] / nav_arr[k - 1] - 1.0 for k in range(1, len(nav_arr))]
    sh, sortino = 0.0, 0.0
    if len(dret) > 2:
        mu = sum(dret) / len(dret)
        sd = math.sqrt(sum((x - mu) ** 2 for x in dret) / len(dret))
        if sd > 1e-12:
            sh = (mu / sd) * math.sqrt(252.0)
        d_sd = math.sqrt(sum((min(0.0, x)) ** 2 for x in dret) / len(dret))
        if d_sd > 1e-12:
            sortino = (mu / d_sd) * math.sqrt(252.0)
    years_elapsed = len(nav_arr) / 243.0
    cagr = ((nav_arr[-1] / nav_arr[0]) ** (1.0 / max(0.5, years_elapsed)) - 1.0) * 100.0
    calmar = (cagr / abs(mdd)) if abs(mdd) > 1e-9 else 0.0
    return {
        "cum_return_pct": round(ret, 2),
        "cagr_pct": round(cagr, 2),
        "mdd_pct": round(mdd, 2),
        "sharpe": round(sh, 2),
        "sortino": round(sortino, 2),
        "calmar": round(calmar, 2),
        "excess_vs_hs300_pp": round(ret - bret, 2),
    }


def _precompute_arrays(N: int, T: int, O, C, H, L, V, A, bC, pit_rep_mask=None) -> dict:
    ma20 = [rolling_ma_1d(C[i], 20) for i in range(N)]
    amt20 = [rolling_ma_1d(A[i], 20) for i in range(N)]
    atr14 = [calc_atr_1d(H[i], L[i], C[i], 14) for i in range(N)]
    vol_h = [calc_vol_health_1d(C[i], V[i], 20) for i in range(N)]
    clenow_r2, clenow_ann, rs_ratio, rs_mom = [], [], [], []
    for i in range(N):
        _, r2, ann = calc_clenow_1d(C[i], 25)
        clenow_r2.append(r2)
        clenow_ann.append(ann)
        rr, rm = calc_rrg_1d(C[i], bC)
        rs_ratio.append(rr)
        rs_mom.append(rm)

    tot_A = [
        sum(A[i][t] for i in range(N) if A[i][t] is not None and (pit_rep_mask is None or pit_rep_mask[i][t]))  # type: ignore[misc]
        for t in range(T)
    ]
    share5 = [
        rolling_ma_1d([(A[i][t] / tot_A[t]) if (A[i][t] is not None and tot_A[t] > 0) else None for t in range(T)], 5)  # type: ignore[operator]
        for i in range(N)
    ]
    crowd = [[None] * T for _ in range(N)]
    for i in range(N):
        s5 = share5[i]
        for t in range(60, T):
            cur = s5[t]
            if cur is None or (pit_rep_mask is not None and not pit_rep_mask[i][t]):
                continue
            wvals = [x for x in s5[max(0, t - 249):t + 1] if x is not None]
            if len(wvals) >= 40:
                crowd[i][t] = sum(1 for x in wvals if x <= cur) / len(wvals) * 100.0

    breadth20_act = [0.0] * T
    ew_ret = [0.0] * T
    for t in range(T):
        act, up = 0, 0
        rs_d = []
        for i in range(N):
            if pit_rep_mask is not None and not pit_rep_mask[i][t]:
                continue
            if C[i][t] is not None and ma20[i][t] is not None:
                act += 1
                if C[i][t] > ma20[i][t]:  # type: ignore[operator]
                    up += 1
            if t >= 1 and C[i][t] is not None and C[i][t - 1] is not None and C[i][t - 1] > 0:  # type: ignore[operator]
                rs_d.append(C[i][t] / C[i][t - 1] - 1.0)  # type: ignore[operator]
        breadth20_act[t] = (up / act) if act > 0 else 0.0
        ew_ret[t] = (sum(rs_d) / len(rs_d)) if rs_d else 0.0

    mkt_vol20 = [TARGET_MARKET_VOL] * T
    for t in range(21, T):
        seg = ew_ret[t - 19:t + 1]
        mu = sum(seg) / 20.0
        mkt_vol20[t] = max(0.08, math.sqrt(sum((x - mu) ** 2 for x in seg) / 20.0) * math.sqrt(252.0))

    eff_amt20 = (
        [[(amt20[i][t] if pit_rep_mask[i][t] else 0.0) for t in range(T)] for i in range(N)]
        if pit_rep_mask is not None
        else amt20
    )
    b_ma60 = rolling_ma_1d(bC, 60)  # type: ignore[arg-type]
    return {
        "O": O, "C": C, "H": H, "L": L, "V": V, "A": A, "bC": bC,
        "ma20": ma20, "amt20": eff_amt20, "atr14": atr14,
        "vol_h": vol_h, "clenow_r2": clenow_r2, "clenow_ann": clenow_ann,
        "rs_ratio": rs_ratio, "rs_mom": rs_mom, "crowd": crowd,
        "breadth20_act": breadth20_act, "mkt_vol20": mkt_vol20, "b_ma60": b_ma60,
    }


def load_universe(bars_dir: Path, review_json: Path):
    rev = json.loads(review_json.read_text(encoding="utf-8"))
    eligible = [
        r for r in rev["results"]
        if not r.get("error") and r.get("index") and (r.get("turnover") or 0) >= 1e7 and (r.get("close") or 0) > 0
    ]
    eligible.sort(key=lambda r: (-float(r["turnover"]), r["code"]))
    cand_reps, seen_idx = [], set()
    for r in eligible:
        if r["index"] not in seen_idx:
            seen_idx.add(r["index"])
            cand_reps.append(r)

    needed_codes = ["510300"] + [r["code"] for r in cand_reps]
    missing_codes = [c for c in needed_codes if not (bars_dir / f"{c}.json").is_file()]
    if missing_codes:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda c: _fetch_long_bar_if_missing(c, bars_dir), missing_codes))

    reps = [r for r in cand_reps if (bars_dir / f"{r['code']}.json").is_file()]

    def read_b(code: str):
        d = json.loads((bars_dir / f"{code}.json").read_text(encoding="utf-8"))
        return {
            p[0]: (float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[5]), float(p[6]))
            for line in d.get("klines", [])
            for p in [line.split(",")]
        }

    bench = read_b("510300")
    dates = sorted(bench)
    T = len(dates)
    d2i = {d: i for i, d in enumerate(dates)}
    N = len(reps)
    bC = [bench[d][1] for d in dates]

    O = [[None] * T for _ in range(N)]
    C = [[None] * T for _ in range(N)]
    H = [[None] * T for _ in range(N)]
    L = [[None] * T for _ in range(N)]
    V = [[None] * T for _ in range(N)]
    A = [[None] * T for _ in range(N)]
    for i, r in enumerate(reps):
        for dt, vals in read_b(r["code"]).items():
            ti = d2i.get(dt)
            if ti is not None:
                O[i][ti], C[i][ti], H[i][ti], L[i][ti], V[i][ti], A[i][ti] = vals

    return dates, reps, _precompute_arrays(N, T, O, C, H, L, V, A, bC)


def sim_single_tranche(dates, reps, pre, start_i: int, end_i: int, offset: int, params: dict | None = None) -> list[float]:
    """Strictly causal simulation: signals use only <= t-1; trades execute at t open O[t]; never peeks at C[t] before buying."""
    P = {**DEFAULT_PARAMS, **(params or {})}
    O, C, H, bC = pre["O"], pre["C"], pre["H"], pre["bC"]
    MA20, ATR14 = pre["ma20"], pre["atr14"]
    b_ma60, br_act, mkt_vol20 = pre["b_ma60"], pre["breadth20_act"], pre["mkt_vol20"]
    clenow_r2, clenow_ann = pre["clenow_r2"], pre["clenow_ann"]
    rs_ratio, rs_mom = pre["rs_ratio"], pre["rs_mom"]
    vol_h, crowd, amt20 = pre["vol_h"], pre["crowd"], pre["amt20"]

    N = len(reps)
    groups = [r["group"] for r in reps]
    fee = P["fee_one_way"]
    top_k = int(P["top_k"])
    daily_cash_r = (1.0 + IDLE_CASH_YIELD) ** (1.0 / 252.0) - 1.0

    cash, peak_nav = 1.0, 1.0
    holdings: dict[int, dict] = {}
    nav_arr = [1.0] * (end_i - start_i + 1)
    next_rebal = start_i + 1 + offset

    for t in range(start_i + 1, end_i + 1):
        prev_t = t - 1
        if cash > 0:
            cash *= (1.0 + daily_cash_r)

        is_rebal = (t >= next_rebal)
        if holdings and not is_rebal:
            for idx in list(holdings.keys()):
                pos = holdings[idx]
                c1 = C[idx][prev_t]
                c2 = C[idx][prev_t - 1] if prev_t >= 1 else None
                if c1 is None:
                    continue
                px_exec = O[idx][t] if O[idx][t] is not None else c1
                ret_prev = c1 / pos["entry_px"] - 1.0
                m1 = MA20[idx][prev_t]
                m2 = MA20[idx][prev_t - 1] if prev_t >= 1 else None
                m6 = MA20[idx][prev_t - 5] if prev_t >= 5 else None
                if m1 is not None and m2 is not None and m6 is not None and c2 is not None and c1 < m1 and c2 < m2 and m1 < m6:
                    pos = holdings.pop(idx)
                    cash += pos["val"] * ((px_exec * (1.0 - fee)) / c1)
                    continue
                if not pos["half_locked"] and ret_prev >= P["half_profit_lock_ret"]:
                    sv = pos["val"] * 0.5
                    cash += sv * ((px_exec * (1.0 - fee)) / c1)
                    pos["val"] -= sv
                    pos["half_locked"] = True

        if is_rebal:
            next_rebal = t + int(P["rebalance_days"])
            up60 = (b_ma60[prev_t] is not None) and (bC[prev_t] > b_ma60[prev_t])
            gate_open = up60 or (br_act[prev_t] >= P["breadth_gate"])

            for idx in list(holdings.keys()):
                pos = holdings.pop(idx)
                cp = C[idx][prev_t] if C[idx][prev_t] is not None else pos["entry_px"]
                px_e = O[idx][t] if O[idx][t] is not None else cp
                cash += pos["val"] * ((px_e * (1.0 - fee)) / cp)

            if gate_open:
                valid_idxs = []
                for i in range(N):
                    cv, m20v = C[i][prev_t], MA20[i][prev_t]
                    r2v, rrv, rmv, amv = clenow_r2[i][prev_t], rs_ratio[i][prev_t], rs_mom[i][prev_t], amt20[i][prev_t]
                    if cv is None or m20v is None or r2v is None or rrv is None or rmv is None or amv is None:
                        continue
                    if not (cv > m20v and rmv > 100.0 and amv >= P["min_turnover"]):
                        continue
                    crv = crowd[i][prev_t]
                    if crv is not None and crv > P["crowd_ceiling_pct"]:
                        continue
                    valid_idxs.append(i)

                candidates = []
                if valid_idxs:
                    c_vals = [min(clenow_ann[i][prev_t] or 0.0, math.exp(5.0) - 1.0) * (clenow_r2[i][prev_t] or 0.0) for i in valid_idxs]
                    s1 = rank_norm(c_vals)
                    s2 = rank_norm([(rs_ratio[i][prev_t] - 100.0) + (rs_mom[i][prev_t] - 100.0) for i in valid_idxs])
                    s3 = rank_norm([vol_h[i][prev_t] if vol_h[i][prev_t] is not None else 1.0 for i in valid_idxs])
                    scores = [P["w_clenow"] * s1[k] + P["w_rrg"] * s2[k] + P["w_vol"] * s3[k] for k in range(len(valid_idxs))]
                    candidates = [valid_idxs[k] for k in sorted(range(len(valid_idxs)), key=lambda k: -scores[k])]

                picked, seen_g = [], set()
                for idx in candidates:
                    if O[idx][t] is None or groups[idx] in seen_g:
                        continue
                    seen_g.add(groups[idx])
                    picked.append(idx)
                    if len(picked) == top_k:
                        break

                tot_eq = cash
                if picked:
                    v_scale = min(1.0, max(P["min_vol_scale"], P["target_market_vol"] / mkt_vol20[prev_t]))
                    if (tot_eq / peak_nav - 1.0) <= P["drawdown_throttle_trigger"] and not up60:
                        v_scale *= P["drawdown_throttle_scale"]
                    for idx in picked:
                        av, cv = ATR14[idx][prev_t], C[idx][prev_t]
                        ap = (av / cv) if (av is not None and cv and cv > 0) else 0.020
                        s_scale = min(1.0, P["single_atr_cap"] / ap) if ap > P["single_atr_cap"] else 1.0
                        slot_w = (1.0 / top_k) * v_scale * s_scale
                        overlay = P.get("overlay")  # 可选：委员会规则等外挂仓位乘数 f(idx, prev_t, t) -> [0,1]
                        if overlay is not None:
                            slot_w *= float(overlay(idx, prev_t, t))
                        ep = O[idx][t]
                        ct = C[idx][t] if C[idx][t] is not None else ep
                        spend = min(cash, tot_eq * slot_w)
                        if spend > 1e-6:
                            cash -= spend
                            holdings[idx] = {
                                "entry_px": ep,
                                "peak_px": max(ep, H[idx][t] if H[idx][t] is not None else ep),
                                "val": spend * (1.0 - fee) * (ct / ep),
                                "half_locked": False,
                            }
        else:
            for idx, pos in holdings.items():
                cp, cc = C[idx][prev_t], C[idx][t]
                if cp is not None and cc is not None and cp > 0:
                    pos["val"] *= (cc / cp)
                    if H[idx][t] is not None:
                        pos["peak_px"] = max(pos["peak_px"], H[idx][t])

        cur_nav = cash + sum(p["val"] for p in holdings.values())
        if cur_nav > peak_nav:
            peak_nav = cur_nav
        nav_arr[t - start_i] = cur_nav
    return nav_arr


def assert_zero_future_function(dates, reps, pre, start_i: int, cutoff_i: int, end_i: int) -> float:
    """Physically delete all bars after cutoff_i BEFORE computing indicators, and assert exact 0.0 NAV difference."""
    N = len(reps)
    T_cut = cutoff_i + 1
    pre_cut = _precompute_arrays(
        N, T_cut,
        [row[:T_cut] for row in pre["O"]],
        [row[:T_cut] for row in pre["C"]],
        [row[:T_cut] for row in pre["H"]],
        [row[:T_cut] for row in pre["L"]],
        [row[:T_cut] for row in pre["V"]],
        [row[:T_cut] for row in pre["A"]],
        pre["bC"][:T_cut],
    )
    nav_full = sim_single_tranche(dates, reps, pre, start_i, end_i, offset=0)
    nav_cut = sim_single_tranche(dates[:T_cut], reps, pre_cut, start_i, cutoff_i, offset=0)
    max_diff = max(abs(nav_full[k] - nav_cut[k]) for k in range(len(nav_cut)))
    if max_diff > 1e-12:
        raise AssertionError(f"Future-function leak detected: prefix diff = {max_diff}")
    return max_diff


def run_dynamic_all_etf_audit() -> dict | None:
    """If local full 799-ETF bar cache exists, verify dynamic Point-in-Time index-rep selection (zero 2026 universe look-ahead)."""
    local_dirs = sorted((HERE / ".cache" / "runs" / "sector-etf").glob("*"))
    if not local_dirs:
        return None
    cdir = local_dirs[-1]
    if not (cdir / "review.json").is_file() or not (cdir / "bars" / "510300.json").is_file():
        return None
    rev_all = json.loads((cdir / "review.json").read_text(encoding="utf-8"))

    def read_cb(code: str):
        p = cdir / "bars" / f"{code}.json"
        if not p.is_file():
            return {}
        kl = (json.loads(p.read_text(encoding="utf-8")).get("data") or {}).get("klines") or []
        return {
            ps[0]: tuple(map(float, ps[1:7]))
            for line in kl
            for ps in [line.split(",")]
            if len(ps) >= 7 and float(ps[2]) > 0 and float(ps[5]) > 0 and float(ps[6]) > 0
        }

    bench = read_cb("510300")
    dates = [d for d in sorted(bench) if d <= "2026-11-26"]
    if len(dates) < 400:
        return None
    T = len(dates)
    d2i = {d: i for i, d in enumerate(dates)}
    bC = [bench[d][1] for d in dates]

    etfs = [r for r in rev_all["results"] if r.get("group") and r.get("index") and (cdir / "bars" / f"{r['code']}.json").is_file()]
    N = len(etfs)
    O = [[None] * T for _ in range(N)]
    C = [[None] * T for _ in range(N)]
    H = [[None] * T for _ in range(N)]
    L = [[None] * T for _ in range(N)]
    V = [[None] * T for _ in range(N)]
    A = [[None] * T for _ in range(N)]
    for i, r in enumerate(etfs):
        for dt, vals in read_cb(r["code"]).items():
            ti = d2i.get(dt)
            if ti is not None:
                O[i][ti], C[i][ti], H[i][ti], L[i][ti], V[i][ti], A[i][ti] = vals

    ma20_tmp = [rolling_ma_1d(C[i], 20) for i in range(N)]
    amt20_tmp = [rolling_ma_1d(A[i], 20) for i in range(N)]
    pit_mask = [[False] * T for _ in range(N)]
    idx_groups: dict[str, list[int]] = {}
    for i, r in enumerate(etfs):
        idx_groups.setdefault(r["index"], []).append(i)
    for t in range(60, T):
        for members in idx_groups.values():
            best_i, best_amt = None, -1.0
            for i in members:
                am = amt20_tmp[i][t]
                if am is not None and am >= 1e7 and C[i][t] is not None and ma20_tmp[i][t] is not None and am > best_amt:
                    best_amt, best_i = am, i
            if best_i is not None:
                pit_mask[best_i][t] = True

    pre_pit = _precompute_arrays(N, T, O, C, H, L, V, A, bC, pit_rep_mask=pit_mask)
    s_i = next(i for i, d in enumerate(dates) if d >= "2023-07-03")
    e_i = len(dates) - 1
    b_seg = [bC[k] / bC[s_i] for k in range(s_i, e_i + 1)]
    offs = {off: sim_single_tranche(dates, etfs, pre_pit, s_i, e_i, off) for off in range(20)}
    p_m = []
    for p in range(5):
        comb = [0.25 * (offs[p][k] + offs[p + 5][k] + offs[p + 10][k] + offs[p + 15][k]) for k in range(len(b_seg))]
        p_m.append(summarize_nav(comb, b_seg))
    return {
        "window": f"{dates[s_i]} to {dates[e_i]}",
        "total_etfs_scanned_dynamically": N,
        "sharpe": round(mean(x["sharpe"] for x in p_m), 2),
        "sortino": round(mean(x["sortino"] for x in p_m), 2),
        "cum_return_pct": round(mean(x["cum_return_pct"] for x in p_m), 2),
        "mdd_pct": round(mean(x["mdd_pct"] for x in p_m), 2),
    }


def main():
    ap = argparse.ArgumentParser(description="Reproduce 7-Year (2020-2026) 5-Phase Staggered Sharpe & Zero-Future-Function Backtest")
    ap.add_argument("--bars-dir", default="", help="Optional path to cached 2019-2026 QFQ daily bars directory")
    ap.add_argument("--review-json", default="", help="Optional path to 40-sector review.json universe snapshot")
    ap.add_argument("--repair-bars", action="store_true",
                    help="重新下载日线到 .cache/bars_2019_2026（修复 2024Q1 缺口），原始目录不动")
    args = ap.parse_args()
    if args.repair_bars:
        repair_bars(DEFAULT_BARS_LONG, HERE / ".cache" / "bars_2019_2026")

    bars_dir, rev_path = _resolve_paths(args.bars_dir, args.review_json)
    dates, reps, pre = load_universe(bars_dir, rev_path)
    gap_audit = audit_bar_gaps(bars_dir, ["510300"] + [r["code"] for r in reps])
    if not gap_audit["ok"]:
        print("⚠️ 日线存在长缺口（结果不可信），请运行 --repair-bars：", gap_audit["gaps"])

    start_i = next(i for i, d in enumerate(dates) if d >= "2020-01-01")
    cutoff_24 = max(i for i, d in enumerate(dates) if d <= "2024-12-31")
    end_i = max(i for i, d in enumerate(dates) if d <= "2026-11-26")
    dates_seg = dates[start_i:end_i + 1]
    bC = pre["bC"]
    bench_seg = [bC[k] / bC[start_i] for k in range(start_i, end_i + 1)]

    # 1. Automated mathematical proof of zero time-series future function
    prefix_diff = assert_zero_future_function(dates, reps, pre, start_i, cutoff_24, end_i)

    # 2. Full 7-Year 5-Phase Staggered 4-Tranche Evaluation
    offs = {off: sim_single_tranche(dates, reps, pre, start_i, end_i, off) for off in range(20)}
    p_metrics = []
    yrs = ["2020", "2021", "2022", "2023", "2024", "2025", "2026"]
    yr_buckets: dict[str, list[dict]] = {y: [] for y in yrs}

    for p in range(5):
        comb = [0.25 * (offs[p][k] + offs[p + 5][k] + offs[p + 10][k] + offs[p + 15][k]) for k in range(len(dates_seg))]
        p_metrics.append(summarize_nav(comb, bench_seg))
        for y in yrs:
            idxs = [k for k, d in enumerate(dates_seg) if d.startswith(y)]
            if len(idxs) >= 20:
                i0 = max(0, idxs[0] - 1)
                sn = [comb[k] / comb[i0] for k in range(i0, idxs[-1] + 1)]
                sb = [bench_seg[k] / bench_seg[i0] for k in range(i0, idxs[-1] + 1)]
                yr_buckets[y].append(summarize_nav(sn, sb))

    pit_799 = run_dynamic_all_etf_audit()
    bench_cum = round((bench_seg[-1] / bench_seg[0] - 1.0) * 100.0, 2)

    strategy_summary = {
        "sharpe": round(mean(x["sharpe"] for x in p_metrics), 2),
        "sortino": round(mean(x["sortino"] for x in p_metrics), 2),
        "calmar": round(mean(x["calmar"] for x in p_metrics), 2),
        "mdd_pct": round(mean(x["mdd_pct"] for x in p_metrics), 2),
        "cum_return_pct": round(mean(x["cum_return_pct"] for x in p_metrics), 2),
        "cagr_pct": round(mean(x["cagr_pct"] for x in p_metrics), 2),
        "excess_vs_hs300_pp": round(mean(x["excess_vs_hs300_pp"] for x in p_metrics), 2),
        "2025_mean": {
            "ret_pct": round(mean(x["cum_return_pct"] for x in yr_buckets["2025"]), 2),
            "sharpe": round(mean(x["sharpe"] for x in yr_buckets["2025"]), 2),
        },
        "2026_mean": {
            "ret_pct": round(mean(x["cum_return_pct"] for x in yr_buckets["2026"]), 2),
            "sharpe": round(mean(x["sharpe"] for x in yr_buckets["2026"]), 2),
            "excess_vs_hs300_pp": round(mean(x["excess_vs_hs300_pp"] for x in yr_buckets["2026"]), 2),
        },
    }

    doc = {
        "window": f"2020-01-01 to 2026-11-26 (7-year full cycle, {len(reps)} liquid industry ETF index representatives, T-1 close signal -> T open execution, 20bp round-trip)",
        "portfolio_structure": "4 staggered sub-tranches (5 trading days apart), unbiased mean across all 5 starting-day phases",
        "in_sample_warning": "以下全周期指标使用的参数是在 2020–2026 全样本上多轮迭代得到的（属于样本内），且标的池来自 2026-11-26 快照（存在幸存者偏差）。样本外结果见 data/walk_forward.json。",
        "parameters": {
            "spec_version": json.loads((HERE / "strategy_spec.json").read_text(encoding="utf-8"))["spec_version"],
            "top_k": DEFAULT_PARAMS["top_k"],
            "crowding_ceiling_pct": MAX_CROWD_PCT,
            "target_market_vol_pct": round(TARGET_MARKET_VOL * 100.0, 1),
            "single_atr14_cap_pct": round(SINGLE_ATR_CAP * 100.0, 1),
            "idle_cash_sweep_yield_pct": round(IDLE_CASH_YIELD * 100.0, 1),
        },
        "benchmark_hs300_cum_return_pct": bench_cum,
        "strategy": strategy_summary,
        "yearly_mean": {
            y: {
                "ret_pct": round(mean(x["cum_return_pct"] for x in yr_buckets[y]), 2),
                "sharpe": round(mean(x["sharpe"] for x in yr_buckets[y]), 2),
                "mdd_pct": round(mean(x["mdd_pct"] for x in yr_buckets[y]), 2),
                "excess_vs_hs300_pp": round(mean(x["excess_vs_hs300_pp"] for x in yr_buckets[y]), 2),
            }
            for y in yrs if yr_buckets[y]
        },
        "data_integrity": gap_audit,
        "causality_and_debiased_audit": {
            "prefix_truncation_max_nav_diff": prefix_diff,
            "prefix_truncation_scope": "只证明信号计算不读取未来 K 线；不能证明没有参数过拟合或标的池幸存者偏差。",
            "signal_to_execution": "T-1 close signal -> T open execution",
            "dynamic_all_etf_pit_verification": pit_799,
            "eight_agent_llm_boundary": "8-agent constituent penetration runs strictly Point-in-Time in live forward simulation (never backtested on 2020-2025 text to eliminate LLM pretraining memory leakage).",
        },
    }

    text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    for dest in [
        HERE / "data" / "backtest_7yr.json",
        HERE / "docs" / "data" / "backtest_7yr.json",
    ]:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")

    print("Prefix-truncation check passed (no future bars read) & updated backtest_7yr.json [IN-SAMPLE parameters]:")
    print("  7-Year Strategy:", json.dumps(strategy_summary, ensure_ascii=False))
    if pit_799:
        print("  Dynamic 799-ETF De-Biased Audit:", json.dumps(pit_799, ensure_ascii=False))


if __name__ == "__main__":
    main()
