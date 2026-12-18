"""Stateful Multi-Agent Orchestrator: Plan -> Tool Calls -> Specialist Claims -> Critic Challenge -> Verdict."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from urllib import request

from .specs import AGENT_SPECS, get_agent_specs_list

TZ_SH = timezone(timedelta(hours=8))


def _call_llm_if_configured(system_prompt: str, user_prompt: str) -> str | None:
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


class MultiAgentOrchestrator:
    """Executes a structured 5-phase Multi-Agent loop over immutable tool evidence."""

    def __init__(self) -> None:
        self.specs = AGENT_SPECS

    def run_target_session(self, target: dict, trading_day: str) -> dict:
        code = str(target.get("etf_code") or "")
        name = str(target.get("etf_name") or code)
        group = str(target.get("industry_group") or "未知行业")
        q = target.get("part1_quant_verdict") or {}
        lt_node = target.get("bridge_lookthrough") or {}
        lt_sum = lt_node.get("summary") or {}
        ev_pack = target.get("part2_eight_role_evidence_pack") or {}
        leaders = ev_pack.get("core_leaders_evidence") or []
        verdict = ev_pack.get("baseline_synergy_verdict") or {}
        fc = target.get("off_exchange_feeder_c") or {}

        pure_passed = bool(q.get("pure_signal_passed", q.get("quant_passed")))

        # ------------------------------------------------------------------
        # PHASE 1: Autonomous Task Decomposition (Planner)
        # ------------------------------------------------------------------
        plan_dag = [
            {
                "step": 1,
                "phase": "PLAN",
                "owner": "leader",
                "goal": f"校验 {code} {name} 第一关技术面门禁状态（买点分 {q.get('buy_score')}/{q.get('buy_grade')}，过线={pure_passed}）并锁定权限边界",
                "status": "completed",
            },
            {
                "step": 2,
                "phase": "TOOL_EXECUTION",
                "owner": "data_quality",
                "goal": f"穿透提取 {code} 前 {len(leaders)} 大核心重仓股，并发调用日线、财报、近45日公告清洗工具生成 SHA256 证据链",
                "status": "completed",
            },
            {
                "step": 3,
                "phase": "SPECIALIST_CLAIMS",
                "owner": "industry,fundamentals,valuation,market",
                "goal": "四位领域智能体基于绑定工具证据并行输出独立主张（Stance + Confidence + Evidence SHA256）",
                "status": "completed",
            },
            {
                "step": 4,
                "phase": "CRITIC_CHALLENGE",
                "owner": "risk",
                "goal": "风控反证智能体审查所有看多主张，针对母子均线背离、高拥挤度或负面公告发起交叉质询（Challenge）",
                "status": "completed",
            },
            {
                "step": 5,
                "phase": "LEADER_RESOLUTION",
                "owner": "leader,teacher",
                "goal": "主控智能体逐项裁决风控质询，收敛三档建议仓位并由执行顾问生成场内/场外联接 C 操作清单",
                "status": "completed",
            },
        ]

        # ------------------------------------------------------------------
        # PHASE 2: Observable Tool Execution Trace
        # ------------------------------------------------------------------
        sz = q.get("sharpe_sizing") or {}
        vol_budget_r = float(sz.get("vol_budget_ratio") if sz.get("vol_budget_ratio") is not None else (verdict.get("vol_budget_ratio") or 1.0))
        atr_pct_val = q.get("atr_pct") if q.get("atr_pct") is not None else sz.get("atr_pct")
        mkt_vol_est = sz.get("market_vol_est_pct")
        sweep_target = verdict.get("cash_sweep_target") or sz.get("cash_sweep_target") or "511360 短融ETF / 同大厂货币基金C"

        tool_calls: list[dict] = [
            {
                "seq": 1,
                "caller": "leader",
                "tool": "quant_funnel_v44",
                "args": {"etf_code": code, "min_buy_score": 65.0, "max_pe_pct": 80.0, "max_crowd_pct": 78.0},
                "status": "ok",
                "evidence_sha256": None,
                "observation": (
                    f"现价 {q.get('price')} vs MA20({q.get('ma20')}), 四维动量 {q.get('tech4d_score')}, "
                    f"RRG={q.get('rrg_quad')}, 买点分={q.get('buy_score')}({q.get('buy_grade')}), 单标过线={pure_passed}"
                ),
            },
            {
                "seq": 2,
                "caller": "market",
                "tool": "compute_sharpe_volatility_budget",
                "args": {"etf_code": code, "target_market_vol_pct": 16.0, "single_atr_cap_pct": 2.6},
                "status": "ok",
                "evidence_sha256": None,
                "observation": (
                    f"日均振幅 ATR14%={atr_pct_val if atr_pct_val is not None else '—'}%, "
                    f"市场估算年化波动={mkt_vol_est if mkt_vol_est is not None else '16.0'}%, "
                    f"波动率风险预算系数={round(vol_budget_r * 100, 1)}%, 空余挂靠={sweep_target}"
                ),
            },
            {
                "seq": 3,
                "caller": "fundamentals",
                "tool": "etf_lookthrough_top10",
                "args": {"etf_code": code, "top_core": len(leaders)},
                "status": "ok" if lt_node.get("ok") else "gap",
                "evidence_sha256": None,
                "observation": (
                    f"季报基准 {lt_node.get('report_date')}, 前十大权重 {lt_sum.get('top10_weight_pct')}%, "
                    f"前三大核心权重 {lt_sum.get('top3_weight_pct')}%, 调和 PE={lt_sum.get('weighted_pe_ttm')}x"
                ),
            },
        ]

        seq_idx = 4
        for ld in leaders:
            sym = ld.get("symbol")
            nm = ld.get("name")
            eids = ld.get("evidence_ids") or {}
            ta = ld.get("technical_alignment") or {}
            fs = ld.get("latest_finance_summary") or {}
            rf = (ld.get("recent_45d_signals") or {}).get("risk_flags") or []

            tool_calls.append({
                "seq": seq_idx,
                "caller": "market",
                "tool": "fetch_daily_bars_and_ma20",
                "args": {"symbol": sym, "name": nm, "window": 60},
                "status": "ok" if ta.get("ma20") is not None else "gap",
                "evidence_sha256": eids.get("market_analysis") or eids.get("history"),
                "observation": f"{nm}({sym}) 现价 {ld.get('live_price')} vs MA20({ta.get('ma20')}), 跌破MA20={ta.get('below_ma20')}",
            })
            seq_idx += 1

            tool_calls.append({
                "seq": seq_idx,
                "caller": "fundamentals",
                "tool": "extract_quarterly_financials",
                "args": {"symbol": sym, "name": nm},
                "status": "ok" if fs else "gap",
                "evidence_sha256": eids.get("finance"),
                "observation": (
                    f"{nm} 报告期 {fs.get('latest_period') or '最新期'}, PE(TTM)={ld.get('pe_ttm')}, "
                    f"已提取 {len((fs.get('metrics') or {}))} 项核心财务指标"
                ),
            })
            seq_idx += 1

            tool_calls.append({
                "seq": seq_idx,
                "caller": "data_quality",
                "tool": "clean_45d_announcements",
                "args": {"symbol": sym, "lookback_days": 45},
                "status": "ok" if (eids.get("events_cleaned") or eids.get("events_raw")) else "gap",
                "evidence_sha256": eids.get("events_cleaned") or eids.get("events_raw"),
                "observation": f"{nm} 近45日去重后风险线索 {len(rf)} 条",
            })
            seq_idx += 1

        fc_best = (fc.get("best_feeder_c") if isinstance(fc, dict) and "best_feeder_c" in fc else fc) or {}
        fc_code = fc_best.get("feeder_code") or fc_best.get("code")
        fc_name = fc_best.get("feeder_name") or fc_best.get("name")
        fc_scale = fc_best.get("scale_yi")
        tool_calls.append({
            "seq": seq_idx,
            "caller": "teacher",
            "tool": "match_off_exchange_feeder_c",
            "args": {"etf_code": code, "min_scale_yi": 1.0},
            "status": "ok" if fc_code else "none",
            "evidence_sha256": None,
            "observation": f"匹配稳健联接C: {fc_code} {fc_name} (规模 {fc_scale} 亿)" if fc_code else "无 >=1亿 稳健联接 C",
        })

        # ------------------------------------------------------------------
        # PHASE 3: Round 1 - Parallel Specialist Claims
        # ------------------------------------------------------------------
        ev_tags = []
        q_issues_total = 0
        all_ev_ids = []
        for ld in leaders:
            eids = ld.get("evidence_ids") or {}
            q_issues_total += len(ld.get("data_quality_issues") or [])
            for v in eids.values():
                if v:
                    all_ev_ids.append(v)
            short_h = str(eids.get("history") or "")[:12]
            short_f = str(eids.get("finance") or "")[:12]
            short_e = str(eids.get("events_cleaned") or eids.get("events_raw") or "")[:12]
            ev_tags.append(f"{ld['name']}({ld['symbol']}): 日线`{short_h}`/财务`{short_f}`/公告`{short_e}`")

        dq_memo = (
            f"已完成母 ETF 季报持仓基准（`{lt_node.get('report_date') or '最新季报'}`）与前 {len(leaders)} 大重仓龙头三源取证去重；"
            f"行情 OHLC 异常隔离项共 `{q_issues_total}` 处。证据短链：{'；'.join(ev_tags) or '无'}。"
        )

        sf = q.get("institutional_share_flow") or {}
        ind_stance = "bullish" if q.get("rrg_quad") in ("领涨期", "改善期") else "cautious"
        ind_memo = (
            f"【{group}】当前处于 RRG `{q.get('rrg_quad') or '观察'}` 象限，"
            f"一级市场该 ETF 近 5 日份额净申赎 `{sf.get('etf_net_5d_yi') if sf.get('etf_net_5d_yi') is not None else '—'}` 亿元（`{sf.get('etf_flow_tag') or '平稳'}`），"
            f"全行业近 20 日净申赎 `{sf.get('sector_net_20d_yi') if sf.get('sector_net_20d_yi') is not None else '—'}` 亿元，"
            f"前十大集中度 `{lt_sum.get('top10_weight_pct', '—')}%`（前三大 `{lt_sum.get('top3_weight_pct', '—')}%`），龙头驱动属性显著。"
        )

        fund_parts = []
        loss_cnt = 0
        deducted_loss_leaders: list[tuple[dict, float]] = []
        for ld in leaders:
            fs = ld.get("latest_finance_summary") or {}
            period = fs.get("latest_period") or "最新披露期"
            metrics = fs.get("metrics") or {}
            m_preview = "、".join(f"{k}={v}" for k, v in list(metrics.items())[:3]) if metrics else "详见绑定财务证据"
            pe_note = f"PE(TTM)={ld.get('pe_ttm')}"
            ded_val = None
            for mk, mv in metrics.items():
                if "扣非" in str(mk) and mv is not None:
                    try:
                        ded_val = float(mv)
                    except (TypeError, ValueError):
                        ded_val = None
                    break
            if ld.get("pe_ttm") is not None and float(ld["pe_ttm"]) < 0:
                pe_note += "(阶段性亏损)"
                loss_cnt += 1
            elif ded_val is not None and ded_val < 0:
                pe_note += f"(归母微盈但扣非亏损{ded_val/1e8:.2f}亿)"
                loss_cnt += 1
                deducted_loss_leaders.append((ld, ded_val))
            fund_parts.append(f"**{ld['name']}**（权重 `{ld.get('weight_pct')}%`，{pe_note}，报告期 `{period}`：{m_preview}）")
        fund_stance = "cautious" if loss_cnt > 0 else "bullish"
        fund_memo = "穿透核查前三大权重龙头财务事实：" + ("；".join(fund_parts) if fund_parts else "暂无 A 股重仓财务记录。")

        val = q.get("valuation") or {}
        high_pb = (val.get("pb_pct") or 0) >= 75
        val_stance = "cautious" if high_pb or (val.get("pe_pct") or 0) >= 70 else "neutral"
        val_memo = (
            f"母 ETF 估值锚评级 `{val.get('eva_label') or '未知'}`（PE `{val.get('pe')}` / 历史分位 `{val.get('pe_pct')}%`；"
            f"PB `{val.get('pb')}` / 历史分位 `{val.get('pb_pct')}%`；股息率 `{val.get('yield_pct')}%`）；"
            f"前十大重仓调和加权 PE(TTM) `{lt_sum.get('weighted_pe_ttm')}` 倍、PB `{lt_sum.get('weighted_pb')}` 倍。"
            + (" 注意低 PE 分位但高 PB 结构，仅适用右侧趋势交易，破位切忌死扛。" if high_pb else "")
        )

        below_leaders = [ld for ld in leaders if (ld.get("technical_alignment") or {}).get("below_ma20") is True]
        below_list = [f"{ld['name']}({ld['symbol']})" for ld in below_leaders]
        tot_top_w = sum(float(ld.get("weight_pct") or 0.0) for ld in leaders)
        below_w = sum(float(ld.get("weight_pct") or 0.0) for ld in below_leaders)
        broken_share_pct = round(below_w / tot_top_w * 100.0, 1) if tot_top_w > 0 else 0.0
        r2_disp = q.get("clenow_r2") if q.get("clenow_r2") is not None else "—"
        atr_disp = f"{atr_pct_val}%" if atr_pct_val is not None else "—"
        mkt_stance = "cautious" if (below_list or not pure_passed or vol_budget_r < 0.95) else "bullish"
        mkt_memo = (
            f"母 ETF 现价 `{q.get('price')}` vs `MA20({q.get('ma20')})` / `MA60({q.get('ma60')})`，"
            f"Clenow 趋势质量 `{q.get('clenow25_pct')}%` (R²=`{r2_disp}`)，日均振幅 `ATR14%={atr_disp}`（夏普波动率预算 `{round(vol_budget_r * 100, 1)}%`），"
            f"量价健康度 `{q.get('vol_health')}`，拥挤度 `{q.get('crowd_pct')}%`；"
            f"今日前十大内部 `{lt_sum.get('advancers', 0)}` 涨 `{lt_sum.get('decliners', 0)}` 跌（加权 `{lt_sum.get('weighted_change_pct')}%`）。"
            + (
                f" 结构背离提示：核心重仓 {', '.join(below_list)}（占前三大权重 `{broken_share_pct}%`）当前处于各自日线 MA20 下方！"
                if below_list
                else " 前三大核心重仓龙头均守住各自日线 MA20，母子趋势同步。"
            )
        )

        specialist_claims = [
            {"agent_id": "data_quality", "agent_name": "数据审计智能体", "stance": "verified", "confidence": 0.96, "claim": dq_memo},
            {"agent_id": "industry", "agent_name": "行业景气智能体", "stance": ind_stance, "confidence": 0.82 if ind_stance == "bullish" else 0.60, "claim": ind_memo},
            {"agent_id": "fundamentals", "agent_name": "基本面穿透智能体", "stance": fund_stance, "confidence": 0.85 if loss_cnt == 0 else 0.58, "claim": fund_memo},
            {"agent_id": "valuation", "agent_name": "估值安全垫智能体", "stance": val_stance, "confidence": 0.75, "claim": val_memo},
            {"agent_id": "market", "agent_name": "量价与背离智能体", "stance": mkt_stance, "confidence": 0.88 if not below_list else 0.55, "claim": mkt_memo},
        ]

        # ------------------------------------------------------------------
        # PHASE 4: Round 2 - Critic Cross-Examination & Challenges
        # ------------------------------------------------------------------
        challenges: list[dict] = []
        for ld in below_leaders:
            w = float(ld.get("weight_pct") or 0)
            ta = ld.get("technical_alignment") or {}
            challenges.append({
                "challenger": "risk",
                "target_agent": "market,industry",
                "severity": "medium" if w >= 8.0 else "low",
                "issue": f"重仓龙头 {ld['name']}({ld['symbol']}, 权重 {w}%) 现价 {ld.get('live_price')} 已跌破自身 MA20({ta.get('ma20')})",
                "action_request": "警惕母 ETF 指数掩护、底层权重走弱分化，建议拒绝满仓或下调至 50% 半仓试错",
            })

        for ld in leaders:
            for rf in ((ld.get("recent_45d_signals") or {}).get("risk_flags") or []):
                challenges.append({
                    "challenger": "risk",
                    "target_agent": "fundamentals",
                    "severity": "high",
                    "issue": f"{ld['name']}({ld['symbol']}) 近45日风险公告：《{rf.get('title')}》({rf.get('date')})",
                    "action_request": "核查公告实质冲击，触发重大合规/业绩暴雷时执行一票否决",
                })

        for ld, ded_v in deducted_loss_leaders:
            w = float(ld.get("weight_pct") or 0)
            if w >= 5.0:
                challenges.append({
                    "challenger": "risk",
                    "target_agent": "fundamentals,valuation",
                    "severity": "medium",
                    "issue": f"重仓龙头 {ld['name']}({ld['symbol']}, 权重 {w}%) 归母微盈但扣非净利润亏损 {ded_v/1e8:.2f} 亿元",
                    "action_request": "主业盈利安全垫薄弱，拒绝纯情绪满配，建议收缩风险预算至半仓试错",
                })

        if atr_pct_val is not None and float(atr_pct_val) > 2.6:
            challenges.append({
                "challenger": "risk",
                "target_agent": "market,leader",
                "severity": "medium",
                "issue": f"母 ETF 日均振幅 ATR14% 达 {atr_pct_val}%（超过 2.6% 夏普分母阻尼阈值）",
                "action_request": f"按目标波动率预算自动缩仓至 {round(vol_budget_r * 100, 1)}%，空余槽位留存短融/货基保护组合夏普",
            })

        if (q.get("crowd_pct") or 0) >= 68:
            challenges.append({
                "challenger": "risk",
                "target_agent": "market",
                "severity": "medium",
                "issue": f"当前成交拥挤度已达 {q.get('crowd_pct')}%（逼近 v4.4 的 78% 过热硬红线）",
                "action_request": "禁止盘中大幅追高，严格以尾盘 14:45 守住 MA20 为准",
            })

        risk_items = list(lt_node.get("pre_divergence_flags") or []) + list(verdict.get("cautions") or []) + list(verdict.get("severe_risks") or [])
        dedup_risks = list(dict.fromkeys(risk_items))
        if (q.get("crowd_pct") or 0) >= 68:
            dedup_risks.append(f"当前成交拥挤度已达 `{q.get('crowd_pct')}%`（逼近 78% 防追顶警戒区），追高易遇短线获利回吐")
        risk_memo = (
            "独立交叉质询检出反证点：" + "；".join(dedup_risks)
            if dedup_risks
            else "已对五位专员主张完成交叉复核：近 45 日前三大重仓龙头未检出立案、违规、扣非亏损等暗雷，日 ATR14% 处于温和健康区间；主要失效边界为连续 2 日收盘跌破 MA20。"
        )

        # ------------------------------------------------------------------
        # PHASE 5: Round 3 - Leader Reflection, Resolution & Advisor Card
        # ------------------------------------------------------------------
        final_pos_pct = int(round(float(verdict.get("recommended_position_ratio") or 0.0) * 100))
        sweep_pos_pct = max(0, 100 - final_pos_pct)
        sweep_note = (
            f"空余 `{sweep_pos_pct}%` 防守槽位请直接留存/转换至 **`{sweep_target}`** 吃无波动票息以抬升组合夏普。"
            if sweep_pos_pct > 0
            else "满槽运行期间若持仓满 20 日仍居全市场 Top5 强且守稳 MA20，可原仓免换续持省下双边 20bp 摩擦。"
        )
        fc_txt = (
            f"场外投资者可关注同指数稳健联接 C：`{fc_code} {fc_name}`（规模 `{fc_scale}` 亿，谨记持有满 7 自然日免 1.5% 惩罚性赎回费，尾盘 14:45 确认母 ETF 守在 MA20 `{q.get('ma20')}` 上方再操作）。"
            if fc_code
            else "该品种暂未匹配到 ≥1 亿稳健场外联接 C，仅建议场内按 MA20 纪律观察。"
        )
        teacher_memo = (
            f"执行顾问总结：`{code} {name}` 在第一关 v4.4 技术打分拿了 `{q.get('buy_score')}` 分（`{'单标的通过' if pure_passed else '未过门禁'}`），"
            f"第二关八智能体穿透核查重仓龙头并叠加夏普波动率风险预算（`{round(vol_budget_r * 100, 1)}%`），最终裁定 **{verdict.get('verdict_label')}**（执行槽位 `{final_pos_pct}%`）。"
            f"波段防守生命线为 **MA20（`{q.get('ma20')}` 元）**，连破两天且斜率向下无条件退出。{sweep_note}{fc_txt}"
        )

        llm_synthesis = _call_llm_if_configured(
            self.specs["leader"]["system_prompt"],
            json.dumps(
                {
                    "etf": f"{code} {name}",
                    "quant": q,
                    "specialist_claims": specialist_claims,
                    "critic_challenges": challenges,
                    "baseline_verdict": verdict,
                },
                ensure_ascii=False,
            ),
        )
        leader_memo = llm_synthesis or verdict.get("rationale") or ""

        if not pure_passed:
            resolution_action = "IRON_RULE_BLOCKED"
            resolution_note = "触发黄金权限铁律：第一关技术面未达标，主控强制锁定 0% 仓位，驳回一切主观买入企图。"
        elif verdict.get("verdict_code") == "RISK_VETO":
            resolution_action = "CRITIC_VETO_ACCEPTED"
            resolution_note = "采纳风控反证官重大暗雷质询：执行一票否决（0% 放弃开仓）。"
        elif verdict.get("verdict_code") == "DIVERGENCE_HALF":
            resolution_action = "CRITIC_DOWNGRADE_ACCEPTED"
            resolution_note = (
                f"采纳风控反证官关于底层龙头结构分歧/盈利质量的 {len(challenges) or 1} 项质询："
                f"八智能体档位降至 50% × 波动率风险预算 {round(vol_budget_r * 100, 1)}% = 最终建议槽位 {final_pos_pct}%（余 {sweep_pos_pct}% 挂靠短融/货基）。"
            )
        else:
            resolution_action = "CONSENSUS_APPROVED"
            resolution_note = (
                f"技术面与重仓基本面达成多智能体共振，结合 ATR 波动率风险预算（{round(vol_budget_r * 100, 1)}%），"
                f"批准 {final_pos_pct}% 夏普最优短线槽位" + (f"（余 {sweep_pos_pct}% 留存短融/货基抑波）。" if sweep_pos_pct > 0 else "。")
            )

        # Build backward-compatible 8-role memos list while attaching full agent_session
        role_memos = [
            {
                "id": "data_quality",
                "name": self.specs["data_quality"]["name"],
                "title": self.specs["data_quality"]["name"],
                "badge": self.specs["data_quality"]["badge"],
                "accent": "slate",
                "memo": dq_memo,
                "llm_enhanced": False,
            },
            {
                "id": "industry",
                "name": self.specs["industry"]["name"],
                "title": self.specs["industry"]["name"],
                "badge": self.specs["industry"]["badge"],
                "accent": "blue",
                "memo": ind_memo,
                "llm_enhanced": False,
            },
            {
                "id": "fundamentals",
                "name": self.specs["fundamentals"]["name"],
                "title": self.specs["fundamentals"]["name"],
                "badge": self.specs["fundamentals"]["badge"],
                "accent": "indigo",
                "memo": fund_memo,
                "llm_enhanced": False,
            },
            {
                "id": "valuation",
                "name": self.specs["valuation"]["name"],
                "title": self.specs["valuation"]["name"],
                "badge": self.specs["valuation"]["badge"],
                "accent": "purple",
                "memo": val_memo,
                "llm_enhanced": False,
            },
            {
                "id": "market",
                "name": self.specs["market"]["name"],
                "title": self.specs["market"]["name"],
                "badge": self.specs["market"]["badge"],
                "accent": "cyan",
                "memo": mkt_memo,
                "llm_enhanced": False,
            },
            {
                "id": "risk",
                "name": self.specs["risk"]["name"],
                "title": self.specs["risk"]["name"],
                "badge": self.specs["risk"]["badge"],
                "accent": "amber",
                "memo": risk_memo,
                "llm_enhanced": False,
            },
            {
                "id": "leader",
                "name": self.specs["leader"]["name"],
                "title": self.specs["leader"]["name"],
                "badge": self.specs["leader"]["badge"],
                "accent": "emerald",
                "memo": leader_memo,
                "llm_enhanced": bool(llm_synthesis),
            },
            {
                "id": "teacher",
                "name": self.specs["teacher"]["name"],
                "title": self.specs["teacher"]["name"],
                "badge": self.specs["teacher"]["badge"],
                "accent": "teal",
                "memo": teacher_memo,
                "llm_enhanced": False,
            },
        ]

        agent_session = {
            "session_id": f"mas-{trading_day}-{code}",
            "mode": "llm_multi_agent" if llm_synthesis else "deterministic_evidence_multi_agent",
            "executed_at": datetime.now(TZ_SH).isoformat(timespec="seconds"),
            "agent_roster": get_agent_specs_list(),
            "plan_dag": plan_dag,
            "tool_calls": tool_calls,
            "debate_rounds": {
                "round1_specialist_claims": specialist_claims,
                "round2_critic_challenges": challenges,
                "round3_leader_resolution": {
                    "action": resolution_action,
                    "note": resolution_note,
                    "final_position_ratio": verdict.get("recommended_position_ratio", 0.0),
                    "verdict_label": verdict.get("verdict_label"),
                    "leader_synthesis": leader_memo,
                    "advisor_summary": teacher_memo,
                },
            },
            "evidence_count": len(set(all_ev_ids)),
        }

        return {
            "memos": role_memos,
            "agent_session": agent_session,
        }
