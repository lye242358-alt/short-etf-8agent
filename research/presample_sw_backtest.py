#!/usr/bin/env python3
"""向前样本外压力测试：用申万一级行业指数，按「冻结的 strategy_spec.json 参数」回测 2010–2019。

为什么：行业 ETF 大多 2019 年后才上市，2020–2026 的回测缺少 2015 股灾、2016 熔断、2018 熊市。
这里用申万一级行业指数（申万官网逐日发布，含成交额）代替 ETF，覆盖这些行情。

原则：
- 参数一个都不改（完全读取 strategy_spec.json → backtest），因此 2010–2019 对策略来说是真正没见过的数据；
- 合格标准在跑之前写死（见 PRE_REGISTERED）；无论结果如何都写进报告；
- 同时在 2020–2026 用同一套指数再跑一次，和 ETF 版结果对照，衡量「用指数代替 ETF」本身带来的偏差。

局限：
- 指数不可直接交易，未计跟踪误差；申万为价格指数，不含分红（偏保守）；
- 申万 2014 版新增的部分一级行业（如计算机、传媒、国防军工、非银等）2014 年以前的历史为回溯编制，
  因此另外单独报告 2014-07 以后（全部实时发布）的子区间；
- 28 个一级行业比 155 只 ETF 指数代表颗粒度粗，「同一行业组只取 1 只」退化为每个行业 1 只。

用法：python3 research/presample_sw_backtest.py   （首次需联网下载，约 1 分钟）
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import reproduce_backtest_7yr as rb  # noqa: E402
import walk_forward as wf  # noqa: E402

CACHE = ROOT / ".cache" / "sw_index"
UA = rb.UA
SW_L1 = {
    "801010": "农林牧渔", "801020": "采掘", "801030": "化工", "801040": "钢铁", "801050": "有色金属",
    "801080": "电子", "801110": "家用电器", "801120": "食品饮料", "801130": "纺织服装", "801140": "轻工制造",
    "801150": "医药生物", "801160": "公用事业", "801170": "交通运输", "801180": "房地产", "801200": "商业贸易",
    "801210": "休闲服务", "801230": "综合", "801710": "建筑材料", "801720": "建筑装饰", "801730": "电气设备",
    "801740": "国防军工", "801750": "计算机", "801760": "传媒", "801770": "通信", "801780": "银行",
    "801790": "非银金融", "801880": "汽车", "801890": "机械设备",
    # 申万 2014 年改版前的旧一级行业（2000–2014 实时发布，改版后停止），保证 2010–2014 的可选范围接近当时真实情况
    "801060": "建筑建材(旧)", "801070": "机械设备(旧)", "801090": "交运设备(旧)", "801100": "信息设备(旧)",
    "801190": "金融服务(旧)", "801220": "信息服务(旧)",
}
PRE_REGISTERED = {
    "presample_sharpe_min": 0.5,
    "max_drawdown_floor_pct": -25.0,
    "note": "2010–2019 冻结参数：夏普 ≥ 0.5 且最大回撤不深于 −25% 视为通过；写于运行之前。",
}
WINDOWS = {
    "presample_2010_2019": ("2010-01-01", "2019-12-31"),
    "realtime_only_2014H2_2019": ("2014-07-01", "2019-12-31"),
    "overlap_2020_2026_sw_proxy": ("2020-01-01", "2026-11-26"),
}


def _curl(url: str, referer: str = "") -> str:
    args = ["curl", "-4", "-fsSL", "--noproxy", "*", "--max-time", "20", "-A", UA]
    if referer:
        args += ["-e", referer]
    for i in range(3):
        r = subprocess.run(args + [url], capture_output=True)
        if r.returncode == 0 and r.stdout:
            return r.stdout.decode("utf-8", errors="replace")
        time.sleep(0.8 * (i + 1))
    return ""


def fetch_sw(code: str) -> list[str]:
    cp = CACHE / f"{code}.json"
    if cp.is_file():
        return json.loads(cp.read_text(encoding="utf-8"))
    txt = _curl(f"https://www.swsresearch.com/institute-sw/api/index_publish/trend/?swindexcode={code}&period=DAY",
                referer="https://www.swsresearch.com/institute_sw/allIndex/releasedIndex")
    rows = []
    try:
        for r in json.loads(txt).get("data") or []:
            d = r["bargaindate"][:10]
            o, h, l, c = (float(r[k]) for k in ("openindex", "maxindex", "minindex", "closeindex"))
            vol, amt = float(r.get("bargainamount") or 0) * 1e8, float(r.get("bargainsum") or 0) * 1e8
            if min(o, h, l, c) > 0 and amt > 0:
                rows.append(f"{d},{o},{c},{h},{l},{vol},{amt}")
    except Exception:
        rows = []
    rows.sort()
    CACHE.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def fetch_hs300() -> list[str]:
    cp = CACHE / "hs300.json"
    if cp.is_file():
        return json.loads(cp.read_text(encoding="utf-8"))
    rows: list[str] = []
    txt = _curl("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
                "?symbol=sh000300&scale=240&ma=no&datalen=10000")
    try:
        for r in json.loads(txt) or []:
            rows.append(f"{r['day']},{r['open']},{r['close']},{r['high']},{r['low']},{r['volume']},0")
    except Exception:
        pass
    rows.sort()
    CACHE.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def build():
    with ThreadPoolExecutor(max_workers=6) as pool:
        series = dict(zip(SW_L1, pool.map(fetch_sw, SW_L1)))
    bench_rows = fetch_hs300()
    bench = {ln.split(",")[0]: float(ln.split(",")[2]) for ln in bench_rows}
    dates = sorted(d for d in bench if "2008-01-01" <= d <= "2026-11-26")
    d2i = {d: i for i, d in enumerate(dates)}
    reps = [{"code": c, "group": c, "index": c, "name": n} for c, n in SW_L1.items() if series.get(c)]
    N, T = len(reps), len(dates)
    O = [[None] * T for _ in range(N)]; C = [[None] * T for _ in range(N)]; H = [[None] * T for _ in range(N)]
    L = [[None] * T for _ in range(N)]; V = [[None] * T for _ in range(N)]; A = [[None] * T for _ in range(N)]
    coverage = {}
    for i, r in enumerate(reps):
        rows = series[r["code"]]
        coverage[r["code"]] = {"name": r["name"], "first": rows[0][:10], "last": rows[-1][:10], "bars": len(rows)}
        for ln in rows:
            p = ln.split(",")
            ti = d2i.get(p[0])
            if ti is not None:
                O[i][ti], C[i][ti], H[i][ti], L[i][ti], V[i][ti], A[i][ti] = map(float, p[1:7])
    bC = [bench[d] for d in dates]
    pre = rb._precompute_arrays(N, T, O, C, H, L, V, A, bC)
    return dates, reps, pre, coverage, bench_rows[0][:10]


def yearly(dates, reps, pre, lo, hi):
    out = {}
    for y in range(int(lo[:4]), int(hi[:4]) + 1):
        try:
            s, e = wf.window_idx(dates, f"{y}-01-01", f"{y}-12-31")
        except (StopIteration, ValueError):
            continue
        if e - s < 20:
            continue
        m = wf.evaluate(dates, reps, pre, s, e, {})
        out[str(y)] = {k: m[k] for k in ("cum_return_pct", "sharpe", "mdd_pct", "benchmark_hs300_pct", "excess_vs_hs300_pp")}
    return out


def main() -> None:
    t0 = time.time()
    dates, reps, pre, coverage, bench_first = build()
    print(f"申万一级 {len(reps)} 个行业，交易日 {len(dates)}（{dates[0]} ~ {dates[-1]}），沪深300 数据起点 {bench_first}")
    res = {}
    for name, (lo, hi) in WINDOWS.items():
        s, e = wf.window_idx(dates, lo, hi)
        res[name] = {"window": f"{dates[s]} ~ {dates[e]}", **wf.evaluate(dates, reps, pre, s, e, {})}
        print(name, res[name])
    yr = yearly(dates, reps, pre, "2010", "2019")
    pre_m = res["presample_2010_2019"]
    passed = pre_m["sharpe"] >= PRE_REGISTERED["presample_sharpe_min"] and pre_m["mdd_pct"] >= PRE_REGISTERED["max_drawdown_floor_pct"]
    etf_bt = json.loads((ROOT / "data" / "backtest_7yr.json").read_text(encoding="utf-8"))["strategy"]
    doc = {
        "question": "冻结参数后，策略在 2010–2019（含 2015 股灾、2016 熔断、2018 熊市）表现如何？",
        "universe": f"申万一级行业指数 {len(reps)} 个（申万官网日线，含成交额）；基准沪深300（新浪）",
        "parameters": "完全读取 strategy_spec.json → backtest，未做任何调整",
        "pre_registered": PRE_REGISTERED,
        "verdict": "PASS" if passed else "FAIL",
        "windows": res,
        "yearly_2010_2019": yr,
        "proxy_calibration": {
            "etf_version_2020_2026": {k: etf_bt[k] for k in ("sharpe", "cum_return_pct", "mdd_pct")},
            "sw_index_version_2020_2026": {k: res["overlap_2020_2026_sw_proxy"][k] for k in ("sharpe", "cum_return_pct", "mdd_pct")},
            "note": "同一区间两种标的池的差异，反映「用 28 个一级行业指数代替 155 只 ETF」本身的偏差。",
        },
        "coverage": coverage,
        "limitations": [
            "指数不可直接交易，未计跟踪误差；申万为价格指数不含分红。",
            "申万 2014 版新增行业的 2014 年前历史为回溯编制，另报 2014-07 以后子区间。",
            "28 个一级行业颗粒度远粗于 ETF 池，策略可选范围更窄。",
            "重仓破位降仓规则需要历史持仓，此处未叠加（只测第一关量化漏斗）。",
        ],
        "runtime_s": round(time.time() - t0, 1),
    }
    for dest in (ROOT / "data" / "presample_sw_backtest.json", ROOT / "docs" / "data" / "presample_sw_backtest.json"):
        dest.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("verdict:", doc["verdict"])
    print(json.dumps(yr, ensure_ascii=False))


if __name__ == "__main__":
    main()
