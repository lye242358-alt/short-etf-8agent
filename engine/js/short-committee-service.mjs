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

  try {
    const evCtx = await collectEventContext({ symbol, lookback_days: 45 }, { query: queryResearch, evidenceDir: paths.evidenceDir });
    event_evidence_id = evCtx?.evidence_id || null;
    if (event_evidence_id) {
      const cleaned = cleanNewsEvidence({ symbol, company: holding?.name || '', evidence_id: event_evidence_id }, { evidenceDir: paths.evidenceDir });
      cleaned_event_evidence_id = cleaned?.evidence_id || null;
      const items = cleaned?.sample || evCtx?.announcements?.sample || [];
      for (const item of items.slice(0, 20)) {
        const title = String(item?.title || '');
        const date = String(item?.date || item?.publish_date || '').slice(0, 10);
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
    },
  };
}

function buildBaselineSynergyVerdict(target, leadersEvidence) {
  const q = target.part1_quant_verdict || {};
  const purePassed = Boolean(q.pure_signal_passed ?? q.quant_passed);
  const portfolioCapHit = purePassed && !q.quant_passed;
  if (!purePassed) {
    return {
      verdict_code: 'QUANT_BLOCKED',
      verdict_label: '⛔ 量化门禁未过（0% 禁买 · 仅观察复盘）',
      recommended_position_ratio: 0.0,
      rationale: `第一部分纯技术面/估值门禁未通过（原因：${q.pure_block_reason || q.block_reason || '未达短线门禁'}）。按双部曲黄金铁律，八人团队不得推翻确定性量化风控强行开仓，仅对底层龙头做跟踪归因。`,
    };
  }

  const cautions = [];
  const severeRisks = [];

  for (const ld of leadersEvidence) {
    const w = Number(ld.weight_pct || 0);
    for (const rf of (ld.recent_45d_signals?.risk_flags || [])) {
      if (/(立案|调查|退市|违规|处罚)/.test(rf.title) && w >= 5.0) {
        severeRisks.push(`${ld.name}(${ld.symbol}, 权重${w}%) 近期重大监管/合规风险公告：《${rf.title}》(${rf.date})`);
      } else {
        cautions.push(`${ld.name}(${ld.symbol}) 公告风险提示：《${rf.title}》(${rf.date})`);
      }
    }
    if (ld.technical_alignment?.below_ma20 === true && w >= 8.0) {
      cautions.push(`重仓龙头 ${ld.name}(权重${w}%) 日线位于 MA20 下方，与母 ETF 多头存在结构分化`);
    }
    if (ld.pe_ttm != null && Number(ld.pe_ttm) < 0 && w >= 5.0) {
      cautions.push(`重仓龙头 ${ld.name}(权重${w}%) 当前 PE(TTM)<0 处于阶段性亏损，需基本面与估值专员确认景气拐点`);
    }
  }

  if (severeRisks.length > 0) {
    return {
      verdict_code: 'RISK_VETO',
      verdict_label: '🔴 暗雷一票否决建议（0% 跳过开仓）',
      recommended_position_ratio: 0.0,
      rationale: `虽量化技术面过线，但底层高权重龙头检出重大合规/暴雷信号：${severeRisks.join('；')}。建议 dsh-risk 复核执行一票否决。`,
      cautions,
      severe_risks: severeRisks,
    };
  }

  if (cautions.length >= 2) {
    return {
      verdict_code: 'DIVERGENCE_HALF',
      verdict_label: '🟡 技术过线但底层有分歧（建议 50% 半仓试错）',
      recommended_position_ratio: 0.5,
      rationale: `第一部分量化动量达标（${q.buy_score}分/${q.buy_grade}级），但穿透前三大龙头存在 ${cautions.length} 项基本面/结构分歧，建议八人团队重点复核并降半仓执行、紧守 MA20(${q.ma20}) 止损线。`,
      cautions,
    };
  }

  const capNote = portfolioCapHit ? `（注：模拟舱今日已建仓该方向，组合层提示「${q.block_reason}」，空仓账户可按标准槽位执行，已满额账户安心持有勿重复超配）` : '';
  return {
    verdict_code: 'RESONANCE_PASS',
    verdict_label: portfolioCapHit
      ? '🟢 技术面 × 基本面共振达标（单标的 100% 放行 · 模拟舱已持满勿重复加码）'
      : '🟢 技术面 × 基本面共振放行（建议 100% 标准短线槽位）',
    recommended_position_ratio: 1.0,
    rationale: `第一部分短线单标的量化过线（${q.buy_score}分/${q.buy_grade}级，RRG ${q.rrg_quad || '强势'}），且前三大重仓龙头均站稳 MA20、未检出重大公告暗雷，技术趋势与底层基本面整体共振。${capNote}`,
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
          leader: '主控统筹（dsh-etf-short-agent）：结合 Part 1 量化得分与 Part 2 八人会诊，在黄金边界内裁定最终三档仓位（100% / 50% / 0%否决）并汇总双版结论',
          'dsh-data-quality': '核查母 ETF 份额/估值时效与前三大重仓龙头行情及公告去重证据（严禁补零或用过期财报冒充当期）',
          'dsh-industry': `研判【${target.industry_group}】赛道近期真实产业催化与景气持续性，区分真主升波段与一日游题材`,
          'dsh-fundamentals': '穿透核查前三大重仓龙头的最新单季营收/净利增速、毛利率与经营现金流质量',
          'dsh-valuation': '结合 ETF 历史 PE/PB 分位与前三大龙头调和估值，评估短线动量的安全垫与泡沫透支度',
          'dsh-market': `比对母 ETF(${target.etf_code}) 与前三大权重龙头的 MA20/量价同步性，排查“权重暗破位、指数掩护出货”背离`,
          'dsh-risk': '独立唱反调：深挖前三大重仓股减持/解禁/亏损/监管函/拥挤度过热等失效点，行使降仓或一票否决建议权',
          'dsh-teacher': '在不改动任何数字、止损线与证据边界的前提下，输出普通基民秒懂的大白话操作与场外联接 C 执行指南',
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
