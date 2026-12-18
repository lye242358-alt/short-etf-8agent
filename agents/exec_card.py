"""一分钟执行卡：把一次会诊压缩成「买不买、买多少、为什么、什么时候走、要留意什么」。

设计原则（见 product/PRD.md D5）：
- 每一行都对应一个用户动作或一个证伪条件；不改变决定的分析放进「留意」区并标明“仅提示，不影响仓位”。
- 只用确定性模板生成，所有数字直接取自裁决结果，不经 LLM 改写，避免数字被“润色”。
"""
from __future__ import annotations


def _pct(x) -> str:
    try:
        return f"{float(x) * 100:.0f}%"
    except (TypeError, ValueError):
        return "—"


def build_card(t: dict) -> dict:
    q = t.get("part1_quant_verdict") or {}
    ev = t.get("part2_eight_role_evidence_pack") or {}
    v = ev.get("baseline_synergy_verdict") or {}
    sess = t.get("agent_session") or {}
    fc = t.get("off_exchange_feeder_c") or {}
    fcb = (fc.get("best_feeder_c") if isinstance(fc, dict) and "best_feeder_c" in fc else fc) or {}
    pos = float(v.get("recommended_position_ratio") or 0.0)
    code, name = t.get("etf_code"), t.get("etf_name")

    if v.get("verdict_code") == "QUANT_BLOCKED" or pos <= 0:
        action = f"不买 {code} {name}"
    else:
        action = f"买入 {code} {name}，用计划资金的 {_pct(pos)}"

    why = [
        f"趋势打分 {q.get('buy_score', '—')} 分（{q.get('buy_grade', '—')} 级），行业轮动处于「{q.get('rrg_quad') or '—'}」",
        f"价格 {q.get('price', '—')} 在 20 日均线 {q.get('ma20', '—')} 之上" if q.get("price") and q.get("ma20") and float(q["price"]) > float(q["ma20"])
        else f"价格 {q.get('price', '—')} / 20 日均线 {q.get('ma20', '—')}",
        f"成交拥挤度 {q.get('crowd_pct', '—')}%（超过 80% 不买），波动率预算把仓位缩到 {_pct(v.get('vol_budget_ratio'))}",
    ]
    exits = [
        f"连续 2 天收盘低于 20 日均线 {q.get('ma20', '—')}，且均线开始向下 → 第二天全部卖出",
        "浮盈达到 +12% → 先卖一半锁定利润",
        "持有满 20 个交易日 → 到期卖出，按当天排名重新选",
    ]
    decision_reasons = list(v.get("severe_risks") or []) + [c for c in (v.get("cautions") or [])]
    info = list(v.get("info_only") or [])
    sweep = v.get("cash_sweep_target") or "511360 短融ETF / 货币基金C"
    rest = max(0.0, 1.0 - pos)
    money = [f"剩下 {_pct(rest)} 放在 {sweep}，不闲置"] if rest > 0 else []
    if fcb.get("feeder_code") or fcb.get("code"):
        money.append(f"场外买：{fcb.get('feeder_code') or fcb.get('code')} {fcb.get('feeder_name') or fcb.get('name')}（持有不满 7 天卖出有 1.5% 惩罚费）")
    return {
        "etf": f"{code} {name}",
        "action": action,
        "position_ratio": pos,
        "verdict_code": v.get("verdict_code"),
        "why": why,
        "exit_rules": exits,
        "position_reducers": decision_reasons,
        "info_only": info,
        "money": money,
        "engine": sess.get("announcement_risk_engine", "rule"),
    }


def render_cards_md(pack: dict) -> str:
    day = pack.get("trading_day")
    L = [f"# 今日执行卡（{day}）", "",
         "> 一分钟读完。仓位 = 第一关量化给的仓位 × 第二关风控折扣；所有数字都由规则计算，没有经过大模型改写。", ""]
    targets = pack.get("committee_targets") or []
    if not targets:
        L += ["今天没有通过第一关的候选：**不买**，资金放在短融ETF / 货币基金。", ""]
    for t in targets:
        c = build_card(t)
        L += [f"## {c['action']}", "", "**为什么是它**"] + [f"- {x}" for x in c["why"]]
        L += ["", "**什么时候走（提前定好，不临时改）**"] + [f"- {x}" for x in c["exit_rules"]]
        if c["position_reducers"]:
            L += ["", "**为什么仓位打了折**（这些规则会改变仓位）"] + [f"- {x}" for x in c["position_reducers"]]
        if c["info_only"]:
            L += ["", "**留意**（仅提示，回测证明不应改变仓位）"] + [f"- {x}" for x in c["info_only"]]
        if c["money"]:
            L += ["", "**资金安排**"] + [f"- {x}" for x in c["money"]]
        L.append("")
    L += ["---", "仅用于模拟盘与方法验证，不构成投资建议。"]
    return "\n".join(L) + "\n"
