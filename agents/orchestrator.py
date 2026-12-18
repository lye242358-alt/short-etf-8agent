"""Multi-Agent Orchestrator：条件规划 -> 上游证据回执 -> 领域专员（确定性）-> 风控质询（含 LLM 公告定性）-> 主控裁决。

诚实分工（与 README/PRD 一致）：
- 决策核心是确定性规则（技术面门禁、MA20/扣非/ATR/拥挤度检查、仓位公式），保证可复现与可审计；
- LLM 只在「公告风险定性」这一个决策点参与，并受护栏约束（见 agents/announcement_risk.py）；
- 主控的自然语言总结（可选 LLM）只是叙述，不改变任何数字与仓位。

所有步骤的状态 / 耗时 / 失败原因都由 StepRunner 真实记录，不再预填 "completed"。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

from .announcement_risk import classify as classify_announcements
from .announcement_risk import resolve_engine
from .llm import LLMClient
from .specs import AGENT_SPECS, get_agent_specs_list
from .verdict import compute_verdict

TZ_SH = timezone(timedelta(hours=8))


class StepRunner:
    """记录每个阶段的真实执行状态：completed / skipped / failed，以及耗时与原因。"""

    def __init__(self) -> None:
        self.steps: list[dict] = []

    def run(self, phase: str, owner: str, goal: str, fn, skip_reason: str | None = None):
        rec = {"step": len(self.steps) + 1, "phase": phase, "owner": owner, "goal": goal,
               "status": "pending", "duration_ms": 0, "note": None}
        self.steps.append(rec)
        if skip_reason:
            rec.update(status="skipped", note=skip_reason)
            return None
        t0 = time.perf_counter()
        try:
            out = fn()
            rec["status"] = "completed"
            return out
        except Exception as exc:  # 单步失败不拖垮整场会诊，但显式记录
            rec.update(status="failed", note=f"{type(exc).__name__}: {str(exc)[:160]}")
            return None
        finally:
            rec["duration_ms"] = int((time.perf_counter() - t0) * 1000)


def _coverage(values: list) -> float:
    return round(sum(v is not None and v != "" for v in values) / len(values), 2) if values else 0.0


class MultiAgentOrchestrator:
    def __init__(self, risk_engine: str | None = None, client: LLMClient | None = None) -> None:
        self.specs = AGENT_SPECS
        self.client = client or LLMClient.from_env()
        self.risk_engine = resolve_engine(risk_engine or os.environ.get("SHORT_AGENT_RISK_MODE"), self.client)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _upstream_receipts(code, q, lt_node, lt_sum, leaders, fc_code, fc_name, fc_scale, sz, atr_pct_val) -> list[dict]:
        """上游 JS 管线（engine/js/short-committee-service.mjs）已执行的工具回执；状态按实际数据是否存在判定。"""
        calls = [
            {"tool": "quant_funnel", "caller": "leader", "args": {"etf_code": code},
             "status": "ok" if q.get("buy_score") is not None else "gap", "evidence_sha256": None,
             "observation": f"现价 {q.get('price')} vs MA20({q.get('ma20')}), 买点分={q.get('buy_score')}({q.get('buy_grade')})"},
            {"tool": "compute_sharpe_volatility_budget", "caller": "market", "args": {"etf_code": code},
             "status": "ok" if sz.get("vol_budget_ratio") is not None else "gap", "evidence_sha256": None,
             "observation": f"ATR14%={atr_pct_val if atr_pct_val is not None else '—'}%, 波动率预算={sz.get('vol_budget_ratio', '—')}"},
            {"tool": "etf_lookthrough_top10", "caller": "fundamentals", "args": {"etf_code": code, "top_core": len(leaders)},
             "status": "ok" if lt_node.get("ok") else "gap", "evidence_sha256": None,
             "observation": f"季报基准 {lt_node.get('report_date')}, 前十大权重 {lt_sum.get('top10_weight_pct')}%"},
        ]
        for ld in leaders:
            sym, nm = ld.get("symbol"), ld.get("name")
            eids = ld.get("evidence_ids") or {}
            ta = ld.get("technical_alignment") or {}
            fs = ld.get("latest_finance_summary") or {}
            anns = (ld.get("recent_45d_signals") or {}).get("announcements")
            calls += [
                {"tool": "fetch_daily_bars_and_ma20", "caller": "market", "args": {"symbol": sym},
                 "status": "ok" if ta.get("ma20") is not None else "gap",
                 "evidence_sha256": eids.get("market_analysis") or eids.get("history"),
                 "observation": f"{nm} 现价 {ld.get('live_price')} vs MA20({ta.get('ma20')})"},
                {"tool": "extract_quarterly_financials", "caller": "fundamentals", "args": {"symbol": sym},
                 "status": "ok" if fs else "gap", "evidence_sha256": eids.get("finance"),
                 "observation": f"{nm} 报告期 {fs.get('latest_period') or '—'}, 指标 {len(fs.get('metrics') or {})} 项"},
                {"tool": "clean_45d_announcements", "caller": "data_quality", "args": {"symbol": sym, "lookback_days": 45},
                 "status": "ok" if anns else ("gap" if anns is None else "empty"),
                 "evidence_sha256": eids.get("events_cleaned") or eids.get("events_raw"),
                 "observation": f"{nm} 近45日公告目录 {len(anns) if anns is not None else '未提供（旧版上游）'} 条"},
            ]
        calls.append({"tool": "match_off_exchange_feeder_c", "caller": "teacher", "args": {"etf_code": code},
                      "status": "ok" if fc_code else "none", "evidence_sha256": None,
                      "observation": f"{fc_code} {fc_name} (规模 {fc_scale} 亿)" if fc_code else "无 >=1亿 稳健联接 C"})
        for i, c in enumerate(calls, 1):
            c["seq"] = i
            c["executed_in"] = "upstream_js_pipeline"
        return calls

    # ------------------------------------------------------------------ main
    def run_target_session(self, target: dict, trading_day: str) -> dict:
        code = str(target.get("etf_code") or "")
        name = str(target.get("etf_name") or code)
        group = str(target.get("industry_group") or "未知行业")
        q = target.get("part1_quant_verdict") or {}
        lt_node = target.get("bridge_lookthrough") or {}
        lt_sum = lt_node.get("summary") or {}
        ev_pack = target.get("part2_eight_role_evidence_pack") or {}
        leaders = ev_pack.get("core_leaders_evidence") or []
        js_verdict = ev_pack.get("baseline_synergy_verdict") or {}
        fc = target.get("off_exchange_feeder_c") or {}
        fc_best = (fc.get("best_feeder_c") if isinstance(fc, dict) and "best_feeder_c" in fc else fc) or {}
        fc_code = fc_best.get("feeder_code") or fc_best.get("code")
        fc_name = fc_best.get("feeder_name") or fc_best.get("name")
        fc_scale = fc_best.get("scale_yi")
        sz = q.get("sharpe_sizing") or {}
        atr_pct_val = q.get("atr_pct") if q.get("atr_pct") is not None else sz.get("atr_pct")
        try:
            vol_budget_r = float(sz.get("vol_budget_ratio")) if sz.get("vol_budget_ratio") is not None else 1.0
        except (TypeError, ValueError):
            vol_budget_r = 1.0
        pure_passed = bool(q.get("pure_signal_passed", q.get("quant_passed")))
        calls_before = len(self.client.calls)
        runner = StepRunner()

        # PHASE 1 —— 条件规划：门禁未过则短路后续高成本步骤（不调用 LLM，省成本也防翻案）
        gate_skip = None if pure_passed else f"量化门禁未过（{q.get('pure_block_reason') or q.get('block_reason') or '未达标'}），按铁律短路"
        runner.run("PLAN", "leader", f"校验 {code} 技术面门禁（买点分 {q.get('buy_score')}，过线={pure_passed}），生成执行计划",
                   lambda: True)

        # PHASE 2 —— 上游工具回执
        tool_calls = runner.run(
            "TOOL_EVIDENCE", "data_quality", f"读取上游工具回执：{len(leaders)} 只重仓龙头的日线/财报/公告证据",
            lambda: self._upstream_receipts(code, q, lt_node, lt_sum, leaders, fc_code, fc_name, fc_scale, sz, atr_pct_val),
        ) or []

        # PHASE 3 —— 领域专员（确定性规则模板）
        claims = runner.run("SPECIALIST_CLAIMS", "industry,fundamentals,valuation,market",
                            "四位领域专员基于证据输出立场（确定性规则，engine=rule）",
                            lambda: self._specialist_claims(q, lt_node, lt_sum, leaders, group, vol_budget_r, atr_pct_val, pure_passed)) or []

        # PHASE 4 —— 风控质询：公告风险智能体（rule/single/debate）+ 规则检查
        ann_items, ann_meta = [], {}
        for ld in leaders:
            for k, a in enumerate((ld.get("recent_45d_signals") or {}).get("announcements") or []):
                iid = f"{ld.get('symbol')}-{k}"
                ann_items.append({"id": iid, "title": a.get("title", ""), "company": ld.get("name"), "symbol": ld.get("symbol")})
                ann_meta[iid] = {"date": a.get("date"), "symbol": str(ld.get("symbol"))}
        engine_used = self.risk_engine if pure_passed else "rule"
        ann_results = runner.run(
            "ANNOUNCEMENT_RISK", "risk", f"公告风险智能体定性 {len(ann_items)} 条近45日公告（engine={engine_used}，含护栏）",
            lambda: classify_announcements(ann_items, engine=engine_used, client=self.client),
            skip_reason=None if ann_items else "上游未提供公告目录",
        ) or []
        ann_by_symbol: dict[str, list[dict]] = {}
        for r in ann_results:
            m = ann_meta.get(r["id"], {})
            ann_by_symbol.setdefault(m.get("symbol", ""), []).append(
                {"title": r["title"], "date": m.get("date"), "label": r["label"], "engine": r["engine"],
                 "rule_label": r["rule_label"], "llm_label": r.get("llm_label"), "reason": r.get("reason"),
                 "guardrail": r.get("guardrail"), "fallback": r.get("fallback")})
        challenges = runner.run("CRITIC_CHALLENGE", "risk", "风控反证官汇总质询（公告定性 + MA20/扣非/ATR/拥挤度规则）",
                                lambda: self._challenges(q, leaders, ann_by_symbol, atr_pct_val, vol_budget_r)) or []

        # PHASE 5 —— 主控裁决（确定性公式；LLM 仅可选叙述）
        verdict = runner.run("LEADER_RESOLUTION", "leader", "按 strategy_spec.json 合成三档仓位 × 波动率预算",
                             lambda: compute_verdict(target, leaders, ann_by_symbol)) or js_verdict
        narrative = runner.run(
            "LEADER_NARRATIVE", "leader", "（可选）LLM 生成主控叙述，不改变任何数字",
            lambda: self.client.chat([
                {"role": "system", "content": self.specs["leader"]["system_prompt"]},
                {"role": "user", "content": json.dumps({"etf": f"{code} {name}", "verdict": verdict, "challenges": challenges},
                                                       ensure_ascii=False)}], role="leader_narrative"),
            skip_reason=gate_skip or (None if self.client.available else "未配置 LLM，使用确定性叙述"),
        )
        delta = None
        if js_verdict and js_verdict.get("verdict_code") != verdict.get("verdict_code"):
            delta = {"rule_only_verdict": js_verdict.get("verdict_code"), "final_verdict": verdict.get("verdict_code"),
                     "rule_only_position": js_verdict.get("recommended_position_ratio"),
                     "final_position": verdict.get("recommended_position_ratio"),
                     "reason": f"公告风险由 {engine_used} 引擎重新定性后裁决改变"}

        final_pos_pct = int(round(float(verdict.get("recommended_position_ratio") or 0.0) * 100))
        sweep_pct = max(0, 100 - final_pos_pct)
        sweep_target = verdict.get("cash_sweep_target") or "511360 短融ETF / 同大厂货币基金C"
        code_map = {"QUANT_BLOCKED": "IRON_RULE_BLOCKED", "RISK_VETO": "CRITIC_VETO_ACCEPTED",
                    "DIVERGENCE_HALF": "CRITIC_DOWNGRADE_ACCEPTED", "RESONANCE_PASS": "CONSENSUS_APPROVED"}
        resolution_note = f"{verdict.get('verdict_label')}：{verdict.get('rationale')}（最终槽位 {final_pos_pct}%，余 {sweep_pct}% 挂靠 {sweep_target}）"
        fc_txt = (f"场外可关注联接 C：`{fc_code} {fc_name}`（规模 `{fc_scale}` 亿，持有满 7 自然日免惩罚性赎回费）。"
                  if fc_code else "暂未匹配到 ≥1 亿场外联接 C。")
        teacher_memo = (f"执行顾问：`{code} {name}` 技术面买点分 `{q.get('buy_score')}`（{'通过' if pure_passed else '未过门禁'}），"
                        f"最终裁定 **{verdict.get('verdict_label')}**（槽位 `{final_pos_pct}%`）。防守线 MA20=`{q.get('ma20')}`，"
                        f"连破两日且斜率向下退出；空余 `{sweep_pct}%` 放 `{sweep_target}`。{fc_txt}")
        leader_memo = narrative or verdict.get("rationale") or ""

        risk_memo = ("独立质询检出：" + "；".join(c["issue"] for c in challenges)) if challenges else \
            "已完成交叉复核：未检出公告风险、龙头破位、扣非亏损或高波动问题；失效边界为连续 2 日收盘跌破 MA20。"
        memo_src = {c["agent_id"]: c["claim"] for c in claims}
        role_memos = []
        for rid, accent in [("data_quality", "slate"), ("industry", "blue"), ("fundamentals", "indigo"), ("valuation", "purple"),
                            ("market", "cyan"), ("risk", "amber"), ("leader", "emerald"), ("teacher", "teal")]:
            memo = {"risk": risk_memo, "leader": leader_memo, "teacher": teacher_memo}.get(rid, memo_src.get(rid, ""))
            llm_flag = (rid == "leader" and bool(narrative)) or (rid == "risk" and engine_used != "rule" and any(
                not r.get("fallback") for r in ann_results))
            role_memos.append({"id": rid, "name": self.specs[rid]["name"], "title": self.specs[rid]["name"],
                               "badge": self.specs[rid]["badge"], "accent": accent, "memo": memo,
                               "engine": self.specs[rid].get("engine", "rule"), "llm_enhanced": llm_flag})

        session_calls = self.client.calls[calls_before:]
        llm_used = any(c.ok for c in session_calls)
        all_ev = {v for ld in leaders for v in (ld.get("evidence_ids") or {}).values() if v}
        agent_session = {
            "session_id": f"mas-{trading_day}-{code}",
            "mode": "hybrid_rule_plus_llm" if llm_used else "deterministic_rule_engine",
            "announcement_risk_engine": engine_used,
            "executed_at": datetime.now(TZ_SH).isoformat(timespec="seconds"),
            "agent_roster": get_agent_specs_list(),
            "plan_dag": runner.steps,
            "tool_calls": tool_calls,
            "announcement_assessments": ann_by_symbol,
            "debate_rounds": {
                "round1_specialist_claims": claims,
                "round2_critic_challenges": challenges,
                "round3_leader_resolution": {
                    "action": code_map.get(verdict.get("verdict_code"), "UNKNOWN"),
                    "note": resolution_note,
                    "final_position_ratio": verdict.get("recommended_position_ratio", 0.0),
                    "verdict_label": verdict.get("verdict_label"),
                    "leader_synthesis": leader_memo,
                    "leader_synthesis_is_llm_narrative": bool(narrative),
                    "advisor_summary": teacher_memo,
                },
            },
            "decision_delta_vs_rule_only": delta,
            "llm_usage": {
                "calls": len(session_calls), "failed": sum(1 for c in session_calls if not c.ok),
                "prompt_tokens": sum(c.prompt_tokens for c in session_calls),
                "completion_tokens": sum(c.completion_tokens for c in session_calls),
            },
            "evidence_count": len(all_ev),
        }
        return {"memos": role_memos, "agent_session": agent_session, "final_verdict": verdict, "rule_only_verdict": js_verdict}

    # ------------------------------------------------------------------ phase 3
    def _specialist_claims(self, q, lt_node, lt_sum, leaders, group, vol_budget_r, atr_pct_val, pure_passed) -> list[dict]:
        ev_tags, q_issues = [], 0
        for ld in leaders:
            e = ld.get("evidence_ids") or {}
            q_issues += len(ld.get("data_quality_issues") or [])
            ev_tags.append(f"{ld.get('name')}({ld.get('symbol')}): 日线`{str(e.get('history') or '')[:12]}`/财务`{str(e.get('finance') or '')[:12]}`/公告`{str(e.get('events_cleaned') or e.get('events_raw') or '')[:12]}`")
        dq_memo = (f"母 ETF 季报基准 `{lt_node.get('report_date') or '—'}`；前 {len(leaders)} 大龙头三源取证；"
                   f"OHLC 异常隔离 `{q_issues}` 处。证据短链：{'；'.join(ev_tags) or '无'}。")

        sf = q.get("institutional_share_flow") or {}
        ind_stance = "bullish" if q.get("rrg_quad") in ("领涨期", "改善期") else "cautious"
        ind_memo = (f"【{group}】RRG `{q.get('rrg_quad') or '—'}`；该 ETF 近 5 日份额净申赎 `{sf.get('etf_net_5d_yi', '—')}` 亿"
                    f"（{sf.get('etf_flow_tag') or '—'}），行业近 20 日 `{sf.get('sector_net_20d_yi', '—')}` 亿；"
                    f"前十大集中度 `{lt_sum.get('top10_weight_pct', '—')}%`。")

        parts, loss = [], 0
        for ld in leaders:
            fs = ld.get("latest_finance_summary") or {}
            metrics = fs.get("metrics") or {}
            note = f"PE(TTM)={ld.get('pe_ttm')}"
            ded = next((float(v) for k, v in metrics.items() if "扣非" in str(k) and isinstance(v, (int, float))), None)
            if ld.get("pe_ttm") is not None and float(ld["pe_ttm"]) < 0:
                note += "(阶段性亏损)"; loss += 1
            elif ded is not None and ded < 0:
                note += f"(扣非亏损{ded / 1e8:.2f}亿)"; loss += 1
            preview = "、".join(f"{k}={v}" for k, v in list(metrics.items())[:3]) or "详见财务证据"
            parts.append(f"**{ld.get('name')}**（权重 `{ld.get('weight_pct')}%`，{note}，`{fs.get('latest_period') or '—'}`：{preview}）")
        fund_memo = "前三大龙头财务事实：" + ("；".join(parts) or "暂无 A 股重仓财务记录。")

        val = q.get("valuation") or {}
        high_pb = (val.get("pb_pct") or 0) >= 75
        val_stance = "cautious" if high_pb or (val.get("pe_pct") or 0) >= 70 else "neutral"
        val_memo = (f"估值锚 `{val.get('eva_label') or '—'}`（PE `{val.get('pe')}`/分位 `{val.get('pe_pct')}%`；PB `{val.get('pb')}`/分位 `{val.get('pb_pct')}%`）；"
                    f"前十大调和 PE `{lt_sum.get('weighted_pe_ttm')}`。" + (" 高 PB 分位，仅适合右侧趋势交易。" if high_pb else ""))

        below = [f"{ld.get('name')}({ld.get('symbol')})" for ld in leaders if (ld.get("technical_alignment") or {}).get("below_ma20") is True]
        mkt_stance = "cautious" if (below or not pure_passed or vol_budget_r < 0.95) else "bullish"
        mkt_memo = (f"母 ETF `{q.get('price')}` vs MA20 `{q.get('ma20')}` / MA60 `{q.get('ma60')}`；Clenow R²=`{q.get('clenow_r2', '—')}`；"
                    f"ATR14%=`{atr_pct_val if atr_pct_val is not None else '—'}`；拥挤度 `{q.get('crowd_pct')}%`。"
                    + (f" 背离：{', '.join(below)} 位于各自 MA20 下方。" if below else " 前三大龙头均在 MA20 上方。"))

        ld_cov = [x for ld in leaders for x in (ld.get("latest_finance_summary"), (ld.get("technical_alignment") or {}).get("ma20"))]
        return [
            {"agent_id": "data_quality", "agent_name": "数据审计（规则）", "engine": "rule", "stance": "verified",
             "evidence_coverage": _coverage([lt_node.get("report_date")] + [ld.get("evidence_ids") for ld in leaders]), "claim": dq_memo},
            {"agent_id": "industry", "agent_name": "行业景气（规则，仅提示）", "engine": "rule", "stance": ind_stance,
             "evidence_coverage": _coverage([q.get("rrg_quad"), sf.get("etf_net_5d_yi"), sf.get("sector_net_20d_yi"), lt_sum.get("top10_weight_pct")]), "claim": ind_memo},
            {"agent_id": "fundamentals", "agent_name": "基本面穿透（规则，未回测）", "engine": "rule", "stance": "cautious" if loss else "bullish",
             "evidence_coverage": _coverage([ld.get("latest_finance_summary") for ld in leaders]), "claim": fund_memo},
            {"agent_id": "valuation", "agent_name": "估值参考（规则，仅提示）", "engine": "rule", "stance": val_stance,
             "evidence_coverage": _coverage([val.get("pe_pct"), val.get("pb_pct"), lt_sum.get("weighted_pe_ttm")]), "claim": val_memo},
            {"agent_id": "market", "agent_name": "重仓破位风控（规则，已回测有效）", "engine": "rule", "stance": mkt_stance,
             "evidence_coverage": _coverage([q.get("ma20"), q.get("ma60"), atr_pct_val, q.get("crowd_pct")] + ld_cov), "claim": mkt_memo},
        ]

    # ------------------------------------------------------------------ phase 4
    @staticmethod
    def _challenges(q, leaders, ann_by_symbol, atr_pct_val, vol_budget_r) -> list[dict]:
        out: list[dict] = []
        for ld in leaders:
            w = float(ld.get("weight_pct") or 0)
            ta = ld.get("technical_alignment") or {}
            if ta.get("below_ma20") is True:
                out.append({"challenger": "risk", "engine": "rule", "target_agent": "market,industry",
                            "severity": "medium" if w >= 8.0 else "low",
                            "issue": f"重仓龙头 {ld.get('name')}(权重 {w}%) 现价 {ld.get('live_price')} 跌破自身 MA20({ta.get('ma20')})",
                            "action_request": "警惕指数掩护下的底层走弱，建议降至半仓"})
            for a in ann_by_symbol.get(str(ld.get("symbol")), []):
                if a["label"] not in ("severe", "caution"):
                    continue
                extra = f"；护栏：{a['guardrail']}" if a.get("guardrail") else ""
                out.append({"challenger": "risk", "engine": a["engine"], "target_agent": "fundamentals",
                            "severity": "high" if a["label"] == "severe" else "medium",
                            "issue": f"{ld.get('name')} 公告《{a['title']}》({a.get('date')}) 定性为 {a['label']}（规则={a['rule_label']}，{a.get('reason') or ''}{extra}）",
                            "action_request": "重大风险且权重≥5% 一票否决；温和风险计入降仓条件"})
            ded = next((float(v) for k, v in ((ld.get("latest_finance_summary") or {}).get("metrics") or {}).items()
                        if "扣非" in str(k) and isinstance(v, (int, float))), None)
            if ded is not None and ded < 0 and w >= 5.0:
                out.append({"challenger": "risk", "engine": "rule", "target_agent": "fundamentals,valuation", "severity": "medium",
                            "issue": f"重仓龙头 {ld.get('name')}(权重 {w}%) 扣非净利润亏损 {ded / 1e8:.2f} 亿",
                            "action_request": "主业盈利安全垫薄弱，建议半仓"})
        if atr_pct_val is not None and float(atr_pct_val) > 2.5:
            out.append({"challenger": "risk", "engine": "rule", "target_agent": "market,leader", "severity": "medium",
                        "issue": f"母 ETF ATR14% = {atr_pct_val}% > 2.5%",
                        "action_request": f"按波动率预算缩仓至 {round(vol_budget_r * 100, 1)}%"})
        if (q.get("crowd_pct") or 0) >= 70:
            out.append({"challenger": "risk", "engine": "rule", "target_agent": "market", "severity": "medium",
                        "issue": f"成交拥挤度 {q.get('crowd_pct')}%（逼近 80% 红线）", "action_request": "禁止盘中追高"})
        return out
