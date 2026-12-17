import { execFile } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { getDataPaths } from './paths.mjs';

export const RESEARCH_KINDS = [
  'dividends', 'profile', 'finance', 'reports', 'announcements', 'news',
  'fund_flow', 'fund_snapshot', 'statement_balance', 'statement_income',
  'statement_cash', 'valuation_pe', 'valuation_pb', 'valuation_cap',
  'industry_metrics', ...[1, 5, 15, 30, 60].map(p => `minute_${p}`)
];

const ADAPTER_PY = fileURLToPath(new URL('../py/market_adapter.py', import.meta.url));
const inflight = new Map();

function runJson(cmd, args, cwd, timeout = 45000) {
  return new Promise(resolve => {
    execFile(cmd, args, { cwd, timeout, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' }, (error, stdout) => {
      if (error && !stdout) {
        return resolve({ ok: false, error: error.message || '执行失败或超时。' });
      }
      try {
        resolve(JSON.parse(stdout));
      } catch {
        resolve({ ok: false, error: '返回格式异常。' });
      }
    });
  });
}

export async function queryMarketData(args) {
  const { operation, symbol, start, end } = args || {};
  if (!['quote', 'history'].includes(operation) || !/^(00|30|60|68)\d{4}$/.test(symbol ?? '')) {
    return { text: JSON.stringify({ ok: false, error: '需要 quote/history 和沪深 A 股六位代码。' }) };
  }
  const argvTail = [operation, symbol];
  for (const [key, value] of Object.entries({ start, end })) {
    if (value != null && value !== '') {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
        return { text: JSON.stringify({ ok: false, error: '日期须为 YYYY-MM-DD。' }) };
      }
      argvTail.push(`--${key}`, value);
    }
  }
  const paths = getDataPaths();
  let res = null;
  if (paths.legacyPython) {
    res = await runJson(paths.legacyPython, ['-m', 'stock_team.market_data', ...argvTail], paths.legacyTeam);
  }
  if (!res || res.ok === false) {
    const fallback = await runJson('python3', [ADAPTER_PY, 'market', ...argvTail], paths.pluginRoot);
    if (fallback?.ok || !res) res = fallback;
  }
  return { text: JSON.stringify(res, null, 2) };
}

export async function queryResearch(kind, symbol = '', refresh = false) {
  const allowed = [
    ...RESEARCH_KINDS,
    'catalog_sz', 'catalog_sh', 'catalog_kcb',
    'catalog_csi300', 'catalog_csi500', 'catalog_csi1000',
  ];
  if (!allowed.includes(kind) || (!kind.startsWith('catalog_') && !/^(00|30|60|68)\d{4}$/.test(symbol))) {
    return { ok: false, error: '不支持的资料类型或代码。' };
  }
  const key = `${kind}:${symbol}`;
  if (inflight.has(key)) return inflight.get(key);
  if (inflight.size >= 4) return { ok: false, error: '正在更新其他资料，请稍后重试。' };

  const promise = (async () => {
    const paths = getDataPaths();
    let res = null;
    if (paths.legacyPython) {
      const pyArgs = ['-m', 'stock_team.research_data', kind, symbol];
      if (refresh) pyArgs.push('--refresh');
      res = await runJson(paths.legacyPython, pyArgs, paths.legacyTeam);
    }
    if (!res || res.ok === false) {
      const fallback = await runJson('python3', [ADAPTER_PY, 'research', kind, symbol], paths.pluginRoot);
      if (fallback?.ok || !res) res = fallback;
    }
    if (res?.ok && symbol && !kind.startsWith('catalog_')) {
      try {
        mkdirSync(paths.cacheDir, { recursive: true });
        writeFileSync(join(paths.cacheDir, `${kind}-${symbol}.json`), JSON.stringify(res), { mode: 0o600 });
      } catch {
        // Non-fatal cache write failure
      }
    }
    return res;
  })().finally(() => inflight.delete(key));

  inflight.set(key, promise);
  return promise;
}

export async function catalog(refresh = false) {
  const receipts = await Promise.all(['catalog_sz', 'catalog_sh', 'catalog_kcb'].map(kind => queryResearch(kind, '', refresh)));
  const companies = [
    ...new Map(
      receipts
        .filter(r => r.ok)
        .flatMap(r => r.data.map(row => ({ ...row, source: r.source, retrieved_at: r.retrieved_at, source_url: r.source_url })))
        .map(row => [row.symbol, row])
    ).values(),
  ];
  const labels = new Map();
  for (const c of companies) {
    const code = /^([A-S])\s/.exec(c.industry || '')?.[1];
    if (code && (!labels.has(code) || c.industry.length > labels.get(code).length)) labels.set(code, c.industry);
  }
  for (const c of companies) {
    const code = /^([A-S])\s/.exec(c.industry || '')?.[1];
    if (code) {
      c.industry_source_label = c.industry;
      c.industry = labels.get(code);
    }
  }
  const industries = [...new Set(companies.map(row => row.industry).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'zh-CN'));
  return {
    companies,
    industries,
    sources: receipts.map(({ data, ...receipt }) => receipt),
    industry_coverage: '行业筛选采用沪深交易所目录的行业门类（如金融业、制造业），不是细分板块。未提供分类的公司不纳入行业筛选。',
  };
}
