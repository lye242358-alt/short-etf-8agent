#!/usr/bin/env python3
"""三线「每日自动买卖引擎」v2.0 —— 内置「三层联动统一卖点体系（大盘层 + 组合层 + 单票分批层）」。

不再是针对单只票的零散止损，而是一套覆盖全组合与所有持仓的通用卖出体系：
【第1层：大盘系统级卖点】
  - 沪深300 < MA60 且 40行业站MA20广度 < 30% 时进入「系统避险态」：
    短线清出浮亏/破MA20仓位；中线移动止损从 3.0×ATR 收紧至 2.0×ATR；长线清出高估破MA60仓位。

【第2层：组合账户级卖点】
  - 组合利润回吐锁利：整体收益突破激活线（短+8%/中+12%/长+20%）后，自高点回撤超阈值（-3.5%/-5%/-7%），全舱自动减仓50%锁利；
  - 组合最大回撤熔断：组合总回撤跌破（短-6%/中-8%/长-12%），自动先卖出亏损最重/最弱的持仓降风险；
  - 单行业集中度削峰：组合持仓 >= 3 笔且单一行业市值占比超阈值（35%/30%），自动削减超重部分防押单一赛道；
  - 汰弱留强轮动：持仓满5日且 RRG 掉入「落后期」且浮亏，自动卖弱腾仓。

【第3层：单票分批阶梯卖点】
  - 分批止盈（Scaled TP）：单票浮盈达（短+10%/中+15%/长+25%）自动先卖50%落袋，剩余50%自动开启「保本线 + 移动ATR跟踪止盈」；
  - 动态防守与到期轮动：短线(20日到期/连2日破MA20且拐头/过热止盈)、中线(3×ATR移动止盈止损/连2日破MA60且亏-5%/60日到期)、长线(PE分位≥80%高估止盈/3.5×ATR+破MA60/连3日破MA120且亏-10%/120日到期)。

【每日自动补资买点】
  - 先卖后买：有达标推荐（深度四维≥70分、未涨停、拥挤度≤85%）自动补充 ¥10,000 本金并买入当日最推荐 Top 2；无推荐则不补充 ¥10,000、不买入。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import argparse
import json
import math
import subprocess
import sys

TZ_SH = timezone(timedelta(hours=8))
PROJECT_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_PY = Path(__file__).resolve().parent
FLOW_PY = PLUGIN_PY / "flow_adapter.py"
SELL_CONFIG_PATH = PROJECT_ROOT / "data" / "sell_config.json"
ACTIVE_HORIZONS = ["short"]
PATHS = {
    "short": PROJECT_ROOT / "data" / "short_ledger.json",
}


def load_sell_config() -> dict:
    return json.loads(SELL_CONFIG_PATH.read_text(encoding="utf-8"))


def next_workday_after(date_str: str, trading_days: int = 1) -> str:
    d = datetime.strptime(date_str, "%Y-%m-%d").date()
    added = 0
    while added < trading_days:
        d += timedelta(days=1)
        if d.weekday() < 5:
            added += 1
    return d.isoformat()


def trading_days_between(start_date: str, end_date: str) -> int:
    if not start_date or end_date <= start_date:
        return 0
    d1 = datetime.strptime(start_date, "%Y-%m-%d").date()
    d2 = datetime.strptime(end_date, "%Y-%m-%d").date()
    cnt = 0
    cur = d1
    while cur < d2:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            cnt += 1
    return cnt


def _compute_indicators(full_code: str, today: str, live_px: float, radar_map: dict) -> dict:
    sys.path.insert(0, str(PLUGIN_PY))
    import flow_adapter as fa
    bars, _ = fa.fetch_bars(full_code, today)
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    if bars and bars[-1]["date"] < today and live_px > 0:
        closes.append(live_px)
        highs.append(max(live_px, closes[-2]))
        lows.append(min(live_px, closes[-2]))

    def ma(arr, n, offset=0):
        end = len(arr) - offset
        return (sum(arr[end - n:end]) / n) if end >= n else None

    ma20 = ma(closes, 20, 0)
    ma20_prev = ma(closes, 20, 1)
    ma20_5ago = ma(closes, 20, 5)
    ma60 = ma(closes, 60, 0)
    ma60_prev = ma(closes, 60, 1)
    ma120 = ma(closes, 120, 0)

    atr14 = None
    if len(closes) >= 16:
        trs = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])) for i in range(len(closes) - 14, len(closes))]
        atr14 = sum(trs) / len(trs)

    c0 = closes[-1] if closes else live_px
    c1 = closes[-2] if len(closes) >= 2 else live_px
    c2 = closes[-3] if len(closes) >= 3 else live_px

    code6 = full_code[-6:]
    rm = radar_map.get(code6) or {}
    return {
        "price": round(live_px or c0, 3),
        "ma20": round(ma20, 3) if ma20 else rm.get("ma20"),
        "ma60": round(ma60, 3) if ma60 else rm.get("ma60"),
        "ma120": round(ma120, 3) if ma120 else rm.get("ma120"),
        "atr14": round(atr14, 4) if atr14 else None,
        "below_ma20_2d": bool(ma20 and ma20_prev and c0 < ma20 and c1 < ma20_prev),
        "ma20_slope_neg": bool(ma20 and ma20_5ago and ma20 < ma20_5ago),
        "below_ma60_2d": bool(ma60 and ma60_prev and c0 < ma60 and c1 < ma60_prev),
        "below_ma120_3d": bool(ma120 and c0 < ma120 and c1 < ma120 and c2 < ma120),
        "crowd_pct": rm.get("crowd_pct"),
        "rrg_quad": rm.get("rrg_quad"),
        "val_pe_pct": (rm.get("valuation") or {}).get("pe_pct"),
        "val_pb_pct": (rm.get("valuation") or {}).get("pb_pct"),
        "val_label": (rm.get("valuation") or {}).get("eva_label"),
        "feeder_c": rm.get("feeder_c"),
    }


def _execute_sell_shares(ledger: dict, pos: dict, sell_shares: int, sell_px: float, today: str, ts: str, fee_rate: float, layer: str, reason: str) -> dict | None:
    """Sell all or part (multiple of 100 shares) of an open position, updating cash, trades, closed_positions, and realized stats."""
    cur_shares = int(pos["shares"])
    sell_shares = min(cur_shares, int(sell_shares // 100) * 100)
    if sell_shares < 100:
        return None
    full_exit = (sell_shares >= cur_shares)
    ratio = sell_shares / cur_shares
    cost_part = round(float(pos["total_outlay"]) * ratio, 2)
    sell_amt = round(sell_shares * sell_px, 2)
    sell_fee = round(sell_amt * fee_rate, 2)
    net_proc = round(sell_amt - sell_fee, 2)
    rpnl = round(net_proc - cost_part, 2)
    rret = round((net_proc / cost_part - 1.0) * 100.0, 2) if cost_part > 0 else 0.0
    days_held = trading_days_between(pos.get("entry_date", today), today)

    ledger["cash"] = round(float(ledger.get("cash", 0.0)) + net_proc, 2)
    rec = {
        "code": pos["code"], "name": pos["name"], "group": pos.get("group", ""),
        "entry_date": pos.get("entry_date"), "exit_date": today, "days_held": days_held,
        "shares": sell_shares, "sell_type": "清仓卖出" if full_exit else "分批减仓",
        "layer": layer, "entry_price": pos["entry_price"], "exit_price": sell_px,
        "realized_pnl": rpnl, "realized_ret_pct": rret, "sell_reason": reason,
    }
    ledger.setdefault("closed_positions", []).append(rec)
    ledger["trades"].append({
        "time": ts, "action": "SELL" if full_exit else "SELL_PARTIAL",
        "layer": layer, "code": pos["code"], "name": pos["name"],
        "price": sell_px, "shares": sell_shares, "amount": sell_amt, "fee": sell_fee,
        "realized_pnl": rpnl, "note": f"[{layer}] {reason}",
    })
    rs = ledger.setdefault("realized_stats", {"count": 0, "wins": 0, "win_rate_pct": None, "realized_pnl": 0.0})
    rs["count"] = int(rs.get("count", 0)) + 1
    rs["wins"] = int(rs.get("wins", 0)) + (1 if rpnl > 0 else 0)
    rs["win_rate_pct"] = round(rs["wins"] / rs["count"] * 100.0, 1)
    rs["realized_pnl"] = round(float(rs.get("realized_pnl", 0.0)) + rpnl, 2)

    if full_exit:
        pos["status"] = "closed"
        pos["exit_date"] = today
        pos["exit_price"] = sell_px
        pos["sell_reason"] = f"[{layer}] {reason}"
    else:
        pos["shares"] = cur_shares - sell_shares
        pos["cost_amount"] = round(float(pos["cost_amount"]) * (1.0 - ratio), 2)
        pos["entry_fee"] = round(float(pos["entry_fee"]) * (1.0 - ratio), 2)
        pos["total_outlay"] = round(float(pos["total_outlay"]) - cost_part, 2)
        if layer == "L3阶梯分批止盈":
            pos["scaled_tp1_done"] = True
    return rec


def evaluate_three_layer_sells(horizon: str, ledger: dict, ind_map: dict, market_state: dict, cfg: dict, today: str, top_ranked_codes: set[str] | None = None) -> dict:
    """Evaluate sell signals. In maturity_only mode, disables all early L1/L2/L3 exits and only sells at max_hold_days."""
    open_positions = [p for p in ledger.get("positions", []) if p.get("status", "open") == "open"]
    maturity_only = cfg.get("mode") == "maturity_only"
    l1_cfg = cfg["layer1_market_system"]
    l2_root = cfg["layer2_portfolio_level"]
    l3_root = cfg["layer3_position_scaled"]
    l1_on = (not maturity_only) and bool(l1_cfg.get("enabled", True))
    l2_on = (not maturity_only) and bool(l2_root.get("enabled", True))
    l3_on = (not maturity_only) and bool(l3_root.get("enabled", True))
    l2_cfg = l2_root[horizon]
    l3_cfg = l3_root[horizon]

    # --- Layer 1: Market System Status ---
    hs300_up = bool(market_state.get("hs300_above_ma60"))
    breadth20 = market_state.get("breadth_ma20_pct")
    system_bear = False if (not l1_on) else ((not hs300_up) and (breadth20 is not None and breadth20 < float(l1_cfg["bear_breadth_threshold_pct"])))
    layer1_status = {
        "hs300_above_ma60": hs300_up,
        "breadth_ma20_pct": breadth20,
        "system_bear_triggered": system_bear,
        "state_label": "纯到期验证模式（已关闭提前卖点）" if maturity_only else ("🔴 系统避险态（收紧全舱卖点）" if system_bear else "🟢 三层主动风控守护中"),
        "action_rule": l1_cfg["actions"][horizon],
    }

    # --- Layer 2: Portfolio-Level Status ---
    contributed = float(ledger.get("total_contributed") or ledger.get("initial_capital", 10000.0))
    cash = float(ledger.get("cash", 0.0))
    mv_total = 0.0
    ind_mv: dict[str, float] = {}
    pos_eval_meta = []
    for pos in open_positions:
        ind = ind_map[pos["full_code"]]
        px = ind["price"]
        mv = round(px * int(pos["shares"]), 2)
        mv_total += mv
        g = pos.get("group") or "其他"
        ind_mv[g] = ind_mv.get(g, 0.0) + mv
        ep = float(pos["entry_price"])
        ret_pct = round((px / ep - 1.0) * 100.0, 2) if ep > 0 else 0.0
        pos_eval_meta.append((pos, ind, mv, ret_pct))

    total_eq = round(cash + mv_total, 2)
    port_ret = round((total_eq / contributed - 1.0) * 100.0, 2) if contributed > 0 else 0.0
    risk_state = ledger.get("portfolio_risk_state") or {}
    peak_ret = max(float(risk_state.get("peak_return_pct", port_ret)), port_ret)
    pullback_from_peak = round(port_ret - peak_ret, 2)

    profit_lock_fired = False if (not l2_on) else ((peak_ret >= float(l2_cfg["profit_lock_activate_ret_pct"])) and (pullback_from_peak <= -float(l2_cfg["profit_lock_pullback_pct"])))
    max_dd_fired = False if (not l2_on) else (port_ret <= float(l2_cfg["max_portfolio_dd_pct"]))

    max_ind_name, max_ind_pct = ("—", 0.0)
    if mv_total > 0 and ind_mv:
        max_ind_name, top_v = max(ind_mv.items(), key=lambda kv: kv[1])
        max_ind_pct = round(top_v / mv_total * 100.0, 1)
    concentration_fired = False if (not l2_on) else ((len(open_positions) >= 3) and (max_ind_pct > float(l2_cfg["max_industry_weight_pct"])))

    layer2_status = {
        "portfolio_return_pct": port_ret,
        "peak_return_pct": peak_ret,
        "pullback_from_peak_pct": pullback_from_peak,
        "profit_lock_rule": "已关闭（纯到期持有验证）" if maturity_only else f"组合盈利≥+{l2_cfg['profit_lock_activate_ret_pct']}%后回撤{l2_cfg['profit_lock_pullback_pct']}%减仓50%",
        "profit_lock_triggered": profit_lock_fired,
        "max_dd_rule": "已关闭（纯到期持有验证）" if maturity_only else f"组合总回撤≤{l2_cfg['max_portfolio_dd_pct']}%触发风控减弱",
        "max_dd_triggered": max_dd_fired,
        "top_industry": max_ind_name,
        "top_industry_weight_pct": max_ind_pct,
        "concentration_rule": "已关闭（纯到期持有验证）" if maturity_only else f"持仓≥3笔且单行业>{l2_cfg['max_industry_weight_pct']}%削峰",
        "concentration_triggered": concentration_fired,
    }

    # --- Combine Layer 1 + Layer 2 + Layer 3 into exact per-position sell decisions ---
    sell_decisions = []
    # Identify weakest position if portfolio max_dd fires
    weakest_id = None
    if max_dd_fired and pos_eval_meta:
        weakest_pos = min(pos_eval_meta, key=lambda item: item[3])[0]
        weakest_id = id(weakest_pos)

    for pos, ind, mv, ret_pct in pos_eval_meta:
        px = ind["price"]
        ep = float(pos["entry_price"])
        peak_px = max(float(pos.get("peak_price") or ep), px)
        days_held = trading_days_between(pos.get("entry_date", today), today)
        atr = ind.get("atr14")
        ma20, ma60, ma120 = ind.get("ma20"), ind.get("ma60"), ind.get("ma120")
        crowd, pe_pct, rrg_q = ind.get("crowd_pct"), ind.get("val_pe_pct"), ind.get("rrg_quad")
        tp1_done = bool(pos.get("scaled_tp1_done"))
        max_days = int(l3_cfg["max_hold_days"])

        action = "HOLD"     # HOLD | SELL_PARTIAL | SELL_ALL
        sell_ratio = 0.0
        layer_hit = None
        reason = None

        days_left = max(0, max_days - days_held)

        # Pure maturity-only mode: disable all early L1/L2/L3 exits and only exit at max_hold_days,
        # while still attaching live reference defense alerts (MA20/3ATR/RRG/TP1) for visibility
        ref_warnings = []
        if horizon == "short" and ret_pct >= float(l3_cfg["scaled_tp1_ret_pct"]) - 0.5:
            ref_warnings.append(f"临近+{float(l3_cfg['scaled_tp1_ret_pct']):.0f}%一阶锁利")
        if rrg_q == "衰减期" and ma20 and px < ma20:
            ref_warnings.append("衰减期+破MA20红灯")
        elif rrg_q == "落后期" and ret_pct < 0:
            ref_warnings.append("RRG落后期且浮亏")
        elif ma20 and px < ma20 and horizon == "short":
            ref_warnings.append("跌破MA20警戒")
        if crowd is not None and float(crowd) >= 80.0:
            ref_warnings.append(f"高拥挤({float(crowd):.0f}%)")

        if maturity_only:
            stop_price = ma20 if horizon == "short" else (round(peak_px - float(l3_cfg["atr_mult_normal"]) * atr, 3) if atr else ma120)
            stop_label = f"纯到期持有（剩{days_left}日" + (f" · 参考线{stop_price:.3f}" if stop_price else "") + "）"
            if days_held >= max_days:
                action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "到期自然卖出"
                reason = f"单笔持仓满 {days_held}/{max_days} 交易日，按纯到期验证规则卖出"
            dist_pct = round((px / stop_price - 1.0) * 100.0, 2) if (stop_price and stop_price > 0) else None
            status = "触发到期卖出" if action != "HOLD" else (f"观测预警({','.join(ref_warnings)})" if ref_warnings else ("临近到期（剩1日）" if days_left <= 1 else "到期前持有"))
        else:
            # Compute protective stop line for display (short vs long)
            if horizon == "short":
                stop_price = max(ep, ma20) if (tp1_done and ma20) else (ep if tp1_done else ma20)
                stop_label = f"{'保本/MA20' if tp1_done else 'MA20防守'} {stop_price:.3f}" if stop_price else "MA20防守"
            else:
                mult = float(l3_cfg["atr_mult_normal"])
                ch = round(peak_px - mult * atr, 3) if atr else None
                stop_price = max(ep, ch) if (tp1_done and ch) else (ch or ma120)
                stop_label = f"{mult:.1f}×ATR{'(保本上移)' if tp1_done else ''} {stop_price:.3f}" if stop_price else "4.0ATR保护"

            # Priority 1: Layer 1 Market Systemic Bear Defense
            if system_bear and days_held >= 2:
                if horizon == "short" and (ret_pct < 0 or (ma20 and px < ma20)):
                    action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L1大盘系统风控"
                    reason = f"大盘破MA60且全市场广度仅{breadth20:.1f}%<30%，自动清出短线弱势仓位"
                elif horizon == "long" and pe_pct is not None and pe_pct >= 70.0 and ma60 and px < ma60:
                    action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L1大盘系统风控"
                    reason = f"大盘转熊且本标的估值偏高(PE分位{pe_pct:.0f}%)破MA60，自动避险卖出"

            # Priority 2: Layer 2 Portfolio-Level Controls
            if action == "HOLD":
                if profit_lock_fired:
                    action, sell_ratio, layer_hit = "SELL_PARTIAL", float(l2_cfg["profit_lock_trim_ratio"]), "L2组合利润锁利"
                    reason = f"组合收益曾达+{peak_ret:.2f}%、现回撤{pullback_from_peak:.2f}%，触发全舱减仓50%锁利"
                elif max_dd_fired and id(pos) == weakest_id and days_held >= 2:
                    action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L2组合回撤熔断"
                    reason = f"组合总回撤达{port_ret:.2f}%触发风控熔断，优先卖出最弱持仓降敞口"
                elif concentration_fired and (pos.get("group") == max_ind_name) and days_held >= 2:
                    action, sell_ratio, layer_hit = "SELL_PARTIAL", 0.5, "L2行业集中度削峰"
                    reason = f"行业「{max_ind_name}」占组合市值{max_ind_pct:.1f}%超限，自动削峰减仓50%"
                elif l2_cfg.get("rrg_weak_exit_enabled") and days_held >= 5 and rrg_q == "落后期" and ret_pct < 0:
                    action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L2汰弱留强轮动"
                    reason = f"持有{days_held}日已掉入RRG落后期且浮亏{ret_pct:.2f}%，自动卖弱腾仓"

            # Priority 3: Layer 3 Position Scaled Take-Profit & Dynamic Stop
            if action == "HOLD" and l3_on:
                tp1_target = float(l3_cfg["scaled_tp1_ret_pct"])
                crowd_lock_ret = float(l3_cfg.get("crowd_lock_ret_pct", 6.0))
                crowd_lock_th = float(l3_cfg.get("crowd_lock_threshold_pct", 90.0))
                decay_lock_ret = float(l3_cfg.get("decay_lock_ret_pct", 8.0))
                atr_mult_s = float(l3_cfg.get("atr_stop_mult", 3.0))
                hard_sl_s = float(l3_cfg.get("hard_stop_loss_pct", -7.0))
                ch_short = round(peak_px - atr_mult_s * atr, 3) if atr else None

                if (not tp1_done) and ret_pct >= tp1_target and int(pos["shares"]) >= 200:
                    action, sell_ratio, layer_hit = "SELL_PARTIAL", float(l3_cfg["scaled_tp1_sell_ratio"]), "L3阶梯分批止盈"
                    reason = f"浮盈达{ret_pct:+.2f}%突破+{tp1_target:.0f}%目标，先自动卖出50%锁利，余仓上移保本线"
                elif horizon == "short" and (not tp1_done) and int(pos["shares"]) >= 200 and (
                    (ret_pct >= crowd_lock_ret and crowd is not None and float(crowd) >= crowd_lock_th)
                    or (ret_pct >= decay_lock_ret and rrg_q == "衰减期")
                ):
                    action, sell_ratio, layer_hit = "SELL_PARTIAL", float(l3_cfg["scaled_tp1_sell_ratio"]), "L3阶梯分批止盈"
                    if crowd is not None and float(crowd) >= crowd_lock_th and ret_pct >= crowd_lock_ret:
                        reason = f"浮盈{ret_pct:+.2f}%且拥挤度高达{float(crowd):.0f}%≥{crowd_lock_th:.0f}%，提前卖出50%防回吐锁利"
                    else:
                        reason = f"浮盈{ret_pct:+.2f}%且RRG转入衰减期，提前卖出50%锁利，余仓依托MA20防守"
                elif tp1_done and l3_cfg.get("post_tp1_breakeven_stop") and px <= ep * 1.002 and days_held >= 2:
                    action, sell_ratio, layer_hit = "L3保本止盈触发", 1.0, "L3保本止盈触发"
                    action = "SELL_ALL"
                    reason = f"分批止盈后余仓回落至成本保本线({ep:.3f})，自动清仓保住全部盈利"
                elif days_held >= max_days:
                    can_renew = bool(
                        horizon == "short"
                        and top_ranked_codes
                        and pos["code"] in top_ranked_codes
                        and (not ind.get("below_ma20_2d"))
                        and (ma20 is None or px >= ma20)
                        and (crowd is None or float(crowd) <= 78.0)
                    )
                    if can_renew:
                        ref_warnings.append("满20日仍居Top前排·免换续持(省20bp)")
                    else:
                        action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L3周期到期轮动"
                        reason = f"单笔持仓满 {days_held}/{max_days} 交易日，自动到期轮动卖出"
                elif horizon == "short":
                    if days_held >= int(l3_cfg["ma20_break_min_days"]) and ind["below_ma20_2d"] and ind["ma20_slope_neg"]:
                        action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L3均线破位防守"
                        reason = f"连续2日破MA20({ma20:.3f})且MA20 5日斜率转负，自动防守卖出"
                    elif days_held >= 2 and ret_pct <= hard_sl_s:
                        action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L3硬止损截断"
                        reason = f"单笔浮亏达{ret_pct:+.2f}%触及{hard_sl_s:.1f}%硬止损线，自动截断亏损"
                    elif days_held >= 2 and ch_short is not None and ma20 is not None and px < ch_short and px < ma20:
                        action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L3移动ATR止损止盈"
                        reason = f"高点({peak_px:.3f})回撤跌破{atr_mult_s:.1f}×ATR({ch_short:.3f})且失守MA20({ma20:.3f})，自动离场"
                    elif ret_pct >= float(l3_cfg["overheat_tp_ret_pct"]) and crowd is not None and float(crowd) >= float(l3_cfg["overheat_crowd_pct"]):
                        action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L3过热止盈"
                        reason = f"浮盈{ret_pct:+.2f}%且拥挤度{float(crowd):.0f}%过热，自动止盈落袋"
                else:  # long (120d)
                    ch = round(peak_px - float(l3_cfg["atr_mult_normal"]) * atr, 3) if atr else None
                    if pe_pct is not None and pe_pct >= float(l3_cfg["valuation_tp_pe_pct"]) and ret_pct >= float(l3_cfg["valuation_tp_min_ret_pct"]):
                        action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L3估值高估止盈"
                        reason = f"跟踪指数估值偏高(PE分位{pe_pct:.1f}%)且浮盈{ret_pct:+.2f}%，自动兑现"
                    elif days_held >= 5 and ch is not None and ma60 is not None and px < ch and px < ma60:
                        action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L3长线利润保护"
                        reason = f"跌破{float(l3_cfg['atr_mult_normal']):.1f}×ATR({ch:.3f})且破季线MA60({ma60:.3f})，自动保护利润"
                    elif days_held >= 5 and ind["below_ma120_3d"] and ret_pct <= float(l3_cfg["ma120_stop_loss_pct"]):
                        action, sell_ratio, layer_hit = "SELL_ALL", 1.0, "L3半年线深跌止损"
                        reason = f"连续3日破半年线MA120({ma120:.3f})且浮亏{ret_pct:.2f}%，自动止损"

            dist_pct = round((px / stop_price - 1.0) * 100.0, 2) if (stop_price and stop_price > 0) else None
            status = "触发自动卖出" if action != "HOLD" else ("临近卖点预警" if (dist_pct is not None and dist_pct <= 1.5) else "安全持有")
        cal_held = (datetime.strptime(today, "%Y-%m-%d").date() - datetime.strptime(pos.get("entry_date", today), "%Y-%m-%d").date()).days if pos.get("entry_date") else 0
        fc_ref = pos.get("feeder_c") or ind.get("feeder_c") or {}
        free_d = int(fc_ref.get("free_redemption_days") or 7)
        if cal_held < 7:
            off_guard = f"未满7自然日(第{cal_held}天·赎回扣1.5%锁仓期)"
        elif cal_held < free_d:
            mid_f = fc_ref.get("mid_tier_fee_pct")
            off_guard = f"已满7天免罚(7-{free_d-1}天赎回仅{f'{mid_f}%' if mid_f is not None else '约0.10%'}·满{free_d}天0费)"
        else:
            off_guard = f"已满{free_d}自然日(0赎回费·14:45-14:55可转换/赎回)"
        sell_decisions.append({
            "pos_ref": pos,
            "code": pos["code"], "name": pos["name"], "group": pos.get("group", ""),
            "feeder_c": pos.get("feeder_c") or ind.get("feeder_c"),
            "entry_date": pos.get("entry_date"), "days_held": days_held, "days_left": max(0, max_days - days_held),
            "calendar_days_held": cal_held,
            "off_exchange_guard": off_guard,
            "shares": int(pos["shares"]), "entry_price": ep, "peak_price": round(peak_px, 3),
            "current_price": px, "return_pct": ret_pct,
            "tp1_target_pct": float(l3_cfg["scaled_tp1_ret_pct"]), "tp1_done": tp1_done,
            "stop_price": stop_price, "stop_label": stop_label, "distance_to_stop_pct": dist_pct,
            "action": action, "sell_ratio": sell_ratio, "layer_hit": layer_hit, "sell_reason": reason, "status": status,
        })

    return {
        "layer1_market": layer1_status,
        "layer2_portfolio": layer2_status,
        "peak_return_pct": peak_ret,
        "decisions": sell_decisions,
    }


def _clamp_lin(val: float | None, lo: float, hi: float, max_pts: float, default_ratio: float = 0.5) -> float:
    if val is None:
        return round(max_pts * default_ratio, 2)
    if hi == lo:
        return round(max_pts if val >= hi else 0.0, 2)
    ratio = (float(val) - lo) / (hi - lo)
    ratio = max(0.0, min(1.0, ratio))
    return round(ratio * max_pts, 2)


DEFAULT_SUPER_SECTORS = {
    "半导体": "大科技", "消费电子": "大科技", "电子": "大科技", "软件及信创": "大科技",
    "计算机及云服务": "大科技", "人工智能": "大科技", "通信": "大科技", "互联网": "大科技",
    "信息科技": "大科技", "科技综合": "大科技", "金融科技": "大科技", "传媒娱乐": "大科技",
    "银行": "大金融地产", "非银金融": "大金融地产", "金融地产": "大金融地产", "金融综合": "大金融地产", "房地产": "大金融地产",
    "家电": "大消费", "食品饮料": "大消费", "消费综合": "大消费", "旅游": "大消费", "农林牧渔": "大消费",
    "医药医疗": "医药健康", "养老产业": "医药健康",
    "国防与航天": "高端制造与新能源", "汽车": "高端制造与新能源", "电池储能": "高端制造与新能源",
    "电力设备与新能源": "高端制造与新能源", "机械设备": "高端制造与新能源", "环保低碳": "高端制造与新能源",
    "有色与矿业": "周期资源", "钢铁": "周期资源", "煤炭": "周期资源", "油气石化": "周期资源",
    "能源综合": "周期资源", "化工材料": "周期资源", "资源综合": "周期资源", "建筑建材": "周期资源",
    "公用事业": "公用交运", "交通运输": "公用交运",
}


def _score_share_flow(x: dict, max_pts: float = 15.0) -> tuple[float, list[str]]:
    sf = x.get("share_flow") or {}
    gsf = x.get("group_share_flow") or {}
    chg5 = sf.get("chg_5d_pct")
    tag = str(sf.get("flow_tag") or "")
    gtag = str(gsf.get("flow_tag") or "")
    flags = []
    if chg5 is None and not tag and not gtag:
        return round(max_pts * 0.5, 2), flags
    pts = max_pts * 0.5
    if chg5 is not None:
        pts += float(chg5) * 0.8
    if ("派发" in tag) or ("持续撤离" in tag):
        pts = min(pts, 3.0)
        flags.append(f"{tag}(降权)")
    elif ("派发" in gtag) or ("持续撤离" in gtag):
        pts = min(pts, 3.0)
        g20 = gsf.get("net_20d_cny_yi")
        flags.append(f"{gtag}({g20:+.1f}亿/降权)" if g20 is not None else f"{gtag}(降权)")
    elif ("越跌越买" in tag) or ("吸筹" in tag) or ("抢筹" in tag) or ("顺势加仓" in tag):
        pts += 2.5
        flags.append(f"{tag}(加分)")
    elif ("顺势加仓" in gtag) or ("越跌越买" in gtag):
        pts += 1.5
        flags.append(f"{gtag}(加分)")
    elif chg5 is not None and float(chg5) <= -5.0:
        flags.append(f"5日份额缩{float(chg5):.1f}%")
    return round(max(0.0, min(max_pts, pts)), 2), flags


def _score_grade(total: float, grades_cfg: dict | None = None) -> str:
    g = grades_cfg or {"S": 85.0, "A": 75.0, "B": 65.0}
    if total >= float(g.get("S", 85.0)):
        return "S"
    if total >= float(g.get("A", 75.0)):
        return "A"
    if total >= float(g.get("B", 65.0)):
        return "B"
    return "C"


def _score_market_env(market_state: dict | None, max_pts: float = 10.0) -> tuple[float, list[str]]:
    """Absolute market environment score (0..10): 7 pts from 40-industry MA20 breadth (20%..70%) + 3 pts from HS300 > MA60."""
    if not market_state:
        return round(max_pts * 0.5, 2), []
    breadth = market_state.get("breadth_ma20_pct")
    hs300_up = bool(market_state.get("hs300_above_ma60"))
    b_pts = _clamp_lin(breadth, 20.0, 70.0, 7.0, 0.5)
    t_pts = 3.0 if hs300_up else 0.0
    flags = []
    if not hs300_up:
        flags.append("大盘破MA60")
    if breadth is not None and float(breadth) < 40.0:
        flags.append(f"广度偏弱({float(breadth):.1f}%)")
    return round(min(max_pts, b_pts + t_pts), 2), flags


def compute_sharpe_position_budget(
    cand_raw: dict,
    market_state: dict | None,
    cfg: dict | None = None,
    portfolio_dd_pct: float = 0.0,
    agent_synergy_ratio: float = 1.0,
    market_vol20_pct: float | None = None,
) -> dict:
    """Compute v4.4 Sharpe-optimal position ratio combining market realized vol target (16%), single-ETF ATR damper (2.6%), weak-market drawdown throttle, and 8-agent penetration ratio."""
    bs_short = (((cfg or {}).get("buy_scoring") or {}).get("short") or {})
    vb_cfg = bs_short.get("sharpe_vol_budget") or {}
    sweep_target = vb_cfg.get("idle_cash_sweep_target", "511360 短融ETF / 同大厂货币基金C")
    if not vb_cfg.get("enabled", True):
        ag_r = max(0.0, min(1.0, float(agent_synergy_ratio)))
        return {
            "atr_pct": cand_raw.get("atr_pct"),
            "market_vol_est_pct": market_vol20_pct,
            "mkt_vol_scale": 1.0,
            "single_atr_scale": 1.0,
            "dd_scale": 1.0,
            "agent_synergy_ratio": round(ag_r, 2),
            "vol_budget_ratio": 1.0,
            "final_position_ratio": round(ag_r, 3),
            "cash_sweep_ratio": round(max(0.0, 1.0 - ag_r), 3),
            "cash_sweep_target": sweep_target,
        }

    target_mvol = float(vb_cfg.get("target_market_vol_pct", 16.0))
    single_cap = float(vb_cfg.get("single_atr_cap_pct", 2.6))
    min_vscale = float(vb_cfg.get("min_vol_scale", 0.40))
    dd_th = float(vb_cfg.get("weak_drawdown_threshold_pct", -8.0))
    dd_mult = float(vb_cfg.get("weak_drawdown_throttle", 0.60))

    px = float(cand_raw.get("today_price") or cand_raw.get("close") or 0.0)
    atr_pct = cand_raw.get("atr_pct")
    if atr_pct is None and cand_raw.get("atr14") is not None and px > 0:
        atr_pct = round(float(cand_raw["atr14"]) / px * 100.0, 2)
    eff_atr_pct = float(atr_pct) if (atr_pct is not None and float(atr_pct) > 0) else 2.0

    eff_mvol = float(market_vol20_pct) if (market_vol20_pct is not None and float(market_vol20_pct) > 0) else target_mvol
    mkt_vol_scale = min(1.0, max(min_vscale, target_mvol / eff_mvol))
    single_atr_scale = min(1.0, single_cap / eff_atr_pct) if eff_atr_pct > single_cap else 1.0

    hs300_up = bool((market_state or {}).get("hs300_above_ma60", True))
    dd_scale = dd_mult if ((not hs300_up) and float(portfolio_dd_pct) <= dd_th) else 1.0

    vol_budget_ratio = round(mkt_vol_scale * single_atr_scale * dd_scale, 3)
    ag_ratio = max(0.0, min(1.0, float(agent_synergy_ratio)))
    final_ratio = round(vol_budget_ratio * ag_ratio, 3)
    return {
        "atr_pct": round(eff_atr_pct, 2) if atr_pct is not None else None,
        "market_vol_est_pct": round(eff_mvol, 2),
        "target_market_vol_pct": target_mvol,
        "single_atr_cap_pct": single_cap,
        "mkt_vol_scale": round(mkt_vol_scale, 3),
        "single_atr_scale": round(single_atr_scale, 3),
        "dd_scale": round(dd_scale, 3),
        "agent_synergy_ratio": round(ag_ratio, 2),
        "vol_budget_ratio": vol_budget_ratio,
        "final_position_ratio": final_ratio,
        "cash_sweep_ratio": round(max(0.0, 1.0 - final_ratio), 3),
        "cash_sweep_target": sweep_target,
    }


def score_buy_candidate(x: dict, horizon: str, cfg: dict | None = None, market_state: dict | None = None, flow_by_name: dict | None = None) -> dict:
    """Compute standardized 0-100 daily buy score v4.3 (100% aligned with flow_adapter.py: PE>=80% independent penalty + live money-flow divergence)."""
    sys.path.insert(0, str(PLUGIN_PY))
    from flow_adapter import summarize_group_live_flow, score_live_flow_divergence

    bs_cfg = (cfg or {}).get("buy_scoring") or {}
    short_cfg = bs_cfg.get("short") or {}
    grades_cfg = bs_cfg.get("grades")
    tech4d = x.get("tech4d_score")
    crowd = x.get("crowd_pct")
    pos250 = x.get("pos250_pct")
    rrg = str(x.get("rrg_quad") or "")
    val = x.get("valuation") or {}
    eva_label = str(val.get("eva_label") or "")
    pe_pct = val.get("pe_pct")
    pb_pct = val.get("pb_pct")
    div_y = val.get("yield_pct") if val.get("yield_pct") is not None else val.get("div_yield")
    px_live = float(x.get("today_price") or x.get("close") or 0.0)
    ma20_ref = float(x.get("ma20") or 0.0)
    above_ma20 = (px_live > 0 and ma20_ref > 0 and px_live >= ma20_ref)

    sf_pts, flags = _score_share_flow(x, max_pts=15.0)
    mkt_pts, mkt_flags = _score_market_env(market_state, max_pts=10.0)
    flags.extend(mkt_flags)
    breakdown: dict[str, float] = {}

    if horizon == "short":
        t_pts = round(max(0.0, min(100.0, float(tech4d or 0.0))) * 0.45, 2)
        m20 = x.get("matched") or {}
        n20 = int(m20.get("n") or 0)
        wr_disc = 1.0
        if n20 < 4:
            f20 = x.get("flat") or {}
            a20 = x.get("all") or {}
            if int(f20.get("n") or 0) >= 4:
                m20, n20, wr_disc = f20, int(f20.get("n") or 0), 0.9
                flags.append(f"开盘档小样本·回退平开档(n={n20})")
            elif int(a20.get("n") or 0) >= 4:
                m20, n20, wr_disc = a20, int(a20.get("n") or 0), 0.85
                flags.append(f"开盘档小样本·回退全样本(n={n20})")
        w20 = min(1.0, n20 / 6.0) if n20 > 0 else 0.0
        wr_pts = round(_clamp_lin(m20.get("lo"), 25.0, 75.0, 20.0, 0.3) * w20 * wr_disc, 2)
        if 0 < n20 < 6 and wr_disc == 1.0:
            flags.append(f"20日小样本折算(n={n20})")
        c_pts = round(10.0 if (crowd is not None and float(crowd) <= 50.0) else _clamp_lin(crowd, 85.0, 50.0, 8.0, 0.5) + (2.0 if crowd is not None and float(crowd) <= 85.0 else 0.0), 2)
        adj = 4.0 if rrg == "领涨期" else (2.0 if rrg == "改善期" else (-6.0 if rrg == "衰减期" else (-12.0 if rrg == "落后期" else 0.0)))
        if rrg == "领涨期":
            flags.append("RRG领涨期(+4)")
        elif rrg == "衰减期":
            flags.append("RRG衰减期(-6)")
        elif rrg == "落后期":
            flags.append("RRG落后期(-12)")
        if ma20_ref > 0 and not above_ma20:
            adj -= 10.0
            flags.append("现价破MA20(-10)")

        pe_hard_th = float(short_cfg.get("max_pe_pct_hard_block", 80.0))
        pe_warn_th = float(short_cfg.get("pe_warn_threshold_pct", 70.0))
        if pe_pct is not None and float(pe_pct) >= pe_hard_th:
            adj -= 12.0
            flags.append(f"PE历史极高分位({float(pe_pct):.1f}%≥{pe_hard_th:.0f}%/-12)")
        elif pe_pct is not None and float(pe_pct) >= pe_warn_th:
            adj -= 5.0
            flags.append(f"PE分位偏高警戒({float(pe_pct):.1f}%/-5)")
        elif eva_label == "偏高" and (
            (pos250 is not None and float(pos250) >= float(short_cfg.get("overvalued_max_pos250_pct", 75.0)))
            or (pb_pct is not None and float(pb_pct) >= float(short_cfg.get("overvalued_max_pb_pct", 85.0)))
        ):
            adj -= 6.0
            flags.append("估值偏高+高位警戒(-6)")

        if short_cfg.get("enable_intraday_flow_divergence", True):
            live_sf = x.get("live_sector_flow") or summarize_group_live_flow(x.get("group") or "", flow_by_name)
            sf_t_s = str((x.get("share_flow") or {}).get("flow_tag") or "")
            gsf_o_s = x.get("group_share_flow") or {}
            gsf_t_s = str(gsf_o_s.get("flow_tag") or "")
            has_dist_s = ("派发" in sf_t_s) or ("持续撤离" in sf_t_s) or ("派发" in gsf_t_s) or ("持续撤离" in gsf_t_s)
            strong_inst_s = bool((gsf_o_s.get("net_5d_cny_yi") or 0.0) >= 10.0 or ("顺势加仓" in sf_t_s) or ("顺势加仓" in gsf_t_s))
            fl_adj, fl_flag = score_live_flow_divergence(live_sf, x.get("today_change_pct"), has_dist_s, strong_inst_s)
            if fl_adj != 0.0:
                adj += fl_adj
            if fl_flag:
                flags.append(fl_flag)

        breakdown = {
            "四维动量(45)": t_pts, "20日置信胜率(20)": wr_pts, "机构份额(15)": sf_pts,
            "低拥挤(10)": c_pts, "大盘环境(10)": mkt_pts, "风控象限调节": round(adj, 2),
        }
    else:  # long (120d): 20 120d_wr + 25 real_val(PE+PB+div+pos) + 25 trend_stab + 15 share_flow + 5 crowd + 10 mkt_env
        h120 = (x.get("h120") or {}).get("all") or {}
        n120 = int(h120.get("n") or 0)
        full_n = float((bs_cfg.get("long") or {}).get("full_sample_n", 8))
        w120 = min(1.0, n120 / full_n) if n120 > 0 else 0.0
        wr_raw = _clamp_lin(h120.get("lo"), 30.0, 75.0, 14.0, 0.3) + _clamp_lin(h120.get("avg"), 0.0, 25.0, 6.0, 0.3)
        wr_pts = round(wr_raw * w120, 2)
        if 0 < n120 < full_n:
            flags.append(f"120日小样本折算(n={n120}/{int(full_n)})")

        pos_pts = 8.0 if (pos250 is not None and float(pos250) <= 25.0) else (_clamp_lin(pos250, 70.0, 25.0, 7.0, 0.4) + (1.0 if pos250 is not None and float(pos250) <= 70.0 else 0.0))
        pe_pts = _clamp_lin(pe_pct, 80.0, 15.0, 6.5, 0.4)
        pb_pts = _clamp_lin(pb_pct, 80.0, 15.0, 6.5, 0.4)
        val_core = pe_pts + pb_pts
        if eva_label == "低估" and (pb_pct is None or float(pb_pct) <= 40.0):
            val_core = max(val_core, 10.0)
            flags.append("PE/PB双低估")
        if pb_pct is not None and float(pb_pct) >= 70.0:
            val_core *= 0.6
            flags.append(f"PB偏高({float(pb_pct):.0f}%伪低估折算)")
        div_pts = 4.0 if (div_y is not None and float(div_y) >= 3.0) else (2.5 if (div_y is not None and float(div_y) >= 2.0) else (1.5 if (div_y is not None and float(div_y) >= 1.5) else 0.0))
        if div_pts >= 2.5:
            flags.append(f"高股息({float(div_y):.2f}%)")
        v_pts = round(min(25.0, pos_pts + val_core + div_pts), 2)

        rrg_pts = 5.0 if rrg == "领涨期" else (4.0 if rrg == "改善期" else (1.0 if rrg == "衰减期" else 0.0))
        ma_pts = 3.0 if above_ma20 else (0.0 if (ma20_ref > 0 and px_live >= ma20_ref * 0.99) else -5.0)
        if ma_pts < 0:
            flags.append("未站稳MA20(防接飞刀)")
        t_pts = round(max(0.0, min(25.0, max(0.0, min(100.0, float(tech4d or 0.0))) * 0.17 + rrg_pts + ma_pts)), 2)
        c_pts = round(5.0 if (crowd is not None and float(crowd) <= 45.0) else (_clamp_lin(crowd, 85.0, 45.0, 4.0, 0.5) + (1.0 if crowd is not None and float(crowd) <= 85.0 else 0.0)), 2)
        breakdown = {
            "120日置信赔率(20)": wr_pts, "真实估值股息(25)": v_pts, "趋势企稳结构(25)": t_pts,
            "机构份额(15)": sf_pts, "低拥挤(5)": c_pts, "大盘环境(10)": mkt_pts,
        }

    total = round(min(100.0, max(0.0, sum(breakdown.values()))), 1)
    return {
        "total": total,
        "grade": _score_grade(total, grades_cfg),
        "breakdown": breakdown,
        "flags": flags,
    }


def _collect_scored_candidates(flow: dict, horizon: str, ledger: dict | None = None, cfg: dict | None = None, min_score: float = 70.0) -> list[dict]:
    """Build full scored & ranked candidate table v4.0 with MA20/RRG/industry-flow gates, super-sector caps, cooldown, and bear-market score floor."""
    rad = flow.get("winrate_radar") or {}
    mkt_node = rad.get("market") or {}
    market_state = {
        "hs300_above_ma60": bool(mkt_node.get("up")),
        "breadth_ma20_pct": (mkt_node.get("breadth") or {}).get("ma20_pct"),
    } if mkt_node else None
    buy_root = (cfg or {}).get("buy_scoring") or {}
    bs_cfg = buy_root.get(horizon) or {}
    super_map = buy_root.get("super_sectors") or DEFAULT_SUPER_SECTORS

    # Build flow_by_name fallback from top_inflow + top_outflow when live_sector_flow isn't pre-attached
    ff_node = flow.get("fund_flow") or {}
    flow_by_name = dict(ff_node.get("by_name") or {})
    if not flow_by_name:
        for item_f in (ff_node.get("top_inflow") or []) + (ff_node.get("top_outflow") or []):
            if item_f.get("name"):
                flow_by_name[item_f["name"]] = item_f

    # Merge unique ETF candidates across all radar lists
    by_code: dict[str, dict] = {}
    for key in ("long_term_leaders", "tech4d_leaders", "all_horizon_matrix", "today_winrate_leaders"):
        for x in (rad.get(key) or []):
            c = x.get("code")
            if c and c not in by_code:
                by_code[c] = x

    # Fallback: aggregate group_share_flow on the fly if flow_adapter hasn't attached it yet
    grp_agg_fallback: dict[str, dict] = {}
    grp_members: dict[str, list[dict]] = {}
    for x in by_code.values():
        grp_members.setdefault(x.get("group") or "其他", []).append(x)
    for g, members in grp_members.items():
        if any(m.get("group_share_flow") for m in members):
            continue
        n20 = sum(float((m.get("share_flow") or {}).get("net_20d_cny_yi") or 0.0) for m in members)
        r20s = [float(m["ret20_pct"]) for m in members if m.get("ret20_pct") is not None]
        avg_r20 = (sum(r20s) / len(r20s)) if r20s else 0.0
        gtag = "行业份额平稳"
        if n20 <= -5.0 and avg_r20 >= 1.0:
            gtag = "行业机构逢高派发"
        elif n20 <= -5.0 and avg_r20 <= -2.0:
            gtag = "行业机构持续撤离"
        elif n20 >= 5.0 and avg_r20 > 0.0:
            gtag = "行业机构顺势加仓"
        grp_agg_fallback[g] = {"group": g, "net_20d_cny_yi": round(n20, 2), "flow_tag": gtag}
    for x in by_code.values():
        if not x.get("group_share_flow"):
            x["group_share_flow"] = grp_agg_fallback.get(x.get("group") or "其他")

    # Compute current open exposure by fine industry AND macro super-sector
    open_pos = [p for p in (ledger or {}).get("positions", []) if p.get("status", "open") == "open"]
    group_lots: dict[str, int] = {}
    group_outlay: dict[str, float] = {}
    super_outlay: dict[str, float] = {}
    total_outlay = 0.0
    for p in open_pos:
        g = p.get("group") or "其他"
        ss = super_map.get(g, g)
        group_lots[g] = group_lots.get(g, 0) + 1
        out = float(p.get("total_outlay") or 0.0)
        group_outlay[g] = group_outlay.get(g, 0.0) + out
        super_outlay[ss] = super_outlay.get(ss, 0.0) + out
        total_outlay += out

    # Track consecutive buying days per code (prevent buying the same ETF 3+ days straight)
    max_consec = int(buy_root.get("max_consecutive_days", 2))
    deployed_recs = ((ledger or {}).get("tranche_plan") or {}).get("deployed_records") or []
    recent_day_codes = [set(r.get("codes") or []) for r in deployed_recs[-max_consec:]] if max_consec > 0 else []

    max_lots = int(bs_cfg.get("max_group_lots", 2 if horizon == "long" else 4))
    max_wt = float(bs_cfg.get("max_group_weight_pct", 20.0 if horizon == "long" else 30.0))
    max_super_wt = float(bs_cfg.get("max_super_sector_weight_pct", 35.0 if horizon == "long" else 45.0))
    min_t4d = float(bs_cfg.get("min_tech4d_score", 60.0 if horizon == "long" else min_score))
    max_pos250 = float(bs_cfg.get("max_pos250_pct", 60.0))

    # Per-horizon bear-market adaptive score floor (calibrated on 2023-2026 3.5y backtest):
    # Short raises bar to 70 in bear markets to hold cash; Long uses 50/52 floor so it never misses bear-bottom reversals
    is_bear_env = bool(market_state and (not market_state.get("hs300_above_ma60")) and (market_state.get("breadth_ma20_pct") is not None and float(market_state["breadth_ma20_pct"]) < float(buy_root.get("bear_breadth_threshold_pct", 50.0))))
    h_normal_min = float(bs_cfg.get("min_buy_score", buy_root.get("min_buy_score", 65.0)))
    h_bear_min = float(bs_cfg.get("bear_min_buy_score", buy_root.get("bear_min_buy_score", 70.0)))
    req_buy_score = h_bear_min if is_bear_env else h_normal_min

    # Preload Top-10 constituent weights for open positions + high-scoring short candidates (7-day disk cached)
    sys.path.insert(0, str(PLUGIN_PY))
    from etf_lookthrough import get_holdings_weights_map, compute_holdings_overlap
    open_codes_unique = sorted({p["code"] for p in open_pos if p.get("code")})
    short_cand_codes = [
        x["code"] for x in by_code.values()
        if x.get("code") and x.get("tech4d_score") is not None and float(x["tech4d_score"]) >= min_t4d
    ]
    holdings_w_map = get_holdings_weights_map(open_codes_unique + short_cand_codes[:15], allow_network=True) if (horizon == "short" and bs_cfg.get("enable_holdings_overlap_dedup", True)) else {}

    # Estimate cross-sectional annualized market volatility from active ETFs' ATR% (fallback to target when sample < 5)
    atr_samples = []
    for item_v in by_code.values():
        px_v = float(item_v.get("today_price") or item_v.get("close") or 0.0)
        ap_v = item_v.get("atr_pct")
        if ap_v is None and item_v.get("atr14") is not None and px_v > 0:
            ap_v = float(item_v["atr14"]) / px_v * 100.0
        if ap_v is not None and float(ap_v) > 0:
            atr_samples.append(float(ap_v))
    est_mkt_vol_pct = round((sum(atr_samples) / len(atr_samples)) * math.sqrt(252.0) * 0.62, 2) if len(atr_samples) >= 5 else None
    port_risk = (ledger or {}).get("portfolio_risk_state") or {}
    cur_pullback_dd = float(port_risk.get("pullback_from_peak_pct") or 0.0)

    rows = []
    for x in by_code.values():
        px = x.get("today_price") or x.get("close")
        chg = x.get("today_change_pct") or 0.0
        crowd = x.get("crowd_pct")
        score4d = x.get("tech4d_score")
        pos250 = x.get("pos250_pct")
        ma20_ref = float(x.get("ma20") or 0.0)
        rrg_q = str(x.get("rrg_quad") or "")
        val_obj = x.get("valuation") or {}
        eva_label = val_obj.get("eva_label")
        pe_pct_val = val_obj.get("pe_pct")
        pb_pct_val = val_obj.get("pb_pct")
        sf_tag = str((x.get("share_flow") or {}).get("flow_tag") or "")
        gsf_tag = str((x.get("group_share_flow") or {}).get("flow_tag") or "")
        h120_rate = ((x.get("h120") or {}).get("all") or {}).get("rate") or 0.0

        if not px or float(px) <= 0 or float(chg) >= 9.5:
            continue
        if horizon != "short" and crowd is not None and float(crowd) > 85.0:
            continue

        px_f = float(px)
        gate_reasons = []
        if bs_cfg.get("forbid_rrg_lagging", True) and rrg_q == "落后期":
            gate_reasons.append("RRG落后期禁买")
        if horizon == "short":
            qualified = (score4d is not None and float(score4d) >= min_t4d)
            max_crowd_th = float(bs_cfg.get("max_crowd_pct", 78.0))
            if crowd is not None and float(crowd) > max_crowd_th:
                gate_reasons.append(f"拥挤度过热防追顶({float(crowd):.1f}%>{max_crowd_th:.0f}%)")
            if bs_cfg.get("require_above_ma20", True) and ma20_ref > 0 and px_f < ma20_ref:
                gate_reasons.append(f"跌破MA20({ma20_ref:.3f})")
            if rrg_q == "衰减期" and crowd is not None and float(crowd) > float(bs_cfg.get("decay_max_crowd_pct", 75.0)):
                gate_reasons.append(f"衰减期+高拥挤({float(crowd):.0f}%)")
            if bs_cfg.get("forbid_industry_distribution", True) and (("派发" in sf_tag) or ("派发" in gsf_tag)):
                gate_reasons.append("个基/行业机构逢高派发")
            # Fix 0: Independent high-PE percentile hard block (blocks Bank PE 96.5% & Coal PE 84.1% regardless of PB/eva_label)
            pe_hard_max = float(bs_cfg.get("max_pe_pct_hard_block", 80.0))
            if bs_cfg.get("forbid_high_pe_percentile", True) and pe_pct_val is not None and float(pe_pct_val) >= pe_hard_max:
                gate_reasons.append(f"PE分位过高硬拦截({float(pe_pct_val):.1f}%≥{pe_hard_max:.0f}%)")
            elif bs_cfg.get("forbid_overvalued_high_pos", True) and eva_label == "偏高":
                ov_pos = float(bs_cfg.get("overvalued_max_pos250_pct", 75.0))
                ov_pe = float(bs_cfg.get("overvalued_max_pe_pct", 80.0))
                ov_pb = float(bs_cfg.get("overvalued_max_pb_pct", 85.0))
                if (
                    (pos250 is not None and float(pos250) >= ov_pos)
                    or (pe_pct_val is not None and float(pe_pct_val) >= ov_pe)
                    or (pb_pct_val is not None and float(pb_pct_val) >= ov_pb)
                ):
                    pe_s = f"{float(pe_pct_val):.0f}%" if pe_pct_val is not None else "—"
                    pb_s = f"{float(pb_pct_val):.0f}%" if pb_pct_val is not None else "—"
                    pos_s = f"{float(pos250):.0f}%" if pos250 is not None else "—"
                    gate_reasons.append(f"估值偏高+高位拦截(PE{pe_s}/PB{pb_s}/年位{pos_s})")
        else:  # long (120d): require non-overvalued, PE<80%, low/mid pos250, stabilization floor tech4d>=60 & near MA20
            l_pe_max = float(bs_cfg.get("max_pe_pct_hard_block", 80.0))
            qualified = (
                eva_label != "偏高"
                and (pe_pct_val is None or float(pe_pct_val) < l_pe_max)
                and (pos250 is None or float(pos250) <= max_pos250)
                and (score4d is not None and float(score4d) >= min_t4d)
                and (h120_rate >= 60.0 or (float(score4d) >= 70.0 and (pos250 is None or float(pos250) <= 50.0)))
            )
            near_ratio = float(bs_cfg.get("require_near_ma20_ratio", 0.99))
            if ma20_ref > 0 and px_f < ma20_ref * near_ratio:
                gate_reasons.append(f"低于MA20支撑({ma20_ref:.3f})")
            if bs_cfg.get("forbid_industry_outflow", True) and (("持续撤离" in sf_tag) or ("持续撤离" in gsf_tag)):
                gate_reasons.append("行业机构持续撤离")
        if not qualified:
            continue

        sc = score_buy_candidate(x, horizon, cfg, market_state=market_state, flow_by_name=flow_by_name)
        g = x.get("group") or "其他"
        ss = super_map.get(g, g)
        cur_lots = group_lots.get(g, 0)
        cur_wt = round(group_outlay.get(g, 0.0) / total_outlay * 100.0, 1) if total_outlay > 0 else 0.0
        cur_ss_wt = round(super_outlay.get(ss, 0.0) / total_outlay * 100.0, 1) if total_outlay > 0 else 0.0
        consec_hit = bool(max_consec > 0 and len(recent_day_codes) >= max_consec and all(x["code"] in s for s in recent_day_codes))

        block_reasons = list(gate_reasons)
        # Fix 1: Dual bear-market exemptions:
        # (a) True counter-trend leader (RRG Leading + above MA20/MA60 + crowd<=60 + PE<80% + no distribution) -> floor 65
        # (b) Low-position Ice-Reversal Pioneer (pos250<=45% + PE<60% + above MA20 + Tech4D>=85 + VolHealth>=1.15 + RRG Leading/Improving + no flow divergence) -> floor 60
        ma60_ref = float(x.get("ma60") or 0.0)
        vh_val = x.get("vol_health")
        no_dist_or_exit = ("派发" not in sf_tag) and ("派发" not in gsf_tag) and ("撤离" not in sf_tag) and ("撤离" not in gsf_tag)
        has_flow_div = any("背离" in fl for fl in sc["flags"])
        is_true_leader = (
            horizon == "short"
            and rrg_q == "领涨期"
            and eva_label != "偏高"
            and (pe_pct_val is None or float(pe_pct_val) < float(bs_cfg.get("max_pe_pct_hard_block", 80.0)))
            and ma20_ref > 0 and px_f >= ma20_ref
            and (ma60_ref <= 0 or px_f >= ma60_ref)
            and (crowd is None or float(crowd) <= 60.0)
            and no_dist_or_exit
            and not has_flow_div
        )
        is_reversal_pioneer = (
            horizon == "short"
            and bool(bs_cfg.get("enable_ice_reversal_pioneer", True))
            and rrg_q in ("领涨期", "改善期")
            and eva_label != "偏高"
            and (pe_pct_val is None or float(pe_pct_val) < float(bs_cfg.get("pioneer_max_pe_pct", 60.0)))
            and (pos250 is not None and float(pos250) <= float(bs_cfg.get("pioneer_max_pos250_pct", 45.0)))
            and ma20_ref > 0 and px_f >= ma20_ref
            and (score4d is not None and float(score4d) >= float(bs_cfg.get("pioneer_min_tech4d_score", 85.0)))
            and (vh_val is not None and float(vh_val) >= float(bs_cfg.get("pioneer_min_vol_health", 1.15)))
            and (crowd is None or float(crowd) <= float(bs_cfg.get("pioneer_max_crowd_pct", 70.0)))
            and no_dist_or_exit
            and not has_flow_div
        )
        pioneer_floor = float(bs_cfg.get("pioneer_min_buy_score", 60.0))
        if is_bear_env and is_reversal_pioneer:
            eff_req_score = pioneer_floor
            sc["flags"].append(f"低位右侧反转先锋(弱市门禁{pioneer_floor:.0f})")
        elif is_bear_env and is_true_leader:
            eff_req_score = h_normal_min
            sc["flags"].append("逆势领涨真主线(免熊市双重惩罚)")
        else:
            eff_req_score = req_buy_score

        if sc["total"] < eff_req_score:
            env_tag = "熊市防守门禁" if (is_bear_env and not (is_true_leader or is_reversal_pioneer)) else "买点最低门禁"
            block_reasons.append(f"{env_tag}({sc['total']:.1f}<{eff_req_score:.0f}分·留现金)")
        if cur_lots >= max_lots or (len(open_pos) >= 6 and cur_wt >= max_wt):
            block_reasons.append(f"同行业已持{cur_lots}笔(上限{max_lots})/占比{cur_wt:.1f}%")
        if len(open_pos) >= 6 and cur_ss_wt >= max_super_wt:
            block_reasons.append(f"大类「{ss}」占比{cur_ss_wt:.1f}%≥上限{max_super_wt:.0f}%")
        # Fix 3a: Portfolio-level Top-10 constituent hidden overlap cap across different industry tags
        if horizon == "short" and len(open_pos) >= 6 and total_outlay > 0 and holdings_w_map.get(x["code"]):
            ov_th = float(bs_cfg.get("max_same_day_overlap_pct", 15.0))
            sh_th = int(bs_cfg.get("max_same_day_shared_top10", 4))
            max_ov_wt = float(bs_cfg.get("max_portfolio_high_overlap_weight_pct", 28.0))
            high_ov_outlay = 0.0
            ov_peers = set()
            w_cand = holdings_w_map[x["code"]]
            for p_open in open_pos:
                pc = p_open.get("code")
                if not pc:
                    continue
                if pc == x["code"]:
                    high_ov_outlay += float(p_open.get("total_outlay") or 0.0)
                    ov_peers.add(pc)
                elif holdings_w_map.get(pc):
                    ov_res = compute_holdings_overlap(w_cand, holdings_w_map[pc])
                    if ov_res["overlap_pct"] > ov_th or ov_res["shared_count"] >= sh_th:
                        high_ov_outlay += float(p_open.get("total_outlay") or 0.0)
                        ov_peers.add(pc)
            ov_port_wt = round(high_ov_outlay / total_outlay * 100.0, 1)
            if ov_port_wt >= max_ov_wt:
                block_reasons.append(f"底层重仓股同源仓位({','.join(sorted(ov_peers))})已占{ov_port_wt:.1f}%≥{max_ov_wt:.0f}%")
        if consec_hit:
            block_reasons.append(f"连买{max_consec}日冷却")

        cap_blocked = len(block_reasons) > 0
        block_reason = "；".join(block_reasons) if block_reasons else None

        sharpe_sizing = compute_sharpe_position_budget(
            x,
            market_state=market_state,
            cfg=cfg,
            portfolio_dd_pct=cur_pullback_dd,
            agent_synergy_ratio=1.0,
            market_vol20_pct=est_mkt_vol_pct,
        ) if horizon == "short" else None

        rows.append({
            "raw": x,
            "price": px_f,
            "code": x["code"],
            "name": x.get("name", ""),
            "group": g,
            "super_sector": ss,
            "feeder_c": x.get("feeder_c"),
            "tech4d_score": score4d,
            "pos250_pct": pos250,
            "rrg_quad": rrg_q,
            "buy_score": sc["total"],
            "buy_grade": sc["grade"],
            "score_breakdown": sc["breakdown"],
            "score_flags": sc["flags"],
            "sharpe_sizing": sharpe_sizing,
            "cap_blocked": cap_blocked,
            "block_reason": block_reason,
        })

    rows.sort(key=lambda r: (0 if r["cap_blocked"] else 1, r["buy_score"], float(r["tech4d_score"] or 0.0)), reverse=True)
    return rows


def _pick_today_recommendations(flow: dict, horizon: str = "short", min_score: float = 70.0, ledger: dict | None = None, cfg: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Select Top 2 scored candidates honoring MA20/RRG/PE<80%/share-flow/live-flow/score-floor/Top-10-constituent-overlap gates."""
    ranked = _collect_scored_candidates(flow, horizon=horizon, ledger=ledger, cfg=cfg, min_score=min_score)
    bs_short = ((cfg or {}).get("buy_scoring") or {}).get("short") or {}
    dedup_on = (horizon == "short") and bool(bs_short.get("enable_holdings_overlap_dedup", True))
    max_ov_pct = float(bs_short.get("max_same_day_overlap_pct", 15.0))
    max_shared_n = int(bs_short.get("max_same_day_shared_top10", 4))

    holdings_map = {}
    if dedup_on and ranked:
        sys.path.insert(0, str(PLUGIN_PY))
        from etf_lookthrough import get_holdings_weights_map, compute_holdings_overlap
        top_unblocked = [r["code"] for r in ranked if not r["cap_blocked"]][:8]
        if len(top_unblocked) >= 2:
            holdings_map = get_holdings_weights_map(top_unblocked, allow_network=True)

    picks, seen_g, seen_ss = [], set(), set()
    for r in ranked:
        if r["cap_blocked"] or r["group"] in seen_g:
            continue
        if horizon == "long" and r.get("super_sector") in seen_ss:
            continue
        # Fix 3b: Same-day Top-10 constituent hidden overlap deduplication (e.g. 159516 vs 588100 sharing 4 semi-equip stocks / 17.9%)
        if dedup_on and picks and holdings_map.get(r["code"]):
            ov_blocked = False
            for p_sel in picks:
                ov_info = compute_holdings_overlap(holdings_map.get(r["code"]), holdings_map.get(p_sel["code"]))
                if ov_info["overlap_pct"] > max_ov_pct or ov_info["shared_count"] >= max_shared_n:
                    r["same_day_overlap_skipped"] = f"与今日首选{p_sel['code']}底层重仓重叠{ov_info['overlap_pct']:.1f}%({ov_info['shared_count']}只:{','.join(ov_info['shared_names'][:3])})·同日去重顺延"
                    ov_blocked = True
                    break
            if ov_blocked:
                continue
        picks.append(r)
        seen_g.add(r["group"])
        seen_ss.add(r.get("super_sector"))
        if len(picks) == 2:
            break
    preview = [{k: v for k, v in r.items() if k != "raw"} for r in sorted(ranked, key=lambda item: (item["buy_score"], float(item["tech4d_score"] or 0.0)), reverse=True)[:6]]
    return picks, preview


def build_score_comparison(ledger: dict, decisions: list[dict]) -> dict:
    """Aggregate cross-date buy scores vs realized/floating returns and grade-bucket performance."""
    dec_by_key = {(d["code"], d["entry_date"], round(float(d["entry_price"]), 3)): d for d in decisions}
    by_date_map: dict[str, dict] = {}
    grade_buckets: dict[str, list[float]] = {"S": [], "A": [], "B": [], "C": [], "旧批次(未打分)": []}

    for pos in ledger.get("positions", []):
        dt = pos.get("entry_date") or "未知"
        key = (pos["code"], dt, round(float(pos["entry_price"]), 3))
        dec = dec_by_key.get(key)
        ret = float(dec["return_pct"]) if dec else (
            round((float(pos["exit_price"]) / float(pos["entry_price"]) - 1.0) * 100.0, 2)
            if pos.get("exit_price") and float(pos["entry_price"]) > 0 else 0.0
        )
        bs = pos.get("buy_score")
        bg = pos.get("buy_grade") if bs is not None else "旧批次(未打分)"
        if bg not in grade_buckets:
            grade_buckets[bg] = []
        grade_buckets[bg].append(ret)

        ent = by_date_map.setdefault(dt, {"date": dt, "count": 0, "scores": [], "rets": [], "wins": 0, "codes": []})
        ent["count"] += 1
        ent["rets"].append(ret)
        ent["wins"] += (1 if ret > 0 else 0)
        ent["codes"].append(f"{pos['code']}({pos['name'][:4]})")
        if bs is not None:
            ent["scores"].append(float(bs))

    by_date = []
    for dt in sorted(by_date_map.keys()):
        ent = by_date_map[dt]
        avg_sc = round(sum(ent["scores"]) / len(ent["scores"]), 1) if ent["scores"] else None
        avg_ret = round(sum(ent["rets"]) / len(ent["rets"]), 2) if ent["rets"] else 0.0
        by_date.append({
            "date": dt,
            "count": ent["count"],
            "avg_buy_score": avg_sc,
            "buy_grade": _score_grade(avg_sc) if avg_sc is not None else "旧批次",
            "avg_return_pct": avg_ret,
            "win_count": ent["wins"],
            "win_rate_pct": round(ent["wins"] / ent["count"] * 100.0, 1) if ent["count"] else 0.0,
            "picks": ent["codes"],
        })

    by_grade = []
    for g in ("S", "A", "B", "C", "旧批次(未打分)"):
        rets = grade_buckets.get(g) or []
        if not rets:
            continue
        wins = sum(1 for r in rets if r > 0)
        by_grade.append({
            "grade": g,
            "count": len(rets),
            "wins": wins,
            "win_rate_pct": round(wins / len(rets) * 100.0, 1),
            "avg_return_pct": round(sum(rets) / len(rets), 2),
        })

    # Fix 4b: Closed-loop v4.3 counterfactual audit + 7-year full-cycle 20d reference anchor
    v43_kept_rets = []
    v43_blocked_entry = []
    active_sell_triggers_now = []
    for pos in ledger.get("positions", []):
        dt = pos.get("entry_date") or "未知"
        key = (pos["code"], dt, round(float(pos["entry_price"]), 3))
        dec = dec_by_key.get(key)
        ret = float(dec["return_pct"]) if dec else 0.0
        fls = pos.get("score_flags") or []
        bs = float(pos.get("buy_score") or 0.0)
        # Check if historical entry would have been blocked by v4.3 gates (PE>=80% high-val, below MA20, distribution, or RRG decay <65)
        blocked_why = None
        if pos.get("group") == "银行" or any("高位高估" in f or "PE历史极高" in f for f in fls):
            blocked_why = "PE历史极高分位/高位高估硬拦截"
        elif any("现价破MA20" in f for f in fls):
            blocked_why = "跌破MA20右侧门禁拦截"
        elif any("RRG衰减期" in f for f in fls) and bs < 65.0:
            blocked_why = f"RRG衰减期低分拦截({bs:.1f}<65)"
        if blocked_why:
            v43_blocked_entry.append({"code": pos["code"], "name": pos["name"], "entry_date": dt, "return_pct": ret, "reason": blocked_why})
        else:
            v43_kept_rets.append(ret)
        if dec and dec.get("action") != "HOLD":
            active_sell_triggers_now.append({
                "code": dec["code"], "name": dec["name"], "entry_date": dt,
                "action": dec["action"], "sell_ratio": dec["sell_ratio"],
                "layer_hit": dec["layer_hit"], "return_pct": ret, "reason": dec["sell_reason"],
            })

    kept_wins = sum(1 for r in v43_kept_rets if r > 0)
    blk_wins = sum(1 for x in v43_blocked_entry if x["return_pct"] > 0)
    v43_closed_loop = {
        "kept_count": len(v43_kept_rets),
        "kept_win_rate_pct": round(kept_wins / len(v43_kept_rets) * 100.0, 1) if v43_kept_rets else None,
        "kept_avg_return_pct": round(sum(v43_kept_rets) / len(v43_kept_rets), 2) if v43_kept_rets else None,
        "blocked_count": len(v43_blocked_entry),
        "blocked_win_rate_pct": round(blk_wins / len(v43_blocked_entry) * 100.0, 1) if v43_blocked_entry else None,
        "blocked_avg_return_pct": round(sum(x["return_pct"] for x in v43_blocked_entry) / len(v43_blocked_entry), 2) if v43_blocked_entry else None,
        "active_sell_triggers_count": len(active_sell_triggers_now),
        "active_sell_triggers": active_sell_triggers_now,
        "historical_20d_benchmark": {
            "window_7y_2020_2026": {"closed_trades": 130, "win_rate_pct": 44.6, "cum_return_pct": 85.13, "excess_vs_hs300_pp": 76.90},
            "oos_2025_2026_active_cutoff": {"median_return_pct": 50.3, "median_mdd_pct": -12.5, "win_rate_pct": 35.0, "payoff_ratio": 3.24},
        },
    }

    return {"by_date": by_date, "by_grade": by_grade, "v43_closed_loop_audit": v43_closed_loop}


def _build_radar_map(flow: dict) -> dict:
    rad = flow.get("winrate_radar") or {}
    rm = {}
    for key in ("tech4d_leaders", "all_horizon_matrix", "long_term_leaders", "today_winrate_leaders"):
        for x in (rad.get(key) or []):
            rm[x["code"]] = x
    return rm


def run_engine(mode: str, horizons: list[str]) -> dict:
    cfg = load_sell_config()
    flow = json.loads(subprocess.check_output(["python3", str(FLOW_PY)], text=True))
    radar_map = _build_radar_map(flow)
    mkt_node = flow.get("winrate_radar", {}).get("market") or {}
    market_state = {
        "hs300_above_ma60": bool(mkt_node.get("up")),
        "breadth_ma20_pct": (mkt_node.get("breadth") or {}).get("ma20_pct"),
    }

    now_sh = datetime.now(TZ_SH)
    ts = now_sh.isoformat(timespec="seconds")
    today = now_sh.strftime("%Y-%m-%d")

    sys.path.insert(0, str(PLUGIN_PY))
    import flow_adapter as fa

    horizons = [h for h in horizons if h in PATHS and PATHS[h].is_file()]
    ledgers = {h: json.loads(PATHS[h].read_text(encoding="utf-8")) for h in horizons}
    all_fc = list({p["full_code"] for l in ledgers.values() for p in l.get("positions", []) if p.get("status", "open") == "open"})
    live_quotes = fa.fetch_live_quotes(all_fc) if all_fc else {}
    ind_map = {fc: _compute_indicators(fc, today, float((live_quotes.get(fc) or {}).get("price") or 0.0), radar_map) for fc in all_fc}

    summary = {"ok": True, "mode": mode, "date": today, "as_of": ts, "sell_system_version": cfg["version"], "horizons": {}}

    for h in horizons:
        ledger = ledgers[h]
        tp = ledger.get("tranche_plan") or {}
        fee_rate = float(ledger.get("fee_bps", 10)) / 10000.0

        min_score = float(tp.get("min_recommend_score", 70.0))
        pre_ranked = _collect_scored_candidates(flow, horizon=h, ledger={"positions": []}, cfg=cfg, min_score=min_score)
        renew_top_n = int((cfg.get("layer3_position_scaled") or {}).get(h, {}).get("maturity_renewal_top_rank", 5)) if h == "short" else 0
        top_renew_codes = {r["code"] for r in [x for x in pre_ranked if not x["cap_blocked"]][:renew_top_n]} if renew_top_n > 0 else None

        eval_res = evaluate_three_layer_sells(h, ledger, ind_map, market_state, cfg, today, top_ranked_codes=top_renew_codes)
        sells_executed = []

        if mode in ("daily_run", "execute_sells"):
            ledger["portfolio_risk_state"] = {
                "peak_return_pct": eval_res["peak_return_pct"],
                "pullback_from_peak_pct": eval_res["layer2_portfolio"]["pullback_from_peak_pct"],
                "last_checked": ts,
                "layer1_system_bear": eval_res["layer1_market"]["system_bear_triggered"],
            }
            for dec in eval_res["decisions"]:
                pos = dec["pos_ref"]
                pos["peak_price"] = dec["peak_price"]
                if dec["action"] != "HOLD":
                    target_sh = int(pos["shares"]) if dec["action"] == "SELL_ALL" else int(math.floor(int(pos["shares"]) * dec["sell_ratio"] / 100.0) * 100)
                    if target_sh < 100 and dec["action"] == "SELL_PARTIAL" and int(pos["shares"]) >= 100:
                        target_sh = 100
                    rec = _execute_sell_shares(ledger, pos, target_sh, dec["current_price"], today, ts, fee_rate, dec["layer_hit"], dec["sell_reason"])
                    if rec:
                        sells_executed.append(rec)
            if mode == "execute_sells" and sells_executed:
                PATHS[h].write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")

        # Preview today's scored candidates (also used in daily_run)
        picks, today_top_candidates = _pick_today_recommendations(flow, horizon=h, min_score=min_score, ledger=ledger, cfg=cfg)

        # Auto-buy (+¥10,000 if recommended, else skip without funding)
        buy_action = f"已执行触发平仓 {len(sells_executed)} 笔（未执行新开仓补资）" if mode == "execute_sells" else "未执行（仅检查模式）"
        bought_codes = []
        if mode == "daily_run":
            deployed_records = tp.setdefault("deployed_records", [])
            skip_log = tp.setdefault("skip_log", [])
            if any(r.get("date") == today for r in deployed_records) or any(r.get("date") == today for r in skip_log):
                buy_action = f"今日 ({today}) 已完成买点检查/补资，跳过重复下单"
            else:
                if not picks:
                    tp["skipped_days"] = int(tp.get("skipped_days", 0)) + 1
                    skip_log.append({"date": today, "reason": f"今日无达标推荐（不满足{h}线门禁或行业上限已满），不补充 ¥10,000、不买入"})
                    tp["next_deploy_date"] = next_workday_after(today, 1)
                    buy_action = "今日无达标推荐：不补充 ¥10,000，不买入"
                else:
                    daily_budget = float(ledger.get("daily_budget", 10000.0))
                    day_seq = int(ledger.get("funded_days", 0)) + 1
                    ledger["total_contributed"] = round(float(ledger.get("total_contributed", 0.0)) + daily_budget, 2)
                    ledger["funded_days"] = day_seq
                    ledger["cash"] = round(float(ledger.get("cash", 0.0)) + daily_budget, 2)
                    ledger["trades"].append({"time": ts, "action": "DEPOSIT", "day_seq": day_seq, "amount": daily_budget, "note": f"{today} 有达标推荐，自动补充当日 ¥{daily_budget:.0f} 本金"})
                    vb_cfg = (((cfg.get("buy_scoring") or {}).get("short") or {}).get("sharpe_vol_budget") or {})
                    max_slot_r = float(vb_cfg.get("max_single_slot_ratio", 0.50)) if h == "short" else 1.0
                    from etf_lookthrough import lookthrough_etf
                    rem_b, outlay_sum = daily_budget, 0.0
                    day_pick_scores = []
                    for idx, cand in enumerate(picks):
                        x, px = cand["raw"], cand["price"]
                        # Quick 8-agent constituent lookthrough check (loss-making heavyweight or sharp leader divergence -> 0.5x half-slot)
                        agent_ratio = 1.0
                        if h == "short":
                            try:
                                lt_q = lookthrough_etf(x["code"])
                                core3 = [hd for hd in (lt_q.get("holdings") or []) if str(hd.get("symbol") or "")[:2] in ("00", "30", "60", "68")][:3]
                                div_hits = 0
                                if core3 and (x.get("today_change_pct") or 0.0) >= -0.3 and (core3[0].get("change_pct") or 0.0) <= -3.0:
                                    div_hits += 1
                                for hd in core3:
                                    if hd.get("pe_ttm") is not None and float(hd["pe_ttm"]) < 0 and float(hd.get("weight_pct") or 0.0) >= 5.0:
                                        div_hits += 1
                                if div_hits >= 1 and not market_state.get("hs300_above_ma60", True):
                                    agent_ratio = 0.5
                                elif div_hits >= 2:
                                    agent_ratio = 0.5
                            except Exception:
                                agent_ratio = 1.0
                        sz = compute_sharpe_position_budget(
                            x,
                            market_state=market_state,
                            cfg=cfg,
                            portfolio_dd_pct=eval_res["layer2_portfolio"]["pullback_from_peak_pct"],
                            agent_synergy_ratio=agent_ratio,
                            market_vol20_pct=(cand.get("sharpe_sizing") or {}).get("market_vol_est_pct"),
                        ) if h == "short" else {"final_position_ratio": 1.0, "vol_budget_ratio": 1.0, "agent_synergy_ratio": 1.0}
                        slot_base = min(max_slot_r, 1.0 / len(picks))
                        target_b = round(daily_budget * slot_base * float(sz["final_position_ratio"]), 2)
                        b = min(rem_b, target_b)
                        shares = int(math.floor(b / (px * (1.0 + fee_rate)) / 100.0) * 100)
                        if shares < 100:
                            continue
                        cost = round(shares * px, 2)
                        fee = round(cost * fee_rate, 2)
                        outlay = round(cost + fee, 2)
                        rem_b = round(rem_b - outlay, 2)
                        outlay_sum = round(outlay_sum + outlay, 2)
                        fc = ("sh" if x["code"].startswith("5") else "sz") + x["code"]
                        bought_codes.append(x["code"])
                        day_pick_scores.append({
                            "code": x["code"], "name": x["name"], "group": x["group"],
                            "buy_score": cand["buy_score"], "buy_grade": cand["buy_grade"],
                            "breakdown": cand["score_breakdown"], "flags": cand["score_flags"],
                        })
                        ledger["positions"].append({
                            "code": x["code"], "full_code": fc, "name": x["name"], "group": x["group"],
                            "role": f"第{day_seq}日(¥1万)·买点打分#{idx+1}({cand['buy_score']}分/{cand['buy_grade']}级)",
                            "tranche_id": day_seq, "entry_date": today, "budget": b,
                            "shares": shares, "entry_price": px, "peak_price": px,
                            "cost_amount": cost, "entry_fee": fee, "total_outlay": outlay, "status": "open",
                            "buy_score": cand["buy_score"], "buy_grade": cand["buy_grade"],
                            "score_breakdown": cand["score_breakdown"], "score_flags": cand["score_flags"],
                        })
                        ledger["trades"].append({
                            "time": ts, "action": "BUY", "day_seq": day_seq, "code": x["code"], "name": x["name"],
                            "price": px, "shares": shares, "amount": cost, "fee": fee,
                            "buy_score": cand["buy_score"], "buy_grade": cand["buy_grade"],
                            "note": f"第{day_seq}日自动补资买入（买点打分 {cand['buy_score']}/{cand['buy_grade']}级，免5按10bp计费）",
                        })
                    ledger["cash"] = round(float(ledger["cash"]) - outlay_sum, 2)
                    tp["funded_days"] = day_seq
                    tp["total_contributed"] = ledger["total_contributed"]
                    tp["next_deploy_date"] = next_workday_after(today, 1)
                    avg_day_score = round(sum(p["buy_score"] for p in day_pick_scores) / len(day_pick_scores), 1) if day_pick_scores else None
                    deployed_records.append({
                        "day_seq": day_seq, "date": today, "funded": daily_budget, "outlay": outlay_sum,
                        "codes": bought_codes, "avg_buy_score": avg_day_score,
                        "buy_grade": _score_grade(avg_day_score, cfg.get("buy_scoring", {}).get("grades")) if avg_day_score is not None else None,
                        "status": "open",
                    })
                    ledger.setdefault("daily_score_log", []).append({
                        "date": today, "day_seq": day_seq, "avg_buy_score": avg_day_score,
                        "buy_grade": _score_grade(avg_day_score, cfg.get("buy_scoring", {}).get("grades")) if avg_day_score is not None else None,
                        "market_breadth_ma20_pct": market_state.get("breadth_ma20_pct"),
                        "hs300_above_ma60": market_state.get("hs300_above_ma60"),
                        "picks": day_pick_scores,
                    })
                    buy_action = f"自动补充 ¥{daily_budget:.0f} 并买入 {bought_codes}（均分 {avg_day_score} / 支出 ¥{outlay_sum:.2f}）"

            ledger["tranche_plan"] = tp
            PATHS[h].write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")

        clean_decisions = [{k: v for k, v in d.items() if k != "pos_ref"} for d in eval_res["decisions"]]
        score_comparison = build_score_comparison(ledger, clean_decisions)
        summary["horizons"][h] = {
            "name": ledger["name"],
            "total_contributed": float(ledger.get("total_contributed", 10000.0)),
            "funded_days": int(ledger.get("funded_days", 1)),
            "cash": float(ledger.get("cash", 0.0)),
            "realized_stats": ledger.get("realized_stats"),
            "layer1_market": eval_res["layer1_market"],
            "layer2_portfolio": eval_res["layer2_portfolio"],
            "sell_checks": clean_decisions,
            "sells_executed": sells_executed,
            "buy_action": buy_action,
            "bought_codes": bought_codes,
            "today_top_candidates": today_top_candidates,
            "score_comparison": score_comparison,
        }

    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--check-sells", action="store_true")
    ap.add_argument("--execute-sells", action="store_true")
    ap.add_argument("--daily-run", action="store_true")
    ap.add_argument("--deploy", choices=["short"])
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    mode = "daily_run" if (args.daily_run or args.deploy) else ("execute_sells" if args.execute_sells else ("check_sells" if args.check_sells else "status"))
    horizons = [args.deploy] if args.deploy else list(ACTIVE_HORIZONS)
    res = run_engine(mode, horizons)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        for h, info in res["horizons"].items():
            l1, l2 = info["layer1_market"], info["layer2_portfolio"]
            print(f"=== [{h}] {info['name']} | 累计本金 ¥{info['total_contributed']:.0f} | 现金 ¥{info['cash']:.2f} ===")
            print(f"  [L1大盘层] {l1['state_label']} (沪深300>MA60={l1['hs300_above_ma60']}, 广度={l1['breadth_ma20_pct']}%)")
            print(f"  [L2组合层] 组合收益={l2['portfolio_return_pct']:+.2f}% (高点{l2['peak_return_pct']:+.2f}%, 回撤{l2['pullback_from_peak_pct']:+.2f}%) | 最大行业={l2['top_industry']}({l2['top_industry_weight_pct']}%)")
            print(f"  [买入状态] {info['buy_action']}")
            for s in info["sells_executed"]:
                print(f"  [已自动卖出] [{s['layer']}] {s['code']} {s['name']} {s['sell_type']} {s['shares']}份 @ {s['exit_price']} | 净盈亏 {s['realized_pnl']:+.2f} ({s['realized_ret_pct']:+.2f}%) | {s['sell_reason']}")
            for sc in info["sell_checks"]:
                dist = f"({sc['distance_to_stop_pct']:+.2f}%)" if sc["distance_to_stop_pct"] is not None else ""
                fc = sc.get("feeder_c") or {}
                fc_txt = f" | 场外C:{fc['code']} {fc['name']}" if fc.get("code") else ""
                print(f"  [L3持仓层] {sc['code']} {sc['name']}{fc_txt} | 持有{sc['days_held']}/{sc['days_held']+sc['days_left']}日 | 现价{sc['current_price']} ({sc['return_pct']:+.2f}%) | {sc['stop_label']}{dist} | {sc.get('off_exchange_guard', '')} | 状态:{sc['status']}")
            scomp = info.get("score_comparison") or {}
            if scomp.get("by_grade"):
                gtxt = " | ".join(f"{g['grade']}级:{g['count']}笔 胜率{g['win_rate_pct']}% 均收{g['avg_return_pct']:+.2f}%" for g in scomp["by_grade"])
                print(f"  [跨天分档汇总] {gtxt}")
            for drow in scomp.get("by_date", []):
                print(f"  [跨天打分] {drow['date']} | 均分 {drow['avg_buy_score']} ({drow['buy_grade']}级) | 均收 {drow['avg_return_pct']:+.2f}% ({drow['win_count']}/{drow['count']}) | {' + '.join(drow['picks'])}")
