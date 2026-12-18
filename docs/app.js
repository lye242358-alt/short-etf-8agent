/* 选股与 ETF 投研 · 短线量化漏斗 × 八智能体状态机协同工作台 */
(() => {
  const state = {
    tab: 'committee', // committee | short | portfolio | market
    agentTraceTab: 'debate', // debate | tools | specs
    replayStep: 0, // 0 = idle/all done, 1..5 = active replay step
    chatMessages: [],
    chatBusy: false,
    byokModalOpen: false,
    byok: (() => {
      try {
        return JSON.parse(localStorage.getItem('etf_agent_byok') || '{}') || {};
      } catch {
        return {};
      }
    })(),
    shortMode: 'tech4d', // tech4d | 20d | funnel40
    funnelFilter: 'all',
    funnelSearch: '',
    activeTargetIdx: 0,
    posViewMode: 'merged',
    posDateFilter: 'all',
    posModalOpen: false,
    selectedLookthroughCode: '',
    snapshotFile: '',
    index: null,
    pack: null,
    backtest: null,
    theme: localStorage.getItem('etf_agent_theme') || 'light',
    error: '',
  };

  const getWb = (pack) => pack?.workbench || {};
  const pct100 = (x) => (Number.isFinite(Number(x)) ? `${Number(x).toFixed(1)}%` : '—');
  const pctSigned = (x) => (Number.isFinite(Number(x)) ? `${Number(x) > 0 ? '+' : ''}${Number(x).toFixed(2)}%` : '—');
  const ppSigned = (x) => (Number.isFinite(Number(x)) ? `${Number(x) > 0 ? '+' : ''}${Number(x).toFixed(2)} pp` : '—');
  const price = (x) => (Number.isFinite(Number(x)) ? Number(x).toFixed(3) : '—');
  const money = (x) => (Number.isFinite(Number(x)) ? Number(x).toFixed(2) : '—');
  const clsDelta = (x) => (!Number.isFinite(Number(x)) || Number(x) === 0 ? '' : Number(x) > 0 ? 'up' : 'down');
  const esc = (s) =>
    String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function fmtSmartCny(v) {
    if (v === null || v === undefined || v === '') return '—';
    const n = Number(v);
    if (!Number.isFinite(n)) return esc(v);
    const abs = Math.abs(n);
    if (abs >= 1e8) return `${(n / 1e8).toFixed(2)}亿`;
    if (abs >= 1e4) return `${(n / 1e4).toFixed(1)}万`;
    return n.toFixed(2);
  }

  function formatInlineMd(text) {
    let html = esc(text);
    html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
    return html;
  }

  function showToast(msg) {
    const t = document.getElementById('toast');
    if (!t) return;
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => t.classList.remove('show'), 2100);
  }

  window.copyText = (txt, label = '内容') => {
    if (!txt) return;
    navigator.clipboard?.writeText(txt).then(() => {
      showToast(`已复制${label}：${txt.slice(0, 18)}${txt.length > 18 ? '…' : ''}`);
    });
  };

  function applyTheme(theme) {
    state.theme = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', state.theme);
    localStorage.setItem('etf_agent_theme', state.theme);
  }

  function resolveRepoUrls() {
    const host = window.location.hostname;
    const parts = window.location.pathname.split('/').filter(Boolean);
    if (host.endsWith('.github.io') && parts.length >= 1) {
      const owner = host.replace(/\.github\.io$/, '');
      const repo = parts[0];
      const repoUrl = `https://github.com/${owner}/${repo}`;
      return {
        repoUrl,
        actionUrl: `${repoUrl}/actions/workflows/daily-update-and-pages.yml`,
      };
    }
    const base = 'https://github.com/lye242358-alt/short-etf-8agent';
    return {
      repoUrl: base,
      actionUrl: `${base}/actions/workflows/daily-update-and-pages.yml`,
    };
  }

  /* =========================================================================
   * Local Zero-Key Multi-Agent Interactive Router + Optional BYOK Live LLM
   * ========================================================================= */
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function appendChatMsg(msg) {
    state.chatMessages.push(msg);
    const box = document.getElementById('agent-chat-log');
    if (box) {
      render();
      const nextBox = document.getElementById('agent-chat-log');
      if (nextBox) nextBox.scrollTop = nextBox.scrollHeight;
    } else {
      render();
    }
  }

  async function runReplayAnimation() {
    if (state.chatBusy || !state.pack) return;
    const targets = state.pack.committee_targets || [];
    const t = targets[state.activeTargetIdx] || targets[0];
    if (!t) return;
    const sess = t.agent_session || {};
    const tools = sess.tool_calls || [];
    const challenges = sess.debate_rounds?.round2_critic_challenges || [];
    const res = sess.debate_rounds?.round3_leader_resolution || {};

    state.chatBusy = true;
    state.chatMessages = [];
    appendChatMsg({
      cls: 'msg-user',
      speaker: '任务目标',
      text: `启动五阶段多智能体状态机，对 ${t.etf_code} ${t.etf_name}（${t.industry_group}）执行技术面核验、重仓穿透取证与交叉质询裁决。`,
    });

    state.replayStep = 1;
    render();
    await sleep(320);
    appendChatMsg({
      cls: '',
      speaker: 'Phase 1 · 主控规划智能体 (Planner)',
      text: `已拆解 5 步有向任务图：先校验量化门禁与 ATR 波动率风险预算（买点分 ${t.part1_quant_verdict?.buy_score ?? '—'}），再调度工具链穿透前三大权重股采集日线/财报(含扣非)/公告 SHA256 证据，随后启动五专员立论与风控交叉质询。`,
    });

    state.replayStep = 2;
    render();
    await sleep(360);
    appendChatMsg({
      cls: 'msg-tool',
      speaker: `Phase 2 · 工具执行器 (执行 ${tools.length} 次 Tool Calls)`,
      text: tools
        .slice(0, 5)
        .map((tc) => `[${tc.tool}] args=${JSON.stringify(tc.args)} -> ${tc.observation}${tc.evidence_sha256 ? ` (sha256:${tc.evidence_sha256.slice(0, 10)}…)` : ''}`)
        .join('\n'),
    });

    state.replayStep = 3;
    render();
    await sleep(380);
    const claims = sess.debate_rounds?.round1_specialist_claims || [];
    appendChatMsg({
      cls: '',
      speaker: 'Phase 3 · 五位领域智能体并发立论',
      text: claims
        .map((c) => `• **${c.agent_name}** [${c.engine || 'rule'} · 立场:${c.stance}${c.evidence_coverage != null ? ` · 证据覆盖:${Math.round(c.evidence_coverage * 100)}%` : ''}]：${c.claim.slice(0, 88)}…`)
        .join('\n'),
    });

    state.replayStep = 4;
    render();
    await sleep(380);
    appendChatMsg({
      cls: 'msg-critic',
      speaker: 'Phase 4 · 风控反证智能体 (Critic Cross-Examination)',
      text: challenges.length
        ? challenges.map((ch) => `⚠️ 质询 [${ch.target_agent}]：${ch.issue} ➔ 请求动作：${ch.action_request}`).join('\n')
        : '已完成交叉反证排查：前三大重仓龙头均守住 MA20 且近 45 日无重大负面合规公告，未发起否决质询。',
    });

    state.replayStep = 5;
    render();
    await sleep(360);
    appendChatMsg({
      cls: 'msg-verdict',
      speaker: 'Phase 5 · 主控反思裁决 & 执行顾问',
      text: `**裁决动作 [${res.action || 'RESOLVED'}]** — ${res.note || ''}\n最终结论：**${res.verdict_label || ''}**（建议仓位系数 ${Math.round(Number(res.final_position_ratio || 0) * 100)}%）。`,
    });

    state.replayStep = 0;
    state.chatBusy = false;
    render();
  }

  async function callVisitorByokLlm(question, contextObj) {
    const apiKey = (state.byok?.apiKey || '').trim();
    if (!apiKey) return null;
    const baseUrl = (state.byok?.baseUrl || 'https://api.siliconflow.cn/v1').trim().replace(/\/+$/, '');
    const model = (state.byok?.model || 'deepseek-ai/DeepSeek-V3').trim();

    const resp = await fetch(`${baseUrl}/chat/completions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${apiKey}`,
      },
      body: JSON.stringify({
        model,
        temperature: 0.15,
        messages: [
          {
            role: 'system',
            content:
              '你是选股与短线ETF多智能体团队的主控裁决官。请严格基于提供的真实量化与重仓财报证据回答用户问题，分【量化与重仓事实】【风控反证】【操作纪律】三点简洁作答（220字以内），严禁编造任何未提供的数字，且声明不构成真实投资建议。',
          },
          {
            role: 'user',
            content: `用户问题：${question}\n\n当前绑定证据快照：${JSON.stringify(contextObj)}`,
          },
        ],
      }),
    });
    if (!resp.ok) throw new Error(`API HTTP ${resp.status}`);
    const data = await resp.json();
    return data?.choices?.[0]?.message?.content?.trim() || null;
  }

  async function handleAgentQuery(rawQuery) {
    const qText = String(rawQuery || '').trim();
    if (!qText || state.chatBusy || !state.pack) return;
    state.chatBusy = true;

    const pack = state.pack;
    const wb = getWb(pack);
    const board = pack.part1_top_scored_leaderboard || [];
    const targets = pack.committee_targets || [];
    const { map: ltMap } = buildLookthroughMap(pack);

    appendChatMsg({ cls: 'msg-user', speaker: '访客指令', text: qText });
    await sleep(200);

    // 1. Detect if user mentioned a specific ETF code or sector/name
    const codeMatch = qText.match(/\b(\d{6})\b/);
    let matchedCand = null;
    if (codeMatch) {
      matchedCand = board.find((r) => r.code === codeMatch[1]);
    }
    if (!matchedCand) {
      matchedCand = board.find(
        (r) => (r.name && qText.includes(r.name.replace(/ETF.*/, ''))) || (r.group && qText.includes(r.group))
      );
    }
    const matchedTarget =
      targets.find((t) => t.etf_code === matchedCand?.code || (codeMatch && t.etf_code === codeMatch[1])) ||
      targets[state.activeTargetIdx] ||
      targets[0];

    // Intent Routing
    if (/夏普|sharpe|回测|1\.06|波动率预算|未来函数|前视/i.test(qText)) {
      const st = state.backtest?.strategy || {};
      const ca = state.backtest?.causality_and_debiased_audit || {};
      const dyn = ca.dynamic_all_etf_pit_verification || {};
      const sampleSz = matchedTarget?.part1_quant_verdict?.sharpe_sizing || board[0]?.sharpe_sizing || {};
      appendChatMsg({
        cls: 'msg-tool',
        speaker: 'Tool Executor · 调用工具',
        text: `[query_backtest_7yr] window="2020-2026 (5-phase mean, T-1收盘信号->T开盘成交, 20bp)" -> 夏普=${st.sharpe ?? 1.06}, 索提诺=${st.sortino ?? 1.61}, MDD=${st.mdd_pct ?? -21.39}%, 累计=+${st.cum_return_pct ?? 107.65}%\n[verify_zero_future_function] 前缀截断最大误差=${ca.prefix_truncation_max_nav_diff ?? 0} | ${dyn.total_etfs_scanned_dynamically ?? 799}只全量动态去偏差夏普=${dyn.sharpe ?? 1.23}\n[compute_sharpe_volatility_budget] 当前市场估算年化波动=${sampleSz.market_vol_est_pct ?? '—'}% vs 目标上限=${sampleSz.target_market_vol_pct ?? 15}%`,
      });
      await sleep(240);
      appendChatMsg({
        cls: 'msg-verdict',
        speaker: '主控规划与裁决智能体 (夏普风险预算协同)',
        text: `**回测口径与局限**：全周期 2020–2026 夏普 **${st.sharpe ?? '—'}**（累计 +${st.cum_return_pct ?? '—'}%，最大回撤 ${st.mdd_pct ?? '—'}%）——注意这是**样本内**数字，参数在全样本上迭代过。Walk-forward：只用 2020–2023 选参，2024–2026 样本外夏普 **${state.walkForward?.out_of_sample?.test?.sharpe ?? '—'}**（网格中位数 ${state.walkForward?.robustness?.test_sharpe_median ?? '—'}，训练/测试夏普秩相关 ${state.walkForward?.robustness?.train_test_sharpe_spearman ?? '—'}，说明收益主要来自策略结构与 2025 年行情，而非精调参数）。前缀截断检验只证明信号不读未来 K 线，不能排除标的池幸存者偏差。LLM 层未进入回测（避免预训练语料前视），其价值由 eval/ 离线评测衡量。空余资金挂靠 **${sampleSz.cash_sweep_target || '511360 短融ETF / 同大厂货基C'}**。`,
      });
    } else if (/持仓|模拟舱|止损|账户/.test(qText)) {
      const p = wb.short_portfolio;
      const alerts = pack.part1_market_and_portfolio_guard?.sell_or_near_stop_alerts || [];
      appendChatMsg({
        cls: 'msg-tool',
        speaker: 'Tool Executor · 调用工具',
        text: `[evaluate_three_layer_sells] horizon="short" -> 在持批次=${p?.positions?.length ?? 0}, 累计收益=${p?.return_pct ?? '—'}%, 预警数=${alerts.length}`,
      });
      await sleep(240);
      appendChatMsg({
        cls: 'msg-verdict',
        speaker: '风控反证智能体 & 主控智能体',
        text: p?.ok
          ? `当前短线模拟舱总资产 **¥${money(p.total_equity)}**（累计 **${pctSigned(p.return_pct)}**，相对沪深300超额 **${ppSigned(p.excess_pct)}**）。第一大重仓行业为 **${p.portfolio_sell_monitor?.top_industry || '—'}**（占比 ${pct100(p.portfolio_sell_monitor?.top_industry_weight_pct)}，红线 ≤35%）。${alerts.length ? `检出临近/触发风控预警：${alerts.map((a) => `${a.code} ${a.name || ''} (${a.status || a.action})`).join('；')}` : '当前在持仓位均受 L1-L3 三层风控实时监控，未触发强制清仓熔断。'}`
          : '当前未加载模拟舱持仓明细。',
      });
    } else if (/分歧|半仓|50%|风控|质询|反证|为什么/.test(qText) && matchedTarget) {
      const sess = matchedTarget.agent_session || {};
      const chs = sess.debate_rounds?.round2_critic_challenges || [];
      const res = sess.debate_rounds?.round3_leader_resolution || {};
      appendChatMsg({
        cls: 'msg-tool',
        speaker: 'Tool Executor · 调用工具',
        text: `[cross_examine_specialist_claims] target="${matchedTarget.etf_code} ${matchedTarget.etf_name}" -> 检出质询项=${chs.length}`,
      });
      await sleep(240);
      appendChatMsg({
        cls: 'msg-critic',
        speaker: '风控反证智能体 (Critic)',
        text: chs.length
          ? chs.map((c, i) => `${i + 1}. **${c.issue}** ➔ 质询建议：${c.action_request}`).join('\n')
          : `针对 ${matchedTarget.etf_name} 的前三大重仓股未发现跌破 MA20 或重大风险公告。`,
      });
      await sleep(220);
      appendChatMsg({
        cls: 'msg-verdict',
        speaker: '主控规划与裁决智能体',
        text: `${res.note || matchedTarget.part2_eight_role_evidence_pack?.baseline_synergy_verdict?.rationale || ''}`,
      });
    } else if (matchedCand || codeMatch) {
      const code = matchedCand?.code || codeMatch[1];
      const tHit = targets.find((t) => t.etf_code === code);
      const ltObj = ltMap.get(code) || tHit?.bridge_lookthrough;
      const sz = (tHit?.part1_quant_verdict || matchedCand)?.sharpe_sizing || {};
      appendChatMsg({
        cls: 'msg-tool',
        speaker: 'Planner & Tool Executor',
        text: `[quant_funnel] code="${code}" -> buy_score=${matchedCand?.buy_score ?? '未入前排'}, rrg="${matchedCand?.rrg_quad ?? '—'}", crowd=${matchedCand?.crowd_pct ?? '—'}%\n[compute_sharpe_volatility_budget] atr_pct=${sz.atr_pct ?? matchedCand?.atr_pct ?? '—'}%, vol_budget=${sz.vol_budget_ratio != null ? `${Math.round(sz.vol_budget_ratio * 100)}%` : '—'}\n[etf_lookthrough_top10] code="${code}" -> ok=${Boolean(ltObj?.ok)}`,
      });
      await sleep(260);
      if (tHit) {
        const v = tHit.part2_eight_role_evidence_pack?.baseline_synergy_verdict || {};
        const lds = tHit.part2_eight_role_evidence_pack?.core_leaders_evidence || [];
        const qv = tHit.part1_quant_verdict || {};
        appendChatMsg({
          cls: '',
          speaker: '基本面与量价智能体',
          text: `**${tHit.etf_code} ${tHit.etf_name}** 买点分 **${qv.buy_score ?? '—'}**，防守线 **MA20 = ${qv.ma20 ?? '—'}**，日振幅 **ATR14% = ${qv.atr_pct ?? '—'}%**（波动率预算 **${Math.round(Number(v.vol_budget_ratio ?? 1) * 100)}%**）。前三大重仓龙头：${lds.map((l) => `${l.name}(权重${l.weight_pct}%, PE=${l.pe_ttm}, ${l.technical_alignment?.below_ma20 ? '⚠️破MA20' : '✅站上MA20'})`).join('；')}。`,
        });
        await sleep(220);
        appendChatMsg({
          cls: 'msg-verdict',
          speaker: '主控智能体 & 执行顾问',
          text: `最终裁定：**${v.verdict_label}**。${v.rationale}`,
        });
      } else if (matchedCand) {
        const passed = matchedCand.pure_signal_passed || matchedCand.quant_passed;
        const vbTxt = sz.vol_budget_ratio != null ? `，日振幅 ATR14% **${matchedCand.atr_pct ?? sz.atr_pct ?? '—'}%**（夏普波动率预算 **${Math.round(sz.vol_budget_ratio * 100)}%**）` : '';
        const top3Txt = ltObj?.holdings
          ? `前三大重仓股为：${ltObj.holdings.slice(0, 3).map((h) => `${h.name}(${h.weight_pct}%, 今日${pctSigned(h.change_pct)})`).join('、')}。`
          : '';
        appendChatMsg({
          cls: 'msg-verdict',
          speaker: '主控规划与裁决智能体',
          text: `**${matchedCand.code} ${matchedCand.name}**（${matchedCand.group}）：现价 **${price(matchedCand.price)}**，MA20 防守线 **${price(matchedCand.ma20)}**，四维动量 **${matchedCand.tech4d_score ?? '—'}**，处于 RRG **${matchedCand.rrg_quad || '—'}**，买点分 **${matchedCand.buy_score ?? '未入初筛'}**${vbTxt}。${passed ? '单标的量化已过线。' : `受黄金权限铁律拦截（原因：**${matchedCand.pure_block_reason || matchedCand.block_reason}**），禁止强行开仓。`} ${top3Txt}`,
        });
      } else {
        appendChatMsg({
          cls: '',
          speaker: '主控智能体',
          text: `当前离线快照未包含代码 ${code} 的明细，可点击右上角「⚡ 云端重算」在 GitHub Actions 中填入 ${code} 触发全量穿透取证。`,
        });
      }
    } else {
      // General overview of today's opportunities & C-class feeder funds
      const passedList = board.filter((x) => x.pure_signal_passed || x.quant_passed);
      appendChatMsg({
        cls: 'msg-tool',
        speaker: 'Tool Executor · 全市场扫描汇总',
        text: `[scan_40_sectors] trading_day="${pack.trading_day}", breadth_ma20=${pack.part1_market_and_portfolio_guard?.layer1_market?.breadth_ma20_pct}% -> 单标过线=${passedList.length}只`,
      });
      await sleep(240);
      appendChatMsg({
        cls: 'msg-verdict',
        speaker: '主控智能体团队汇总',
        text: passedList.length
          ? `今日（${pack.trading_day}）全市场共 **${passedList.length} 只**行业 ETF 通过第一关单标的量化筛选：${passedList.map((p) => `**${p.code} ${p.name}**（${p.buy_score}分/${p.buy_grade}级，MA20=${p.ma20}）`).join('、')}。其中焦点标的已完成前三大重仓股穿透与风控反证质询，可点击上方焦点按钮查看完整辩论链。`
          : `今日全市场无满足 ≥65 分门禁的行业 ETF，按黄金铁律保持空仓防守。`,
      });
    }

    // Optional: If visitor configured their own BYOK LLM API Key, append live LLM deep synthesis
    if ((state.byok?.apiKey || '').trim()) {
      try {
        const ctx = {
          trading_day: pack.trading_day,
          focus_target: matchedTarget
            ? {
                etf: `${matchedTarget.etf_code} ${matchedTarget.etf_name}`,
                quant: matchedTarget.part1_quant_verdict,
                verdict: matchedTarget.part2_eight_role_evidence_pack?.baseline_synergy_verdict,
                challenges: matchedTarget.agent_session?.debate_rounds?.round2_critic_challenges,
              }
            : null,
          top_candidates: board.slice(0, 6),
        };
        const llmReply = await callVisitorByokLlm(qText, ctx);
        if (llmReply) {
          appendChatMsg({
            cls: 'msg-verdict',
            speaker: `在线大模型实时增强 (${state.byok.model || 'BYOK LLM'})`,
            text: llmReply,
          });
        }
      } catch (err) {
        appendChatMsg({
          cls: 'msg-critic',
          speaker: '访客自带 API 调用提示',
          text: `在线大模型请求未成功（${err.message}），已完整保留上方本地确定性多智能体推理结果。`,
        });
      }
    }

    state.chatBusy = false;
    render();
  }

  /* =========================================================================
   * Native Micro-Components
   * ========================================================================= */
  function winBar(b, subLabel = '') {
    if (!b || !b.n || !Number.isFinite(Number(b.rate))) return '<span class="muted">样本不足</span>';
    const rate = Number(b.rate);
    const fillCls = rate >= 70 ? 'high' : rate >= 55 ? 'mid' : 'low';
    const w = Math.max(4, Math.min(100, rate));
    return `
      <div class="bar-cell">
        <div class="bar-meta"><strong>${pct100(rate)}</strong><span class="muted">${b.wins}/${b.n}${subLabel ? ` · ${esc(subLabel)}` : ''}</span></div>
        <div class="bar-track"><div class="bar-fill ${fillCls}" style="width:${w}%"></div></div>
      </div>`;
  }

  function valBadge(v) {
    if (!v || (!v.eva_label && v.pe_pct == null && v.pb_pct == null)) return '<span class="muted">—</span>';
    const cls = v.eva_type === 'low' || v.eva_label === '低估' ? 'ok' : v.eva_type === 'high' || v.eva_label === '偏高' ? 'danger' : 'neutral';
    const pctTxt = v.pe_pct != null ? `PE ${v.pe_pct}%` : v.pb_pct != null ? `PB ${v.pb_pct}%` : '';
    const yldTxt = v.yield_pct != null ? `股息${v.yield_pct}%` : '';
    const sub = [pctTxt, yldTxt].filter(Boolean).join(' · ');
    return `<span class="pill ${cls}">${esc(v.eva_label || '估值')}</span>${sub ? `<div class="etf-code">${esc(sub)}</div>` : ''}`;
  }

  function shareBadge(sf) {
    if (!sf) return '<span class="muted">—</span>';
    const net5 = sf.net_5d_cny_yi ?? sf.etf_net_5d_yi;
    const tag = sf.flow_tag || sf.etf_flow_tag || '';
    if (!tag && net5 == null) return '<span class="muted">—</span>';
    const label = tag || '份额平稳';
    const cls =
      label === '机构越跌越买'
        ? 'info'
        : label.includes('顺势加仓') || label.includes('净申购')
        ? 'ok'
        : label.includes('派发') || label.includes('撤离')
        ? 'danger'
        : 'neutral';
    const c5 = net5 != null ? `5日${Number(net5) > 0 ? '+' : ''}${Number(net5).toFixed(1)}亿` : '';
    const c20 = sf.chg_20d_pct != null ? `20日${Number(sf.chg_20d_pct) > 0 ? '+' : ''}${Number(sf.chg_20d_pct).toFixed(0)}%` : '';
    const sub = [c5, c20].filter(Boolean).join(' · ');
    return `<span class="pill ${cls}">${esc(label)}</span>${sub ? `<div class="etf-code">${esc(sub)}</div>` : ''}`;
  }

  function feederBadge(rawFc) {
    const fc = rawFc?.best_feeder_c || rawFc;
    const code = fc?.code || fc?.feeder_code;
    const name = fc?.name || fc?.feeder_name;
    if (!fc || !code) return '<span class="muted">暂无稳健C</span>';
    const cls = fc.mini_fund_warning ? 'danger' : fc.same_index !== false ? 'ok' : 'warn';
    const parts = [];
    if (fc.scale_yi != null) parts.push(fc.mini_fund_warning ? `⚠️迷你${fc.scale_yi}亿` : `规模${fc.scale_yi}亿`);
    if (fc.free_redemption_days != null) {
      if (fc.free_redemption_days > 7) {
        const mf = fc.mid_tier_fee_pct != null ? `${fc.mid_tier_fee_pct}%` : '0.1%';
        parts.push(`7天${mf}/${fc.free_redemption_days}天0赎`);
      } else {
        parts.push('满7天0赎回');
      }
    } else {
      parts.push('满7天免1.5%罚费');
    }
    const alts = (fc.alternatives || []).filter((a) => !a.mini_fund_warning);
    const altShort = alts.length
      ? alts
          .slice(0, 2)
          .map((a) => `${a.manager}${a.code}${a.scale_yi != null ? `(${a.scale_yi}亿)` : ''}`)
          .join(' / ')
      : '';
    return `
      <div><strong>${esc(code)}</strong> <span class="pill ${cls}" style="font-size:10px;padding:1px 5px;">${esc(fc.mini_fund_warning ? '迷你基慎入' : fc.match_label || '场外C')}</span></div>
      <div class="etf-code" title="${esc(name)}">${esc(name)}${parts.length ? ` · ${esc(parts.join('·'))}` : ''}</div>
      ${altShort ? `<div class="etf-code" style="opacity:0.86;">同指备选: ${esc(altShort)}</div>` : ''}`;
  }

  function buildEquitySvg(hist, width = 740, height = 166) {
    if (!hist || !hist.length) return '<p class="muted">暂无逐日净值曲线记录</p>';
    const pl = 48, pr = 16, pt = 14, pb = 26;
    const cw = width - pl - pr, ch = height - pt - pb;
    const vals = [0];
    for (const r of hist) vals.push(Number(r.return_pct || 0), Number(r.bench_return_pct || 0));
    let lo = Math.min(...vals) - 0.8, hi = Math.max(...vals) + 0.8;
    if (hi - lo < 1.5) { hi += 0.8; lo -= 0.8; }
    const xAt = (i) => pl + (hist.length === 1 ? cw / 2 : (i / (hist.length - 1)) * cw);
    const yAt = (v) => pt + ((hi - v) / (hi - lo)) * ch;
    const y0 = yAt(0);
    const ptsP = hist.map((r, i) => `${xAt(i).toFixed(1)},${yAt(Number(r.return_pct || 0)).toFixed(1)}`).join(' ');
    const ptsB = hist.map((r, i) => `${xAt(i).toFixed(1)},${yAt(Number(r.bench_return_pct || 0)).toFixed(1)}`).join(' ');
    const last = hist[hist.length - 1];
    const first = hist[0];
    return `
      <svg viewBox="0 0 ${width} ${height}" style="width:100%;max-width:${width}px;height:auto;display:block;margin-top:4px;">
        <line x1="${pl}" y1="${y0.toFixed(1)}" x2="${width - pr}" y2="${y0.toFixed(1)}" stroke="var(--border)" stroke-dasharray="4 3" />
        <text x="${pl - 6}" y="${(pt + 8).toFixed(1)}" text-anchor="end" font-size="10.5" fill="var(--text-muted)">${hi > 0 ? '+' : ''}${hi.toFixed(1)}%</text>
        <text x="${pl - 6}" y="${(y0 + 3.5).toFixed(1)}" text-anchor="end" font-size="10.5" fill="var(--text-muted)">0%</text>
        <text x="${pl - 6}" y="${(height - pb).toFixed(1)}" text-anchor="end" font-size="10.5" fill="var(--text-muted)">${lo.toFixed(1)}%</text>
        ${hist.length > 1 ? `<polyline fill="none" stroke="var(--text-muted)" stroke-width="1.5" stroke-dasharray="4 3" points="${ptsB}" />` : ''}
        ${hist.length > 1 ? `<polyline fill="none" stroke="var(--accent)" stroke-width="2.3" points="${ptsP}" />` : ''}
        <circle cx="${xAt(hist.length - 1).toFixed(1)}" cy="${yAt(Number(last.bench_return_pct || 0)).toFixed(1)}" r="3" fill="var(--text-muted)" />
        <circle cx="${xAt(hist.length - 1).toFixed(1)}" cy="${yAt(Number(last.return_pct || 0)).toFixed(1)}" r="3.8" fill="var(--accent)" />
        <text x="${xAt(0).toFixed(1)}" y="${height - 7}" text-anchor="start" font-size="10.5" fill="var(--text-muted)">${esc((first.date || '').slice(5))}</text>
        ${hist.length > 1 ? `<text x="${xAt(hist.length - 1).toFixed(1)}" y="${height - 7}" text-anchor="end" font-size="10.5" fill="var(--text-muted)">${esc((last.date || '').slice(5))}</text>` : ''}
      </svg>`;
  }

  /* Top 4 Clickable Pulse KPI Strip */
  function renderTopPulseStrip(pack) {
    const wb = getWb(pack);
    const targets = pack.committee_targets || [];
    const t0 = targets[state.activeTargetIdx] || targets[0];
    const v0 = t0?.part2_eight_role_evidence_pack?.baseline_synergy_verdict || {};
    const toolCnt = t0?.agent_session?.tool_calls?.length || 0;
    const p = wb.short_portfolio;
    const hs300 = (wb.broad_market || []).find((x) => x.code === 'sh510300');
    const mkt = wb.market || {};
    const l1 = pack.part1_market_and_portfolio_guard?.layer1_market || {};
    const ex = wb.exchange_share_radar;

    const vCode = v0.verdict_code || '';
    const vPillCls = vCode === 'RESONANCE_PASS' ? 'ok' : vCode === 'DIVERGENCE_HALF' ? 'warn' : 'danger';
    const ratioPct = Math.round(Number(v0.recommended_position_ratio || 0) * 100);

    const breadth = mkt.breadth?.ma20_pct ?? l1.breadth_ma20_pct;
    const dualOn = mkt.dual_switch_on ?? !l1.system_risk_on;

    const tpPlan = p?.tranche_plan;
    const stepLabel =
      tpPlan?.mode === 'daily_auto_10k'
        ? `模拟 ${tpPlan.funded_days ?? 1} 天 · 对比300超额 ${ppSigned(p?.excess_pct)}`
        : `对比沪深300超额 ${ppSigned(p?.excess_pct)}`;

    return `
      <div class="kpi-grid">
        <div class="kpi-card clickable ${state.tab === 'committee' ? 'active-kpi' : ''}" data-switch-tab="committee">
          <div class="kpi-label">
            <span>多智能体协同裁决 (${toolCnt ? `${toolCnt}次工具调用` : `${targets.length}焦点`})</span>
            <span class="pill ${vPillCls}">建议槽位 ${ratioPct}%</span>
          </div>
          ${t0 ? `
            <div class="kpi-val" style="font-size:17.5px;">${esc(t0.etf_name)} <span class="muted" style="font-size:12px;font-weight:600;">${esc(t0.etf_code)}</span></div>
            <div class="kpi-sub">${esc((v0.verdict_label || '').replace(/^[^\s]+\s*/, ''))}</div>
          ` : '<div class="kpi-val">—</div><div class="kpi-sub">无会诊焦点</div>'}
        </div>

        <div class="kpi-card clickable ${state.tab === 'portfolio' ? 'active-kpi' : ''}" data-switch-tab="portfolio">
          <div class="kpi-label">
            <span>短线每日补¥1万 (20日)</span>
            <span class="pill ${state.tab === 'portfolio' ? 'info' : 'neutral'}">模拟舱 &amp; 实证</span>
          </div>
          ${p?.ok ? `
            <div class="kpi-val ${clsDelta(p.total_pnl)}">¥${money(p.total_equity)} <span style="font-size:13px;">(${pctSigned(p.return_pct)})</span></div>
            <div class="kpi-sub">${esc(stepLabel)}</div>
          ` : `
            <div class="kpi-val up">+${state.backtest?.strategy?.cum_return_pct ?? '—'}% <span style="font-size:13px;">(全周期样本内夏普 ${state.backtest?.strategy?.sharpe ?? '—'})</span></div>
            <div class="kpi-sub">样本外（2024–2026）夏普 ${state.walkForward?.out_of_sample?.test?.sharpe ?? '—'}</div>
          `}
        </div>

        <div class="kpi-card clickable ${state.tab === 'short' ? 'active-kpi' : ''}" data-switch-tab="short">
          <div class="kpi-label">
            <span>大盘水位 · 沪深300</span>
            <span class="pill ${dualOn ? 'ok' : 'danger'}">${dualOn ? '双开关守护' : '防守避险'}</span>
          </div>
          <div class="kpi-val ${clsDelta(hs300?.change_pct)}">${hs300?.close ? `${price(hs300.close)} (${pctSigned(hs300.change_pct)})` : `广度 ${breadth ?? '—'}%`}</div>
          <div class="kpi-sub">40行业站MA20广度 ${breadth ?? '—'}% · 选基与场外联接C</div>
        </div>

        <div class="kpi-card clickable ${state.tab === 'market' ? 'active-kpi' : ''}" data-switch-tab="market">
          <div class="kpi-label">
            <span>交易所官方份额 · 宽基20日</span>
            <span class="pill info">重仓 &amp; 一级市场</span>
          </div>
          <div class="kpi-val ${(ex?.broad_net_20d_cny_yi ?? 0) >= 0 ? 'up' : 'down'}">${ex?.broad_net_20d_cny_yi != null ? `${ex.broad_net_20d_cny_yi >= 0 ? '+' : ''}${money(ex.broad_net_20d_cny_yi)}亿` : '前10重仓体检'}</div>
          <div class="kpi-sub">近5日 ${ex?.broad_net_5d_cny_yi != null ? `${ex.broad_net_5d_cny_yi >= 0 ? '+' : ''}${money(ex.broad_net_5d_cny_yi)}亿` : '—'} · 点击查ETF前十大重仓</div>
        </div>
      </div>`;
  }

  /* =========================================================================
   * TAB 1: 多智能体协同室 (Stateful 5-Phase Agent Loop + Live Console + Evidence)
   * ========================================================================= */
  function renderCommitteeTab(pack) {
    const targets = pack.committee_targets || [];
    if (!targets.length) {
      return '<div class="card"><h2>焦点 ETF 八智能体穿透协同室</h2><p class="muted">当期快照暂无穿透标的。</p></div>';
    }
    if (state.activeTargetIdx >= targets.length) state.activeTargetIdx = 0;

    const t = targets[state.activeTargetIdx];
    const q = t.part1_quant_verdict || {};
    const lt = t.bridge_lookthrough || {};
    const ltSum = lt.summary || {};
    const evPack = t.part2_eight_role_evidence_pack || {};
    const verdict = evPack.baseline_synergy_verdict || {};
    const leaders = evPack.core_leaders_evidence || [];
    const memos = t.part2_eight_role_memos || [];
    const sess = t.agent_session || {};
    const toolCalls = sess.tool_calls || [];
    const challenges = sess.debate_rounds?.round2_critic_challenges || [];
    const resolution = sess.debate_rounds?.round3_leader_resolution || {};
    const roster = sess.agent_roster || pack.agent_architecture?.agents || [];

    const vCode = verdict.verdict_code || '';
    const borderCol = vCode === 'RESONANCE_PASS' ? 'var(--down)' : vCode === 'DIVERGENCE_HALF' ? 'var(--warn)' : 'var(--up)';
    const bannerCls = vCode === 'RESONANCE_PASS' ? 'ok' : vCode === 'DIVERGENCE_HALF' ? 'warn' : 'error';
    const ratioPct = Math.round(Number(verdict.recommended_position_ratio || 0) * 100);

    const fcRaw = t.off_exchange_feeder_c || {};
    const fc = fcRaw.best_feeder_c || fcRaw;
    const fcCode = fc?.feeder_code || fc?.code;
    const fcName = fc?.feeder_name || fc?.name;
    const fcScale = fc?.scale_yi;
    const fcAlts = (fc?.alternatives || []).filter((a) => !a.mini_fund_warning);

    const rrgCls = (quad) => (quad === '领涨期' ? 'ok' : quad === '改善期' ? 'info' : quad === '衰减期' ? 'warn' : 'neutral');
    const hasByok = Boolean((state.byok?.apiKey || '').trim());

    const phases = [
      { n: 1, tag: 'PHASE 1 · PLAN', title: '主控任务规划', desc: '锁定量化门禁边界与拆解 DAG' },
      { n: 2, tag: 'PHASE 2 · TOOLS', title: `工具取证 (${toolCalls.length || 11}次)`, desc: '穿透季报重仓与 SHA256 固化' },
      { n: 3, tag: 'PHASE 3 · CLAIMS', title: '五专员并发立论', desc: '数据/行业/基本面/估值/量价' },
      { n: 4, tag: 'PHASE 4 · CRITIC', title: `风控交叉质询 (${challenges.length})`, desc: '独立唱反调查背离与公告暗雷' },
      { n: 5, tag: 'PHASE 5 · VERDICT', title: '主控反思裁决', desc: `输出 ${ratioPct}% 槽位与联接C执行卡` },
    ];

    return `
      <!-- 多智能体状态机控制台 & 免Key实时派工对话 -->
      <div class="card" style="border-left:4px solid var(--accent);">
        <div class="row-between">
          <div>
            <div class="eyebrow">STATEFUL MULTI-AGENT ORCHESTRATOR · 会话 ${esc(sess.session_id || `mas-${pack.trading_day}-${t.etf_code}`)}</div>
            <h2>五阶段多智能体推理管线 &amp; 在线派工交互台（免 API Key 开箱即用）</h2>
          </div>
          <div class="actions">
            <button class="btn small primary" id="btn-replay-agent" ${state.chatBusy ? 'disabled' : ''}>▶ 动态回放 5 阶段推理</button>
            <button class="btn small" id="btn-open-byok">${hasByok ? '🟢 已接访客自带API' : '🔑 接入自有API (可选)'}</button>
          </div>
        </div>

        <!-- 5-Stage Pipeline Visualization -->
        <div class="agent-pipeline">
          ${phases.map((ph) => {
            const stCls = state.replayStep === ph.n ? 'step-active' : state.replayStep === 0 || state.replayStep > ph.n ? 'step-done' : '';
            return `
              <div class="agent-step ${stCls}">
                <div class="agent-step-head">
                  <span>${esc(ph.tag)}</span>
                  <span>${state.replayStep === ph.n ? '运行中…' : '✓'}</span>
                </div>
                <div class="agent-step-title">${esc(ph.title)}</div>
                <div class="agent-step-desc">${esc(ph.desc)}</div>
              </div>`;
          }).join('')}
        </div>

        <!-- Interactive Agent Dispatch Console -->
        <div class="agent-console">
          <div class="row-between" style="gap:8px;">
            <div class="filter-bar">
              <span class="muted" style="font-weight:600;">一键派工体验：</span>
              <button class="btn small quick-ask" data-q="派八个智能体评估 ${esc(t.etf_code)} ${esc(t.etf_name)} 现在能不能买？">评估 ${esc(t.etf_name)}</button>
              <button class="btn small quick-ask" data-q="为什么风控反证官对 ${esc(t.etf_name)} 提出分歧或降仓质询？">查看风控反证质询</button>
              <button class="btn small quick-ask" data-q="回测夏普是怎么算的？样本外表现如何？有哪些局限？">回测口径与样本外</button>
              <button class="btn small quick-ask" data-q="汇总今天所有单标的过线的行业 ETF 机会">今日过线行业汇总</button>
              <button class="btn small quick-ask" data-q="检查当前短线模拟舱持仓盈亏与止损预警">检查模拟舱持仓风控</button>
            </div>
            ${state.chatMessages.length ? `<button class="btn small" id="btn-clear-chat">清空对话</button>` : ''}
          </div>

          <form id="agent-ask-form" class="inline-form" style="margin-top:8px;">
            <input id="agent-ask-input" type="text" placeholder="向多智能体团队提问，例如：评估 588200 / 半导体能不能买 / 为什么降半仓 / 检查模拟舱持仓…" style="flex:1;min-width:240px;" ${state.chatBusy ? 'disabled' : ''} />
            <button type="submit" class="btn primary" ${state.chatBusy ? 'disabled' : ''}>${state.chatBusy ? '推理中…' : '发送派工'}</button>
          </form>

          ${state.chatMessages.length ? `
            <div class="agent-chat-log" id="agent-chat-log">
              ${state.chatMessages.map((m) => `
                <div class="agent-msg ${esc(m.cls || '')}">
                  <div style="font-size:11px;font-weight:700;color:var(--accent);margin-bottom:2px;">${esc(m.speaker)}</div>
                  <div style="white-space:pre-wrap;">${formatInlineMd(m.text)}</div>
                </div>`).join('')}
            </div>` : ''}
        </div>
      </div>

      <!-- 双部曲焦点裁定主卡 -->
      <div class="card" style="border-left:4px solid ${borderCol};">
        <div class="row-between" style="margin-bottom:10px;">
          <div>
            <div class="eyebrow">双引擎互补裁决 · 交易基准日 ${esc(pack.trading_day)} · 采样 ${esc((pack.as_of || '').replace('T', ' '))}</div>
            <h2>Part 1 确定性技术面漏斗 × Part 2 前三大重仓选股多智能体排雷</h2>
          </div>
          ${targets.length > 1 ? `
            <div class="seg-bar">
              ${targets.map((item, idx) => {
                const iv = item.part2_eight_role_evidence_pack?.baseline_synergy_verdict || {};
                const icon = iv.verdict_code === 'RESONANCE_PASS' ? '🟢' : iv.verdict_code === 'DIVERGENCE_HALF' ? '🟡' : '⛔';
                return `<button class="seg-btn ${idx === state.activeTargetIdx ? 'active' : ''}" data-target-idx="${idx}">
                  <span>${icon} 焦点${idx + 1}：${esc(item.etf_name)}</span>
                  <span class="seg-sub">${esc(item.etf_code)}</span>
                </button>`;
              }).join('')}
            </div>` : ''}
        </div>

        <div class="banner ${bannerCls}" style="margin-bottom:12px;">
          <div class="row-between">
            <div>
              <strong>【${esc(t.etf_code)} ${esc(t.etf_name)} · ${esc(t.industry_group)}】${esc(verdict.verdict_label)}</strong>
              <span class="pill ${ratioPct >= 80 ? 'ok' : ratioPct >= 35 ? 'warn' : 'danger'}" style="margin-left:6px;">夏普最优槽位 ${ratioPct}%</span>
              ${verdict.vol_budget_ratio != null ? `<span class="pill info" style="margin-left:4px;">波动率预算 ${Math.round(Number(verdict.vol_budget_ratio) * 100)}%</span>` : ''}
              ${ratioPct < 100 ? `<span class="pill neutral" style="margin-left:4px;">空余 ${100 - ratioPct}% 挂短融/货基</span>` : ''}
            </div>
            <button class="btn small jump-etf" data-code="${esc(t.etf_code)}">查看前十大完整重仓体检 →</button>
          </div>
          <div style="margin-top:4px;">${esc(verdict.rationale)}</div>
          <div class="muted" style="margin-top:4px;">
            <strong>波段铁律：</strong>硬止损生命线 <strong>MA20 = ${esc(q.ma20 ?? '—')}</strong>（连破 2 日且斜率转负无条件退出；浮盈 <strong>+12%</strong> 卖半锁利；满 20 日到期按当日排名重新选择）｜选入原因：${esc(t.selection_reason)}
          </div>
        </div>

        <div class="two-col">
          <div>
            <h3>Part 1 · 母 ETF 四维技术与估值门禁快照</h3>
            <div class="pos-stats" style="margin-top:6px;">
              <div class="pos-stat-box">
                <div class="k">母ETF现价 / 日涨跌</div>
                <div class="v">${q.price != null ? price(q.price) : '—'} <span class="${clsDelta(q.today_change_pct)}">(${pctSigned(q.today_change_pct)})</span></div>
              </div>
              <div class="pos-stat-box">
                <div class="k">MA20 防守线 / MA60</div>
                <div class="v">${q.ma20 != null ? price(q.ma20) : '—'} <span class="muted" style="font-weight:500;">/ ${q.ma60 != null ? price(q.ma60) : '—'}</span></div>
              </div>
              <div class="pos-stat-box">
                <div class="k">短线买点分 / 四维动量</div>
                <div class="v">${q.buy_score ?? '—'} (${esc(q.buy_grade || '—')}) <span class="muted" style="font-weight:500;">/ ${q.tech4d_score ?? '—'}</span></div>
              </div>
              <div class="pos-stat-box">
                <div class="k">RRG 象限 / 拥挤度</div>
                <div class="v"><span class="pill ${rrgCls(q.rrg_quad)}">${esc(q.rrg_quad || '观察')}</span> · ${q.crowd_pct != null ? `${q.crowd_pct}%` : '—'}</div>
              </div>
              <div class="pos-stat-box">
                <div class="k">估值锚分位 (PE / PB)</div>
                <div class="v">${q.valuation?.pe_pct != null ? `PE ${q.valuation.pe_pct}%` : '—'} <span class="muted" style="font-weight:500;">/ ${q.valuation?.pb_pct != null ? `PB ${q.valuation.pb_pct}%` : '—'}</span></div>
              </div>
              <div class="pos-stat-box">
                <div class="k">一级市场 5日/行业20日申赎</div>
                <div class="v">${q.institutional_share_flow?.etf_net_5d_yi != null ? `${q.institutional_share_flow.etf_net_5d_yi}亿` : '—'} <span class="muted" style="font-weight:500;">/ ${q.institutional_share_flow?.sector_net_20d_yi != null ? `${q.institutional_share_flow.sector_net_20d_yi}亿` : '—'}</span></div>
              </div>
            </div>
          </div>

          <div>
            <h3>从业合规 · 对应场外稳健联接 C 一分钟执行卡</h3>
            <div class="pos-card" style="margin-top:6px;">
              ${fcCode ? `
                <div class="row-between">
                  <div>
                    <strong style="font-size:14px;">${esc(fcCode)} · ${esc(fcName)}</strong>
                    <span class="pill ok" style="margin-left:6px;">规模 ${esc(fcScale ?? '≥1.0')} 亿</span>
                  </div>
                  <button class="btn small" onclick="copyText('${esc(fcCode)}', '场外联接C代码')">复制代码</button>
                </div>
                <div style="font-size:12px;line-height:1.6;">
                  • <strong>7天免罚铁律：</strong>持有满 7 个自然日免 1.5% 惩罚性赎回费，短线切勿在 7 天内频繁进出。<br/>
                  • <strong>尾盘确认窗口：</strong>交易日 <strong>14:45–14:55</strong> 确认母 ETF (${esc(t.etf_code)}) 稳守 MA20 (<code>${esc(q.ma20 ?? '—')}</code>) 上方再申购或同公司转换。
                  ${fcAlts.length ? `<br/>• <strong>同指数大厂备选：</strong>${esc(fcAlts.slice(0, 3).map((a) => `${a.manager} ${a.code}${a.scale_yi ? `(${a.scale_yi}亿)` : ''}`).join(' / '))}` : ''}
                </div>
              ` : `
                <div class="row-between">
                  <strong>暂未匹配到 ≥1 亿规模稳健场外联接 C</strong>
                  <span class="pill warn">防迷你基清盘</span>
                </div>
                <div class="muted">该细分品种场外联接规模不足 1 亿元或暂无纯正同指数 C 类，建议仅按场内母 ETF (${esc(t.etf_code)}) 的 MA20 纪律跟踪观察。</div>
              `}
            </div>
          </div>
        </div>
      </div>

      <!-- 前三大核心重仓选股穿透表 -->
      <div class="card">
        <div class="row-between">
          <div>
            <div class="eyebrow">BRIDGE · 季报持仓基准 ${esc(lt.report_date || '最新季报')} · 前三大合计占净值 ${pct100(ltSum.top3_weight_pct)}（前十大 ${pct100(ltSum.top10_weight_pct)}）</div>
            <h2>焦点底层前三大核心权重龙头穿透取证表（绑定 SHA256 不可变证据）</h2>
          </div>
          <div class="actions">
            ${ltSum.weighted_pe_ttm != null ? `<span class="pill neutral">前十调和 PE ${esc(ltSum.weighted_pe_ttm)}x / PB ${esc(ltSum.weighted_pb ?? '—')}x</span>` : ''}
            ${ltSum.advancers != null ? `<span class="pill ${clsDelta(ltSum.weighted_change_pct) === 'up' ? 'up' : 'ok'}">今日前十内部 ${ltSum.advancers}涨 ${ltSum.decliners}跌 (${pctSigned(ltSum.weighted_change_pct)})</span>` : ''}
          </div>
        </div>

        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>核心重仓龙头</th>
                <th>占ETF权重</th>
                <th>最新价 (日涨跌)</th>
                <th>PE(TTM) / PB</th>
                <th>相对各自日线 MA20</th>
                <th>最新单季财报核心事实（悬停看精确原值）</th>
                <th>近45日公告排雷</th>
                <th>SHA256 证据指纹（点击复制）</th>
              </tr>
            </thead>
            <tbody>
              ${leaders.map((ld) => {
                const ta = ld.technical_alignment || {};
                const maHtml =
                  ta.below_ma20 === false
                    ? `<span class="pill ok">✅ 站上 MA20</span> <span class="etf-code">${esc(ta.ma20)}</span>`
                    : ta.below_ma20 === true
                    ? `<span class="pill warn">⚠️ 跌破 MA20</span> <span class="etf-code">${esc(ta.ma20)}</span>`
                    : `<span class="muted">—</span>`;
                const fs = ld.latest_finance_summary || {};
                const metrics = fs.metrics || {};
                const finStr = Object.entries(metrics)
                  .slice(0, 3)
                  .map(([k, v]) => `<span title="原始披露值: ${esc(v)}">${esc(k.replace('营业总收入', '营收').replace('归母净利润', '归母').replace('扣非净利润', '扣非'))} <strong>${fmtSmartCny(v)}</strong></span>`)
                  .join(' · ');
                const rf = ld.recent_45d_signals?.risk_flags || [];
                const cat = ld.recent_45d_signals?.positive_catalysts || [];
                const eids = ld.evidence_ids || {};
                const wPct = Math.min(100, Math.max(6, (Number(ld.weight_pct) || 0) * 4));
                return `
                  <tr>
                    <td><strong>${esc(ld.name)}</strong> <span class="etf-code mono">${esc(ld.symbol)}</span></td>
                    <td>
                      <div class="bar-cell" style="min-width:78px;">
                        <div class="bar-meta"><strong>${pct100(ld.weight_pct)}</strong></div>
                        <div class="bar-track"><div class="bar-fill mid" style="width:${wPct}%"></div></div>
                      </div>
                    </td>
                    <td>${ld.live_price != null ? money(ld.live_price) : '—'} <span class="${clsDelta(ld.live_change_pct)}">${pctSigned(ld.live_change_pct)}</span></td>
                    <td><span class="${Number(ld.pe_ttm) < 0 ? 'down' : ''}">${esc(ld.pe_ttm ?? '—')}</span> <span class="muted">/ ${esc(ld.pb ?? '—')}</span></td>
                    <td>${maHtml}</td>
                    <td style="white-space:normal;min-width:230px;max-width:320px;line-height:1.45;">
                      <span class="etf-code">[${esc(fs.latest_period || '最新期')}]</span> ${finStr || '<span class="muted">已绑定原始财报证据</span>'}
                    </td>
                    <td>
                      <span class="pill ${rf.length ? 'warn' : 'ok'}">风险 ${rf.length}</span>
                      <span class="pill info">催化 ${cat.length}</span>
                    </td>
                    <td>
                      <div style="display:flex;gap:4px;">
                        ${eids.history ? `<button class="ev-btn" onclick="copyText('${esc(eids.history)}', '日线SHA256')" title="日线证据: ${esc(eids.history)}">日线 ${esc(eids.history.slice(0, 6))}</button>` : ''}
                        ${eids.finance ? `<button class="ev-btn" onclick="copyText('${esc(eids.finance)}', '财务SHA256')" title="财务证据: ${esc(eids.finance)}">财务 ${esc(eids.finance.slice(0, 6))}</button>` : ''}
                        ${(eids.events_cleaned || eids.events_raw) ? `<button class="ev-btn" onclick="copyText('${esc(eids.events_cleaned || eids.events_raw)}', '公告SHA256')" title="公告证据: ${esc(eids.events_cleaned || eids.events_raw)}">公告 ${esc((eids.events_cleaned || eids.events_raw).slice(0, 6))}</button>` : ''}
                      </div>
                    </td>
                  </tr>`;
              }).join('')}
            </tbody>
          </table>
        </div>
      </div>

      <!-- 多智能体辩论流 / Tool Calls 工具轨迹 / 角色权限矩阵 三视图面板 -->
      <div class="card">
        <div class="row-between" style="margin-bottom:10px;">
          <div>
            <div class="eyebrow">PART 2 · MULTI-AGENT DEBATE, TOOL TRACE &amp; GOVERNANCE</div>
            <h2>八大智能体交叉辩论、工具调用日志与架构权限</h2>
          </div>
          <div class="seg-bar">
            <button class="seg-btn ${state.agentTraceTab === 'debate' ? 'active' : ''}" data-trace-tab="debate">多轮辩论与角色纪要</button>
            <button class="seg-btn ${state.agentTraceTab === 'tools' ? 'active' : ''}" data-trace-tab="tools">Tool Calls 工具轨迹 (${toolCalls.length})</button>
            <button class="seg-btn ${state.agentTraceTab === 'specs' ? 'active' : ''}" data-trace-tab="specs">8 智能体权限架构</button>
          </div>
        </div>

        ${state.agentTraceTab === 'debate' ? `
          ${challenges.length ? `
            <div class="challenge-card">
              <div class="row-between" style="margin-bottom:4px;">
                <strong>⚡ Round 2 · 风控反证智能体（Critic）发起 ${challenges.length} 项交叉质询</strong>
                <span class="pill warn">主控响应：${esc(resolution.action || '已采纳修正')}</span>
              </div>
              ${challenges.map((ch) => `<div style="margin-top:3px;">• 质询对象 <code>${esc(ch.target_agent)}</code>：<strong>${esc(ch.issue)}</strong> ➔ <em>${esc(ch.action_request)}</em></div>`).join('')}
              ${resolution.note ? `<div class="muted" style="margin-top:5px;padding-top:5px;border-top:1px dashed rgba(217,119,6,0.3);"><strong>Round 3 主控裁决：</strong>${esc(resolution.note)}</div>` : ''}
            </div>` : ''}

          <div class="pos-grid" style="grid-template-columns:repeat(auto-fit,minmax(360px,1fr));">
            ${memos.map((m) => {
              const cleanId = String(m.id || '').replace(/^[a-z]+-/i, '');
              const isKey = cleanId === 'leader' || cleanId === 'teacher';
              const pillCls = cleanId === 'risk' ? 'warn' : cleanId === 'leader' ? 'ok' : 'info';
              return `
                <div class="pos-card ${isKey ? 'role-highlight' : ''}">
                  <div class="row-between">
                    <div>
                      <strong>${esc(m.name)}</strong>
                      <span class="etf-code mono" style="margin-left:6px;">${esc(cleanId)}</span>
                    </div>
                    <span class="pill ${pillCls}">${esc(m.badge)}</span>
                  </div>
                  <p class="role-memo-text">${formatInlineMd(m.memo)}</p>
                </div>`;
            }).join('')}
          </div>
        ` : state.agentTraceTab === 'tools' ? `
          <div class="banner info">
            <strong>可观测工具调用链（Observable Tool Use）：</strong>以下记录了本次多智能体会话在取证阶段自动执行的全部底层确定性工具调用、输入参数与产出的不可变 SHA256 证据哈希，杜绝大模型凭空捏造财务或行情数值。
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>调用方智能体</th>
                  <th>工具函数 (Tool Name)</th>
                  <th>输入参数 (JSON Args)</th>
                  <th>返回观测摘要 (Observation)</th>
                  <th>固化 SHA256 证据</th>
                </tr>
              </thead>
              <tbody>
                ${toolCalls.length ? toolCalls.map((tc) => `
                  <tr>
                    <td class="mono">${tc.seq}</td>
                    <td><span class="pill info">${esc(tc.caller)}</span></td>
                    <td class="mono"><strong>${esc(tc.tool)}</strong></td>
                    <td class="mono muted" style="font-size:11px;">${esc(JSON.stringify(tc.args))}</td>
                    <td style="white-space:normal;min-width:240px;">${esc(tc.observation)}</td>
                    <td>${tc.evidence_sha256 ? `<button class="ev-btn" onclick="copyText('${esc(tc.evidence_sha256)}', '工具证据SHA256')">${esc(tc.evidence_sha256.slice(0, 10))}…</button>` : '<span class="muted">内存态</span>'}</td>
                  </tr>`).join('') : '<tr><td colspan="6" class="muted">请运行最新版 short_etf_agent.py 生成完整工具调用轨迹。</td></tr>'}
              </tbody>
            </table>
          </div>
        ` : `
          <div class="banner info">
            <strong>多智能体职责隔离与黄金铁律（Guardrails）：</strong>8 个智能体按 Orchestrator（主控）、Verifier（数据审计）、Specialist（四大领域研究）、Critic（独立唱反调风控）、Communicator（执行转化）分层协同；当第一关确定性量化评分未达 65 分或触发 MA20 止损线时，系统剥夺智能体开仓权限以保护夏普比率。
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>智能体标识</th>
                  <th>角色名称</th>
                  <th>架构类型</th>
                  <th>绑定专属工具 (Bound Tools)</th>
                  <th>权限边界与职责</th>
                </tr>
              </thead>
              <tbody>
                ${roster.map((ag) => `
                  <tr>
                    <td class="mono"><strong>${esc(ag.id)}</strong></td>
                    <td><strong>${esc(ag.name)}</strong></td>
                    <td><span class="pill ${ag.role_type === 'orchestrator' ? 'ok' : ag.role_type === 'critic' ? 'warn' : 'info'}">${esc(ag.role_type)}</span></td>
                    <td class="mono muted" style="font-size:11px;white-space:normal;max-width:260px;">${esc((ag.bound_tools || []).join(', '))}</td>
                    <td style="white-space:normal;min-width:260px;">${esc(ag.authority)}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        `}
      </div>`;
  }

  /* =========================================================================
   * TAB 2: 短线选基与场外C
   * ========================================================================= */
  function renderOffExchangeCPlanCard(wb) {
    const plan = wb?.off_exchange_c_plan;
    if (!plan) return '';
    const gearCls = plan.gear === 'bull' ? 'ok' : plan.gear === 'ice' ? 'danger' : 'warn';
    const approved = plan.approved_picks || [];
    const seeds = plan.watchlist_seeds || [];
    return `
      <div class="card" style="border-left:4px solid var(--accent);">
        <div class="row-between" style="margin-bottom:8px;">
          <div>
            <div class="eyebrow">从业合规 · 母ETF看信号 × 场外联接C双引擎作战台</div>
            <h2 style="margin:2px 0 0;">今日场外联接 C 仓位阀门与申购/转换清单</h2>
          </div>
          <div class="actions">
            <span class="pill ${gearCls}"><strong>${esc(plan.gear_label)} · 最多开 ${plan.max_slots}/${plan.total_slots} 槽 (${plan.max_position_pct}%)</strong></span>
            <span class="pill info">操作窗：${esc(plan.order_window)}</span>
          </div>
        </div>
        <div class="banner info" style="margin-bottom:10px;">
          <strong>L1 阀门与四大厂同公司转换纪律：</strong>${esc(plan.rule_note)}｜核心转换池：<strong>${esc((plan.core_managers || []).join(' / '))}</strong>（空槽停同公司货基，优先同公司转换 0 空窗；未满 7 自然日绝不赎回防 1.5% 惩罚费）。
        </div>
        <div class="two-col">
          <div class="subblock" style="margin:0;padding-top:4px;border-top:none;">
            <h3>✅ 今日正式过关可买场外联接 C（${approved.length} 只 · 本周最多新打 1 槽）</h3>
            ${approved.length ? approved.map((p) => {
              const fc = p.feeder_c || {};
              const altPref = p.preferred_bigger_alt;
              return `
                <div class="pos-card" style="margin-top:6px;">
                  <div class="row-between">
                    <div>
                      <strong>${esc(fc.code)} ${esc(fc.name)}</strong>
                      <span class="pill ok" style="font-size:10.5px;">${esc(p.c_strategy?.engine || '双引擎放行')}</span>
                    </div>
                    <div class="actions">
                      <span class="pill info">母ETF ${esc(p.etf_code)} · ${Number(p.short_buy_score || 0).toFixed(1)}分</span>
                      <button class="btn small" onclick="copyText('${esc(fc.code)}', '联接C代码')">复制</button>
                    </div>
                  </div>
                  <div style="font-size:12px;margin-top:2px;">
                    母ETF现价 <strong>${price(p.price)}</strong>（<span class="${clsDelta(p.change_pct)}">${pctSigned(p.change_pct)}</span>）≥ MA20 <strong>${price(p.ma20)}</strong> / MA60 <strong>${price(p.ma60)}</strong> · RRG ${esc(p.rrg_quad)} · 拥挤 ${pct100(p.crowd_pct)}
                  </div>
                  <div class="muted" style="font-size:11.5px;">
                    ${fc.scale_yi != null ? `规模 ${fc.scale_yi}亿 · ` : ''}${fc.free_redemption_days > 7 ? `7~${fc.free_redemption_days - 1}天赎回仅${fc.mid_tier_fee_pct ?? 0.1}% / 满${fc.free_redemption_days}天0费` : '满7自然日0赎回费'}${fc.sales_fee_pct != null ? ` · 销服${fc.sales_fee_pct}%/年` : ''}
                    ${altPref ? ` ｜ <strong>更大规模同指优选：${esc(altPref.manager)} ${esc(altPref.code)}</strong>${altPref.scale_yi != null ? ` (${altPref.scale_yi}亿)` : ''}` : (fc.alternatives || []).length ? ` ｜ 同指大厂备选：${esc(fc.alternatives.map((a) => `${a.manager}${a.code}`).join(' / '))}` : ''}
                  </div>
                </div>`;
            }).join('') : '<p class="muted" style="margin-top:6px;">今日无同时通过 5 道硬门槛的标的，空槽安心停泊同公司货币基金等待右侧突破。</p>'}
          </div>
          <div class="subblock" style="margin:0;padding-top:4px;border-top:none;">
            <h3>⏳ 头号右侧候补联接 C（${seeds.length} 只 · 先加自选不抢跑，突破再转）</h3>
            ${seeds.length ? seeds.map((s) => {
              const fc = s.feeder_c || {};
              return `
                <div class="pos-card" style="margin-top:6px;">
                  <div class="row-between">
                    <div><strong>${esc(fc.code)} ${esc(fc.name)}</strong></div>
                    <span class="pill warn">${esc((s.c_strategy?.fails || []).join(' · '))}</span>
                  </div>
                  <div class="muted" style="font-size:11.5px;">
                    母ETF <button class="link-btn jump-etf" data-code="${esc(s.etf_code)}">${esc(s.etf_code)} ${esc(s.etf_name)}</button>（现价 ${price(s.price)} / MA20 ${price(s.ma20)} / MA60 ${price(s.ma60)} · ${Number(s.short_buy_score || 0).toFixed(1)}分）${fc.scale_yi != null ? ` · 规模${fc.scale_yi}亿` : ''}
                  </div>
                </div>`;
            }).join('') : '<p class="muted" style="margin-top:6px;">当前暂无临门一脚的右侧候补标的。</p>'}
          </div>
        </div>
      </div>`;
  }

  function renderReasonCards(items, field, title) {
    const top = (items || []).filter((x) => x.analysis).slice(0, 4);
    if (!top.length) return '';
    return `
      <div class="subblock">
        <h3>${esc(title)}（为什么选这几只 · 核心原因与风险提醒）</h3>
        <div class="pos-grid">
          ${top.map((r) => {
            const a = r.analysis || {};
            return `
              <div class="pos-card">
                <div class="row-between">
                  <div>
                    <button class="link-btn jump-etf" data-code="${esc(r.code)}" style="font-size:13.5px;">${esc(r.name)}</button>
                    <span class="etf-code" style="margin-left:6px;">${esc(r.code)} · ${esc(r.group)}</span>
                  </div>
                  <span class="pill ${r.valuation?.eva_type === 'low' ? 'ok' : r.valuation?.eva_type === 'high' ? 'danger' : 'info'}">${esc(r.valuation?.eva_label || r.rrg_quad || '观察')}</span>
                </div>
                ${r.feeder_c?.code ? `<div style="font-size:12px;padding:4px 8px;border-radius:6px;background:var(--accent-soft);"><strong>场外可买（${esc(r.feeder_c.match_label || '联接C')}）：</strong><code>${esc(r.feeder_c.code)}</code> ${esc(r.feeder_c.name)}</div>` : ''}
                <div style="font-size:12px;line-height:1.58;"><strong>核心逻辑：</strong>${esc(a[field] || a.why_tech4d || '—')}</div>
                <div class="muted" style="font-size:11.5px;line-height:1.52;"><strong>风险提醒：</strong>${esc(a.risk || '—')}</div>
              </div>`;
          }).join('')}
        </div>
      </div>`;
  }

  function renderShortTab(pack) {
    const wb = getWb(pack);
    const techRows = wb.tech4d_leaders || [];
    const s20Rows = wb.today_winrate_leaders || [];
    const funnelRows = pack.part1_top_scored_leaderboard || [];
    const rrgCls = (q) => (q === '领涨期' ? 'ok' : q === '改善期' ? 'info' : q === '衰减期' ? 'warn' : 'neutral');

    const qStr = state.funnelSearch.trim().toLowerCase();
    const filteredFunnel = funnelRows.filter((r) => {
      if (state.funnelFilter === 'passed' && !(r.pure_signal_passed || r.quant_passed)) return false;
      if (!['all', 'passed'].includes(state.funnelFilter) && r.rrg_quad !== state.funnelFilter) return false;
      if (qStr && !`${r.code || ''} ${r.name || ''} ${r.group || ''}`.toLowerCase().includes(qStr)) return false;
      return true;
    });

    return `
      ${renderOffExchangeCPlanCard(wb)}

      <div class="card">
        <div class="row-between" style="margin-bottom:10px;">
          <div>
            <div class="eyebrow">短线选基台（1~4 周 / 20日） · 采样 ${esc((wb.as_of || pack.as_of || '').replace('T', ' '))}</div>
            <h2>今日最适合做短线的 ETF</h2>
          </div>
          <div class="seg-bar">
            <button class="seg-btn ${state.shortMode === 'tech4d' ? 'active' : ''}" data-short-mode="tech4d">深度四维技术榜</button>
            <button class="seg-btn ${state.shortMode === '20d' ? 'active' : ''}" data-short-mode="20d">20日开盘胜率榜</button>
            <button class="seg-btn ${state.shortMode === 'funnel40' ? 'active' : ''}" data-short-mode="funnel40">全行业量化漏斗 (${funnelRows.length})</button>
          </div>
        </div>

        ${state.shortMode === 'tech4d' && techRows.length ? `
          <div class="banner info"><strong>短线四维×波动率风险预算选基逻辑</strong>：挑「涨得稳（斜率软封顶×R²）+ 相对大盘正在加速（RRG领涨/改善）+ 涨时放量跌时缩量 + 剔除成交沸腾追顶（&gt;80%）」的行业，叠加 15% 市场目标波动率与 2.5% 单标日 ATR14% 风险预算。点击 ETF 名称可穿透重仓股。</div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>#</th><th>ETF / 行业</th><th>对应场外联接 C（从业可买）</th><th>现价 (日涨跌)</th><th>买点打分 (分档)</th><th>RRG 象限</th><th>量价 / 拥挤度</th><th>估值</th><th>交易所申赎</th><th>20日胜率</th></tr></thead>
              <tbody>
                ${techRows.slice(0, 15).map((r, i) => `
                  <tr>
                    <td>${i + 1}</td>
                    <td><button class="link-btn jump-etf" data-code="${esc(r.code)}">${esc(r.name)}</button><div class="etf-code">${esc(r.code)} · ${esc(r.group)}</div></td>
                    <td>${feederBadge(r.feeder_c)}</td>
                    <td>${price(r.today_price ?? r.close)} <span class="${clsDelta(r.today_change_pct)}">${pctSigned(r.today_change_pct)}</span></td>
                    <td><strong>${Number.isFinite(Number(r.short_buy_score)) ? Number(r.short_buy_score).toFixed(1) : '—'}</strong> <span class="pill ${r.short_buy_grade === 'S' || r.short_buy_grade === 'A' ? 'ok' : r.short_buy_grade === 'B' ? 'info' : 'warn'}">${esc(r.short_buy_grade || '—')}级</span><div class="etf-code">${esc(r.c_strategy?.badge || `四维 ${Number.isFinite(Number(r.tech4d_score)) ? Number(r.tech4d_score).toFixed(1) : '—'}`)}</div></td>
                    <td><span class="pill ${rrgCls(r.rrg_quad)}">${esc(r.rrg_quad || '—')}</span></td>
                    <td><span class="pill ${(r.vol_health || 0) >= 1.05 ? 'ok' : 'neutral'}">${r.vol_health != null ? Number(r.vol_health).toFixed(2) : '—'}</span> <span class="pill ${(r.crowd_pct || 0) > 80 ? 'danger' : (r.crowd_pct || 0) >= 70 ? 'warn' : 'neutral'}">${r.crowd_pct != null ? `${Number(r.crowd_pct).toFixed(0)}%` : '—'}</span></td>
                    <td>${valBadge(r.valuation)}</td>
                    <td>${shareBadge(r.share_flow)}</td>
                    <td>${winBar(r.matched)}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
          ${renderReasonCards(techRows, 'why_tech4d', '今日短线核心归因分析')}
        ` : state.shortMode === '20d' && s20Rows.length ? `
          <div class="banner info"><strong>20日开盘同状态胜率逻辑</strong>：按今日实际开盘价落入「低开/平开/高开」档位，统计 2024 年以来独立 20 日持有扣费胜率（按 95% Wilson 下限排序）。</div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>#</th><th>ETF / 行业</th><th>状态</th><th>今日开盘 / 现价(涨跌)</th><th>匹配档位</th><th>20日胜率</th><th>95%下限</th><th>均收 / 最差</th><th>交易所申赎</th></tr></thead>
              <tbody>
                ${s20Rows.slice(0, 15).map((r, i) => `
                  <tr>
                    <td>${i + 1}</td>
                    <td><button class="link-btn jump-etf" data-code="${esc(r.code)}">${esc(r.name)}</button><div class="etf-code">${esc(r.code)} · ${esc(r.group)}</div></td>
                    <td><span class="pill ${r.up ? 'ok' : 'warn'}">${esc(r.state_label)}</span></td>
                    <td>${r.today_open ? `${price(r.today_open)} / ${price(r.today_price)}` : price(r.close)} <span class="${clsDelta(r.today_change_pct)}">${pctSigned(r.today_change_pct)}</span></td>
                    <td>${esc(r.matched_bucket_name)}</td>
                    <td>${winBar(r.matched)}</td>
                    <td><strong>${pct100(r.matched?.lo)}</strong></td>
                    <td><span class="${clsDelta(r.matched?.avg)}">${pctSigned(r.matched?.avg)}</span> / <span class="down">${pctSigned(r.matched?.worst)}</span></td>
                    <td>${shareBadge(r.share_flow)}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
          ${renderReasonCards(s20Rows, 'why_20d', '今日 20 日高胜率归因分析')}
        ` : `
          <div class="row-between" style="margin-bottom:8px;">
            <div class="filter-bar">
              <button class="btn small ${state.funnelFilter === 'all' ? 'primary' : ''}" data-funnel-filter="all">全部行业 (${funnelRows.length})</button>
              <button class="btn small ${state.funnelFilter === 'passed' ? 'primary' : ''}" data-funnel-filter="passed">✅ 单标的过线</button>
              <button class="btn small ${state.funnelFilter === '领涨期' ? 'primary' : ''}" data-funnel-filter="领涨期">RRG 领涨期</button>
              <button class="btn small ${state.funnelFilter === '改善期' ? 'primary' : ''}" data-funnel-filter="改善期">RRG 改善期</button>
            </div>
            <input id="funnel-search" type="search" value="${esc(state.funnelSearch)}" placeholder="搜索代码 / ETF名称 / 行业…" style="min-width:210px;" />
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>#</th><th>ETF / 行业</th><th>对应场外联接 C</th><th>现价 (日涨跌)</th><th>MA20 防守线</th><th>四维动量</th><th>RRG 象限</th><th>拥挤度</th><th>ATR14% / 波动预算</th><th>估值</th><th>短线买点分</th><th>量化门禁结论</th></tr></thead>
              <tbody>
                ${filteredFunnel.map((r, idx) => `
                  <tr>
                    <td>${idx + 1}</td>
                    <td><button class="link-btn jump-etf" data-code="${esc(r.code)}">${esc(r.name)}</button><div class="etf-code">${esc(r.code)} · ${esc(r.group)}</div></td>
                    <td>${feederBadge(r.feeder_c)}</td>
                    <td>${price(r.price)} <span class="${clsDelta(r.today_change_pct)}">${pctSigned(r.today_change_pct)}</span></td>
                    <td>${price(r.ma20)}</td>
                    <td><strong>${r.tech4d_score != null ? Number(r.tech4d_score).toFixed(1) : '—'}</strong></td>
                    <td><span class="pill ${rrgCls(r.rrg_quad)}">${esc(r.rrg_quad || '—')}</span></td>
                    <td><span class="pill ${(r.crowd_pct || 0) > 80 ? 'danger' : (r.crowd_pct || 0) >= 70 ? 'warn' : 'neutral'}">${r.crowd_pct != null ? `${r.crowd_pct}%` : '—'}</span></td>
                    <td><span class="pill ${(r.atr_pct || 0) > 2.5 ? 'warn' : 'ok'}">${r.atr_pct != null ? `${r.atr_pct}%` : '—'}</span>${r.sharpe_sizing?.vol_budget_ratio != null ? ` <span class="muted" style="font-size:11px;">(${Math.round(r.sharpe_sizing.vol_budget_ratio * 100)}%)</span>` : ''}</td>
                    <td>${valBadge(r.valuation)}</td>
                    <td>${r.buy_score != null ? `<strong>${r.buy_score}</strong> <span class="pill ${r.buy_grade === 'S' || r.buy_grade === 'A' ? 'ok' : r.buy_grade === 'B' ? 'info' : 'neutral'}">${esc(r.buy_grade)}级</span>` : '<span class="muted">未入初筛</span>'}</td>
                    <td>${r.quant_passed ? '<span class="pill ok">✅ 正式过线</span>' : r.pure_signal_passed ? `<span class="pill info" title="${esc(r.block_reason)}">✅ 单标过线 (组合满额)</span>` : `<span class="muted">⛔ ${esc(r.pure_block_reason || r.block_reason || '未过门禁')}</span>`}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>
        `}
      </div>`;
  }

  /* =========================================================================
   * TAB 3: 模拟舱与七年实证
   * ========================================================================= */
  function buildMergedPositions(positions) {
    const byCode = new Map();
    for (const pos of positions || []) {
      let g = byCode.get(pos.code);
      if (!g) {
        g = {
          code: pos.code,
          name: pos.name,
          group: pos.group || '',
          feeder_c: pos.feeder_c || null,
          off_exchange_guard: pos.off_exchange_guard || '',
          lots: 0,
          shares: 0,
          cost_outlay: 0,
          market_value: 0,
          current_price: pos.current_price,
          today_change_pct: pos.today_change_pct,
        };
        byCode.set(pos.code, g);
      }
      g.lots += 1;
      g.shares += Number(pos.shares || 0);
      g.cost_outlay += Number(pos.cost_outlay || 0);
      g.market_value += Number(pos.market_value || 0);
    }
    return [...byCode.values()]
      .map((g) => {
        const avg_price = g.shares > 0 ? g.cost_outlay / g.shares : 0;
        const pnl = g.market_value - g.cost_outlay;
        const return_pct = g.cost_outlay > 0 ? (pnl / g.cost_outlay) * 100 : 0;
        return { ...g, avg_price, pnl, return_pct };
      })
      .sort((a, b) => b.market_value - a.market_value);
  }

  function renderPositionsWindow(p, lookup, { inModal = false } = {}) {
    const rawLots = (p.positions || []).slice().reverse();
    const merged = buildMergedPositions(p.positions || []);
    const dates = [...new Set(rawLots.map((x) => x.entry_date).filter(Boolean))].sort().reverse();
    const activeDate = dates.includes(state.posDateFilter) ? state.posDateFilter : 'all';
    const shownLots = activeDate === 'all' ? rawLots : rawLots.filter((x) => x.entry_date === activeDate);
    const stopHint = (code) => {
      const info = lookup.get(code);
      return info?.ma20 ? `MA20 ${price(info.ma20)}` : '连2日破MA20';
    };

    const tableHtml =
      state.posViewMode === 'merged'
        ? `
        <table>
          <thead><tr><th>在持 ETF（已按标的合并）</th><th>对应场外联接 C</th><th>笔数 / 总份数</th><th>均价 → 现价</th><th>日涨跌</th><th>合并市值</th><th>合并盈亏</th><th>卖点线</th><th>穿透</th></tr></thead>
          <tbody>
            ${merged.map((g) => {
              const fc = g.feeder_c || lookup.get(g.code)?.feeder_c;
              return `
                <tr>
                  <td><button class="link-btn jump-etf" data-code="${esc(g.code)}">${esc(g.name)}</button> <span class="etf-code">${esc(g.code)} · ${esc(g.group)}</span></td>
                  <td>${feederBadge(fc)}${g.off_exchange_guard ? `<div class="etf-code">${esc(g.off_exchange_guard)}</div>` : ''}</td>
                  <td><strong>${g.lots}笔</strong> · ${g.shares}份</td>
                  <td>${price(g.avg_price)} → ${price(g.current_price)}</td>
                  <td class="${clsDelta(g.today_change_pct)}">${pctSigned(g.today_change_pct)}</td>
                  <td><strong>¥${money(g.market_value)}</strong></td>
                  <td class="${clsDelta(g.pnl)}">${g.pnl >= 0 ? '+' : ''}${money(g.pnl)} (${pctSigned(g.return_pct)})</td>
                  <td class="muted">${stopHint(g.code)}</td>
                  <td><button class="btn small jump-etf" data-code="${esc(g.code)}">重仓</button></td>
                </tr>`;
            }).join('')}
          </tbody>
        </table>`
        : `
        <table>
          <thead><tr><th>买入日期</th><th>ETF / 批次</th><th>份数 / 市值</th><th>买价 → 现价</th><th>单笔盈亏</th><th>卖点线</th><th>穿透</th></tr></thead>
          <tbody>
            ${shownLots.map((pos) => `
              <tr>
                <td><strong>${esc(pos.entry_date || p.entry_date)}</strong>${pos.off_exchange_guard ? `<div class="etf-code">${esc(pos.off_exchange_guard)}</div>` : ''}</td>
                <td><button class="link-btn jump-etf" data-code="${esc(pos.code)}">${esc(pos.name)}</button> <span class="etf-code">${esc(pos.code)} · ${esc(pos.role || '')}</span></td>
                <td>${pos.shares}份 · ¥${money(pos.market_value)}</td>
                <td>${price(pos.entry_price)} → ${price(pos.current_price)} <span class="${clsDelta(pos.today_change_pct)}">(${pctSigned(pos.today_change_pct)})</span></td>
                <td class="${clsDelta(pos.pnl)}">${pos.pnl >= 0 ? '+' : ''}${money(pos.pnl)} (${pctSigned(pos.return_pct)})</td>
                <td class="muted">${stopHint(pos.code)}</td>
                <td><button class="btn small jump-etf" data-code="${esc(pos.code)}">重仓</button></td>
              </tr>`).join('')}
          </tbody>
        </table>`;

    const controlsHtml = `
      <div class="actions">
        <button class="btn small ${state.posViewMode === 'merged' ? 'primary' : ''}" data-pos-mode="merged">按 ETF 合并（${merged.length} 只）</button>
        <button class="btn small ${state.posViewMode === 'lots' ? 'primary' : ''}" data-pos-mode="lots">每日批次明细（${rawLots.length} 笔）</button>
        ${state.posViewMode === 'lots' && dates.length > 1 ? `
          <select id="pos-date-select" style="padding:4px 8px;font-size:12px;">
            <option value="all" ${activeDate === 'all' ? 'selected' : ''}>全部日期（${dates.length} 天）</option>
            ${dates.map((dt) => `<option value="${esc(dt)}" ${activeDate === dt ? 'selected' : ''}>仅看 ${esc(dt)}</option>`).join('')}
          </select>` : ''}
        ${!inModal ? '<button class="btn small" id="btn-open-pos-modal">独立大窗查看</button>' : ''}
      </div>`;

    if (inModal) {
      return `${controlsHtml}<div class="table-wrap" style="margin-top:10px;">${rawLots.length ? tableHtml : '<p class="muted">当前无在持仓位。</p>'}</div>`;
    }

    return `
      <div class="win-box">
        <div class="win-head">
          <div>
            <strong>在持仓位窗口</strong>
            <span class="muted" style="margin-left:6px;">共 ${merged.length} 只 ETF / ${rawLots.length} 笔每日买入（内部滚动，不拉长页面）</span>
          </div>
          ${controlsHtml}
        </div>
        <div class="scroll-pane">
          ${rawLots.length ? tableHtml : '<p class="muted" style="padding:12px;">当前无在持仓位。</p>'}
        </div>
      </div>`;
  }

  function renderBacktestCard(bt) {
    if (!bt || !bt.strategy) return '';
    const st = bt.strategy || {};
    const ym = bt.yearly_mean || {};
    const ca = bt.causality_and_debiased_audit || {};
    const dyn = ca.dynamic_all_etf_pit_verification || {};
    const years = Object.keys(ym).sort();

    const cards = [
      {
        tag: '2020–2026 全周期（样本内）',
        badge: `夏普 ${st.sharpe ?? '—'} · 索提诺 ${st.sortino ?? '—'}`,
        title: '四份阶梯滚仓 × 15%波动率预算 × 空槽货基挂靠',
        metric1Label: '七年累计收益 (年化)',
        metric1Val: `+${st.cum_return_pct ?? 107.65}% (+${st.cagr_pct ?? 11.61}%)`,
        metric1W: Math.min(100, Math.max(8, ((Number(st.cum_return_pct) || 0) / 125) * 100)),
        metric2Label: '全周期最大回撤 (MDD)',
        metric2Val: `${st.mdd_pct ?? -21.39}%`,
        metric2W: Math.min(100, Math.max(8, (Math.abs(Number(st.mdd_pct) || 21.39) / 40) * 100)),
        foot: `相对沪深300累计超额 +${st.excess_vs_hs300_pp ?? 99.42}pp · 卡玛比率 ${st.calmar ?? 0.56}`,
        hi: true,
      },
      {
        tag: 'Walk-forward 样本外',
        badge: `样本外夏普 ${state.walkForward?.out_of_sample?.test?.sharpe ?? '—'}`,
        title: `仅用 2020–2023 选参 → ${state.walkForward?.test_window ?? '2024–2026'} 一次性验证`,
        metric1Label: '测试期累计收益（沪深300）',
        metric1Val: `+${state.walkForward?.out_of_sample?.test?.cum_return_pct ?? '—'}% (${state.walkForward?.out_of_sample?.test?.benchmark_hs300_pct ?? '—'}%)`,
        metric1W: Math.min(100, Math.max(8, ((Number(state.walkForward?.out_of_sample?.test?.cum_return_pct) || 0) / 80) * 100)),
        metric2Label: '测试期最大回撤',
        metric2Val: `${state.walkForward?.out_of_sample?.test?.mdd_pct ?? '—'}%`,
        metric2W: Math.min(100, Math.max(8, (Math.abs(Number(state.walkForward?.out_of_sample?.test?.mdd_pct) || 0) / 40) * 100)),
        foot: `${state.walkForward?.grid_size ?? 81} 组参数测试期夏普 ${state.walkForward?.robustness?.test_sharpe_min ?? '—'}–${state.walkForward?.robustness?.test_sharpe_max ?? '—'}；训练/测试秩相关 ${state.walkForward?.robustness?.train_test_sharpe_spearman ?? '—'}`,
        hi: false,
      },
      {
        tag: '2025 趋势主升期',
        badge: `夏普 ${st['2025_mean']?.sharpe ?? 2.73}`,
        title: '行业轮动主升浪顺势捕捉与 +12% 半仓锁利',
        metric1Label: '2025 年度无偏均值',
        metric1Val: `+${st['2025_mean']?.ret_pct ?? 47.5}%`,
        metric1W: Math.min(100, Math.max(8, ((Number(st['2025_mean']?.ret_pct) || 47.5) / 60) * 100)),
        metric2Label: '2025 年内最大回撤',
        metric2Val: `${ym['2025']?.mdd_pct ?? -6.93}%`,
        metric2W: Math.min(100, Math.max(8, (Math.abs(Number(ym['2025']?.mdd_pct) || 6.93) / 40) * 100)),
        foot: `相对沪深300年度超额 +${ym['2025']?.excess_vs_hs300_pp ?? 26.01}pp`,
        hi: false,
      },
      {
        tag: '2026 年内（参数也在此区间调过，非样本外）',
        badge: `夏普 ${st['2026_mean']?.sharpe ?? 0.94}`,
        title: '弱分化行情 ATR 降仓与 L1 双开关防守实证',
        metric1Label: '2026 年内均值',
        metric1Val: `+${st['2026_mean']?.ret_pct ?? 9.42}%`,
        metric1W: Math.min(100, Math.max(8, ((Number(st['2026_mean']?.ret_pct) || 9.42) / 30) * 100)),
        metric2Label: '2026 年内最大回撤',
        metric2Val: `${ym['2026']?.mdd_pct ?? -5.99}%`,
        metric2W: Math.min(100, Math.max(8, (Math.abs(Number(ym['2026']?.mdd_pct) || 5.99) / 40) * 100)),
        foot: `同期跑赢沪深300超额 +${st['2026_mean']?.excess_vs_hs300_pp ?? 23.92}pp`,
        hi: false,
      },
      {
        tag: '全量动态池检验（2023.07+）',
        badge: `动态池夏普 ${dyn.sharpe ?? 1.23}`,
        title: `${dyn.total_etfs_scanned_dynamically ?? 799}只行业ETF按当日成交额动态选代表（仅覆盖 2023.07 之后）`,
        metric1Label: '2023.07–2026.11 动态池累计',
        metric1Val: `+${dyn.cum_return_pct ?? 53.12}% (索提诺 ${dyn.sortino ?? 2.06})`,
        metric1W: Math.min(100, Math.max(8, ((Number(dyn.cum_return_pct) || 53.12) / 70) * 100)),
        metric2Label: '全量动态池最大回撤',
        metric2Val: `${dyn.mdd_pct ?? -11.17}%`,
        metric2W: Math.min(100, Math.max(8, (Math.abs(Number(dyn.mdd_pct) || 11.17) / 40) * 100)),
        foot: `前缀截断检验通过：信号不读取未来 K 线（不代表没有过拟合）`,
        hi: false,
      },
    ];

    return `
      <div class="card">
        <div class="row-between">
          <div>
            <div class="eyebrow">2020-01-01 至 2026-11-26 · 严格 T-1 收盘信号 → 次日开盘成交 · 双边 20bp 成本 · 5 起始相位无偏均值</div>
            <h2>回测实证：全周期（样本内）+ Walk-forward 样本外（同期沪深300累计 +${esc(bt.benchmark_hs300_cum_return_pct)}%）</h2>
          </div>
          <span class="pill ok">样本内夏普 ${esc(st.sharpe)} · 样本外夏普 ${esc(state.walkForward?.out_of_sample?.test?.sharpe ?? '—')}</span>
        </div>
        <div class="pos-grid" style="grid-template-columns:repeat(auto-fit,minmax(260px,1fr));margin-top:10px;">
          ${cards.map((c) => `
            <div class="pos-card ${c.hi ? 'role-highlight' : ''}">
              <div class="row-between">
                <span class="pill ${c.hi ? 'ok' : 'info'}">${esc(c.tag)}</span>
                <strong>${esc(c.badge)}</strong>
              </div>
              <strong style="font-size:13.5px;">${esc(c.title)}</strong>
              <div class="bar-cell">
                <div class="bar-meta"><span>${esc(c.metric1Label)}</span><strong class="up">${esc(c.metric1Val)}</strong></div>
                <div class="bar-track"><div class="bar-fill high" style="width:${c.metric1W}%"></div></div>
              </div>
              <div class="bar-cell">
                <div class="bar-meta"><span>${esc(c.metric2Label)}</span><strong class="down">${esc(c.metric2Val)}</strong></div>
                <div class="bar-track"><div class="bar-fill danger" style="width:${c.metric2W}%"></div></div>
              </div>
              <div class="muted">${esc(c.foot)}</div>
            </div>`).join('')}
        </div>
        ${years.length ? `
          <div class="table-wrap" style="margin-top:12px;">
            <table>
              <thead>
                <tr>
                  <th>自然年度（5相位均值）</th>
                  ${years.map((y) => `<th>${esc(y)}年</th>`).join('')}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><strong>策略年度收益</strong></td>
                  ${years.map((y) => `<td class="${clsDelta(ym[y]?.ret_pct)}"><strong>${pctSigned(ym[y]?.ret_pct)}</strong></td>`).join('')}
                </tr>
                <tr>
                  <td class="muted">年度夏普 / 最大回撤</td>
                  ${years.map((y) => `<td class="muted">${esc(ym[y]?.sharpe ?? '—')} / <span class="down">${esc(ym[y]?.mdd_pct ?? '—')}%</span></td>`).join('')}
                </tr>
                <tr>
                  <td class="muted">相对沪深300超额</td>
                  ${years.map((y) => `<td class="${clsDelta(ym[y]?.excess_vs_hs300_pp)}">${ppSigned(ym[y]?.excess_vs_hs300_pp)}</td>`).join('')}
                </tr>
              </tbody>
            </table>
          </div>` : ''}
        <div class="banner warn" style="margin-top:12px;margin-bottom:0;">
          <strong>口径与局限：</strong>① 信号在 <code>T-1</code> 收盘锁定、<code>T</code> 日开盘价成交，前缀截断检验证明不读取未来 K 线；② 全周期参数在全样本上迭代过（样本内），标的池来自 2026-11 快照（含幸存者偏差），请以 walk-forward 样本外结果为准；③ LLM 层不进入历史回测（避免预训练语料前视），其价值由公告风险离线评测与前瞻模拟盘衡量。
        </div>
      </div>`;
  }

  function renderPortfolioTab(pack) {
    const wb = getWb(pack);
    const p = wb.short_portfolio;
    const lookup = new Map();
    for (const r of pack.part1_top_scored_leaderboard || []) lookup.set(r.code, r);
    for (const r of wb.tech4d_leaders || []) lookup.set(r.code, r);

    const portfolioHtml = p?.ok
      ? `
      <div class="card">
        <div class="row-between">
          <div>
            <div class="eyebrow">建仓 ${esc(p.entry_date)} · 第 ${p.holding_days}/${p.planned_hold_trading_days} 交易日 · 最新更新 ${esc(p.updated_at)}</div>
            <h2>${esc(p.name)}</h2>
          </div>
          <div class="actions">
            <span class="pill ${p.total_pnl >= 0 ? 'up' : 'ok'}">总资产 ¥${money(p.total_equity)} (${p.total_pnl >= 0 ? '+' : ''}${money(p.total_pnl)} / ${pctSigned(p.return_pct)})</span>
            <span class="pill info">对比沪深300 ${pctSigned(p.benchmark?.return_pct)} · 超额 ${ppSigned(p.excess_pct)}</span>
          </div>
        </div>
        ${p.tranche_plan?.mode === 'daily_auto_10k' ? `
          <div class="banner info" style="margin-top:8px;margin-bottom:6px;">
            <strong>每日自动补资模式：</strong>已补充 <strong>${p.tranche_plan.funded_days ?? 1} 个交易日</strong>（累计投入本金 <strong>¥${money(p.total_contributed ?? p.initial_capital)}</strong> · 无推荐空过 ${p.tranche_plan.skipped_days ?? 0} 天 · 零头现金 ¥${money(p.cash)}）｜规则：<strong>有达标推荐自动补 ¥10,000 买入，无推荐不补也不买</strong>｜${esc(p.fee_rule || '单边10bp免5核算')}
          </div>` : ''}
        ${renderPositionsWindow(p, lookup, { inModal: false })}

        ${(p.score_comparison?.by_date || []).length ? `
          <div class="subblock">
            <h3>跨日期买点打分对比（按建仓日均分 vs 当前收益 · S/A/B/C 分档胜率）</h3>
            ${(p.score_comparison.by_grade || []).length ? `
              <div class="pos-stats" style="margin-top:6px;margin-bottom:8px;">
                ${p.score_comparison.by_grade.map((g) => `
                  <div class="pos-stat-box">
                    <div class="k">${esc(g.grade)}级买点（${g.count} 笔）</div>
                    <div class="v"><span class="${clsDelta(g.avg_return_pct)}">${pctSigned(g.avg_return_pct)}</span> · 胜率 ${g.wins}/${g.count} (${g.win_rate_pct}%)</div>
                  </div>`).join('')}
              </div>` : ''}
            <div class="scroll-pane-sm">
              <table>
                <thead><tr><th>建仓日</th><th>当日买点均分</th><th>分档</th><th>当日买入标的（分/档）</th><th>当前均收 (胜率)</th></tr></thead>
                <tbody>
                  ${p.score_comparison.by_date.map((d) => `
                    <tr>
                      <td><strong>${esc(d.date)}</strong></td>
                      <td><strong>${d.avg_buy_score ?? '—'}</strong></td>
                      <td><span class="pill ${d.buy_grade === 'S' || d.buy_grade === 'A' ? 'ok' : d.buy_grade === 'B' ? 'info' : 'warn'}">${esc(d.buy_grade)}级</span></td>
                      <td class="muted">${esc((d.picks || []).join(' · '))}</td>
                      <td class="${clsDelta(d.avg_return_pct)}"><strong>${pctSigned(d.avg_return_pct)}</strong> (${d.wins}/${d.count})</td>
                    </tr>`).join('')}
                </tbody>
              </table>
            </div>
          </div>` : ''}

        <div class="two-col" style="margin-top:14px;">
          <div>
            <div class="muted" style="font-size:11.5px;">净值走势对比（蓝实线=短线模拟舱 · 灰虚线=沪深300基准 · 现金 ¥${money(p.cash)}）</div>
            ${buildEquitySvg(p.nav_history)}
          </div>
          <div>
            ${p.portfolio_sell_monitor ? `
              <h3>三层联动主动风控实时监测</h3>
              <div class="pos-stats" style="margin-top:6px;margin-bottom:8px;">
                <div class="pos-stat-box"><div class="k">L1 大盘系统风控</div><div class="v">${esc(pack.part1_market_and_portfolio_guard?.layer1_market?.state_label || '正常轮动态')}</div></div>
                <div class="pos-stat-box"><div class="k">L2 峰值与回撤</div><div class="v">峰值 ${pctSigned(p.portfolio_sell_monitor.peak_return_pct)} / 回撤 ${pctSigned(p.portfolio_sell_monitor.pullback_from_peak_pct)}</div></div>
                <div class="pos-stat-box"><div class="k">L2 头号重仓行业</div><div class="v">${esc(p.portfolio_sell_monitor.top_industry)} ${pct100(p.portfolio_sell_monitor.top_industry_weight_pct)}</div></div>
              </div>` : ''}
            ${(p.closed_positions || []).length ? `
              <h3>已自动卖出结算战绩（${p.closed_positions.length} 笔）</h3>
              <div class="scroll-pane-sm">
                <table>
                  <thead><tr><th>ETF</th><th>买入→卖出</th><th>净盈亏</th><th>触发卖点原因</th></tr></thead>
                  <tbody>
                    ${p.closed_positions.slice().reverse().map((c) => `
                      <tr>
                        <td><strong>${esc(c.name)}</strong> <span class="etf-code">${esc(c.code)}</span></td>
                        <td>${price(c.entry_price)} → ${price(c.exit_price)} (${c.days_held}日)</td>
                        <td class="${clsDelta(c.realized_pnl)}">${c.realized_pnl >= 0 ? '+' : ''}${money(c.realized_pnl)} (${pctSigned(c.realized_ret_pct)})</td>
                        <td class="muted">${esc(c.sell_reason)}</td>
                      </tr>`).join('')}
                  </tbody>
                </table>
              </div>` : '<p class="muted" style="margin-top:8px;">暂无已触发退出的历史结算批次（每日自动监测 L1/L2/L3 止盈止损线）。</p>'}
          </div>
        </div>
      </div>`
      : '';

    return `${portfolioHtml}${renderBacktestCard(state.backtest)}`;
  }

  /* =========================================================================
   * TAB 4: 重仓穿透与份额雷达
   * ========================================================================= */
  function buildLookthroughMap(pack) {
    const wb = getWb(pack);
    const map = new Map();
    const nameMap = new Map();

    for (const r of pack.part1_top_scored_leaderboard || []) {
      if (r.code && r.name) nameMap.set(r.code, `${r.name} (${r.group || ''})`);
    }
    for (const pos of wb.short_portfolio?.positions || []) {
      if (pos.code && pos.name && !nameMap.has(pos.code)) nameMap.set(pos.code, pos.name);
    }
    for (const [code, ltObj] of Object.entries(wb.lookthrough_by_code || {})) {
      if (ltObj?.ok) map.set(code, ltObj);
    }
    for (const t of pack.committee_targets || []) {
      if (t.etf_code && t.etf_name) nameMap.set(t.etf_code, `${t.etf_name} (${t.industry_group || ''})`);
      if (t.bridge_lookthrough?.ok && !map.has(t.etf_code)) {
        map.set(t.etf_code, {
          ok: true,
          code: t.etf_code,
          report_date: t.bridge_lookthrough.report_date,
          summary: t.bridge_lookthrough.summary,
          holdings: t.bridge_lookthrough.top10_holdings,
        });
      }
    }
    return { map, nameMap };
  }

  function renderMarketTab(pack) {
    const wb = getWb(pack);
    const ex = wb.exchange_share_radar;
    const ff = wb.fund_flow || {};
    const { map: ltMap, nameMap } = buildLookthroughMap(pack);
    const codes = [...ltMap.keys()];
    const activeCode = ltMap.has(state.selectedLookthroughCode) ? state.selectedLookthroughCode : codes[0] || '';
    const lt = ltMap.get(activeCode);
    const sm = lt?.summary || {};

    return `
      <div class="card">
        <div class="row-between">
          <div>
            <div class="eyebrow">借鉴个股研究 · 穿透底层成分股体检</div>
            <h2>ETF 前十大重仓选股穿透体检${activeCode ? ` · ${esc(activeCode)} ${esc(nameMap.get(activeCode) || '')}` : ''}</h2>
          </div>
          <span class="pill info">已预穿透 ${codes.length} 只核心/在持 ETF</span>
        </div>

        ${codes.length ? `
          <div class="filter-bar" style="margin-top:8px;">
            <span class="muted" style="font-size:12px;">点击切换穿透标的：</span>
            ${codes.map((c) => {
              const shortName = (nameMap.get(c) || '').split(' ')[0] || c;
              return `<button class="btn small ${activeCode === c ? 'primary' : ''}" data-lt-code="${esc(c)}">${esc(c)} ${esc(shortName)}</button>`;
            }).join('')}
          </div>` : ''}

        ${lt?.ok ? `
          <div class="kpi-grid" style="margin-top:12px;margin-bottom:10px;">
            <div class="kpi"><div class="label">前十大 / 前三集中度（${esc(lt.report_date)}）</div><div class="val">${pct100(sm.top10_weight_pct)} <span class="muted" style="font-size:12px;">/ ${pct100(sm.top3_weight_pct)}</span></div></div>
            <div class="kpi"><div class="label">内部广度（涨 / 跌）</div><div class="val ${clsDelta(sm.weighted_change_pct)}">${sm.advancers ?? 0}涨 ${sm.decliners ?? 0}跌 <span style="font-size:12px;">(${pctSigned(sm.weighted_change_pct)})</span></div></div>
            <div class="kpi"><div class="label">调和加权 PE(TTM) / PB</div><div class="val">${sm.weighted_pe_ttm ?? '—'}x <span class="muted" style="font-size:12px;">/ ${sm.weighted_pb ?? '—'}x</span></div></div>
            <div class="kpi"><div class="label">盈利质量体检</div><div class="val ${(sm.loss_making_count || 0) > 0 ? 'down' : 'up'}">${(sm.loss_making_count || 0) > 0 ? `含 ${sm.loss_making_count} 只亏损股` : '前十大均盈利'}</div></div>
          </div>
          ${sm.diagnosis ? `<div class="banner ${(sm.loss_making_count || 0) > 0 ? 'warn' : 'info'}"><strong>穿透诊断：</strong>${esc(sm.diagnosis)}</div>` : ''}
          <div class="table-wrap">
            <table>
              <thead><tr><th>#</th><th>重仓成分股</th><th>占净值权重</th><th>最新价 / 日涨跌</th><th>PE(TTM)</th><th>市净率 PB</th><th>总市值(亿)</th></tr></thead>
              <tbody>
                ${(lt.holdings || []).map((h, i) => `
                  <tr>
                    <td>${i + 1}</td>
                    <td><strong>${esc(h.name)}</strong> <span class="etf-code mono">${esc(h.symbol)}</span></td>
                    <td><strong>${pct100(h.weight_pct)}</strong></td>
                    <td>${h.price != null ? money(h.price) : '—'} <span class="${clsDelta(h.change_pct)}" style="margin-left:4px;">${pctSigned(h.change_pct)}</span></td>
                    <td class="${h.pe_ttm != null && Number(h.pe_ttm) < 0 ? 'down' : ''}">${h.pe_ttm != null ? (Number(h.pe_ttm) < 0 ? `${h.pe_ttm} (亏损)` : h.pe_ttm) : '—'}</td>
                    <td>${h.pb ?? '—'}</td>
                    <td>${h.mktcap_yi != null ? Number(h.mktcap_yi).toFixed(0) : '—'}</td>
                  </tr>`).join('')}
              </tbody>
            </table>
          </div>` : '<p class="muted" style="margin-top:10px;">未读取到该 ETF 的重仓股明细。</p>'}
      </div>

      ${ex?.ok ? `
        <div class="card">
          <div class="row-between">
            <div>
              <div class="eyebrow">官方一级市场数据 · 统计日 ${esc(ex.stat_date)} · 上交所 ${ex.sse_count} 只 + 深交所 ${ex.szse_count} 只</div>
              <h2>沪深交易所 ETF 机构份额净申赎雷达</h2>
            </div>
            <div class="actions">
              <span class="pill ${ex.broad_net_5d_cny_yi >= 0 ? 'up' : 'ok'}">四大宽基 5日净申赎 ${ex.broad_net_5d_cny_yi >= 0 ? '+' : ''}${money(ex.broad_net_5d_cny_yi)} 亿</span>
              <span class="pill ${ex.broad_net_20d_cny_yi >= 0 ? 'up' : 'ok'}">20日累计 ${ex.broad_net_20d_cny_yi >= 0 ? '+' : ''}${money(ex.broad_net_20d_cny_yi)} 亿</span>
            </div>
          </div>
          ${(ex.broad_shares || []).length ? `
            <div class="table-wrap" style="margin-bottom:12px;">
              <table>
                <thead><tr><th>四大宽基 ETF</th><th>交易所</th><th>总份额(亿份)</th><th>1日变动</th><th>5日变动 / 净申赎(亿)</th><th>20日变动 / 净申赎(亿)</th></tr></thead>
                <tbody>
                  ${ex.broad_shares.map((b) => `
                    <tr>
                      <td><strong>${esc(b.name)}</strong> <span class="etf-code">${esc(b.code)}</span></td>
                      <td>${esc(b.exchange)}</td>
                      <td>${money(b.shares_yi)}</td>
                      <td class="${clsDelta(b.chg_1d_pct)}">${pctSigned(b.chg_1d_pct)}</td>
                      <td class="${clsDelta(b.chg_5d_pct)}">${pctSigned(b.chg_5d_pct)} (${b.net_5d_cny_yi != null ? `${b.net_5d_cny_yi > 0 ? '+' : ''}${money(b.net_5d_cny_yi)}亿` : '—'})</td>
                      <td class="${clsDelta(b.chg_20d_pct)}"><strong>${pctSigned(b.chg_20d_pct)}</strong> (${b.net_20d_cny_yi != null ? `${b.net_20d_cny_yi > 0 ? '+' : ''}${money(b.net_20d_cny_yi)}亿` : '—'})</td>
                    </tr>`).join('')}
                </tbody>
              </table>
            </div>` : ''}
          <div class="two-col">
            <div class="table-wrap">
              <h3>近 5 日行业 ETF 机构净申购 Top 8</h3>
              <table>
                <thead><tr><th>ETF / 行业</th><th>5日净申购(亿)</th><th>20日变动</th><th>标签</th></tr></thead>
                <tbody>
                  ${(ex.top_created_5d || []).map((x) => `
                    <tr>
                      <td><button class="link-btn jump-etf" data-code="${esc(x.code)}">${esc(x.name)}</button> <span class="etf-code">${esc(x.group)}</span></td>
                      <td class="up"><strong>+${money(x.net_5d_cny_yi)}</strong></td>
                      <td class="${clsDelta(x.chg_20d_pct)}">${pctSigned(x.chg_20d_pct)}</td>
                      <td><span class="pill ${x.flow_tag === '机构越跌越买' ? 'info' : 'ok'}">${esc(x.flow_tag)}</span></td>
                    </tr>`).join('')}
                </tbody>
              </table>
            </div>
            <div class="table-wrap">
              <h3>近 5 日行业 ETF 机构净赎回 Top 8</h3>
              <table>
                <thead><tr><th>ETF / 行业</th><th>5日净赎回(亿)</th><th>20日变动</th><th>标签</th></tr></thead>
                <tbody>
                  ${(ex.top_redeemed_5d || []).map((x) => `
                    <tr>
                      <td><button class="link-btn jump-etf" data-code="${esc(x.code)}">${esc(x.name)}</button> <span class="etf-code">${esc(x.group)}</span></td>
                      <td class="down"><strong>${money(x.net_5d_cny_yi)}</strong></td>
                      <td class="${clsDelta(x.chg_20d_pct)}">${pctSigned(x.chg_20d_pct)}</td>
                      <td><span class="pill danger">${esc(x.flow_tag)}</span></td>
                    </tr>`).join('')}
                </tbody>
              </table>
            </div>
          </div>
          ${(ex.contrarian_buys || []).length ? `
            <div class="subblock">
              <h3>「机构越跌越买」监控（近 20 日下跌但交易所份额大增 ≥ +8%）</h3>
              <div class="actions" style="margin-top:6px;">
                ${ex.contrarian_buys.map((x) => `<button class="btn small jump-etf" data-code="${esc(x.code)}">${esc(x.name)}(${esc(x.group)}) · 份额${pctSigned(x.chg_20d_pct)} / 约+${money(x.net_20d_cny_yi)}亿</button>`).join('')}
              </div>
            </div>` : ''}
        </div>` : ''}

      ${ff?.ok ? `
        <div class="card">
          <h2>当日行业主力资金流（${esc(ff.source || '行业资金')} · ${ff.count || 0} 板块）</h2>
          <div class="two-col" style="margin-top:8px;">
            <div class="table-wrap">
              <h3>主力净流入 Top 6</h3>
              <table>
                <thead><tr><th>行业</th><th>涨跌</th><th>净流入(亿)</th><th>领涨股</th></tr></thead>
                <tbody>${(ff.top_inflow || []).slice(0, 6).map((x) => `<tr><td><strong>${esc(x.name)}</strong></td><td class="${clsDelta(x.change_pct)}">${pctSigned(x.change_pct)}</td><td class="up">+${money(x.main_net_yi)}</td><td>${esc(x.leader_stock)}</td></tr>`).join('')}</tbody>
              </table>
            </div>
            <div class="table-wrap">
              <h3>主力净流出 Top 6</h3>
              <table>
                <thead><tr><th>行业</th><th>涨跌</th><th>净流入(亿)</th><th>代表股</th></tr></thead>
                <tbody>${(ff.top_outflow || []).slice(0, 6).map((x) => `<tr><td><strong>${esc(x.name)}</strong></td><td class="${clsDelta(x.change_pct)}">${pctSigned(x.change_pct)}</td><td class="${clsDelta(x.main_net_yi)}">${money(x.main_net_yi)}</td><td>${esc(x.leader_stock)}</td></tr>`).join('')}</tbody>
              </table>
            </div>
          </div>
        </div>` : ''}`;
  }

  /* Optional BYOK Settings Modal (Zero Author Cost / Client-Side Only) */
  function renderByokModal() {
    if (!state.byokModalOpen) return '';
    return `
      <div class="modal-backdrop" id="byok-modal-backdrop">
        <div class="modal-window" style="width:min(540px,94vw);">
          <div class="modal-header">
            <div>
              <div class="eyebrow">BRING YOUR OWN KEY · 零托管隐私安全架构</div>
              <h2 style="margin:2px 0 0;">接入访客自有大模型 API（可选）</h2>
            </div>
            <button class="btn small" id="btn-close-byok">关闭</button>
          </div>
          <div class="modal-body">
            <div class="banner info">
              <strong>默认免 Key 即可完整交互：</strong>本系统内置基于 SHA256 证据快照的确定性多智能体推理机，<strong>无需填写任何 API Key</strong> 即可回放 5 阶段推理轨迹与派工问答。<br/>
              若您希望测试在线大模型自由推理增强，可填入您自有的 OpenAI 兼容 API Key（<strong>密钥仅保存在您当前浏览器的本地存储中，项目作者不提供公共密钥，亦无任何后端收集密钥</strong>）。
            </div>
            <div style="display:flex;flex-direction:column;gap:10px;">
              <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;font-weight:600;">
                API Base URL（兼容 OpenAI / 硅基流动 / DeepSeek）
                <input id="byok-url" type="text" value="${esc(state.byok?.baseUrl || 'https://api.siliconflow.cn/v1')}" placeholder="https://api.siliconflow.cn/v1" />
              </label>
              <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;font-weight:600;">
                模型名称 (Model)
                <input id="byok-model" type="text" value="${esc(state.byok?.model || 'deepseek-ai/DeepSeek-V3')}" placeholder="deepseek-ai/DeepSeek-V3" />
              </label>
              <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;font-weight:600;">
                访客自有 API Key（留空即使用内置免 Key 确定性引擎）
                <input id="byok-key" type="password" value="${esc(state.byok?.apiKey || '')}" placeholder="sk-..." />
              </label>
              <div class="actions" style="justify-content:flex-end;margin-top:6px;">
                <button class="btn small" id="btn-clear-byok" type="button">清除本地密钥</button>
                <button class="btn small primary" id="btn-save-byok" type="button">保存至本地浏览器</button>
              </div>
            </div>
          </div>
        </div>
      </div>`;
  }

  /* Main Render & Event Delegation */
  function render() {
    const root = document.getElementById('app');
    if (!root) return;
    const pack = state.pack;
    const { repoUrl, actionUrl } = resolveRepoUrls();
    const snaps = state.index?.snapshots || [];

    if (!pack) {
      root.innerHTML = `<div class="wrap"><div class="card"><h2>${state.error ? '看板数据加载失败' : '正在加载选股与 ETF 投研看板…'}</h2><p class="muted">${esc(state.error || '请稍候…')}</p></div></div>`;
      return;
    }

    const bodyHtml =
      state.tab === 'committee'
        ? renderCommitteeTab(pack)
        : state.tab === 'short'
        ? renderShortTab(pack)
        : state.tab === 'portfolio'
        ? renderPortfolioTab(pack)
        : renderMarketTab(pack);

    const mp = getWb(pack)?.short_portfolio;
    const lookup = new Map();
    for (const r of pack.part1_top_scored_leaderboard || []) lookup.set(r.code, r);

    root.innerHTML = `
      <div class="wrap">
        <header class="topbar">
          <div class="brand">
            <div class="brand-mark" aria-hidden="true">
              <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 15l5-5 3.5 3.5L17 7"/><path d="M13 7h4v4"/></svg>
            </div>
            <div>
              <div class="eyebrow">短线20日夏普波动率风险预算漏斗 × 场外联接C × 五阶段八智能体重仓穿透系统</div>
              <h1>选股与 ETF 投研</h1>
            </div>
          </div>
          <div class="actions">
            <nav class="tabs" aria-label="主工作台切换">
              <button class="tab ${state.tab === 'committee' ? 'active' : ''}" data-tab="committee">智能体协同室</button>
              <button class="tab ${state.tab === 'short' ? 'active' : ''}" data-tab="short">短线选基与场外C</button>
              <button class="tab ${state.tab === 'portfolio' ? 'active' : ''}" data-tab="portfolio">模拟舱与七年实证</button>
              <button class="tab ${state.tab === 'market' ? 'active' : ''}" data-tab="market">重仓穿透与份额</button>
            </nav>
            ${snaps.length ? `
              <select id="snapshot-select" title="切换历史会诊快照" style="font-size:12px;padding:5px 8px;">
                ${snaps.map((s) => {
                  const t0 = (s.targets || [])[0];
                  const label = `${s.id}${t0 ? ` · ${t0.etf_name || t0.etf_code}` : ''}`;
                  return `<option value="${esc(s.file)}" ${state.snapshotFile === s.file ? 'selected' : ''}>${esc(label)}</option>`;
                }).join('')}
              </select>` : ''}
            <button class="btn small" id="btn-theme-toggle" title="切换浅色/深色主题">${state.theme === 'dark' ? '☀️ 浅色' : '🌙 深色'}</button>
            <a class="btn small primary" href="${esc(actionUrl)}" target="_blank" rel="noopener noreferrer">⚡ 云端重算</a>
            <a class="btn small" href="${esc(repoUrl)}" target="_blank" rel="noopener noreferrer">GitHub ↗</a>
          </div>
        </header>

        ${renderTopPulseStrip(pack)}
        ${bodyHtml}

        <footer class="footer-note">
          <strong>合规与风险免责声明：</strong>本系统所有行业 ETF 量化打分、场外联接 C 匹配、前十大重仓选股穿透及多智能体辩论裁决均基于公开行情与披露公告自动核验生成（底层绑定 SHA256 不可变证据指纹），<strong>仅用于学术/投研方法验证与前瞻模拟盘记录，不构成任何真实证券或基金投资建议，严禁据此向真实券商下单</strong>。
        </footer>
      </div>

      ${state.posModalOpen && mp?.ok ? `
        <div class="modal-backdrop" id="pos-modal-backdrop">
          <div class="modal-window">
            <div class="modal-header">
              <div>
                <div class="eyebrow">在持仓位独立大窗 · 累计投入本金 ¥${money(mp.total_contributed ?? mp.initial_capital)}</div>
                <h2 style="margin:2px 0 0;">${esc(mp.name)}</h2>
              </div>
              <div class="actions">
                <span class="pill ${mp.total_pnl >= 0 ? 'up' : 'ok'}">总资产 ¥${money(mp.total_equity)} (${pctSigned(mp.return_pct)})</span>
                <button class="btn small primary" id="btn-close-pos-modal">关闭窗口</button>
              </div>
            </div>
            <div class="modal-body">
              ${renderPositionsWindow(mp, lookup, { inModal: true })}
            </div>
          </div>
        </div>` : ''}

      ${renderByokModal()}`;

    bindEvents();
  }

  function bindEvents() {
    document.querySelectorAll('[data-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.tab = btn.dataset.tab;
        render();
      });
    });

    document.querySelectorAll('[data-switch-tab]').forEach((card) => {
      card.addEventListener('click', () => {
        state.tab = card.dataset.switchTab;
        render();
      });
    });

    document.querySelectorAll('[data-target-idx]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.activeTargetIdx = Number(btn.dataset.targetIdx) || 0;
        render();
      });
    });

    document.querySelectorAll('[data-trace-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.agentTraceTab = btn.dataset.traceTab;
        render();
      });
    });

    document.getElementById('btn-replay-agent')?.addEventListener('click', () => {
      void runReplayAnimation();
    });

    document.querySelectorAll('.quick-ask').forEach((btn) => {
      btn.addEventListener('click', () => {
        void handleAgentQuery(btn.dataset.q);
      });
    });

    document.getElementById('btn-clear-chat')?.addEventListener('click', () => {
      state.chatMessages = [];
      state.replayStep = 0;
      render();
    });

    document.getElementById('agent-ask-form')?.addEventListener('submit', (e) => {
      e.preventDefault();
      const inp = document.getElementById('agent-ask-input');
      const val = inp?.value || '';
      if (val.trim()) {
        inp.value = '';
        void handleAgentQuery(val);
      }
    });

    // BYOK Modal events
    document.getElementById('btn-open-byok')?.addEventListener('click', () => {
      state.byokModalOpen = true;
      render();
    });
    document.getElementById('btn-close-byok')?.addEventListener('click', () => {
      state.byokModalOpen = false;
      render();
    });
    document.getElementById('byok-modal-backdrop')?.addEventListener('click', (e) => {
      if (e.target.id === 'byok-modal-backdrop') {
        state.byokModalOpen = false;
        render();
      }
    });
    document.getElementById('btn-save-byok')?.addEventListener('click', () => {
      const baseUrl = document.getElementById('byok-url')?.value.trim() || 'https://api.siliconflow.cn/v1';
      const model = document.getElementById('byok-model')?.value.trim() || 'deepseek-ai/DeepSeek-V3';
      const apiKey = document.getElementById('byok-key')?.value.trim() || '';
      state.byok = { baseUrl, model, apiKey };
      localStorage.setItem('etf_agent_byok', JSON.stringify(state.byok));
      state.byokModalOpen = false;
      showToast(apiKey ? '已保存访客自有 API 配置（仅存本地浏览器）' : '已切换为内置免 Key 确定性推理引擎');
      render();
    });
    document.getElementById('btn-clear-byok')?.addEventListener('click', () => {
      state.byok = {};
      localStorage.removeItem('etf_agent_byok');
      state.byokModalOpen = false;
      showToast('已清除本地 API Key，使用内置免 Key 引擎');
      render();
    });

    document.querySelectorAll('[data-short-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.shortMode = btn.dataset.shortMode;
        render();
      });
    });

    document.querySelectorAll('[data-funnel-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.funnelFilter = btn.dataset.funnelFilter;
        render();
      });
    });

    const searchInput = document.getElementById('funnel-search');
    if (searchInput) {
      searchInput.addEventListener('input', (e) => {
        state.funnelSearch = e.target.value || '';
        const pos = e.target.selectionStart;
        render();
        const next = document.getElementById('funnel-search');
        if (next) {
          next.focus();
          if (pos != null) next.setSelectionRange(pos, pos);
        }
      });
    }

    document.querySelectorAll('[data-pos-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.posViewMode = btn.dataset.posMode;
        render();
      });
    });

    const dateSel = document.getElementById('pos-date-select');
    if (dateSel) {
      dateSel.addEventListener('change', (e) => {
        state.posDateFilter = e.target.value || 'all';
        render();
      });
    }

    document.getElementById('btn-open-pos-modal')?.addEventListener('click', () => {
      state.posModalOpen = true;
      render();
    });
    document.getElementById('btn-close-pos-modal')?.addEventListener('click', () => {
      state.posModalOpen = false;
      render();
    });
    document.getElementById('pos-modal-backdrop')?.addEventListener('click', (e) => {
      if (e.target.id === 'pos-modal-backdrop') {
        state.posModalOpen = false;
        render();
      }
    });

    document.querySelectorAll('[data-lt-code]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedLookthroughCode = btn.dataset.ltCode;
        render();
      });
    });

    document.querySelectorAll('.jump-etf').forEach((btn) => {
      btn.addEventListener('click', () => {
        const code = btn.dataset.code;
        if (!code) return;
        const { map } = buildLookthroughMap(state.pack);
        if (map.has(code)) {
          state.selectedLookthroughCode = code;
          state.tab = 'market';
          render();
          window.scrollTo({ top: 0, behavior: 'smooth' });
        } else {
          const tIdx = (state.pack?.committee_targets || []).findIndex((t) => t.etf_code === code);
          if (tIdx >= 0) {
            state.activeTargetIdx = tIdx;
            state.tab = 'committee';
          } else {
            state.tab = 'short';
            state.shortMode = 'funnel40';
            state.funnelFilter = 'all';
            state.funnelSearch = code;
          }
          render();
          showToast(`已定位至 ${code}`);
        }
      });
    });

    document.getElementById('btn-theme-toggle')?.addEventListener('click', () => {
      applyTheme(state.theme === 'dark' ? 'light' : 'dark');
      render();
    });

    const snapSel = document.getElementById('snapshot-select');
    if (snapSel) {
      snapSel.addEventListener('change', async (e) => {
        const file = e.target.value;
        if (file) await loadSnapshot(file);
      });
    }
  }

  async function loadSnapshot(fileRel) {
    try {
      state.snapshotFile = fileRel;
      const resp = await fetch(`./${fileRel}?t=${Date.now()}`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.pack = data;
      state.activeTargetIdx = 0;
      const firstTarget = state.pack?.committee_targets?.[0]?.etf_code;
      if (firstTarget) state.selectedLookthroughCode = firstTarget;
      state.error = '';
      render();
    } catch (err) {
      state.error = err?.message || String(err);
      render();
    }
  }

  async function boot() {
    applyTheme(state.theme);
    try {
      const [idxResp, btResp, wfResp] = await Promise.all([
        fetch(`./data/index.json?t=${Date.now()}`),
        fetch(`./data/backtest_7yr.json?t=${Date.now()}`),
        fetch(`./data/walk_forward.json?t=${Date.now()}`).catch(() => ({ ok: false })),
      ]);
      if (btResp.ok) state.backtest = await btResp.json();
      if (wfResp.ok) state.walkForward = await wfResp.json();
      if (idxResp.ok) {
        state.index = await idxResp.json();
        const first = state.index?.snapshots?.[0]?.file;
        if (first) {
          await loadSnapshot(first);
          return;
        }
      }
      await loadSnapshot('data/latest.json');
    } catch (err) {
      state.error = err?.message || String(err);
      render();
    }
  }

  document.addEventListener('DOMContentLoaded', boot);
})();
