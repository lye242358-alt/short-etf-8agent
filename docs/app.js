/* ShortEtfAgent v4.3 Interactive Web Dashboard */
(() => {
  const state = {
    index: null,
    pack: null,
    backtest: null,
    activeTargetIdx: 0,
    quadFilter: 'all',
    searchQuery: '',
  };

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function formatInlineMd(text) {
    let html = esc(text);
    html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
    return html;
  }

  function fmtNum(v, digits = 2, suffix = '') {
    if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '—';
    return `${Number(v).toFixed(digits)}${suffix}`;
  }

  function fmtSmartCny(v) {
    if (v === null || v === undefined || v === '') return '—';
    const n = Number(v);
    if (!Number.isFinite(n)) return esc(v);
    const abs = Math.abs(n);
    if (abs >= 1e8) return `${(n / 1e8).toFixed(2)} 亿`;
    if (abs >= 1e4) return `${(n / 1e4).toFixed(2)} 万`;
    return n.toFixed(2);
  }

  function showToast(msg) {
    const t = $('toast');
    if (!t) return;
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => t.classList.remove('show'), 2200);
  }

  window.copyText = (txt, label = '内容') => {
    if (!txt) return;
    navigator.clipboard?.writeText(txt).then(() => {
      showToast(`已复制${label}：${txt.slice(0, 18)}${txt.length > 18 ? '…' : ''}`);
    });
  };

  /* Auto-detect GitHub repository link from GitHub Pages hostname */
  function setupRepoLinks() {
    const host = window.location.hostname;
    const pathParts = window.location.pathname.split('/').filter(Boolean);
    const repoLink = $('repoLink');
    const actionLink = $('runActionLink');

    if (host.endsWith('.github.io') && pathParts.length >= 1) {
      const owner = host.replace(/\.github\.io$/, '');
      const repo = pathParts[0];
      const baseRepoUrl = `https://github.com/${owner}/${repo}`;
      if (repoLink) repoLink.href = baseRepoUrl;
      if (actionLink) {
        actionLink.href = `${baseRepoUrl}/actions/workflows/daily-update-and-pages.yml`;
        actionLink.style.display = 'inline-flex';
      }
    } else if (repoLink) {
      repoLink.href = 'https://github.com/Yangchi-spike7/short-etf-8agent';
    }
  }

  /* Theme management */
  function initTheme() {
    const saved = localStorage.getItem('short_etf_theme') || 'dark';
    applyTheme(saved);
    $('themeToggleBtn')?.addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme') || 'dark';
      const next = cur === 'dark' ? 'light' : 'dark';
      localStorage.setItem('short_etf_theme', next);
      applyTheme(next);
    });
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    const icon = $('themeIcon');
    const txt = $('themeText');
    if (theme === 'dark') {
      if (icon) icon.textContent = '☀️';
      if (txt) txt.textContent = '浅色';
    } else {
      if (icon) icon.textContent = '🌙';
      if (txt) txt.textContent = '深色';
    }
  }

  /* Render Top KPI Cards */
  function renderKpis(pack) {
    $('tradingDayText').textContent = pack.trading_day || '—';
    $('asOfText').textContent = (pack.as_of || '—').replace('T', ' ');

    const guard = pack.part1_market_and_portfolio_guard || {};
    const l1 = guard.layer1_market || {};
    const l2 = guard.layer2_portfolio || {};

    const breadth = l1.breadth_ma20_pct;
    $('l1BreadthVal').textContent = breadth != null ? `${breadth}%` : '—%';
    $('l1BreadthBar').style.width = `${Math.min(100, Math.max(0, Number(breadth) || 0))}%`;
    $('l1Badge').textContent = l1.state_label || '正常守护';
    $('l1Badge').className = `badge ${l1.system_risk_on ? 'badge-rose' : 'badge-emerald'}`;
    $('l1Foot').textContent = `沪深300 > MA60：${l1.hs300_above_ma60 ? '✅ 是（多头）' : '⚠️ 否（结构震荡）'}`;

    const ret = l2.portfolio_return_pct;
    $('l2RetVal').textContent = ret != null ? `${ret >= 0 ? '+' : ''}${ret}%` : '—%';
    $('l2RetVal').className = `kpi-main ${Number(ret) >= 0 ? 'chg-up' : 'chg-down'}`;
    $('l2PeakSub').textContent = `历史峰值收益：${l2.peak_return_pct != null ? `+${l2.peak_return_pct}%` : '—'}`;
    $('l2OpenCount').textContent = `在持 ${guard.open_position_count ?? '—'} 笔`;
    const topWt = Number(l2.top_industry_weight_pct) || 0;
    $('l2SectorBar').style.width = `${Math.min(100, (topWt / 35) * 100)}%`;
    $('l2SectorBar').className = `progress-fill ${topWt >= 32 ? 'fill-amber' : 'fill-indigo'}`;
    $('l2Foot').textContent = `头号行业：${l2.top_industry || '—'}（${topWt}% / 红线 ≤35%）`;

    const board = pack.part1_top_scored_leaderboard || [];
    const passedList = board.filter((x) => x.pure_signal_passed || x.quant_passed);
    $('passedCountVal').textContent = String(passedList.length);
    $('totalScannedVal').textContent = String(board.length);

    const pillsWrap = $('topPassedPills');
    if (passedList.length) {
      pillsWrap.innerHTML = passedList
        .slice(0, 3)
        .map((p) => `<span class="mini-tag tag-good">${esc(p.code)} ${esc((p.name || '').slice(0, 6))} (${esc(p.buy_score)})</span>`)
        .join('');
    } else {
      pillsWrap.innerHTML = '<span class="mini-tag tag-warn">今日无≥65分达标标的 · 持币观望</span>';
    }
  }

  /* Render Part 2: Focus ETF Tabs + Deep Penetration + 8-Role Committee */
  function renderCommitteeSection(pack) {
    const targets = pack.committee_targets || [];
    const tabsEl = $('targetTabs');
    const container = $('committeeContainer');

    if (!targets.length) {
      tabsEl.innerHTML = '';
      container.innerHTML = '<div class="card empty-state">当期无穿透会诊焦点标的。</div>';
      return;
    }

    if (state.activeTargetIdx >= targets.length) state.activeTargetIdx = 0;

    tabsEl.innerHTML = targets
      .map((t, idx) => {
        const v = t.part2_eight_role_evidence_pack?.baseline_synergy_verdict || {};
        const dot = v.verdict_code === 'RESONANCE_PASS' ? '🟢' : v.verdict_code === 'DIVERGENCE_HALF' ? '🟡' : v.verdict_code === 'RISK_VETO' ? '🔴' : '⛔';
        return `<button type="button" role="tab" class="target-tab ${idx === state.activeTargetIdx ? 'active' : ''}" data-idx="${idx}">
          <span>${dot} 焦点 ${idx + 1}：${esc(t.etf_code)} ${esc(t.etf_name)}</span>
        </button>`;
      })
      .join('');

    tabsEl.querySelectorAll('.target-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.activeTargetIdx = Number(btn.dataset.idx) || 0;
        renderCommitteeSection(state.pack);
      });
    });

    const t = targets[state.activeTargetIdx];
    const q = t.part1_quant_verdict || {};
    const lt = t.bridge_lookthrough || {};
    const ltSum = lt.summary || {};
    const evPack = t.part2_eight_role_evidence_pack || {};
    const verdict = evPack.baseline_synergy_verdict || {};
    const leaders = evPack.core_leaders_evidence || [];
    const memos = t.part2_eight_role_memos || [];

    const vClass =
      verdict.verdict_code === 'RESONANCE_PASS'
        ? 'verdict-pass'
        : verdict.verdict_code === 'DIVERGENCE_HALF'
        ? 'verdict-half'
        : 'verdict-veto';

    const ratioPct = Math.round(Number(verdict.recommended_position_ratio || 0) * 100);

    // Feeder C extraction
    const fcRaw = t.off_exchange_feeder_c || {};
    const fc = fcRaw.best_feeder_c || fcRaw;
    const fcCode = fc?.feeder_code || fc?.code;
    const fcName = fc?.feeder_name || fc?.name;
    const fcScale = fc?.scale_yi;

    const feederHtml = fcCode
      ? `<div class="feeder-box">
          <div class="feeder-box-head">
            <span class="feeder-title">🏦 场外稳健联接 C 一分钟执行卡</span>
            <button type="button" class="ev-chip" onclick="copyText('${esc(fcCode)}', '场外联接C代码')">复制代码 ${esc(fcCode)}</button>
          </div>
          <div class="feeder-fund-name">${esc(fcCode)} · ${esc(fcName)}</div>
          <ul class="feeder-rules">
            <li>基金规模：<strong>${esc(fcScale ?? '≥1.0')} 亿元</strong>（严选 ≥1 亿非迷你稳健 C 类）</li>
            <li>费率铁律：<strong>持有满 7 自然日免 1.5% 惩罚赎回费</strong></li>
            <li>申购窗口：交易日 <strong>14:45–14:55</strong> 确认母 ETF 守住 MA20 (<code>${esc(q.ma20 ?? '—')}</code>) 再动手</li>
          </ul>
        </div>`
      : `<div class="feeder-box">
          <div class="feeder-box-head">
            <span class="feeder-title">🏦 场外联接 C 匹配状态</span>
          </div>
          <div class="feeder-fund-name">暂未匹配到 ≥1 亿稳健联接 C</div>
          <p class="kpi-sub" style="margin:0;">建议仅在场内按母 ETF (${esc(t.etf_code)}) 的 MA20 防守纪律跟踪观察，避开迷你场外联接清盘与大额申赎冲击成本。</p>
        </div>`;

    const leadersHtml = leaders.length
      ? `<div class="leaders-grid">
          ${leaders
            .map((ld) => {
              const ta = ld.technical_alignment || {};
              const maBadge =
                ta.below_ma20 === false
                  ? `<span class="badge badge-emerald">✅ 站上 MA20 (${esc(ta.ma20)})</span>`
                  : ta.below_ma20 === true
                  ? `<span class="badge badge-amber">⚠️ 跌破 MA20 (${esc(ta.ma20)})</span>`
                  : `<span class="badge badge-neutral">MA20: ${esc(ta.ma20 ?? '—')}</span>`;

              const chg = Number(ld.live_change_pct);
              const chgCls = Number.isFinite(chg) ? (chg >= 0 ? 'chg-up' : 'chg-down') : '';
              const chgTxt = Number.isFinite(chg) ? `${chg >= 0 ? '+' : ''}${chg}%` : '—';

              const fs = ld.latest_finance_summary || {};
              const metrics = fs.metrics || {};
              const metricItems = Object.entries(metrics)
                .slice(0, 3)
                .map(([k, v]) => `<span title="原始披露精确值: ${esc(v)}">${esc(k)} <strong>${fmtSmartCny(v)}</strong></span>`)
                .join(' · ');

              const rf = ld.recent_45d_signals?.risk_flags || [];
              const cat = ld.recent_45d_signals?.positive_catalysts || [];
              const eids = ld.evidence_ids || {};

              return `<article class="card leader-card">
                <div class="leader-top">
                  <div>
                    <div class="leader-name">${esc(ld.name)} <span class="leader-code mono">${esc(ld.symbol)}</span></div>
                    <div style="margin-top:6px;">${maBadge}</div>
                  </div>
                  <span class="weight-pill">权重 ${esc(ld.weight_pct)}%</span>
                </div>

                <div class="leader-metrics">
                  <div class="lm-item">
                    <span>最新价 / 今日</span>
                    <strong class="${chgCls}">${esc(ld.live_price ?? '—')} (${chgTxt})</strong>
                  </div>
                  <div class="lm-item">
                    <span>PE (TTM)</span>
                    <strong class="${Number(ld.pe_ttm) < 0 ? 'chg-down' : ''}">${esc(ld.pe_ttm ?? '—')}</strong>
                  </div>
                  <div class="lm-item">
                    <span>市净率 PB</span>
                    <strong>${esc(ld.pb ?? '—')}</strong>
                  </div>
                </div>

                <div class="leader-finance">
                  <div style="font-weight:700;margin-bottom:3px;">📑 最新财报期：<code>${esc(fs.latest_period || '最新披露期')}</code></div>
                  <div>${metricItems || '已绑定原始财务报表证据（悬停或复制下方 SHA256 核验）'}</div>
                </div>

                <div class="leader-events">
                  <span class="mini-tag ${rf.length ? 'tag-warn' : 'tag-good'}">近45日风险公告：${rf.length} 条</span>
                  <span class="mini-tag tag-info">正向催化公告：${cat.length} 条</span>
                  ${rf.map((r) => `<div style="width:100%;color:var(--amber);font-size:0.75rem;">⚠️ [${esc(r.date)}] ${esc(r.title)}</div>`).join('')}
                </div>

                <div class="evidence-bar">
                  <span class="kpi-sub">SHA256 证据：</span>
                  ${eids.history ? `<button type="button" class="ev-chip mono" onclick="copyText('${esc(eids.history)}', '日线证据SHA256')" title="点击复制完整64位SHA256">日线 ${esc(eids.history.slice(0, 8))}…</button>` : ''}
                  ${eids.finance ? `<button type="button" class="ev-chip mono" onclick="copyText('${esc(eids.finance)}', '财务证据SHA256')" title="点击复制完整64位SHA256">财务 ${esc(eids.finance.slice(0, 8))}…</button>` : ''}
                  ${(eids.events_cleaned || eids.events_raw) ? `<button type="button" class="ev-chip mono" onclick="copyText('${esc(eids.events_cleaned || eids.events_raw)}', '公告证据SHA256')" title="点击复制完整64位SHA256">公告 ${esc((eids.events_cleaned || eids.events_raw).slice(0, 8))}…</button>` : ''}
                </div>
              </article>`;
            })
            .join('')}
        </div>`
      : '<div class="card empty-state">未提取到沪深 A 股重仓股记录。</div>';

    const rolesHtml = `<div class="roles-grid">
      ${memos
        .map((m) => {
          const isWide = m.id === 'dsh-teacher' || m.id === 'leader';
          return `<article class="card role-card ${isWide ? 'role-card-wide' : ''}" data-accent="${esc(m.accent)}">
            <div class="role-head">
              <div class="role-name-wrap">
                <span class="role-name">${esc(m.name)}</span>
                <span class="role-id mono">${esc(m.id)}</span>
              </div>
              <span class="badge badge-neutral">${esc(m.badge)}${m.llm_enhanced ? ' · LLM增强' : ''}</span>
            </div>
            <p class="role-memo">${formatInlineMd(m.memo)}</p>
          </article>`;
        })
        .join('')}
    </div>`;

    container.innerHTML = `
      <div class="card verdict-banner ${vClass}">
        <div>
          <div class="verdict-top-row">
            <span class="badge badge-blue">${esc(t.industry_group)}</span>
            <span class="badge badge-neutral">${esc(t.selection_reason)}</span>
            <span class="badge ${ratioPct === 100 ? 'badge-emerald' : ratioPct === 50 ? 'badge-amber' : 'badge-rose'}">建议标准槽位系数：${ratioPct}%</span>
          </div>
          <h3 class="etf-hero-name">${esc(t.etf_code)} · ${esc(t.etf_name)}</h3>
          <div class="verdict-headline">${esc(verdict.verdict_label)}</div>
          <p class="verdict-rationale">${esc(verdict.rationale)}</p>
          <div class="stop-strip">
            <span>🛡️ <strong>硬止损生命线：MA20 = ${esc(q.ma20 ?? '—')}</strong>（连续 2 日收盘跌破且 MA20 5日斜率转负无条件退出）</span>
            <span>🎯 <strong>主动锁利：</strong>单笔浮盈 <strong>+12%</strong> 自动阶梯止盈卖半</span>
          </div>
        </div>
        ${feederHtml}
      </div>

      <div class="sub-heading-row">
        <h3 class="sub-heading">🔗 Bridge · 前三大核心权重龙头穿透取证（季报基准：${esc(lt.report_date || '最新季报')} · 前三大合计权重 ${esc(ltSum.top3_weight_pct ?? '—')}% / 前十大 ${esc(ltSum.top10_weight_pct ?? '—')}%）</h3>
      </div>
      ${leadersHtml}

      <div class="sub-heading-row">
        <h3 class="sub-heading">🧠 Part 2 · 八角色投研子智能体交叉核验纪要</h3>
      </div>
      ${rolesHtml}
    `;
  }

  /* Render Part 1: 40-Sector Quant Funnel Leaderboard */
  function renderLeaderboard(pack) {
    const rows = pack.part1_top_scored_leaderboard || [];
    const tbody = $('leaderboardBody');
    const q = state.searchQuery.trim().toLowerCase();

    const filtered = rows.filter((r) => {
      if (state.quadFilter === 'passed' && !(r.pure_signal_passed || r.quant_passed)) return false;
      if (state.quadFilter !== 'all' && state.quadFilter !== 'passed' && r.rrg_quad !== state.quadFilter) return false;
      if (q) {
        const hay = `${r.code || ''} ${r.name || ''} ${r.group || ''} ${r.super_sector || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (!filtered.length) {
      tbody.innerHTML = '<tr><td colspan="11" class="empty-cell">无匹配筛选条件的行业 ETF</td></tr>';
      return;
    }

    tbody.innerHTML = filtered
      .map((r, idx) => {
        const chg = Number(r.today_change_pct);
        const chgHtml = Number.isFinite(chg)
          ? `<span class="${chg >= 0 ? 'chg-up' : 'chg-down'}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%</span>`
          : '—';

        const quadCls =
          r.rrg_quad === '领涨期'
            ? 'badge-emerald'
            : r.rrg_quad === '改善期'
            ? 'badge-blue'
            : r.rrg_quad === '衰减期'
            ? 'badge-amber'
            : 'badge-rose';

        const pePct = r.valuation?.pe_pct;
        const peCls = pePct != null && Number(pePct) >= 80 ? 'chg-up' : '';
        const crowd = r.crowd_pct;
        const crowdCls = crowd != null && Number(crowd) >= 75 ? 'color:var(--amber);font-weight:700;' : '';

        const grade = r.buy_grade || 'C';
        const scoreHtml =
          r.buy_score != null
            ? `<span class="score-pill grade-${esc(grade)}">${esc(r.buy_score)} (${esc(grade)})</span>`
            : `<span class="badge badge-neutral">未入初筛</span>`;

        let gateHtml = '';
        if (r.quant_passed) {
          gateHtml = '<span class="badge badge-emerald">✅ 量化正式过线</span>';
        } else if (r.pure_signal_passed) {
          gateHtml = `<span class="badge badge-blue" title="${esc(r.block_reason)}">✅ 单标的过线 (模拟舱满额)</span>`;
        } else {
          gateHtml = `<span class="kpi-sub">⛔ ${esc(r.pure_block_reason || r.block_reason || '未过门禁')}</span>`;
        }

        return `<tr>
          <td class="mono">${idx + 1}</td>
          <td><strong>${esc(r.name)}</strong> <span class="kpi-sub mono">${esc(r.code)}</span></td>
          <td>${esc(r.group)}</td>
          <td class="num mono">${esc(r.price ?? '—')} (${chgHtml})</td>
          <td class="num mono">${esc(r.ma20 ?? '—')}</td>
          <td class="num mono"><strong>${fmtNum(r.tech4d_score, 1)}</strong></td>
          <td><span class="badge ${quadCls}">${esc(r.rrg_quad || '—')}</span></td>
          <td class="num mono" style="${crowdCls}">${crowd != null ? `${crowd}%` : '—'}</td>
          <td class="num mono ${peCls}">${pePct != null ? `${pePct}%` : '—'}</td>
          <td class="num">${scoreHtml}</td>
          <td>${gateHtml}</td>
        </tr>`;
      })
      .join('');
  }

  /* Render 7-Year Backtest Comparison */
  function renderBacktest(bt) {
    const grid = $('backtestGrid');
    if (!bt || !grid) return;

    const cols = [
      {
        title: 'S0 · 原始单均线 MA60 基线',
        tag: '传统基准',
        data: bt.S0_original_single_ma60_baseline || {},
        highlight: false,
      },
      {
        title: 'v1 · 固定20日四份阶梯滚仓',
        tag: '无主动止损',
        data: bt.v1_fixed_20d_hold_4tranche_mean || {},
        highlight: false,
      },
      {
        title: 'v4.3 · MA20斜率主动截断',
        tag: '趋势止损',
        data: bt.v43_ma20_slope_stop_only_4tranche_mean || {},
        highlight: false,
      },
      {
        title: 'v4.3 完整版 · MA20止损 + 12%半仓锁利',
        tag: '当前实装引擎',
        data: bt.v43_full_active_defense_ma20_stop_plus_12pct_half_lock_4tranche_mean || {},
        highlight: true,
      },
    ];

    grid.innerHTML = cols
      .map((c) => {
        const d = c.data;
        const cum = Number(d.cum_return_pct) || 0;
        const mdd = Math.abs(Number(d.mdd_pct) || 0);
        return `<div class="bt-col ${c.highlight ? 'bt-highlight' : ''}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <span class="badge ${c.highlight ? 'badge-emerald' : 'badge-neutral'}">${esc(c.tag)}</span>
            <span class="mono" style="font-size:0.78rem;font-weight:700;">夏普 ${esc(d.sharpe ?? '—')}</span>
          </div>
          <div class="bt-title">${esc(c.title)}</div>

          <div class="bt-stat-row"><span>七年累计收益</span><strong class="chg-up">+${esc(d.cum_return_pct)}%</strong></div>
          <div class="bt-bar-wrap"><div class="progress-fill fill-emerald" style="width:${Math.min(100, (cum / 125) * 100)}%"></div></div>

          <div class="bt-stat-row"><span>年化复合 (CAGR)</span><strong>+${esc(d.cagr_pct)}%</strong></div>
          <div class="bt-stat-row"><span>最大回撤 (MDD)</span><strong class="chg-down">${esc(d.mdd_pct)}%</strong></div>
          <div class="bt-bar-wrap"><div class="progress-fill fill-rose" style="width:${Math.min(100, (mdd / 40) * 100)}%"></div></div>

          ${d['2025_mean'] ? `<div class="bt-stat-row"><span>2025 均值 (夏普)</span><span>+${esc(d['2025_mean'].ret_pct)}% (${esc(d['2025_mean'].sharpe)})</span></div>` : ''}
          ${d['2026_mean'] ? `<div class="bt-stat-row"><span>2026 样本外均值</span><span>+${esc(d['2026_mean'].ret_pct)}% (${esc(d['2026_mean'].sharpe)})</span></div>` : ''}
        </div>`;
      })
      .join('');
  }

  async function loadSnapshotByFile(fileUrl) {
    const resp = await fetch(`${fileUrl}?t=${Date.now()}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    state.pack = await resp.json();
    state.activeTargetIdx = 0;
    renderKpis(state.pack);
    renderCommitteeSection(state.pack);
    renderLeaderboard(state.pack);
  }

  async function boot() {
    initTheme();
    setupRepoLinks();

    // Wire search & filter pills
    $('searchInput')?.addEventListener('input', (e) => {
      state.searchQuery = e.target.value || '';
      if (state.pack) renderLeaderboard(state.pack);
    });

    $('quadFilterPills')?.querySelectorAll('.pill-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        $('quadFilterPills').querySelectorAll('.pill-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        state.quadFilter = btn.dataset.filter || 'all';
        if (state.pack) renderLeaderboard(state.pack);
      });
    });

    // Load backtest & snapshot index in parallel
    try {
      const [idxResp, btResp] = await Promise.all([
        fetch(`./data/index.json?t=${Date.now()}`),
        fetch(`./data/backtest_7yr.json?t=${Date.now()}`),
      ]);

      if (btResp.ok) {
        state.backtest = await btResp.json();
        renderBacktest(state.backtest);
      }

      const sel = $('snapshotSelect');
      if (idxResp.ok) {
        state.index = await idxResp.json();
        const snaps = state.index.snapshots || [];
        if (snaps.length) {
          sel.innerHTML = snaps
            .map((s, i) => {
              const firstT = (s.targets || [])[0];
              const tag = firstT ? ` · ${firstT.etf_name || firstT.etf_code}` : '';
              return `<option value="${esc(s.file)}" ${i === 0 ? 'selected' : ''}>${esc(s.id)}${esc(tag)}</option>`;
            })
            .join('');
          sel.addEventListener('change', () => loadSnapshotByFile(`./${sel.value}`));
          await loadSnapshotByFile(`./${snaps[0].file}`);
          return;
        }
      }
      await loadSnapshotByFile('./data/latest.json');
    } catch (err) {
      $('committeeContainer').innerHTML = `<div class="card empty-state">加载看板数据失败：${esc(err.message)}。请先运行 <code>python3 short_etf_agent.py</code> 生成数据。</div>`;
    }
  }

  document.addEventListener('DOMContentLoaded', boot);
})();
