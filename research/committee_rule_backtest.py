#!/usr/bin/env python3
"""委员会降仓规则回测：「重仓龙头跌破 MA20 → 降半仓」到底是帮忙还是拖后腿？

只检验能用历史价格复现的规则（不涉及 LLM，无预训练语料前视问题）：
- 规则与线上 agents/verdict.py 一致（阈值读 strategy_spec.json → committee）：
  · 权重 ≥8% 的龙头破 MA20 → 记 1 条风险提示；母 ETF ATR14% > 2.5% → 记 1 条
  · 风险提示 ≥2 条，或（沪深300 ≤ MA60 且 头号/≥10% 龙头破 MA20），或 破位权重占前三大 ≥50% → 降至 50%
- 历史持仓：天天基金季度前十大持仓，按「报告期末 + 30 天」才视为可得（季报须在 15 个工作日内披露，偏保守）。
- 扣非亏损、公告风险两条规则缺少可复现的历史时点数据，本脚本不检验（报告中注明）。

事先约定的判定标准（写在跑结果之前）：
  规则只有在 训练期(2020–2023) 与 测试期(2024–2026) 夏普都 不低于 基线 时才保留在决策层；
  否则降级为「提示信息」，不再改变仓位。

用法：python3 research/committee_rule_backtest.py   （首次运行需联网下载历史持仓与个股日线，约 3–6 分钟）
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import reproduce_backtest_7yr as rb  # noqa: E402
import walk_forward as wf  # noqa: E402

CFG = json.loads((ROOT / "strategy_spec.json").read_text(encoding="utf-8"))["committee"]
HOLD_DIR = ROOT / ".cache" / "hist_holdings"
STOCK_DIR = ROOT / ".cache" / "stock_bars"
AVAIL_LAG_DAYS = 30
UA = rb.UA
WINDOWS = {"full": ("2020-01-01", "2026-11-26"), "train": ("2020-01-01", "2023-12-31"), "test": ("2024-01-01", "2026-11-26")}


def _curl(url: str, referer: str = "") -> str:
    args = ["curl", "-4", "-fsSL", "--noproxy", "*", "--max-time", "12", "-A", UA]
    if referer:
        args += ["-e", referer]
    for attempt in range(3):
        r = subprocess.run(args + [url], capture_output=True)
        if r.returncode == 0 and r.stdout:
            return r.stdout.decode("utf-8", errors="replace")
        time.sleep(0.5 * (attempt + 1))
    return ""


# ----------------------------------------------------------------------------- 历史持仓
def fetch_hist_holdings(code: str) -> list[dict]:
    cp = HOLD_DIR / f"{code}.json"
    if cp.is_file():
        return json.loads(cp.read_text(encoding="utf-8"))
    out: dict[str, list] = {}
    for y in range(2019, 2027):
        txt = _curl(f"https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=jjcc&code={code}&topline=10&year={y}",
                    referer="https://fundf10.eastmoney.com/")
        for box in txt.split("<div class='box'>")[1:]:
            m = re.search(r"截止至：<font[^>]*>([^<]+)</font>", box)
            tb = re.search(r"<tbody>(.*?)</tbody>", box, re.S)
            if not m or not tb:
                continue
            th = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<th[^>]*>(.*?)</th>", box, re.S)]
            wi = next((i for i, h in enumerate(th) if "占净值" in h), None)
            rows = []
            for tr in re.findall(r"<tr>(.*?)</tr>", tb.group(1), re.S):
                tds = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                if wi is None or len(tds) <= wi or not re.fullmatch(r"\d{6}", tds[1]):
                    continue
                try:
                    rows.append({"symbol": tds[1], "name": tds[2], "weight_pct": float(tds[wi].replace("%", ""))})
                except ValueError:
                    continue
            if rows:
                out[m.group(1).strip()] = sorted(rows, key=lambda r: -r["weight_pct"])[:10]
        time.sleep(0.15)
    res = [{"report_date": k, "holdings": v} for k, v in sorted(out.items())]
    HOLD_DIR.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    return res


# ----------------------------------------------------------------------------- 个股日线
def _prefix(sym: str) -> str | None:
    if sym.startswith(("60", "68", "90")):
        return "sh" + sym
    if sym.startswith(("00", "30", "20")):
        return "sz" + sym
    return None  # 北交所/港股等不处理


def fetch_stock_bars(sym: str) -> dict[str, float]:
    cp = STOCK_DIR / f"{sym}.json"
    if cp.is_file():
        return json.loads(cp.read_text(encoding="utf-8"))
    pre = _prefix(sym)
    closes: dict[str, float] = {}
    if pre:
        ends = ["2020-12-31", "2022-06-30", "2023-12-31", "2025-06-30", "2026-11-26"]
        for e in ends:
            txt = _curl(f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={pre},day,2019-01-01,{e},640,qfq")
            try:
                node = (json.loads(txt).get("data") or {}).get(pre) or {}
            except Exception:
                continue
            for r in node.get("qfqday") or node.get("day") or []:
                if isinstance(r, list) and len(r) >= 3 and "2019-01-01" <= r[0] <= "2026-11-26":
                    try:
                        closes[r[0]] = float(r[2])
                    except (TypeError, ValueError):
                        pass
    STOCK_DIR.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(closes), encoding="utf-8")
    return closes


# ----------------------------------------------------------------------------- 规则
def build_context(dates, reps, pre):
    print(f"下载/读取 {len(reps)} 只 ETF 的历史季度持仓 …")
    with ThreadPoolExecutor(max_workers=6) as pool:
        hist = dict(zip([r["code"] for r in reps], pool.map(fetch_hist_holdings, [r["code"] for r in reps])))
    # 每只 ETF：[(可得日期, [(symbol, weight)...前三])]
    sched: dict[int, list[tuple[str, list]]] = {}
    syms: set[str] = set()
    for i, r in enumerate(reps):
        lst = []
        for q in hist.get(r["code"]) or []:
            try:
                avail = (date.fromisoformat(q["report_date"]) + timedelta(days=AVAIL_LAG_DAYS)).isoformat()
            except ValueError:
                continue
            top3 = [(h["symbol"], h["weight_pct"]) for h in q["holdings"][:3]]
            lst.append((avail, top3))
            syms.update(s for s, _ in top3)
        sched[i] = sorted(lst)
    print(f"下载/读取 {len(syms)} 只重仓股日线 …")
    with ThreadPoolExecutor(max_workers=8) as pool:
        bars = dict(zip(sorted(syms), pool.map(fetch_stock_bars, sorted(syms))))
    T = len(dates)
    stock_c, stock_ma = {}, {}
    for s, cl in bars.items():
        arr = [cl.get(d) for d in dates]
        stock_c[s] = arr
        stock_ma[s] = rb.rolling_ma_1d(arr, 20)
    b_ma60 = pre["b_ma60"]
    return {"sched": sched, "stock_c": stock_c, "stock_ma": stock_ma, "b_ma60": b_ma60, "T": T,
            "n_holdings_etfs": sum(1 for v in sched.values() if v), "n_stocks": len(syms)}


def committee_flag(ctx, dates, pre, idx: int, prev_t: int, with_atr: bool = True) -> dict:
    """返回 {'covered': bool, 'half': bool, 'reasons': [...]}，只用 prev_t 及之前可得的信息。"""
    d = dates[prev_t]
    q = None
    for avail, top3 in ctx["sched"].get(idx, []):
        if avail <= d:
            q = top3
        else:
            break
    if not q:
        return {"covered": False, "half": False, "reasons": []}
    cautions, tot_w, broken_w, heavy = [], 0.0, 0.0, False
    known = 0
    for k, (s, w) in enumerate(q):
        ca, ma = ctx["stock_c"].get(s), ctx["stock_ma"].get(s)
        c = ca[prev_t] if ca else None
        m = ma[prev_t] if ma else None
        if c is None or m is None:
            continue
        known += 1
        tot_w += w
        if c < m:
            broken_w += w
            if w >= CFG["caution_ma20_min_weight_pct"]:
                cautions.append(f"{s}破MA20")
            if k == 0 or w >= CFG["heavy_leader_weight_pct"]:
                heavy = True
    if known == 0:
        return {"covered": False, "half": False, "reasons": []}
    if with_atr:
        atr, cc = pre["atr14"][idx][prev_t], pre["C"][idx][prev_t]
        if atr is not None and cc and atr / cc * 100 > CFG["atr_caution_pct"]:
            cautions.append("ATR>2.5%")
    bc, bm = pre["bC"][prev_t], ctx["b_ma60"][prev_t]
    hs300_up = bm is None or bc > bm
    share = broken_w / tot_w if tot_w > 0 else 0.0
    reasons = []
    if len(cautions) >= CFG["half_trigger_min_cautions"]:
        reasons.append("提示≥2")
    if (not hs300_up) and heavy:
        reasons.append("弱市+头号龙头破位")
    if share >= CFG["half_trigger_broken_share"]:
        reasons.append("破位权重≥50%")
    return {"covered": True, "half": bool(reasons), "reasons": reasons}


def main() -> None:
    t0 = time.time()
    bars_dir, rev = rb._resolve_paths()
    dates, reps, pre = rb.load_universe(bars_dir, rev)
    ctx = build_context(dates, reps, pre)

    events: dict[tuple[int, int], dict] = {}

    def make_overlay(mode: str):
        def f(idx, prev_t, t):
            fl = committee_flag(ctx, dates, pre, idx, prev_t, with_atr=(mode != "divergence_only_half"))
            if mode == "probe":
                events[(idx, t)] = fl
                return 1.0
            if not fl["half"]:
                return 1.0
            return 0.0 if mode == "veto" else 0.5
        return f

    variants = {
        "baseline_quant_only": None,
        "live_rule_half": "half",
        "divergence_only_half": "divergence_only_half",
        "live_rule_veto": "veto",
    }
    results: dict[str, dict] = {}
    for name, mode in variants.items():
        results[name] = {}
        for wname, (lo, hi) in WINDOWS.items():
            s, e = wf.window_idx(dates, lo, hi)
            params = {"overlay": make_overlay(mode)} if mode else {}
            results[name][wname] = wf.evaluate(dates, reps, pre, s, e, params)
        print(name, {w: results[name][w]["sharpe"] for w in WINDOWS})

    # 事件层：基线组合真实买入的每一笔，被规则标记 vs 未标记，之后 20 日 ETF 收益
    s, e = wf.window_idx(dates, *WINDOWS["full"])
    wf.evaluate(dates, reps, pre, s, e, {"overlay": make_overlay("probe")})
    O = pre["O"]

    def fwd(idx, t, h=20):
        if t + h < len(dates) and O[idx][t] and O[idx][t + h]:
            return (O[idx][t + h] / O[idx][t] - 1) * 100
        return None

    def stat(sel):
        xs = [fwd(i, t) for (i, t), fl in events.items() if sel(fl)]
        xs = [x for x in xs if x is not None]
        return {"n": len(xs), "mean_fwd20_pct": round(mean(xs), 2) if xs else None,
                "win_rate": round(sum(x > 0 for x in xs) / len(xs), 3) if xs else None}

    ev = {
        "entries_total": len(events),
        "coverage": round(sum(1 for f in events.values() if f["covered"]) / max(1, len(events)), 3),
        "flagged_half": stat(lambda f: f["half"]),
        "not_flagged": stat(lambda f: f["covered"] and not f["half"]),
        "not_covered": stat(lambda f: not f["covered"]),
    }
    by_reason = {}
    for rsn in ("提示≥2", "弱市+头号龙头破位", "破位权重≥50%"):
        by_reason[rsn] = stat(lambda f, r=rsn: r in f["reasons"])
    ev["by_reason"] = by_reason

    base, live = results["baseline_quant_only"], results["live_rule_half"]
    keep = all(live[w]["sharpe"] >= base[w]["sharpe"] for w in ("train", "test"))
    doc = {
        "question": "委员会『重仓龙头跌破 MA20 → 降半仓』规则是否提升风险调整后收益？",
        "pre_registered_criterion": "训练期(2020–2023)与测试期(2024–2026)夏普都不低于基线才保留在决策层",
        "decision": "KEEP_IN_DECISION_LAYER" if keep else "DEMOTE_TO_INFO_ONLY",
        "holdings_availability_lag_days": AVAIL_LAG_DAYS,
        "data": {"etfs_with_holdings": ctx["n_holdings_etfs"], "etfs_total": len(reps), "constituent_stocks": ctx["n_stocks"]},
        "variants": results,
        "event_study_fwd20": ev,
        "not_tested": ["扣非亏损降仓（缺少历史时点财报快照）", "公告风险否决（需匿名化历史公告库，见路线图）"],
        "runtime_s": round(time.time() - t0, 1),
    }
    (ROOT / "data" / "committee_rule_backtest.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (ROOT / "docs" / "data" / "committee_rule_backtest.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: doc[k] for k in ("decision", "data", "event_study_fwd20")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
