#!/usr/bin/env python3
"""Standalone Short-Term (20d) ETF Quant x 8-Role Penetration Agent Runner & Web Data Builder.

Combines:
- Part 1: Deterministic v4.3 40-sector short-term technical quant funnel & L1/L2/L3 active stop checks.
- Bridge: Automatic Top-3 heavyweight constituent look-through & Feeder-C solid fund matching.
- Part 2: Immutable SHA256 evidence collection (daily bars, data audit, technical divergence, financials,
  45-day announcements) + 8-role specialist committee evaluation (supports optional live LLM API or
  zero-hallucination deterministic specialist engine).
- Web Data Pipeline: Emits structured JSON snapshots + historical index to `docs/data/` for GitHub Pages.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import request

TZ_SH = timezone(timedelta(hours=8))
HERE = Path(__file__).resolve().parent
REPORTS_DIR = HERE / "reports"
DOCS_DATA_DIR = HERE / "docs" / "data"
SNAPSHOTS_DIR = DOCS_DATA_DIR / "snapshots"
BACKTEST_SRC = HERE / "data" / "v43_backtest_7yr.json"

ROLE_META = [
    {
        "id": "leader",
        "name": "研究负责人",
        "avatar": "主",
        "title": "研究负责人",
        "badge": "综合定稿",
        "accent": "indigo",
    },
    {
        "id": "data_quality",
        "name": "数据清洗与挖掘师",
        "avatar": "数",
        "title": "数据清洗与挖掘师",
        "badge": "证据核查",
        "accent": "slate",
    },
    {
        "id": "industry",
        "name": "行业研究员",
        "avatar": "行",
        "title": "行业研究员",
        "badge": "产业景气",
        "accent": "blue",
    },
    {
        "id": "fundamentals",
        "name": "基本面研究员",
        "avatar": "基",
        "title": "基本面研究员",
        "badge": "财务核对",
        "accent": "indigo",
    },
    {
        "id": "valuation",
        "name": "估值研究员",
        "avatar": "估",
        "title": "估值研究员",
        "badge": "估值比较",
        "accent": "purple",
    },
    {
        "id": "market",
        "name": "行情分析师",
        "avatar": "情",
        "title": "行情分析师",
        "badge": "均线与量价",
        "accent": "cyan",
    },
    {
        "id": "risk",
        "name": "风险复核员",
        "avatar": "风",
        "title": "风险复核员",
        "badge": "反证与失效条件",
        "accent": "amber",
    },
    {
        "id": "teacher",
        "name": "投资学习老师",
        "avatar": "师",
        "title": "投资学习老师",
        "badge": "通俗讲解",
        "accent": "teal",
    },
]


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


def _call_optional_llm(system_prompt: str, user_prompt: str) -> str | None:
    api_key = (
        os.environ.get("SHORT_AGENT_API_KEY")
        or os.environ.get("SILICONFLOW_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    ).strip()
    if not api_key or api_key == "YOUR_API_KEY":
        return None
    base_url = (
        os.environ.get("SHORT_AGENT_BASE_URL")
        or ("https://api.siliconflow.cn/v1" if os.environ.get("SILICONFLOW_API_KEY") else "https://api.openai.com/v1")
    ).rstrip("/")
    model = os.environ.get("SHORT_AGENT_MODEL") or "deepseek-ai/DeepSeek-V3"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.1,
    }
    req = request.Request(
        url=f"{base_url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str(data["choices"][0]["message"]["content"]).strip()
    except Exception:
        return None


def _build_eight_role_memos(target: dict) -> list[dict]:
    q = target.get("part1_quant_verdict") or {}
    lt_node = target.get("bridge_lookthrough") or {}
    lt_sum = lt_node.get("summary") or {}
    ev_pack = target.get("part2_eight_role_evidence_pack") or {}
    leaders = ev_pack.get("core_leaders_evidence") or []
    verdict = ev_pack.get("baseline_synergy_verdict") or {}
    fc = target.get("off_exchange_feeder_c") or {}

    # 1. dsh-data-quality
    ev_tags = []
    q_issues_total = 0
    for ld in leaders:
        eids = ld.get("evidence_ids") or {}
        q_issues_total += len(ld.get("data_quality_issues") or [])
        short_h = str(eids.get("history") or "")[:12]
        short_f = str(eids.get("finance") or "")[:12]
        short_e = str(eids.get("events_cleaned") or eids.get("events_raw") or "")[:12]
        ev_tags.append(f"{ld['name']}({ld['symbol']}): 日线`{short_h}`/财务`{short_f}`/公告`{short_e}`")
    dq_memo = (
        f"已完成母 ETF 季报持仓基准（`{lt_node.get('report_date') or '最新季报'}`）与前 {len(leaders)} 大重仓龙头三源取证去重；"
        f"行情 OHLC 异常隔离项共 `{q_issues_total}` 处。证据短链：{'；'.join(ev_tags) or '无'}。"
    )

    # 2. dsh-industry
    sf = q.get("institutional_share_flow") or {}
    ind_memo = (
        f"【{target.get('industry_group')}】当前处于 RRG `{q.get('rrg_quad') or '观察'}` 象限，"
        f"一级市场该 ETF 近 5 日份额净申赎 `{sf.get('etf_net_5d_yi') if sf.get('etf_net_5d_yi') is not None else '—'}` 亿元（`{sf.get('etf_flow_tag') or '平稳'}`），"
        f"全行业近 20 日净申赎 `{sf.get('sector_net_20d_yi') if sf.get('sector_net_20d_yi') is not None else '—'}` 亿元，"
        f"前十大集中度 `{lt_sum.get('top10_weight_pct', '—')}%`（前三大 `{lt_sum.get('top3_weight_pct', '—')}%`），龙头驱动属性显著。"
    )

    # 3. dsh-fundamentals
    fund_parts = []
    for ld in leaders:
        fs = ld.get("latest_finance_summary") or {}
        period = fs.get("latest_period") or "最新披露期"
        metrics = fs.get("metrics") or {}
        m_preview = "、".join(f"{k}={v}" for k, v in list(metrics.items())[:3]) if metrics else "详见绑定财务证据"
        pe_note = f"PE(TTM)={ld.get('pe_ttm')}"
        if ld.get("pe_ttm") is not None and float(ld["pe_ttm"]) < 0:
            pe_note += "(⚠️阶段性亏损)"
        fund_parts.append(f"**{ld['name']}**（权重 `{ld.get('weight_pct')}%`，{pe_note}，报告期 `{period}`：{m_preview}）")
    fund_memo = "穿透核查前三大权重龙头财务事实：" + ("；".join(fund_parts) if fund_parts else "暂无 A 股重仓财务记录。")

    # 4. dsh-valuation
    val = q.get("valuation") or {}
    val_memo = (
        f"母 ETF 估值锚评级 `{val.get('eva_label') or '未知'}`（PE `{val.get('pe')}` / 历史分位 `{val.get('pe_pct')}%`；"
        f"PB `{val.get('pb')}` / 历史分位 `{val.get('pb_pct')}%`；股息率 `{val.get('yield_pct')}%`）；"
        f"前十大重仓调和加权 PE(TTM) `{lt_sum.get('weighted_pe_ttm')}` 倍、PB `{lt_sum.get('weighted_pb')}` 倍。"
        + (" ⚠️ 注意低 PE 分位但高 PB 结构，仅适用右侧趋势交易，破位切忌死扛。" if (val.get("pb_pct") or 0) >= 75 else "")
    )

    # 5. dsh-market
    below_list = [f"{ld['name']}({ld['symbol']})" for ld in leaders if (ld.get("technical_alignment") or {}).get("below_ma20") is True]
    mkt_memo = (
        f"母 ETF 现价 `{q.get('price')}` vs `MA20({q.get('ma20')})` / `MA60({q.get('ma60')})`，"
        f"Clenow 趋势质量 `{q.get('clenow25_pct')}%` (R²=`{q.get('clenow_r2')}`)，量价健康度 `{q.get('vol_health')}`，拥挤度 `{q.get('crowd_pct')}%`；"
        f"今日前十大内部 `{lt_sum.get('advancers', 0)}` 涨 `{lt_sum.get('decliners', 0)}` 跌（加权 `{lt_sum.get('weighted_change_pct')}%`）。"
        + (f" ⚠️ 结构背离提示：核心重仓 {', '.join(below_list)} 当前处于各自日线 MA20 下方！" if below_list else " ✅ 前三大核心重仓龙头均守住各自日线 MA20，母子趋势同步。")
    )

    # 6. dsh-risk
    risk_items = list(lt_node.get("pre_divergence_flags") or []) + list(verdict.get("cautions") or []) + list(verdict.get("severe_risks") or [])
    dedup_risks = list(dict.fromkeys(risk_items))
    if (q.get("crowd_pct") or 0) >= 75:
        dedup_risks.append(f"当前成交拥挤度已达 `{q.get('crowd_pct')}%`（逼近 85% 过热警戒区），追高易遇短线获利回吐")
    risk_memo = (
        "独立反证排查检出风险点：" + "；".join(dedup_risks)
        if dedup_risks
        else "近 45 日前三大重仓龙头未检出立案、违规、大额预亏等重大负面公告暗雷；主要失效风险为大盘跌破广度阈值或单票连续 2 日收盘跌破 MA20。"
    )

    # 7. dsh-teacher
    fc_best = (fc.get("best_feeder_c") if isinstance(fc, dict) and "best_feeder_c" in fc else fc) or {}
    fc_code = fc_best.get("feeder_code") or fc_best.get("code")
    fc_name = fc_best.get("feeder_name") or fc_best.get("name")
    fc_scale = fc_best.get("scale_yi")
    fc_txt = (
        f"场外投资者可关注同指数稳健联接 C：`{fc_code} {fc_name}`（规模 `{fc_scale}` 亿，谨记持有满 7 自然日免 1.5% 惩罚性赎回费，尾盘 14:45 确认母 ETF 守在 MA20 `{q.get('ma20')}` 上方再操作）。"
        if fc_code
        else "该品种暂未匹配到 ≥1 亿稳健场外联接 C，仅建议场内按 MA20 纪律观察。"
    )
    passed_flag = bool(q.get("pure_signal_passed", q.get("quant_passed")))
    teacher_memo = (
        f"大白话总结：`{target.get('etf_code')} {target.get('etf_name')}` 在第一关技术打分拿了 `{q.get('buy_score')}` 分（`{'单标的通过' if passed_flag else '未过门禁'}`），"
        f"第二关八人团队掀开盖子检查了它肚子里占比最高的三家龙头公司，最终给出 **{verdict.get('verdict_label')}**。"
        f"记住波段生命线就是 **MA20（`{q.get('ma20')}` 元）**，连破两天就撤退，绝不跟短线波段谈恋爱。{fc_txt}"
    )

    llm_synthesis = _call_optional_llm(
        "你是短线ETF量化×八智能体穿透主控负责人。请用120字以内精炼总结技术面与前三大重仓基本面的互补裁定结论，严禁编造输入以外的数字。",
        json.dumps({"quant": q, "verdict": verdict, "risk": risk_memo}, ensure_ascii=False),
    )
    leader_memo = llm_synthesis or verdict.get("rationale") or ""

    text_by_id = {
        "data_quality": dq_memo,
        "industry": ind_memo,
        "fundamentals": fund_memo,
        "valuation": val_memo,
        "market": mkt_memo,
        "risk": risk_memo,
        "leader": leader_memo,
        "teacher": teacher_memo,
    }
    out = []
    for meta in ROLE_META:
        out.append({
            **meta,
            "memo": text_by_id.get(meta["id"], ""),
            "llm_enhanced": bool(llm_synthesis) if meta["id"] == "leader" else False,
        })
    return out


def enrich_pack_with_memos(pack: dict) -> dict:
    for t in pack.get("committee_targets") or []:
        t["part2_eight_role_memos"] = _build_eight_role_memos(t)
    return pack


def render_markdown_report(pack: dict) -> str:
    lines = [
        f"# 短线（20日）ETF 技术面量化 × 八智能体穿透互补决策报告（{pack.get('trading_day')}）",
        "",
        f"> **生成时间**：`{pack.get('as_of')}`  ",
        "> **智能体架构**：`Part 1: v4.3 确定性技术面量化漏斗` ➔ `Bridge: Top 3 重仓龙头穿透` ➔ `Part 2: 八角色子智能体 SHA256 取证会诊`  ",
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

    lines.extend(["", "---", "", "## 二、第二部分：焦点 ETF 重仓龙头穿透与八人研究团队协同会诊", ""])

    for idx, t in enumerate(pack.get("committee_targets") or [], start=1):
        q = t.get("part1_quant_verdict") or {}
        ev_pack = t.get("part2_eight_role_evidence_pack") or {}
        verdict = ev_pack.get("baseline_synergy_verdict") or {}
        leaders = ev_pack.get("core_leaders_evidence") or []
        memos = t.get("part2_eight_role_memos") or _build_eight_role_memos(t)

        lines.extend([
            f"### 焦点 {idx}：`{t.get('etf_code')} {t.get('etf_name')}`（{t.get('industry_group')} · {t.get('selection_reason')}）",
            "",
            f"- **【最终双部曲互补裁定】**：**{verdict.get('verdict_label')}**（建议标准槽位系数：`{int(float(verdict.get('recommended_position_ratio', 0)) * 100)}%`）",
            f"- **【波段硬止损生命线】**：场内 `MA20 = {q.get('ma20')}`（连续 2 个交易日收盘跌破且 MA20 5 日斜率转负无条件退出；单笔浮盈 `+12%` 阶梯止盈卖半）",
            "",
            "#### 1. 穿透前三大核心权重龙头证据总表",
            "",
            "| 股票代码 / 名称 | 占 ETF 权重 | 现价 (今日涨跌) | PE(TTM) / PB | 相对各自 MA20 | 近 45 日风险公告数 | 近 45 日正向催化数 | 不可变证据 ID (日线 / 财务) |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ])
        for ld in leaders:
            ta = ld.get("technical_alignment") or {}
            ma_tag = "⚠️ 低于MA20" if ta.get("below_ma20") is True else ("✅ 站上MA20" if ta.get("below_ma20") is False else "—")
            rf_n = len((ld.get("recent_45d_signals") or {}).get("risk_flags") or [])
            cat_n = len((ld.get("recent_45d_signals") or {}).get("positive_catalysts") or [])
            eids = ld.get("evidence_ids") or {}
            lines.append(
                f"| `{ld.get('symbol')}` **{ld.get('name')}** | `{ld.get('weight_pct')}%` | `{ld.get('live_price')}` (`{ld.get('live_change_pct')}%`) | "
                f"`{ld.get('pe_ttm')}` / `{ld.get('pb')}` | {ma_tag} (`{ta.get('ma20')}`) | `{rf_n}` 条 | `{cat_n}` 条 | "
                f"`{str(eids.get('history') or '')[:10]}…` / `{str(eids.get('finance') or '')[:10]}…` |"
            )

        lines.extend(["", "#### 2. 八角色投研团队会诊纪要", ""])
        for item in memos:
            lines.append(f"- **{item['title']}**：{item['memo']}")
        lines.append("")

    lines.extend([
        "---",
        "",
        "> **合规免责声明**：本报告由短线量化模型与八角色投研子智能体基于公开行情与披露公告自动核验生成，仅用于投研逻辑验证与模拟盘记录，**不构成任何真实证券投资建议，严禁向真实券商下单**。",
    ])
    return "\n".join(lines) + "\n"


def export_web_dashboard_data(pack: dict, custom_codes: list[str] | None = None) -> Path:
    """Write latest.json, dated snapshot JSON, backtest_7yr.json, and index.json under docs/data/."""
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)

    if BACKTEST_SRC.is_file():
        shutil.copyfile(BACKTEST_SRC, DOCS_DATA_DIR / "backtest_7yr.json")

    day = str(pack.get("trading_day") or datetime.now(TZ_SH).strftime("%Y-%m-%d"))
    snap_id = f"{day}_{'-'.join(custom_codes)}" if custom_codes else day
    snap_path = SNAPSHOTS_DIR / f"{snap_id}.json"
    snap_path.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

    # Update latest.json when running full daily scan (or if latest.json doesn't exist yet)
    latest_path = DOCS_DATA_DIR / "latest.json"
    if not custom_codes or not latest_path.is_file():
        latest_path.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

    # Rebuild snapshots index.json: primary daily scans first within the same trading day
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
    ap = argparse.ArgumentParser(description="Run Standalone Short-Term ETF Quant x 8-Role Penetration Agent")
    ap.add_argument("--codes", default="", help="Optional comma-separated 6-digit ETF codes, e.g. 159516")
    ap.add_argument("--max-etfs", type=int, default=2)
    ap.add_argument("--top-holdings", type=int, default=3)
    ap.add_argument("--out", default="", help="Optional output markdown file path")
    ap.add_argument("--no-site", action="store_true", help="Skip updating docs/data/*.json web dashboard files")
    args = ap.parse_args()

    codes = [c.strip() for c in args.codes.split(",") if c.strip()] if args.codes else []
    pack = fetch_committee_pack_via_node(codes, max_etfs=args.max_etfs, top_holdings=args.top_holdings)
    pack = enrich_pack_with_memos(pack)
    md = render_markdown_report(pack)

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    suffix = f"_{'_'.join(codes)}" if codes else ""
    out_path = Path(args.out) if args.out else (REPORTS_DIR / f"{pack.get('trading_day')}_短线ETF技术面x八智能体穿透会诊报告{suffix}.md")
    out_path.write_text(md, encoding="utf-8")
    print(f"[ShortEtfAgent] 已生成双部曲会诊报告: {out_path}")

    if not args.no_site:
        snap_path = export_web_dashboard_data(pack, custom_codes=codes or None)
        print(f"[ShortEtfAgent] 已同步更新在线看板数据: {snap_path}")

    for t in pack.get("committee_targets") or []:
        v = (t.get("part2_eight_role_evidence_pack") or {}).get("baseline_synergy_verdict") or {}
        print(f"  -> {t.get('etf_code')} {t.get('etf_name')}: {v.get('verdict_label')}")


if __name__ == "__main__":
    main()
