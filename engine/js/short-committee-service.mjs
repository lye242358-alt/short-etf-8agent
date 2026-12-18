import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { fileURLToPath } from 'node:url';
import { getDataPaths } from './paths.mjs';
import { queryMarketData, queryResearch } from './market-service.mjs';
import { saveEvidence } from './core/evidence-store.js';
import { auditReceipt, marketStatistics } from './core/data-analysis.js';
import { collectEventContext } from './core/event-context.js';
import { cleanNewsEvidence } from './core/news-cleaning.js';

const run = promisify(execFile);
const COMMITTEE_PY = fileURLToPath(new URL('../py/short_etf_committee.py', import.meta.url));

const NEGATIVE_EVENT_RE = /(立案|调查|违规|警示函|处罚|减持|质押|冻结|诉讼|仲裁|预亏|亏损扩大|下修|计提|减值|退市|风险提示|解禁)/;
const POSITIVE_EVENT_RE = /(回购|增持|预增|扭亏|中标|大单|获批|突破|分红|派息|新高)/;

async function collectLeaderEvidence(holding, paths) {
  const symbol = String(holding?.symbol || '').trim();
  if (!/^(00|30|60|68)\d{4}$/.test(symbol)) {
    return { symbol, name: holding?.name, ok: false, error: '非沪深 A 股六位代码，跳过个股取证' };
  }

  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' });
  const endD = new Date(`${today}T00:00:00Z`);
  endD.setUTCDate(endD.getUTCDate() - 1);
  const startD = new Date(endD);
  startD.setUTCFullYear(startD.getUTCFullYear() - 3);

  // Sequential / low-concurrency evidence collection respecting market-service inflight<4 limit
  const histRaw = JSON.parse((await queryMarketData({
    operation: 'history',
    symbol,
    start: startD.toISOString().slice(0, 10),
    end: endD.toISOString().slice(0, 10),
  })).text);
  const histReceipt = { ...histRaw, kind: 'history' };
  const history_evidence_id = saveEvidence(histReceipt, paths.evidenceDir);

  let quality_evidence_id = null;
  let cleaned_history_evidence_id = null;
  let market_analysis_evidence_id = null;
  let tech_stats = null;
  let quality_issues = [];

  try {
    const audit = auditReceipt(histReceipt, {});
    quality_issues = audit.issues || [];
    const at = new Date().toISOString();
    if (audit.rows) {
      cleaned_history_evidence_id = saveEvidence({
        ...histReceipt,
        kind: 'cleaned_history',
        data: audit.rows,
        parent_evidence_id: history_evidence_id,
        retrieved_at: at,
      }, paths.evidenceDir);
    }
    const { rows, ...qReport } = audit;
    quality_evidence_id = saveEvidence({
      ok: true,
      symbol,
      kind: 'data_quality',
      parent_evidence_id: history_evidence_id,
      retrieved_at: at,
      data: qReport,
      cleaned_evidence_id: cleaned_history_evidence_id,
    }, paths.evidenceDir);

    if (histReceipt.ok && !histReceipt.stale && rows && rows.length >= 25) {
      const derived = marketStatistics(rows, { symbol });
      market_analysis_evidence_id = saveEvidence({
        ok: true,
        symbol,
        kind: 'market_analysis',
        retrieved_at: at,
        data: { ...derived, parent_evidence_id: history_evidence_id },
      }, paths.evidenceDir);
      tech_stats = derived.statistics || null;
    }
  } catch {
    // Keep partial evidence gaps explicit without fabricating numbers
  }

  // Profile & Finance (concurrency 2)
  const [profileRec, financeRec] = await Promise.all([
    queryResearch('profile', symbol, false),
    queryResearch('finance', symbol, false),
  ]);
  const profile_evidence_id = saveEvidence(profileRec, paths.evidenceDir);
  const finance_evidence_id = saveEvidence(financeRec, paths.evidenceDir);

  // Event & Announcement context + dedup cleaning
  let event_evidence_id = null;
  let cleaned_event_evidence_id = null;
  const risk_announcements = [];
  const catalyst_announcements = [];
  const announcements_45d = [];

  try {
    const evCtx = await collectEventContext({ symbol, lookback_days: 45 }, { query: queryResearch, evidenceDir: paths.evidenceDir });
    event_evidence_id = evCtx?.evidence_id || null;
    if (event_evidence_id) {
      const cleaned = cleanNewsEvidence({ symbol, company: holding?.name || '', evidence_id: event_evidence_id }, { evidenceDir: paths.evidenceDir });
      cleaned_event_evidence_id = cleaned?.evidence_id || null;
      // BUGFIX(2026-12-18): 旧代码读取不存在的 `cleaned.sample` / `evCtx.announcements.sample`，
      // 导致 risk_flags 恒为空、公告风险一票否决从未生效。cleanNews 返回 `items`，collectEventContext 返回 `events`。
      const items = cleaned?.items || evCtx?.events || [];
      for (const item of items.slice(0, 30)) {
        const title = String(item?.title || '');
        const date = String(item?.published_at || item?.date || item?.publish_date || '').slice(0, 10);
        announcements_45d.push({ date, title, kind: item?.kind || '', url: item?.canonical_url || item?.url || '' });
        if (NEGATIVE_EVENT_RE.test(title)) {
          risk_announcements.push({ date, title });
        } else if (POSITIVE_EVENT_RE.test(title)) {
          catalyst_announcements.push({ date, title });
        }
      }
    }
  } catch {
    // Explicit gap preserved
  }

  // Extract latest period snapshot from financeRec without altering units
  let latest_finance_summary = null;
  if (financeRec?.ok && financeRec?.data) {
    const d = financeRec.data;
    if (Array.isArray(d.periods) && d.periods.length) {
      const latestP = typeof d.periods[0] === 'string' ? d.periods[0] : d.periods[0]?.period;
      const picked = {};
      for (const m of (d.metrics || []).slice(0, 10)) {
        const label = m?.label || m?.name;
        if (label && m?.values && latestP in m.values && m.values[latestP] != null) {
          picked[label] = m.values[latestP];
        }
      }
      latest_finance_summary = { latest_period: latestP, stale: Boolean(financeRec.stale), metrics: picked };
    } else if (Array.isArray(d) && d.length) {
      latest_finance_summary = { latest_record: d[0], stale: Boolean(financeRec.stale) };
    }
  }

  const refClose = holding?.price ?? tech_stats?.close ?? null;
  const ma20Rounded = tech_stats?.ma20 != null ? Number(Number(tech_stats.ma20).toFixed(2)) : null;
  const ma60Rounded = tech_stats?.ma60 != null ? Number(Number(tech_stats.ma60).toFixed(2)) : null;
  const below_ma20 = refClose != null && ma20Rounded != null
    ? Number(refClose) < ma20Rounded
    : null;

  return {
    symbol,
    name: holding?.name,
    weight_pct: holding?.weight_pct,
    live_price: holding?.price,
    live_change_pct: holding?.change_pct,
    pe_ttm: holding?.pe_ttm,
    pb: holding?.pb,
    evidence_ids: {
      history: history_evidence_id,
      data_quality: quality_evidence_id,
      cleaned_history: cleaned_history_evidence_id,
      market_analysis: market_analysis_evidence_id,
      profile: profile_evidence_id,
      finance: finance_evidence_id,
      events_raw: event_evidence_id,
      events_cleaned: cleaned_event_evidence_id,
    },
    data_quality_issues: quality_issues,
    technical_alignment: {
      close: refClose,
      ma20: ma20Rounded,
      ma60: ma60Rounded,
      ret20_pct: tech_stats?.price_change_pct != null ? Number(Number(tech_stats.price_change_pct).toFixed(2)) : null,
      below_ma20,
    },
    latest_finance_summary,
    recent_45d_signals: {
      risk_flags: risk_announcements.slice(0, 5),
      positive_catalysts: catalyst_announcements.slice(0, 5),
      // 完整公告目录交给 Python 端公告风险智能体（rule / single / debate）定性
      announcements: announcements_45d,
    },
  };
}

function extractDeductedProfit(ld) {
  const metrics = ld?.latest_finance_summary?.metrics || {};
  for (const [k, v] of Object.entries(metrics)) {
    if (k.includes('扣非') && v != null && Number.isFinite(Number(v))) {
      return Number(v);
    }
  }
  return null;
}

function buildBaselineSynergyVerdict(target, leadersEvidence) {
  const q = target.part1_quant_verdict || {};
  const mktRegime = target.market_regime || {};
  const hs300Up = mktRegime.hs300_above_ma60 !== false;
  const sz = q.sharpe_sizing || {};
  const volBudgetRatio = Number.isFinite(Number(sz.vol_budget_ratio)) ? Number(sz.vol_budget_ratio) : 1.0;
  const cashSweepTarget = sz.cash_sweep_target || '511360 短融ETF / 同大厂货币基金C';

  const purePassed = Boolean(q.pure_signal_passed ?? q.quant_passed);
  const portfolioCapHit = purePassed && !q.quant_passed;
  if (!purePassed) {
    return {
      verdict_code: 'QUANT_BLOCKED',
      verdict_label: '⛔ 量化门禁未过（0% 禁买 · 闲置资金留存短融/货基）',
      agent_tier_ratio: 0.0,
      vol_budget_ratio: Number(volBudgetRatio.toFixed(3)),
      recommended_position_ratio: 0.0,
      cash_sweep_ratio: 1.0,
      cash_sweep_target: cashSweepTarget,
      rationale: `第一部分纯技术面/估值门禁未通过（原因：${q.pure_block_reason || q.block_reason || '未达短线门禁'}）。按双部曲黄金铁律，风控模块不得推翻确定性量化风控强行开仓；100% 预算留存「${cashSweepTarget}」保护夏普比率。`,
    };
  }

  const cautions = [];
  const severeRisks = [];
  let totalTopWeight = 0;
  let belowMa20Weight = 0;
  let heavyLeaderBroken = false;

  leadersEvidence.forEach((ld, idx) => {
    const w = Number(ld.weight_pct || 0);
    totalTopWeight += w;
    for (const rf of (ld.recent_45d_signals?.risk_flags || [])) {
      if (/(立案|调查|退市|违规|处罚)/.test(rf.title) && w >= 5.0) {
        severeRisks.push(`${ld.name}(${ld.symbol}, 权重${w}%) 近期重大监管/合规风险公告：《${rf.title}》(${rf.date})`);
      } else {
        cautions.push(`${ld.name}(${ld.symbol}) 公告风险提示：《${rf.title}》(${rf.date})`);
      }
    }
    if (ld.technical_alignment?.below_ma20 === true) {
      belowMa20Weight += w;
      if (w >= 8.0) {
        cautions.push(`重仓龙头 ${ld.name}(权重${w}%) 日线位于 MA20 下方，与母 ETF 多头存在结构分化`);
      }
      if (idx === 0 || w >= 10.0) {
        heavyLeaderBroken = true;
      }
    }
    const deductedNet = extractDeductedProfit(ld);
    if (ld.pe_ttm != null && Number(ld.pe_ttm) < 0 && w >= 5.0) {
      cautions.push(`重仓龙头 ${ld.name}(权重${w}%) 当前 PE(TTM)<0 处于阶段性亏损，需基本面与估值专员确认景气拐点`);
    } else if (deductedNet !== null && deductedNet < 0 && w >= 5.0) {
      cautions.push(`重仓龙头 ${ld.name}(权重${w}%) 归母微盈但扣非净利润为负(${(deductedNet / 1e8).toFixed(2)}亿元)，主业盈利安全垫偏弱`);
    }
  });

  if (q.atr_pct != null && Number(q.atr_pct) > 2.5) {
    cautions.push(`母 ETF 日均振幅 ATR14% 达 ${q.atr_pct}%(>2.5% 夏普分母警戒线)，已激活波动率阻尼系数 ${volBudgetRatio.toFixed(2)}`);
  }

  if (severeRisks.length > 0) {
    return {
      verdict_code: 'RISK_VETO',
      verdict_label: '🔴 暗雷一票否决建议（0% 跳过开仓 · 全额转短融/货基）',
      agent_tier_ratio: 0.0,
      vol_budget_ratio: Number(volBudgetRatio.toFixed(3)),
      recommended_position_ratio: 0.0,
      cash_sweep_ratio: 1.0,
      cash_sweep_target: cashSweepTarget,
      rationale: `虽量化技术面过线，但底层高权重龙头检出重大合规/风险信号：${severeRisks.join('；')}。风控反证官执行一票否决，资金留存「${cashSweepTarget}」。`,
      cautions,
      severe_risks: severeRisks,
    };
  }

  const brokenShare = totalTopWeight > 0 ? belowMa20Weight / totalTopWeight : 0;
  const triggerHalf = cautions.length >= 2 || (!hs300Up && heavyLeaderBroken) || brokenShare >= 0.5;

  if (triggerHalf) {
    const finalRatio = Number((0.5 * volBudgetRatio).toFixed(2));
    const sweepRatio = Number(Math.max(0, 1.0 - finalRatio).toFixed(2));
    const volNote = volBudgetRatio < 0.99 ? ` × 波动率预算 ${Math.round(volBudgetRatio * 100)}% = 最终槽位 ${Math.round(finalRatio * 100)}%` : '';
    return {
      verdict_code: 'DIVERGENCE_HALF',
      verdict_label: `🟡 技术过线但底层有分歧（建议 ${Math.round(finalRatio * 100)}% 降仓试错 · 余仓挂货基）`,
      agent_tier_ratio: 0.5,
      vol_budget_ratio: Number(volBudgetRatio.toFixed(3)),
      recommended_position_ratio: finalRatio,
      cash_sweep_ratio: sweepRatio,
      cash_sweep_target: cashSweepTarget,
      rationale: `第一部分量化动量达标（${q.buy_score}分/${q.buy_grade}级），但穿透前三大龙头检出 ${cautions.length || 1} 项结构/盈利分歧（破MA20权重占比 ${Math.round(brokenShare * 100)}%），按重仓破位风控规则降半仓${volNote}，空余 ${Math.round(sweepRatio * 100)}% 留存「${cashSweepTarget}」增厚夏普分子，紧守 MA20(${q.ma20}) 防守线。`,
      cautions,
    };
  }

  const finalRatio = Number((1.0 * volBudgetRatio).toFixed(2));
  const sweepRatio = Number(Math.max(0, 1.0 - finalRatio).toFixed(2));
  const volNote = volBudgetRatio < 0.99 ? `（经 ATR 波动率预算缩放至 ${Math.round(finalRatio * 100)}%，余 ${Math.round(sweepRatio * 100)}% 留存货基抑波）` : '';
  const capNote = portfolioCapHit ? `（注：模拟舱今日已建仓该方向，组合层提示「${q.block_reason}」，空仓账户可按建议槽位执行，已满额账户勿重复超配）` : '';
  return {
    verdict_code: 'RESONANCE_PASS',
    verdict_label: portfolioCapHit
      ? `🟢 技术面 × 基本面共振达标（单标的 ${Math.round(finalRatio * 100)}% 放行 · 模拟舱已持满勿重复加码）`
      : `🟢 技术面 × 基本面共振放行（建议 ${Math.round(finalRatio * 100)}% 夏普最优槽位）`,
    agent_tier_ratio: 1.0,
    vol_budget_ratio: Number(volBudgetRatio.toFixed(3)),
    recommended_position_ratio: finalRatio,
    cash_sweep_ratio: sweepRatio,
    cash_sweep_target: cashSweepTarget,
    rationale: `第一部分短线单标的量化过线（${q.buy_score}分/${q.buy_grade}级，RRG ${q.rrg_quad || '强势'}），且前三大重仓龙头核心趋势同步、主业盈利与公告未见暗雷，技术趋势与底层基本面整体共振。${volNote}${capNote}`,
    cautions,
  };
}

export async function buildShortEtfCommitteePack({ codes = [], maxEtfs = 2, topHoldings = 3, collectEvidence = true } = {}) {
  const cleanCodes = (Array.isArray(codes) ? codes : String(codes || '').split(/[\s,，]+/))
    .map(s => String(s || '').trim())
    .filter(Boolean);
  const pyArgs = [
    COMMITTEE_PY,
    '--max-etfs', String(Math.max(1, Math.min(3, Number(maxEtfs) || 2))),
    '--top-holdings', String(Math.max(1, Math.min(5, Number(topHoldings) || 3))),
  ];
  if (cleanCodes.length) {
    pyArgs.push('--codes', cleanCodes.join(','));
  }

  const { stdout } = await run('python3', pyArgs, { timeout: 180000, maxBuffer: 10 * 1024 * 1024 });
  const snap = JSON.parse(stdout);
  const paths = getDataPaths();

  const enrichedTargets = [];
  for (const target of (snap.committee_targets || [])) {
    const coreHoldings = target.bridge_lookthrough?.core_leaders_for_8role_audit || [];
    const leadersEvidence = [];
    if (collectEvidence) {
      for (const h of coreHoldings) {
        const ev = await collectLeaderEvidence(h, paths);
        leadersEvidence.push(ev);
      }
    }
    const baselineVerdict = buildBaselineSynergyVerdict(target, leadersEvidence);
    enrichedTargets.push({
      ...target,
      part2_eight_role_evidence_pack: {
        collected: Boolean(collectEvidence),
        core_leaders_evidence: leadersEvidence,
        eight_role_assignments: {
          leader: '研究负责人：结合第一部分量化筛选与第二部分团队核查，在规则边界内确定三档仓位并汇总结论',
          data_quality: '数据清洗与挖掘师：核查母 ETF 份额/估值时效与前三大重仓公司行情及公告去重证据',
          industry: `行业研究员：研判【${target.industry_group}】行业近期真实产业景气与持续性`,
          fundamentals: '基本面研究员：穿透核查前三大重仓公司的最新单季营收、净利润与盈利质量',
          valuation: '估值研究员：结合 ETF 历史 PE/PB 分位与前三大重仓调和估值评估安全边际',
          market: `行情分析师：比对母 ETF(${target.etf_code}) 与前三大权重公司的 20 日均线与量价同步性`,
          risk: '风险复核员：独立查找前三大重仓股减持、亏损、监管函、拥挤过热等反证与失效条件',
          teacher: '投资学习老师：在不改动任何数字与风险边界的前提下，输出清晰易懂的通俗讲解与场外联接 C 执行要点',
        },
        baseline_synergy_verdict: baselineVerdict,
      },
    });
  }

  return {
    ...snap,
    committee_targets: enrichedTargets,
  };
}
