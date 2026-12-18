#!/usr/bin/env python3
"""Standalone Short-Term (20d) ETF Quant x 8-Agent Penetration Orchestrator & Web Data Builder.

Architecture:
1. Part 1: Deterministic 40-sector short-term technical quant funnel, Sharpe volatility budget & L1/L2/L3 active stop checks.
2. Bridge: Automatic Top-3 heavyweight constituent stock look-through & Feeder-C solid fund matching.
3. Part 2: Stateful 5-Phase Multi-Agent Orchestrator (`agents/orchestrator.py`):
   - Phase 1 (Plan) -> Phase 2 (Tool Execution & SHA256 Evidence) -> Phase 3 (Specialist Claims)
     -> Phase 4 (Critic Cross-Examination) -> Phase 5 (Leader Resolution & Advisor Checklist).
4. Web Data Pipeline: Emits structured JSON snapshots + Multi-Agent execution traces to `docs/data/`.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agents import MultiAgentOrchestrator, get_agent_specs_list

TZ_SH = timezone(timedelta(hours=8))
HERE = Path(__file__).resolve().parent
REPORTS_DIR = HERE / "reports"
DOCS_DATA_DIR = HERE / "docs" / "data"
SNAPSHOTS_DIR = DOCS_DATA_DIR / "snapshots"
BACKTEST_SRC = HERE / "data" / "backtest_7yr.json"


def fetch_committee_pack_via_node(codes: list[str], max_etfs: int = 2, top_holdings: int = 3) -> dict:
    js_code = f"""
import {{ buildShortEtfCommitteePack }} from './engine/js/short-committee-service.mjs';
const res = await buildShortEtfCommitteePack({{
  codes: {json.dumps(codes)},
  maxEtfs: {int(max_etfs)},
  topHoldings: {int(top_holdings)},
  collectEvidence: true,
}});
process.stdout.write(JSON.stringify(res));
"""
    out = subprocess.check_output(
        ["node", "--input-type=module", "-e", js_code],
        cwd=str(HERE),
        text=True,
        timeout=240,
    )
    return json.loads(out)


def enrich_pack_with_multi_agent_sessions(pack: dict) -> dict:
    orchestrator = MultiAgentOrchestrator()
    trading_day = str(pack.get("trading_day") or datetime.now(TZ_SH).strftime("%Y-%m-%d"))
    pack["agent_architecture"] = {
        "paradigm": "Hybrid: deterministic rule engine decides; LLM only classifies announcement risk under guardrails",
        "announcement_risk_engine": orchestrator.risk_engine,
        "agent_count": 8,
        "agents": get_agent_specs_list(),
    }
    for t in pack.get("committee_targets") or []:
        res = orchestrator.run_target_session(t, trading_day=trading_day)
        t["part2_eight_role_memos"] = res["memos"]
        t["agent_session"] = res["agent_session"]
        ev = t.setdefault("part2_eight_role_evidence_pack", {})
        # 最终裁决以 Python verdict 为准（公告已经公告风险智能体定性）；保留 JS 纯规则裁决用于对照
        ev["rule_only_verdict"] = res["rule_only_verdict"]
        ev["baseline_synergy_verdict"] = res["final_verdict"]
    return pack


def render_markdown_report(pack: dict) -> str:
    lines = [
        f"# 选股与短线（20日）ETF 量化 × 多智能体穿透决策报告（{pack.get('trading_day')}）",
        "",
        f"> **生成时间**：`{pack.get('as_of')}`  ",
        f"> **架构**：确定性规则引擎决策 + LLM 仅做公告风险定性（引擎：`{(pack.get('agent_architecture') or {}).get('announcement_risk_engine', 'rule')}`，含护栏）  ",
        f"> **黄金权限边界**：{pack.get('governance_iron_rule', {}).get('quant_rejected_policy', '')}",
        "",
        "---",
        "",
        "## 一、第一部分：40 行业短线技术面量化漏斗与 L1–L3 风控总览",
        "",
    ]

    guard = pack.get("part1_market_and_portfolio_guard") or {}
    l1 = guard.get("layer1_market") or {}
    l2 = guard.get("layer2_portfolio") or {}
    if l1:
        lines.append(
            f"- **L1 大盘双开关水位**：`{l1.get('state_label', '—')}`（沪深300 > MA60：`{l1.get('hs300_above_ma60')}`，行业站上 MA20 广度：`{l1.get('breadth_ma20_pct')}%`）"
        )
    if l2:
        lines.append(
            f"- **L2 短线模拟舱组合水位**：当前累计收益率 `{l2.get('portfolio_return_pct')}%`（历史峰值 `{l2.get('peak_return_pct')}%`），第一大重仓行业 `{l2.get('top_industry')}`（占比 `{l2.get('top_industry_weight_pct')}%`，红线 `≤35%`）"
        )

    lines.extend([
        "",
        "### 今日短线量化前排候选评分表（Part 1 初筛）",
        "",
        "| 代码 / 名称 | 行业 | 现价 | MA20 防守线 | 四维动量分 | RRG 象限 | 拥挤度 | PE 分位 | 短线买点分 | 量化门禁结论 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
    ])
    for c in (pack.get("part1_top_scored_leaderboard") or [])[:10]:
        pe_p = (c.get("valuation") or {}).get("pe_pct")
        pe_txt = f"{pe_p}%" if pe_p is not None else "—"
        if c.get("quant_passed"):
            q_ok = "✅ 量化过线"
        elif c.get("pure_signal_passed"):
            q_ok = f"✅ 单标的过线（模拟舱已持满：{c.get('block_reason')}）"
        else:
            q_ok = f"⛔ 拦截（{c.get('pure_block_reason') or c.get('block_reason')}）"
        lines.append(
            f"| `{c.get('code')}` {c.get('name')} | {c.get('group')} | `{c.get('price')}` | `{c.get('ma20')}` | "
            f"`{c.get('tech4d_score')}` | {c.get('rrg_quad')} | `{c.get('crowd_pct')}%` | `{pe_txt}` | "
            f"**{c.get('buy_score')} ({c.get('buy_grade')})** | {q_ok} |"
        )

    lines.extend(["", "---", "", "## 二、第二部分：焦点 ETF 重仓选股穿透与多智能体协同辩论", ""])

    for idx, t in enumerate(pack.get("committee_targets") or [], start=1):
        q = t.get("part1_quant_verdict") or {}
        ev_pack = t.get("part2_eight_role_evidence_pack") or {}
        verdict = ev_pack.get("baseline_synergy_verdict") or {}
        leaders = ev_pack.get("core_leaders_evidence") or []
        memos = t.get("part2_eight_role_memos") or []
        session = t.get("agent_session") or {}
        tool_calls = session.get("tool_calls") or []

        pos_pct = int(round(float(verdict.get("recommended_position_ratio", 0)) * 100))
        vol_pct = int(round(float(verdict.get("vol_budget_ratio", 1.0)) * 100))
        sweep_pct = max(0, 100 - pos_pct)
        sweep_tgt = verdict.get("cash_sweep_target") or "511360 短融ETF / 同大厂货币基金C"

        lines.extend([
            f"### 焦点 {idx}：`{t.get('etf_code')} {t.get('etf_name')}`（{t.get('industry_group')} · {t.get('selection_reason')}）",
            "",
            f"- **【多智能体夏普协同裁决】**：**{verdict.get('verdict_label')}**（建议股票槽位：`{pos_pct}%` ｜ 波动率风险预算：`{vol_pct}%` ｜ 空余货基挂靠：`{sweep_pct}%` ➔ `{sweep_tgt}`）",
            f"- **【工具调用与证据轨迹】**：本次会话共执行 `{len(tool_calls)}` 次工具调用，固化 `{session.get('evidence_count', 0)}` 份不可变 `SHA256` 证据快照",
            f"- **【波段硬止损纪律】**：场内 `MA20 = {q.get('ma20')}`（连续 2 日跌破且斜率转负退出；单笔 `+12%` 卖半锁利；满 20 日到期按当日排名重新选择，见 strategy_spec.md）",
            *([f"- **【与纯规则裁决的差异】**：纯规则 `{session['decision_delta_vs_rule_only']['rule_only_verdict']}` → 最终 `{session['decision_delta_vs_rule_only']['final_verdict']}`（{session['decision_delta_vs_rule_only']['reason']}）"] if session.get('decision_delta_vs_rule_only') else []),
            f"- **【执行步骤】**：" + " → ".join(f"{s['phase']}:{s['status']}" for s in session.get('plan_dag') or []),
            "",
            "#### 1. 穿透前三大核心权重龙头证据总表",
            "",
            "| 股票代码 / 名称 | 占 ETF 权重 | 现价 (今日涨跌) | PE(TTM) / PB | 相对各自 MA20 | 近 45 日风险公告数 | 近 45 日正向催化数 | 不可变证据 ID (日线 / 财务) |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ])
        for ld in leaders:
            ta = ld.get("technical_alignment") or {}
            ma_tag = "⚠️ 低于MA20" if ta.get("below_ma20") is True else ("✅ 站上MA20" if ta.get("below_ma20") is False else "—")
            assessed = (session.get("announcement_assessments") or {}).get(str(ld.get("symbol")), [])
            if assessed:
                rf_n = sum(1 for a in assessed if a.get("label") in ("severe", "caution"))
                cat_n = sum(1 for a in assessed if a.get("label") == "positive")
            else:
                rf_n = len((ld.get("recent_45d_signals") or {}).get("risk_flags") or [])
                cat_n = len((ld.get("recent_45d_signals") or {}).get("positive_catalysts") or [])
            eids = ld.get("evidence_ids") or {}
            lines.append(
                f"| `{ld.get('symbol')}` **{ld.get('name')}** | `{ld.get('weight_pct')}%` | `{ld.get('live_price')}` (`{ld.get('live_change_pct')}%`) | "
                f"`{ld.get('pe_ttm')}` / `{ld.get('pb')}` | {ma_tag} (`{ta.get('ma20')}`) | `{rf_n}` 条 | `{cat_n}` 条 | "
                f"`{str(eids.get('history') or '')[:10]}…` / `{str(eids.get('finance') or '')[:10]}…` |"
            )

        lines.extend(["", "#### 2. 八大智能体协同立论、质询与裁决纪要", ""])
        for item in memos:
            lines.append(f"- **{item['title']}**：{item['memo']}")
        lines.append("")

    lines.extend([
        "---",
        "",
        "> **合规免责声明**：本报告由短线量化模型与多智能体团队基于公开行情与披露公告自动核验生成，仅用于投研逻辑验证与模拟盘记录，**不构成任何真实证券投资建议，严禁向真实券商下单**。",
    ])
    return "\n".join(lines) + "\n"


def export_web_dashboard_data(pack: dict, custom_codes: list[str] | None = None) -> Path:
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)

    if BACKTEST_SRC.is_file():
        shutil.copyfile(BACKTEST_SRC, DOCS_DATA_DIR / "backtest_7yr.json")

    day = str(pack.get("trading_day") or datetime.now(TZ_SH).strftime("%Y-%m-%d"))
    snap_id = f"{day}_{'-'.join(custom_codes)}" if custom_codes else day
    snap_path = SNAPSHOTS_DIR / f"{snap_id}.json"
    snap_path.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

    latest_path = DOCS_DATA_DIR / "latest.json"
    if not custom_codes or not latest_path.is_file():
        latest_path.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

    entries = []
    for f in sorted(
        SNAPSHOTS_DIR.glob("*.json"),
        key=lambda p: (p.stem.split("_")[0], "_" not in p.stem, p.stem),
        reverse=True,
    ):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            targets_summary = []
            for t in d.get("committee_targets") or []:
                v = ((t.get("part2_eight_role_evidence_pack") or {}).get("baseline_synergy_verdict") or {})
                targets_summary.append({
                    "etf_code": t.get("etf_code"),
                    "etf_name": t.get("etf_name"),
                    "industry_group": t.get("industry_group"),
                    "verdict_code": v.get("verdict_code"),
                    "verdict_label": v.get("verdict_label"),
                    "position_ratio": v.get("recommended_position_ratio"),
                })
            leaderboard = d.get("part1_top_scored_leaderboard") or []
            passed_cnt = sum(1 for x in leaderboard if x.get("pure_signal_passed") or x.get("quant_passed"))
            entries.append({
                "id": f.stem,
                "file": f"data/snapshots/{f.name}",
                "trading_day": d.get("trading_day"),
                "as_of": d.get("as_of"),
                "leaderboard_count": len(leaderboard),
                "passed_count": passed_cnt,
                "targets": targets_summary,
            })
        except Exception:
            continue

    index_payload = {
        "updated_at": datetime.now(TZ_SH).isoformat(timespec="seconds"),
        "latest_id": entries[0]["id"] if entries else snap_id,
        "snapshots": entries,
    }
    (DOCS_DATA_DIR / "index.json").write_text(json.dumps(index_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return snap_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Standalone Short-Term ETF & Stock Multi-Agent Orchestrator")
    ap.add_argument("--codes", default="", help="Optional comma-separated 6-digit ETF codes, e.g. 159516")
    ap.add_argument("--max-etfs", type=int, default=2)
    ap.add_argument("--top-holdings", type=int, default=3)
    ap.add_argument("--out", default="", help="Optional output markdown file path")
    ap.add_argument("--no-site", action="store_true", help="Skip updating docs/data/*.json web dashboard files")
    ap.add_argument("--risk-engine", default="", choices=["", "auto", "rule", "single", "debate"],
                    help="公告风险定性引擎（默认 auto：有 API Key 走 debate，否则 rule）")
    args = ap.parse_args()
    if args.risk_engine:
        import os
        os.environ["SHORT_AGENT_RISK_MODE"] = args.risk_engine

    codes = [c.strip() for c in args.codes.split(",") if c.strip()] if args.codes else []
    pack = fetch_committee_pack_via_node(codes, max_etfs=args.max_etfs, top_holdings=args.top_holdings)
    pack = enrich_pack_with_multi_agent_sessions(pack)
    md = render_markdown_report(pack)

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    suffix = f"_{'_'.join(codes)}" if codes else ""
    from agents.exec_card import build_card, render_cards_md
    for t in pack.get("committee_targets") or []:
        t["execution_card"] = build_card(t)
    card_path = REPORTS_DIR / f"{pack.get('trading_day')}_今日执行卡{suffix}.md"
    card_path.write_text(render_cards_md(pack), encoding="utf-8")
    print(f"[MultiAgent] 一分钟执行卡: {card_path}")
    out_path = Path(args.out) if args.out else (REPORTS_DIR / f"{pack.get('trading_day')}_短线ETF技术面x八智能体穿透会诊报告{suffix}.md")
    out_path.write_text(md, encoding="utf-8")
    print(f"[MultiAgent] 已生成多智能体会诊报告: {out_path}")

    if not args.no_site:
        snap_path = export_web_dashboard_data(pack, custom_codes=codes or None)
        print(f"[MultiAgent] 已同步更新在线工作台与智能体轨迹: {snap_path}")

    for t in pack.get("committee_targets") or []:
        v = (t.get("part2_eight_role_evidence_pack") or {}).get("baseline_synergy_verdict") or {}
        tc_len = len((t.get("agent_session") or {}).get("tool_calls") or [])
        print(f"  -> {t.get('etf_code')} {t.get('etf_name')} ({tc_len} tool calls): {v.get('verdict_label')}")


if __name__ == "__main__":
    main()
