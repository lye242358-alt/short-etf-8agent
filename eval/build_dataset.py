#!/usr/bin/env python3
"""从本地工具证据缓存中抽取真实公告标题，生成评测集与人工标注表。

数据来源：`.cache/tool-evidence/`（本项目运行时落盘的 SHA256 证据）以及可选的插件数据目录。
输出：
- eval/data/announcements_v0.jsonl   评测集（含规则标签、预标注、人工金标）
- eval/data/labeling_sheet.csv       用 Excel/Numbers 打开复核：确认或改写 gold_label，并把 reviewed 改成 1

用法：python3 eval/build_dataset.py [--max 200] [--extra-root ~/.gemini/antigravity/plugin_data]
重复运行时会保留已存在的人工复核结果（按 id 合并），不会覆盖你改过的标签。
"""
from __future__ import annotations

import argparse
import csv
import glob
import hashlib
import json
import os
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from agents.announcement_risk import rule_classify  # noqa: E402

DATA_DIR = HERE / "data"
JSONL = DATA_DIR / "announcements_v0.jsonl"
CSV = DATA_DIR / "labeling_sheet.csv"
PRELABELS = DATA_DIR / "prelabels_assistant.json"
FIELDS = ["id", "symbol", "company", "published_at", "title", "rule_label", "prelabel", "prelabel_reason",
          "gold_label", "reviewed", "reviewer_note", "url"]


def _scan(roots: list[Path]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for root in roots:
        for f in glob.glob(str(root / "**" / "*.json"), recursive=True):
            if os.path.getsize(f) > 5_000_000:
                continue
            try:
                d = json.loads(Path(f).read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            rows = []
            if d.get("kind") == "announcements" and isinstance(d.get("data"), list):
                rows = d["data"]
            elif d.get("kind") == "event_context":
                rows = [e for e in (d.get("data") or {}).get("events") or [] if e.get("kind") == "announcements"]
            sym = str(d.get("symbol") or "")
            for e in rows:
                if not isinstance(e, dict) or not e.get("title"):
                    continue
                title = str(e["title"]).strip()
                iid = hashlib.sha256(f"{sym}|{title}".encode("utf-8")).hexdigest()[:12]
                company = title.split(":", 1)[0] if ":" in title[:12] else ""
                found.setdefault(iid, {
                    "id": iid, "symbol": sym, "company": company, "title": title,
                    "published_at": str(e.get("published_at") or e.get("date") or "")[:10],
                    "url": e.get("url") or "",
                })
    return found


def _load_existing() -> dict[str, dict]:
    old: dict[str, dict] = {}
    if CSV.is_file():
        with CSV.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                old[r["id"]] = r
    return old


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=200)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--extra-root", action="append",
                    default=[str(Path.home() / ".gemini/antigravity/plugin_data")])
    args = ap.parse_args()

    roots = [ROOT / ".cache" / "tool-evidence"] + [Path(os.path.expanduser(r)) for r in args.extra_root]
    pool = _scan([r for r in roots if r.exists()])
    for it in pool.values():
        it["rule_label"] = rule_classify(it["title"])["label"]

    # 分层抽样：规则判为非中性的全部保留（稀有类别），其余随机补足
    flagged = sorted([i for i in pool.values() if i["rule_label"] != "neutral"], key=lambda x: x["id"])
    rest = sorted([i for i in pool.values() if i["rule_label"] == "neutral"], key=lambda x: x["id"])
    random.Random(args.seed).shuffle(rest)
    picked = (flagged + rest)[: args.max]

    pre = json.loads(PRELABELS.read_text(encoding="utf-8")) if PRELABELS.is_file() else {}
    old = _load_existing()
    rows = []
    for it in sorted(picked, key=lambda x: (x["symbol"], x["published_at"], x["id"])):
        p = pre.get(it["id"], {})
        o = old.get(it["id"], {})
        reviewed = str(o.get("reviewed", "0")).strip() == "1"
        rows.append({
            **{k: it.get(k, "") for k in ("id", "symbol", "company", "published_at", "title", "rule_label", "url")},
            "prelabel": p.get("label", ""),
            "prelabel_reason": p.get("reason", ""),
            # 未复核时 gold_label 预填为预标注，方便只改不同意的行；评测只统计 reviewed=1 的行
            "gold_label": o.get("gold_label") if reviewed else (p.get("label", "") or o.get("gold_label", "")),
            "reviewed": "1" if reviewed else "0",
            "reviewer_note": o.get("reviewer_note", ""),
        })

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    with JSONL.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    from collections import Counter
    print(f"候选公告 {len(pool)} 条（{len({i['symbol'] for i in pool.values()})} 家公司），入选 {len(rows)} 条")
    print("规则标签分布:", dict(Counter(r["rule_label"] for r in rows)))
    print("预标注覆盖:", sum(1 for r in rows if r["prelabel"]), "/", len(rows),
          "；已人工复核:", sum(1 for r in rows if r["reviewed"] == "1"))
    print("标注表:", CSV)


if __name__ == "__main__":
    main()
