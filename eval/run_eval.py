#!/usr/bin/env python3
"""公告风险定性评测：规则 vs 单 Agent vs 多 Agent 质询（含/不含护栏）。

用法：
  python3 eval/run_eval.py                      # 自动：有 API Key 跑三种引擎，没有只跑规则
  python3 eval/run_eval.py --engines rule,single,debate
  python3 eval/run_eval.py --allow-prelabel     # 人工复核未完成时，临时用预标注当参照（报告会醒目标注“非金标”）

数据集：
  real      eval/data/labeling_sheet.csv 中 reviewed=1 的真实公告（人工金标）
  challenge eval/data/challenge_set_v0.jsonl 合成压力测试集（误报/漏报陷阱，金标由设计给定）

指标（风险类 = severe ∪ caution）：
  accuracy / macro_f1         四分类整体
  risk_recall / miss_rate     风险公告召回率与漏雷率（最重要：漏掉风险代价最高）
  severe_recall               重大风险召回率
  false_alarm_rate            非风险公告被判为风险的比例（打扰用户、错杀仓位）
  false_veto_rate             非风险公告被判为 severe（直接一票否决）的比例
  calls / tokens / latency    成本
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from agents.announcement_risk import LABELS, classify  # noqa: E402
from agents.llm import LLMClient  # noqa: E402

RISK = {"severe", "caution"}
RESULTS = HERE / "results"


def load_real(allow_prelabel: bool) -> tuple[list[dict], str]:
    rows = list(csv.DictReader((HERE / "data" / "labeling_sheet.csv").open(encoding="utf-8-sig")))
    reviewed = [r for r in rows if r.get("reviewed") == "1" and r.get("gold_label") in LABELS]
    if reviewed:
        return [{"id": r["id"], "title": r["title"], "company": r["company"], "gold": r["gold_label"]} for r in reviewed], "human_gold"
    if allow_prelabel:
        return [{"id": r["id"], "title": r["title"], "company": r["company"], "gold": r["prelabel"]}
                for r in rows if r.get("prelabel") in LABELS], "PRELABEL_PROXY_NOT_GOLD"
    return [], "pending_review"


def load_challenge() -> list[dict]:
    out = []
    for line in (HERE / "data" / "challenge_set_v0.jsonl").open(encoding="utf-8"):
        if line.strip():
            r = json.loads(line)
            out.append({"id": r["id"], "title": r["title"], "company": r["company"], "gold": r["gold_label"], "trap": r.get("trap")})
    return out


def metrics(gold: list[str], pred: list[str]) -> dict:
    n = len(gold)
    if n == 0:
        return {"n": 0}
    acc = sum(g == p for g, p in zip(gold, pred)) / n
    f1s = []
    for lab in LABELS:
        tp = sum(g == lab and p == lab for g, p in zip(gold, pred))
        fp = sum(g != lab and p == lab for g, p in zip(gold, pred))
        fn = sum(g == lab and p != lab for g, p in zip(gold, pred))
        if tp + fp + fn == 0:
            continue
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * prec * rec / (prec + rec) if prec + rec else 0.0)
    risk_g = [i for i, g in enumerate(gold) if g in RISK]
    sev_g = [i for i, g in enumerate(gold) if g == "severe"]
    safe_g = [i for i, g in enumerate(gold) if g not in RISK]
    rr = (sum(pred[i] in RISK for i in risk_g) / len(risk_g)) if risk_g else None
    return {
        "n": n,
        "accuracy": round(acc, 3),
        "macro_f1": round(sum(f1s) / len(f1s), 3) if f1s else None,
        "risk_support": len(risk_g),
        "risk_recall": round(rr, 3) if rr is not None else None,
        "miss_rate": round(1 - rr, 3) if rr is not None else None,
        "severe_support": len(sev_g),
        "severe_recall": round(sum(pred[i] == "severe" for i in sev_g) / len(sev_g), 3) if sev_g else None,
        "false_alarm_rate": round(sum(pred[i] in RISK for i in safe_g) / len(safe_g), 3) if safe_g else None,
        "false_veto_rate": round(sum(pred[i] == "severe" for i in safe_g) / len(safe_g), 3) if safe_g else None,
    }


def run_engine(items: list[dict], engine: str, guarded: bool) -> dict:
    client = LLMClient.from_env()
    t0 = time.time()
    res = classify(items, engine=engine, client=client, guarded=guarded)
    wall = time.time() - t0
    gold = [it["gold"] for it in items]
    pred = [r["label"] for r in res]
    u = client.usage_summary()
    errors = [
        {"id": it["id"], "title": it["title"], "gold": it["gold"], "pred": r["label"],
         "rule": r["rule_label"], "trap": it.get("trap"), "guardrail": r.get("guardrail")}
        for it, r in zip(items, res) if it["gold"] != r["label"]
    ]
    return {
        "engine": engine,
        "guarded": guarded,
        "metrics": metrics(gold, pred),
        "fallback_count": sum(1 for r in res if r.get("fallback")),
        "guardrail_triggers": sum(1 for r in res if r.get("guardrail")),
        "cost": {**u, "wall_s": round(wall, 2),
                 "tokens_per_item": round((u["prompt_tokens"] + u["completion_tokens"]) / max(1, len(items)), 1)},
        "errors": errors,
    }


def fmt(v) -> str:
    if v is None:
        return "—"
    return f"{v:.1%}" if isinstance(v, float) else str(v)


def render_md(doc: dict) -> str:
    L = [f"# 公告风险定性评测报告", "", f"- 生成时间：`{doc['generated_at']}`",
         f"- LLM：`{doc['llm']}`", ""]
    for ds_name, ds in doc["datasets"].items():
        L += [f"## 数据集：{ds_name}（n={ds['n']}，参照={ds['reference']}）", ""]
        if ds["reference"] == "PRELABEL_PROXY_NOT_GOLD":
            L += ["> [!WARNING]", "> 参照为助手预标注而非人工金标，仅用于联调，不能写进简历。", ""]
        if not ds["runs"]:
            L += ["暂无可评测样本（请先在 labeling_sheet.csv 中复核并把 reviewed 改为 1）。", ""]
            continue
        L += ["| 引擎 | 护栏 | 准确率 | Macro-F1 | 风险召回 | 漏雷率 | 重大召回 | 误报率 | 误否决率 | 回退 | 护栏触发 | 调用 | tokens/条 |",
              "| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for r in ds["runs"]:
            m, c = r["metrics"], r["cost"]
            L.append(f"| {r['engine']} | {'✓' if r['guarded'] else '✗'} | {fmt(m.get('accuracy'))} | {fmt(m.get('macro_f1'))} | "
                     f"{fmt(m.get('risk_recall'))} | {fmt(m.get('miss_rate'))} | {fmt(m.get('severe_recall'))} | "
                     f"{fmt(m.get('false_alarm_rate'))} | {fmt(m.get('false_veto_rate'))} | {r['fallback_count']} | "
                     f"{r['guardrail_triggers']} | {c['calls']} | {c['tokens_per_item']} |")
        L.append("")
        for r in ds["runs"]:
            if r["errors"]:
                L += [f"<details><summary>{r['engine']}{'（护栏）' if r['guarded'] else '（无护栏）'} 错例 {len(r['errors'])} 条</summary>", "",
                      "| id | 标题 | 金标 | 预测 | 规则 | 陷阱/护栏 |", "| :-- | :-- | :-- | :-- | :-- | :-- |"]
                for e in r["errors"][:40]:
                    L.append(f"| {e['id']} | {e['title'][:46]} | {e['gold']} | {e['pred']} | {e['rule']} | {e.get('trap') or e.get('guardrail') or ''} |")
                L += ["", "</details>", ""]
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="auto")
    ap.add_argument("--allow-prelabel", action="store_true")
    args = ap.parse_args()

    client = LLMClient.from_env()
    if args.engines == "auto":
        engines = ["rule", "single", "debate"] if client.available else ["rule"]
    else:
        engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    if not client.available and any(e != "rule" for e in engines):
        print("⚠️ 未检测到 API Key：single/debate 将全部回退为规则，并在报告中计入 fallback。")

    real, ref = load_real(args.allow_prelabel)
    datasets = {"real_announcements": (real, ref), "challenge_synthetic": (load_challenge(), "designed_gold")}
    doc = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "llm": f"{client.model} @ {client.base_url}" if client.available else "未配置（离线模式）",
           "datasets": {}}
    for name, (items, reference) in datasets.items():
        runs = []
        if items:
            for e in engines:
                runs.append(run_engine(items, e, guarded=True))
                if e != "rule":
                    runs.append(run_engine(items, e, guarded=False))
        doc["datasets"][name] = {"n": len(items), "reference": reference, "runs": runs}

    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "latest.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (RESULTS / "REPORT.md").write_text(render_md(doc), encoding="utf-8")
    for name, ds in doc["datasets"].items():
        for r in ds["runs"]:
            m = r["metrics"]
            print(f"[{name}/{ds['reference']}] {r['engine']:<6} guarded={r['guarded']!s:<5} acc={fmt(m.get('accuracy'))} "
                  f"risk_recall={fmt(m.get('risk_recall'))} false_alarm={fmt(m.get('false_alarm_rate'))} fallback={r['fallback_count']}")
        if not ds["runs"]:
            print(f"[{name}] {ds['reference']}：暂无可评测样本")
    print("报告:", RESULTS / "REPORT.md")


if __name__ == "__main__":
    main()
