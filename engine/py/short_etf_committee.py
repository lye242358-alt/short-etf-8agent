#!/usr/bin/env python3
"""Part 1 (Short-Term 20d Technical Quant Funnel v4.3) + Look-Through Bridge for 8-Role Agent Committee.

Unifies:
1. Part 1 - Technical & Portfolio Risk Funnel:
   - 40-sector short-term 20d v4.3 scoring (Clenow25, RRG, vol_health, crowding<=85%, PE>=80% hard block,
     exchange institutional share flow, intraday main money-flow divergence, Top-10 holdings overlap dedup).
   - Active L1/L2/L3 3-layer sell/warning state on open positions (read-only check, never mutates ledger).
   - Off-exchange Feeder-C solid fund derivation (>=1.0 yi scale, 6 major managers).
2. Bridge - Top-N Core Constituent Look-Through:
   - Extracts Top-3 (configurable 1..5) core holdings of each target short-term ETF with live quotes,
     harmonic weighted PE/PB, internal breadth, and ETF-vs-leader divergence pre-flags for the 8-role team.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ_SH = timezone(timedelta(hours=8))
PLUGIN_PY = Path(__file__).resolve().parent
PROJECT_ROOT = PLUGIN_PY.parents[1]
ENGINE_PY = PLUGIN_PY / "short_quant_engine.py"
FLOW_PY = PLUGIN_PY / "flow_adapter.py"

sys.path.insert(0, str(PLUGIN_PY))
import etf_lookthrough as lt  # noqa: E402
import feeder_matcher as fm  # noqa: E402


def _ensure_sector_review_ready() -> None:
    """Ensure a dated 40-sector review.json exists under .cache/runs/sector-etf (auto-fetch on fresh clone or CI)."""
    sector_root = PROJECT_ROOT / ".cache" / "runs" / "sector-etf"
    sector_root.mkdir(parents=True, exist_ok=True)
    force = os.environ.get("SHORT_ETF_FORCE_REFRESH", "").strip() == "1"
    existing = sorted(
        [p.name for p in sector_root.iterdir() if p.is_dir() and (p / "review.json").is_file()],
        reverse=True,
    )
    if existing and not force:
        return
    try:
        import flow_adapter as fa
        import refresh as rf
        now_sh = datetime.now(TZ_SH)
        today_str = now_sh.strftime("%Y-%m-%d")
        bars_510300, _ = fa.fetch_bars("sh510300", today_str)
        if not bars_510300:
            return
        settled = [
            b["date"] for b in bars_510300
            if b["date"] < today_str or (b["date"] == today_str and now_sh.hour >= 15)
        ]
        if not settled:
            return
        latest_day = settled[-1]
        if existing and existing[0] >= latest_day:
            return
        sys.stderr.write(f"[short_etf_committee] Auto-building 40-sector review baseline for {latest_day}...\n")
        rf.refresh(sector_root / latest_day, latest_day)
    except Exception as exc:
        sys.stderr.write(f"[short_etf_committee] Auto-refresh warning: {exc}\n")


def _load_three_line_engine():
    if not ENGINE_PY.is_file():
        return None
    spec = importlib.util.spec_from_file_location("three_line_engine", ENGINE_PY)
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _slim_candidate(row: dict) -> dict:
    raw = row.get("raw") or {}
    val = raw.get("valuation") or {}
    sf = raw.get("share_flow") or {}
    gsf = raw.get("group_share_flow") or {}
    return {
        "code": row.get("code"),
        "name": row.get("name"),
        "group": row.get("group"),
        "super_sector": row.get("super_sector"),
        "price": row.get("price"),
        "today_change_pct": raw.get("today_change_pct"),
        "ma5": raw.get("ma5"),
        "ma20": raw.get("ma20"),
        "ma60": raw.get("ma60"),
        "atr14": raw.get("atr14"),
        "atr_pct": raw.get("atr_pct"),
        "chandelier_3": raw.get("chandelier_3"),
        "ma20_slope5_pct": raw.get("ma20_slope5_pct"),
        "clenow25_pct": raw.get("clenow25"),
        "clenow_r2": raw.get("clenow_r2") if raw.get("clenow_r2") is not None else raw.get("r2_25"),
        "rrg_quad": row.get("rrg_quad"),
        "rrg_rs": raw.get("rrg_rs") if raw.get("rrg_rs") is not None else raw.get("rs_ratio"),
        "rrg_mom": raw.get("rrg_mom") if raw.get("rrg_mom") is not None else raw.get("rs_mom"),
        "vol_health": raw.get("vol_health"),
        "crowd_pct": raw.get("crowd_pct"),
        "pos250_pct": row.get("pos250_pct"),
        "tech4d_score": row.get("tech4d_score"),
        "buy_score": row.get("buy_score"),
        "buy_grade": row.get("buy_grade"),
        "score_breakdown": row.get("score_breakdown"),
        "score_flags": row.get("score_flags") or [],
        "sharpe_sizing": row.get("sharpe_sizing"),
        "pure_signal_passed": bool(row.get("pure_signal_passed", not bool(row.get("cap_blocked")))),
        "pure_block_reason": row.get("pure_block_reason"),
        "quant_passed": not bool(row.get("cap_blocked")),
        "block_reason": row.get("block_reason"),
        "same_day_overlap_skipped": row.get("same_day_overlap_skipped"),
        "valuation": {
            "eva_label": val.get("eva_label"),
            "pe": val.get("pe"),
            "pe_pct": val.get("pe_pct"),
            "pb": val.get("pb"),
            "pb_pct": val.get("pb_pct"),
            "yield_pct": val.get("yield_pct"),
        },
        "institutional_share_flow": {
            "etf_net_5d_yi": sf.get("net_5d_cny_yi"),
            "etf_chg_5d_pct": sf.get("chg_5d_pct"),
            "etf_flow_tag": sf.get("flow_tag"),
            "sector_net_20d_yi": gsf.get("net_20d_cny_yi"),
            "sector_flow_tag": gsf.get("flow_tag"),
        },
        "feeder_c": row.get("feeder_c"),
    }


def build_short_committee_snapshot(
    explicit_codes: list[str] | None = None,
    max_etfs: int = 2,
    top_holdings_n: int = 3,
) -> dict:
    clean_explicit = []
    for c in (explicit_codes or []):
        c6 = re.sub(r"^(sh|sz)", "", str(c or "").strip().lower())
        if re.fullmatch(r"\d{6}", c6) and c6 not in clean_explicit:
            clean_explicit.append(c6)

    _ensure_sector_review_ready()
    flow_cmd = ["python3", str(FLOW_PY), *clean_explicit]
    flow = json.loads(subprocess.check_output(flow_cmd, text=True, timeout=60))

    eng = _load_three_line_engine()
    now_sh = datetime.now(TZ_SH)
    today = now_sh.strftime("%Y-%m-%d")

    quant_candidates = []
    quant_picks = []
    portfolio_guard = None

    if eng is not None:
        cfg = eng.load_sell_config()
        short_ledger_path = eng.PATHS.get("short")
        ledger = (
            json.loads(short_ledger_path.read_text(encoding="utf-8"))
            if short_ledger_path and short_ledger_path.is_file()
            else {"positions": [], "cash": 0.0, "total_contributed": 0.0}
        )
        min_score = float((ledger.get("tranche_plan") or {}).get("min_recommend_score", 70.0))
        ranked = eng._collect_scored_candidates(flow, horizon="short", ledger=ledger, cfg=cfg, min_score=min_score)
        ranked_fresh = eng._collect_scored_candidates(flow, horizon="short", ledger={"positions": []}, cfg=cfg, min_score=min_score)
        fresh_map = {r["code"]: r for r in ranked_fresh}
        picks, _ = eng._pick_today_recommendations(flow, horizon="short", min_score=min_score, ledger=ledger, cfg=cfg)
        picks_fresh, _ = eng._pick_today_recommendations(flow, horizon="short", min_score=min_score, ledger={"positions": []}, cfg=cfg)
        for r in ranked:
            fr = fresh_map.get(r["code"])
            r["pure_signal_passed"] = not bool(fr.get("cap_blocked")) if fr else (not bool(r.get("cap_blocked")))
            r["pure_block_reason"] = fr.get("block_reason") if fr else r.get("block_reason")
        quant_picks = [_slim_candidate(p) for p in (picks or picks_fresh)]
        quant_candidates = [_slim_candidate(r) for r in ranked[:40]]

        # Append remaining sectors from all_horizon_matrix so the web leaderboard covers all ~40 sectors
        seen_codes = {c["code"] for c in quant_candidates if c.get("code")}
        all_mat = ((flow.get("winrate_radar") or {}).get("all_horizon_matrix") or [])
        for mx in sorted(all_mat, key=lambda item: float(item.get("tech4d_score") or 0.0), reverse=True):
            mc = mx.get("code")
            if not mc or mc in seen_codes:
                continue
            seen_codes.add(mc)
            t4 = mx.get("tech4d_score")
            cr = mx.get("crowd_pct")
            val_m = mx.get("valuation") or {}
            sf_m = mx.get("share_flow") or {}
            gsf_m = mx.get("group_share_flow") or {}
            if cr is not None and float(cr) > 78.0:
                reason_m = f"拥挤度过热防追顶({cr}%>78%)"
            else:
                reason_m = f"四维右侧动量未达70分初筛线({t4 if t4 is not None else '—'})"
            quant_candidates.append({
                "code": mc,
                "name": mx.get("name"),
                "group": mx.get("group"),
                "super_sector": None,
                "price": mx.get("today_price") or mx.get("close"),
                "today_change_pct": mx.get("today_change_pct"),
                "ma5": mx.get("ma5"),
                "ma20": mx.get("ma20"),
                "ma60": mx.get("ma60"),
                "atr14": mx.get("atr14"),
                "atr_pct": mx.get("atr_pct"),
                "ma20_slope5_pct": mx.get("ma20_slope5_pct"),
                "clenow25_pct": mx.get("clenow25"),
                "clenow_r2": mx.get("clenow_r2") if mx.get("clenow_r2") is not None else mx.get("r2_25"),
                "rrg_quad": mx.get("rrg_quad"),
                "vol_health": mx.get("vol_health"),
                "crowd_pct": cr,
                "pos250_pct": mx.get("pos250_pct"),
                "tech4d_score": t4,
                "buy_score": None,
                "buy_grade": "观察",
                "pure_signal_passed": False,
                "pure_block_reason": reason_m,
                "quant_passed": False,
                "block_reason": reason_m,
                "valuation": {
                    "eva_label": val_m.get("eva_label"),
                    "pe": val_m.get("pe"),
                    "pe_pct": val_m.get("pe_pct"),
                    "pb": val_m.get("pb"),
                    "pb_pct": val_m.get("pb_pct"),
                    "yield_pct": val_m.get("yield_pct"),
                },
                "institutional_share_flow": {
                    "etf_net_5d_yi": sf_m.get("net_5d_cny_yi"),
                    "etf_flow_tag": sf_m.get("flow_tag"),
                    "sector_net_20d_yi": gsf_m.get("net_20d_cny_yi"),
                    "sector_flow_tag": gsf_m.get("flow_tag"),
                },
                "feeder_c": mx.get("feeder_c"),
            })

        # Read-only L1/L2/L3 active risk snapshot on open positions
        radar_map = eng._build_radar_map(flow)
        open_fc = list({p["full_code"] for p in ledger.get("positions", []) if p.get("status", "open") == "open"})
        import flow_adapter as fa
        live_q = fa.fetch_live_quotes(open_fc) if open_fc else {}
        ind_map = {
            fc: eng._compute_indicators(fc, today, float((live_q.get(fc) or {}).get("price") or 0.0), radar_map)
            for fc in open_fc
        }
        mkt_node = (flow.get("winrate_radar") or {}).get("market") or {}
        mkt_state = {
            "hs300_above_ma60": bool(mkt_node.get("up")),
            "breadth_ma20_pct": (mkt_node.get("breadth") or {}).get("ma20_pct"),
        }
        eval_res = eng.evaluate_three_layer_sells("short", ledger, ind_map, mkt_state, cfg, today)
        sell_alerts = [
            {k: v for k, v in d.items() if k != "pos_ref"}
            for d in eval_res["decisions"]
            if d.get("action") != "HOLD" or (d.get("distance_to_stop_pct") is not None and float(d["distance_to_stop_pct"]) <= 1.5)
        ]
        portfolio_guard = {
            "version": cfg.get("version"),
            "layer1_market": eval_res["layer1_market"],
            "layer2_portfolio": eval_res["layer2_portfolio"],
            "open_position_count": len(eval_res["decisions"]),
            "sell_or_near_stop_alerts": sell_alerts,
        }
    else:
        leaders = ((flow.get("winrate_radar") or {}).get("tech4d_leaders") or [])[:8]
        for x in leaders:
            quant_candidates.append({
                "code": x.get("code"),
                "name": x.get("name"),
                "group": x.get("group"),
                "price": x.get("today_price") or x.get("close"),
                "ma20": x.get("ma20"),
                "ma60": x.get("ma60"),
                "tech4d_score": x.get("tech4d_score"),
                "rrg_quad": x.get("rrg_quad"),
                "crowd_pct": x.get("crowd_pct"),
                "quant_passed": bool(x.get("above_ma20")),
                "block_reason": None if x.get("above_ma20") else "未站上MA20",
            })

    # Determine target ETFs for 8-role deep penetration
    by_code_cand = {c["code"]: c for c in quant_candidates if c.get("code")}
    target_codes: list[str] = []
    selection_reason_map: dict[str, str] = {}

    if clean_explicit:
        for c6 in clean_explicit[: max(1, max_etfs)]:
            target_codes.append(c6)
            selection_reason_map[c6] = "用户指定短线会诊标的"
    else:
        for p in quant_picks:
            if p["code"] not in target_codes and len(target_codes) < max_etfs:
                target_codes.append(p["code"])
                selection_reason_map[p["code"]] = f"今日短线 v4.4 正式过线候选（{p['buy_score']}分/{p['buy_grade']}级）"
        for c_item in quant_candidates:
            if len(target_codes) >= max_etfs:
                break
            if c_item.get("pure_signal_passed") and c_item["code"] not in target_codes:
                target_codes.append(c_item["code"])
                selection_reason_map[c_item["code"]] = (
                    f"今日短线 v4.4 单标的量化过线（{c_item.get('buy_score')}分/{c_item.get('buy_grade')}级 · 组合同源提醒：{c_item.get('block_reason')}）"
                )
        if not target_codes and quant_candidates:
            top1 = quant_candidates[0]
            target_codes.append(top1["code"])
            selection_reason_map[top1["code"]] = (
                f"今日无正式过线标的，取技术面头号观察候选复盘（拦截原因：{top1.get('block_reason') or '门禁观察'}）"
            )
        if portfolio_guard and len(target_codes) < max_etfs:
            for al in portfolio_guard.get("sell_or_near_stop_alerts") or []:
                ac = al.get("code")
                if ac and ac not in target_codes:
                    target_codes.append(ac)
                    selection_reason_map[ac] = f"在持短线临近/触发风控线复核（{al.get('status') or al.get('action')}）"
                    break

    # Feeder-C batch lookup for target codes
    feeder_map = {}
    if target_codes:
        try:
            f_res = fm.lookup_feeders_for_codes(target_codes, min_scale_yi=1.0) if hasattr(fm, "lookup_feeders_for_codes") else None
            if not f_res:
                f_out = subprocess.check_output(
                    ["python3", str(PLUGIN_PY / "feeder_matcher.py"), "--lookup", *target_codes, "--min-scale", "1.0"],
                    text=True,
                    timeout=15,
                )
                f_res = json.loads(f_out)
            for item in (f_res.get("results") or f_res.get("mappings") or []):
                if item.get("etf_code"):
                    feeder_map[str(item["etf_code"])] = item
        except Exception:
            pass

    targets_detail = []
    for c6 in target_codes:
        q_info = by_code_cand.get(c6)
        if not q_info:
            # Pull basic info from flow sector_etfs if explicit code wasn't in top 12 scored
            raw_sec = next(
                (s for s in (flow.get("sector_etfs") or []) if str(s.get("code", "")).endswith(c6)),
                {},
            )
            q_info = {
                "code": c6,
                "name": raw_sec.get("name") or c6,
                "group": raw_sec.get("group") or "未知行业",
                "price": raw_sec.get("close"),
                "today_change_pct": raw_sec.get("change_pct"),
                "ma20": raw_sec.get("ma20"),
                "ma60": raw_sec.get("ma60"),
                "ma20_slope5_pct": raw_sec.get("ma20_slope5_pct"),
                "quant_passed": False,
                "buy_score": None,
                "buy_grade": "未入围Top候选",
                "block_reason": "未进入今日短线四维动量前排或已被门禁过滤",
            }

        lt_res = lt.lookthrough_etf(c6)
        holdings = (lt_res.get("holdings") or []) if lt_res.get("ok") else []
        a_share_holdings = [
            h for h in holdings if re.fullmatch(r"(00|30|60|68)\d{4}", str(h.get("symbol") or ""))
        ]
        core_leaders = a_share_holdings[: max(1, min(5, top_holdings_n))]

        # Pre-detect intraday divergence between ETF and its #1/#2 heavyweight leaders
        etf_chg = q_info.get("today_change_pct")
        divergence_pre_flags = []
        if core_leaders:
            top1 = core_leaders[0]
            if (
                etf_chg is not None
                and top1.get("change_pct") is not None
                and float(etf_chg) >= -0.3
                and float(top1["change_pct"]) <= -3.0
            ):
                divergence_pre_flags.append(
                    f"头号重仓股 {top1['name']}({top1['symbol']}, 权重{top1.get('weight_pct')}%) 今日大跌 {top1['change_pct']}%，警惕权重龙头走弱拖累"
                )
            loss_leaders = [h for h in core_leaders if h.get("pe_ttm") is not None and float(h["pe_ttm"]) < 0]
            if loss_leaders:
                names_str = "、".join(f"{h['name']}(权重{h.get('weight_pct')}%)" for h in loss_leaders)
                divergence_pre_flags.append(f"前三大重仓含阶段性亏损股：{names_str}（PE<0，需基本面与风控专员核查亏幅收敛或减值风险）")

        targets_detail.append({
            "etf_code": c6,
            "etf_name": q_info.get("name"),
            "industry_group": q_info.get("group"),
            "selection_reason": selection_reason_map.get(c6, ""),
            "market_regime": (portfolio_guard or {}).get("layer1_market") or {},
            "part1_quant_verdict": q_info,
            "off_exchange_feeder_c": feeder_map.get(c6) or q_info.get("feeder_c"),
            "bridge_lookthrough": {
                "ok": bool(lt_res.get("ok")),
                "report_date": lt_res.get("report_date"),
                "summary": lt_res.get("summary"),
                "top10_holdings": holdings,
                "core_leaders_for_8role_audit": core_leaders,
                "pre_divergence_flags": divergence_pre_flags,
            },
        })

    # Attach sanitized full short-term workbench data for the web UI
    rad_raw = flow.get("winrate_radar") or {}
    ff_raw = flow.get("fund_flow") or {}
    short_p = dict((flow.get("three_portfolios") or {}).get("short") or {})
    short_p.pop("ledger_path", None)

    lt_cache_codes = list(target_codes)
    for pos_item in (short_p.get("positions") or []):
        cp = pos_item.get("code")
        if cp and cp not in lt_cache_codes:
            lt_cache_codes.append(cp)
    for ldr_item in (rad_raw.get("tech4d_leaders") or [])[:8]:
        cl = ldr_item.get("code")
        if cl and cl not in lt_cache_codes:
            lt_cache_codes.append(cl)

    lookthrough_by_code = {}
    for lc_code in lt_cache_codes[:14]:
        try:
            lr = lt.lookthrough_etf(lc_code)
            if lr and lr.get("ok"):
                lookthrough_by_code[lc_code] = lr
        except Exception:
            pass

    workbench = {
        "as_of": flow.get("as_of") or now_sh.isoformat(timespec="seconds"),
        "broad_market": flow.get("broad_market") or [],
        "market": rad_raw.get("market") or {},
        "off_exchange_c_plan": rad_raw.get("off_exchange_c_plan"),
        "tech4d_leaders": (rad_raw.get("tech4d_leaders") or [])[:20],
        "today_winrate_leaders": (rad_raw.get("today_winrate_leaders") or [])[:20],
        "exchange_share_radar": rad_raw.get("exchange_share_radar"),
        "fund_flow": {
            "ok": ff_raw.get("ok"),
            "source": ff_raw.get("source"),
            "count": ff_raw.get("count"),
            "top_inflow": (ff_raw.get("top_inflow") or [])[:8],
            "top_outflow": (ff_raw.get("top_outflow") or [])[:8],
        },
        "short_portfolio": short_p if short_p.get("ok") else None,
        "lookthrough_by_code": lookthrough_by_code,
    }

    return {
        "ok": True,
        "as_of": now_sh.isoformat(timespec="seconds"),
        "trading_day": today,
        "architecture": "Short-Term 20d ETF Dual-Complementary Engine (Part 1: v4.4 Sharpe-Vol Quant Funnel + Part 2: 8-Role Constituent Penetration Committee)",
        "governance_iron_rule": {
            "quant_rejected_policy": "当 part1_quant_verdict.quant_passed=false 或持仓触发 L1/L2/L3 止损线时，严格执行确定性代码纪律（0%禁买 / 按律止损），严禁八人智能体凭基本面叙事强行翻案买入或扛单。",
            "quant_passed_tiers": {
                "RESONANCE_PASS": "🟢 技术×基本面共振放行（100% 标准短线槽位）：量化过线 + 核心重仓龙头景气/业绩支撑且无重大公告暗雷",
                "DIVERGENCE_HALF": "🟡 分歧降仓试错（50% 半槽试错）：量化过线，但核心重仓股存在估值极高泡沫、龙头跌破MA20背离、阶段亏损或大额减持压制",
                "RISK_VETO": "🔴 暗雷一票否决（0% 放弃开仓）：风控专员查实核心权重龙头突发立案调查、财务暴雷、停牌重挫等 K 线尚未充分计价的黑天鹅",
            },
        },
        "part1_market_and_portfolio_guard": portfolio_guard,
        "part1_today_quant_picks": quant_picks,
        "part1_top_scored_leaderboard": quant_candidates[:40],
        "committee_targets": targets_detail,
        "workbench": workbench,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Short-Term ETF Quant + 8-Role Penetration Snapshot Builder")
    ap.add_argument("--codes", default="", help="Comma-separated 6-digit ETF codes (optional)")
    ap.add_argument("--max-etfs", type=int, default=2)
    ap.add_argument("--top-holdings", type=int, default=3)
    args = ap.parse_args()
    codes = [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else []
    res = build_short_committee_snapshot(codes, max_etfs=args.max_etfs, top_holdings_n=args.top_holdings)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
