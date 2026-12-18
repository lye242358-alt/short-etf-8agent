"""Python 端最终裁决（与 engine/js buildBaselineSynergyVerdict 同逻辑，但公告风险改由公告风险智能体定性）。

阈值全部来自 strategy_spec.json → committee。JS 端的 baseline verdict 仍保留，用于对比
「纯规则裁决」与「LLM 公告定性后的裁决」是否不同（decision_delta）。
"""
from __future__ import annotations

import json
from pathlib import Path

CFG = json.loads((Path(__file__).resolve().parent.parent / "strategy_spec.json").read_text(encoding="utf-8"))["committee"]
SWEEP_DEFAULT = "511360 短融ETF / 同大厂货币基金C"


def _deducted(ld: dict):
    for k, v in ((ld.get("latest_finance_summary") or {}).get("metrics") or {}).items():
        if "扣非" in str(k) and v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
    return None


def compute_verdict(target: dict, leaders: list[dict], ann_by_symbol: dict[str, list[dict]]) -> dict:
    """ann_by_symbol: {symbol: [{"title","date","label","engine","reason"}]}（来自 announcement_risk.classify）"""
    q = target.get("part1_quant_verdict") or {}
    hs300_up = (target.get("market_regime") or {}).get("hs300_above_ma60") is not False
    sz = q.get("sharpe_sizing") or {}
    try:
        vol_r = float(sz.get("vol_budget_ratio")) if sz.get("vol_budget_ratio") is not None else 1.0
    except (TypeError, ValueError):
        vol_r = 1.0
    sweep = sz.get("cash_sweep_target") or SWEEP_DEFAULT
    tiers = CFG["tiers"]

    def pack(code, label, tier, cautions=None, severe=None, rationale=""):
        final = round(tier * vol_r, 2)
        return {
            "verdict_code": code, "verdict_label": label, "agent_tier_ratio": tier,
            "vol_budget_ratio": round(vol_r, 3), "recommended_position_ratio": final,
            "cash_sweep_ratio": round(max(0.0, 1.0 - final), 2), "cash_sweep_target": sweep,
            "cautions": cautions or [], "severe_risks": severe or [], "rationale": rationale,
            "info_only": list(info_only_ref),
        }

    info_only_ref: list[str] = []

    if not bool(q.get("pure_signal_passed", q.get("quant_passed"))):
        return pack("QUANT_BLOCKED", "⛔ 量化门禁未过（0%）", tiers["veto"],
                    rationale=f"技术面门禁未通过（{q.get('pure_block_reason') or q.get('block_reason') or '未达短线门禁'}），铁律禁止翻案。")

    cautions, severe = [], []
    info_only: list[str] = []
    div_decision = CFG.get("divergence_rule_mode", "decision") == "decision"
    div_bucket = cautions if div_decision else info_only
    tot_w = broken_w = 0.0
    heavy_broken = False
    for idx, ld in enumerate(leaders):
        w = float(ld.get("weight_pct") or 0)
        tot_w += w
        for a in ann_by_symbol.get(str(ld.get("symbol")), []):
            tag = f"{ld.get('name')}({ld.get('symbol')}, 权重{w}%)《{a['title']}》({a.get('date')}) [{a.get('engine')}]"
            if a["label"] == "severe" and w >= CFG["severe_min_weight_pct"]:
                severe.append("重大风险公告：" + tag)
            elif a["label"] in ("severe", "caution"):
                cautions.append("公告风险提示：" + tag)
        if (ld.get("technical_alignment") or {}).get("below_ma20") is True:
            broken_w += w
            if w >= CFG["caution_ma20_min_weight_pct"]:
                div_bucket.append(f"重仓龙头 {ld.get('name')}(权重{w}%) 位于 MA20 下方")
            if idx == 0 or w >= CFG["heavy_leader_weight_pct"]:
                heavy_broken = True
        ded = _deducted(ld)
        if ld.get("pe_ttm") is not None and float(ld["pe_ttm"]) < 0 and w >= CFG["deducted_loss_min_weight_pct"]:
            cautions.append(f"重仓龙头 {ld.get('name')}(权重{w}%) PE(TTM)<0 阶段性亏损")
        elif ded is not None and ded < 0 and w >= CFG["deducted_loss_min_weight_pct"]:
            cautions.append(f"重仓龙头 {ld.get('name')}(权重{w}%) 扣非净利润为负({ded / 1e8:.2f}亿)")
    if q.get("atr_pct") is not None and float(q["atr_pct"]) > CFG["atr_caution_pct"]:
        div_bucket.append(f"母 ETF ATR14%={q['atr_pct']}% > {CFG['atr_caution_pct']}%（波动率预算已缩仓）")

    if severe:
        info_only_ref.extend(info_only)
        return pack("RISK_VETO", "🔴 重大风险一票否决（0%）", tiers["veto"], cautions, severe,
                    "高权重龙头存在重大风险公告：" + "；".join(severe))
    share = broken_w / tot_w if tot_w > 0 else 0.0
    info_only_ref.extend(info_only)
    div_trigger = div_decision and ((not hs300_up and heavy_broken) or share >= CFG["half_trigger_broken_share"])
    if not div_decision and ((not hs300_up and heavy_broken) or share >= CFG["half_trigger_broken_share"]):
        info_only_ref.append(f"破 MA20 权重占前三大 {round(share * 100)}%（回测表明该信号不应降仓，仅提示）")
    if len(cautions) >= CFG["half_trigger_min_cautions"] or div_trigger:
        return pack("DIVERGENCE_HALF", f"🟡 底层分歧降仓（{round(tiers['half'] * vol_r * 100)}%）", tiers["half"], cautions,
                    rationale=f"检出 {len(cautions)} 项分歧，破 MA20 权重占比 {round(share * 100)}%，降至半仓 × 波动率预算。")
    return pack("RESONANCE_PASS", f"🟢 共振放行（{round(tiers['full'] * vol_r * 100)}%）", tiers["full"], cautions,
                rationale="技术面过线且重仓龙头未见重大分歧。")
