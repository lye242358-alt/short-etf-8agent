#!/usr/bin/env python3
"""Walk-forward 样本外检验：只用 2020–2023 选参数，2024-01-01 至 2026-11-26 一次性验证，结果不回头修改。

做法：
1. 在训练期对参数网格（拥挤度上限 × 目标波动率 × 单标 ATR 上限 × 持仓数）逐一回测，
   以「5 个起始相位 × 4 份阶梯」的平均夏普为唯一选择标准；
2. 把训练期最优参数原封不动用于测试期；
3. 同时报告：当前 strategy_spec.json 参数（在全样本上调出来的）在两段的表现、
   全部网格在测试期的夏普分布、训练/测试夏普的秩相关——用来判断参数是否稳健。

局限（会写进报告）：标的池仍来自 2026-11-26 快照（幸存者偏差未消除）；网格只覆盖 4 个维度；
测试期只有约 2.9 年，且包含 2025 年单边行情。
用法：python3 walk_forward.py   （约 1–3 分钟，结果写入 data/walk_forward.json 与 docs/data/walk_forward.json）
"""
from __future__ import annotations

import itertools
import json
import time
from pathlib import Path
from statistics import mean, median

import reproduce_backtest_7yr as rb

HERE = Path(__file__).resolve().parent
TRAIN = ("2020-01-01", "2023-12-31")
TEST = ("2024-01-01", "2026-11-26")
GRID = {
    "crowd_ceiling_pct": [70.0, 80.0, 90.0],
    "target_market_vol": [0.12, 0.15, 0.18],
    "single_atr_cap": [0.020, 0.025, 0.030],
    "top_k": [2, 3, 4],
}


def window_idx(dates, lo, hi):
    s = next(i for i, d in enumerate(dates) if d >= lo)
    e = max(i for i, d in enumerate(dates) if d <= hi)
    return s, e


def evaluate(dates, reps, pre, s, e, params) -> dict:
    bC = pre["bC"]
    bench = [bC[k] / bC[s] for k in range(s, e + 1)]
    offs = {o: rb.sim_single_tranche(dates, reps, pre, s, e, o, params) for o in range(20)}
    ms = []
    for p in range(5):
        comb = [0.25 * (offs[p][k] + offs[p + 5][k] + offs[p + 10][k] + offs[p + 15][k]) for k in range(len(bench))]
        ms.append(rb.summarize_nav(comb, bench))
    keys = ["sharpe", "sortino", "cum_return_pct", "cagr_pct", "mdd_pct", "excess_vs_hs300_pp"]
    out = {k: round(mean(m[k] for m in ms), 2) for k in keys}
    out["benchmark_hs300_pct"] = round((bench[-1] - 1) * 100, 2)
    return out


def spearman(a, b) -> float:
    def ranks(x):
        order = sorted(range(len(x)), key=lambda i: x[i])
        r = [0.0] * len(x)
        for k, i in enumerate(order):
            r[i] = float(k)
        return r
    ra, rb_ = ranks(a), ranks(b)
    n = len(a)
    ma, mb = mean(ra), mean(rb_)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb_))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb_) ** 0.5
    return round(cov / (va * vb), 3) if va and vb and n > 2 else 0.0


def main() -> None:
    t0 = time.time()
    bars_dir, rev = rb._resolve_paths()
    dates, reps, pre = rb.load_universe(bars_dir, rev)
    tr = window_idx(dates, *TRAIN)
    te = window_idx(dates, *TEST)

    keys = list(GRID)
    rows = []
    for combo in itertools.product(*(GRID[k] for k in keys)):
        params = dict(zip(keys, combo))
        rows.append({"params": params,
                     "train": evaluate(dates, reps, pre, *tr, params),
                     "test": evaluate(dates, reps, pre, *te, params)})
    # 选择只看训练期；测试期数据在选择时不被使用（这里一起算只是为了报告网格分布，选择逻辑不读取它）
    best = max(rows, key=lambda r: (r["train"]["sharpe"], -abs(r["train"]["mdd_pct"])))
    spec = {k: rb.DEFAULT_PARAMS[k] for k in keys}
    spec_row = {"params": spec, "train": evaluate(dates, reps, pre, *tr, spec), "test": evaluate(dates, reps, pre, *te, spec)}

    test_sh = [r["test"]["sharpe"] for r in rows]
    doc = {
        "method": "walk-forward: 训练期网格选参 -> 测试期一次性验证（4 份阶梯 × 5 相位均值，T-1 信号 T 开盘成交，单边 10bp）",
        "train_window": f"{dates[tr[0]]} ~ {dates[tr[1]]}",
        "test_window": f"{dates[te[0]]} ~ {dates[te[1]]}",
        "grid": GRID,
        "grid_size": len(rows),
        "selection_rule": "训练期 5 相位平均夏普最高（并列时回撤更小者）",
        "out_of_sample": {"selected_params": best["params"], "train": best["train"], "test": best["test"]},
        "reference_spec_params_in_sample_tuned": spec_row,
        "robustness": {
            "test_sharpe_min": min(test_sh),
            "test_sharpe_median": round(median(test_sh), 2),
            "test_sharpe_max": max(test_sh),
            "share_of_grid_with_test_sharpe_gt_0": round(sum(s > 0 for s in test_sh) / len(test_sh), 3),
            "train_test_sharpe_spearman": spearman([r["train"]["sharpe"] for r in rows], test_sh),
            "selected_test_sharpe_rank_in_grid": 1 + sorted(test_sh, reverse=True).index(best["test"]["sharpe"]),
        },
        "limitations": [
            "标的池来自 2026-11-26 的 review.json 快照，含幸存者/事后选样偏差；799 只动态池检验只覆盖 2023-07 之后。",
            "只对 4 个参数做网格；打分权重、止盈阈值、调仓周期等结构性选择仍是在全样本上形成的，样本外结果偏乐观。",
            "测试期约 2.9 年且包含 2025 年单边上涨行情，统计置信度有限。",
            "八智能体/LLM 层未进入回测（避免 LLM 预训练语料造成的前视偏差），其价值由 eval/ 离线评测与前瞻模拟盘单独衡量。",
        ],
        "all_grid_results": rows,
        "runtime_s": round(time.time() - t0, 1),
    }
    text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    for dest in (HERE / "data" / "walk_forward.json", HERE / "docs" / "data" / "walk_forward.json"):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")

    o = doc["out_of_sample"]
    print(f"训练 {doc['train_window']} | 测试 {doc['test_window']} | 网格 {len(rows)} 组 | {doc['runtime_s']}s")
    print("训练期选出参数:", o["selected_params"])
    print("  训练期:", o["train"])
    print("  测试期(样本外):", o["test"])
    print("现行 spec 参数（全样本调参，仅作参照）:", spec_row["test"])
    print("稳健性:", doc["robustness"])


if __name__ == "__main__":
    main()
