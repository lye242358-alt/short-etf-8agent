# 短线（20 日）行业 ETF 投研 Agent：量化漏斗 × 重仓穿透 × LLM 公告风险定性

> **在线工作台（GitHub Pages）**：https://lye242358-alt.github.io/short-etf-8agent/
> **一句话定位**：规则引擎负责“买哪个、买多少、何时走”，保证可复现、可回测；LLM 只负责规则最不擅长、又能离线评测的一件事——**判断重仓股公告到底是不是风险**，并且受“只能加严”的护栏约束。
> 产品思考与复盘见 [product/PRD.md](./product/PRD.md)；全部规则见 [strategy_spec.md](./strategy_spec.md)。
> **看不懂先读 [先读这个_白话说明.md](./先读这个_白话说明.md)；每天只需要看 `reports/日期_今日执行卡.md`。**

> [!TIP]
> **Agent 层第一个被数据证明的正贡献**：「重仓龙头先于 ETF 跌破 MA20 就降半仓」。用 153 只 ETF 的历史季度持仓做回测，全周期夏普从 1.00 升到 **1.09**，最大回撤从 −22.9% 收窄到 **−19.5%**，总收益基本不变；训练期和测试期都通过了事先定好的标准。见 [research/REPORT_committee_rules.md](./research/REPORT_committee_rules.md)。

---

## 1. 架构：谁在做决定

```mermaid
flowchart LR
    Q["第一关：量化漏斗（确定性）<br/>MA20/RRG/拥挤度/波动率定仓"] -->|"未过线：0%，短路，不调用 LLM"| X["空仓：短融/货基"]
    Q -->|"过线"| E["上游取证（JS）<br/>前三大龙头日线/财报/45日公告 + SHA256"]
    E --> A["公告风险智能体<br/>rule | single | debate"]
    A --> G{"护栏<br/>LLM 只能加严"}
    E --> R["规则检查<br/>MA20 背离/扣非/ATR/拥挤度"]
    G --> V["主控裁决（确定性公式）<br/>0% / 50% / 100% × 波动率预算"]
    R --> V
    V --> T["执行卡：场内止损线 + 场外联接C"]
```

| 角色 | 引擎 | 说明 |
| :--- | :--- | :--- |
| 量价与背离 · 龙头破位降仓 | 确定性规则 | **已回测验证有效** |
| 风控反证官 · 公告定性 | **LLM**（`single` 或 `debate`：分析员 → 反方 → 裁判）+ 规则兜底 | 唯一由 LLM 影响仓位的环节 |
| 主控裁决 | 规则公式（`agents/verdict.py`）+ 可选 LLM 叙述 | LLM 叙述不改变任何数字 |
| 数据审计 / 行业 / 基本面 / 估值 / 量价 / 执行顾问 | 确定性规则模板 | 在报告、JSON（`engine` 字段）和网页上如实标注 |

**护栏**（`strategy_spec.json → announcement_risk.guardrails`）：

1. LLM 可以随时把风险升级。
2. 规则命中“立案/调查/退市/违规/处罚”的，LLM 最多降到 `caution`。
3. 单个 Agent 不能把规则判定的风险降级；debate 中反方与裁判都同意才允许降级，并且留痕。

**可观测性**：每次会诊都会记录以下内容，写入 `docs/data/latest.json`，网页上可以回放：

- 每个阶段的真实状态（`completed / skipped / failed`）、耗时和失败原因（`StepRunner`）；
- 上游工具回执及其 SHA256；
- 每条公告的规则标签、LLM 标签、最终标签和触发的护栏；
- LLM 调用次数与 token 数；
- 与纯规则裁决的差异（`decision_delta_vs_rule_only`）。

---

## 2. 公告风险评测（LLM 是否值得用）

```bash
python3 eval/build_dataset.py   # 从本地证据缓存抽取 200 条真实公告 → eval/data/labeling_sheet.csv
python3 eval/run_eval.py        # 有 API Key 时跑 rule / single / debate（含/不含护栏）；没有时只跑规则
```

| 数据集 | 说明 | 金标状态 |
| :--- | :--- | :--- |
| 真实公告 200 条（18 家公司） | 来自运行时证据缓存，已附助手预标注 | **待人工复核**（把 `reviewed` 改为 1 才会计入评测） |
| 压力测试 30 条 | 合成标题，专门设计误报/漏报陷阱（如“回购注销”“终止重大资产重组”“不予处罚决定书”） | 由设计给定 |

**规则基线（压力测试集，n=30）**：准确率 23.3%，风险召回 36.8%（**漏雷率 63.2%**），重大风险召回 20.0%，误报率 54.5%，误否决率 9.1%。规则的短板很明确，LLM 的对照结果需要配置 API Key 后运行 `run_eval.py` 生成（报告：[eval/results/REPORT.md](./eval/results/REPORT.md)）。

> [!IMPORTANT]
> 在人工复核完真实公告金标、并实际跑出 single/debate 的结果之前，不要对外宣称“LLM 提升了 X%”。

---

## 3. 回测：样本内与样本外并列披露

口径：T−1 收盘出信号，T 日开盘成交，单边 10bp；4 份子仓位错峰，取 5 个起始相位的平均值；标的为 155 只行业 ETF 指数代表；**LLM 层不进回测**（避免预训练语料带来的前视偏差）。

| 口径 | 区间 | 夏普 | 索提诺 | 累计收益 | 最大回撤 | 同期沪深300 |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| 全周期（**样本内**：参数在全样本上迭代过） | 2020-01 ~ 2026-11 | 1.00 | 1.52 | +102.23% | −22.90% | +8.23% |
| Walk-forward 训练期（网格选参） | 2020-01 ~ 2023-12 | 0.78 | 1.13 | +33.98% | −16.23% | −12.00% |
| **Walk-forward 测试期（样本外，一次性验证）** | 2024-01 ~ 2026-11 | **1.44** | 2.40 | +55.35% | −11.22% | +24.77% |

**怎么读这些数字**：

- 81 组参数在测试期的夏普全部落在 1.21–1.74 之间，训练期与测试期夏普的秩相关只有 0.04。这说明**结果对这 4 个参数不敏感**，收益主要来自策略结构（趋势 + 拥挤度过滤 + 波动率定仓）和 2025 年的行情，而不是精调参数“调”出来的。反过来，也说明网格选参几乎没有增加价值。
- 年度表现分化很大：2022、2023 年亏损，2024 年跑输沪深300约 19 个百分点，2025 年 +46%。**收益高度依赖趋势行情。**
- 尚未解决的偏差：标的池来自 2026-11 的快照（幸存者偏差）；打分权重、止盈阈值等结构性选择是在全样本上形成的。799 只全量动态池检验（2023-07 起）的夏普为 1.23，可以作为部分佐证。

**v1.0 修复的数据问题**：旧下载逻辑因接口只返回“截至结束日的最近 640 根 K 线”，导致 **2024-01-02 至 2024-04-08 的日线在约 120 只 ETF（含基准 510300）中整段缺失**，回测把 3 个月的涨跌压缩成“一天”。修复后全周期夏普从 1.06 降到 1.00，最大回撤从 −21.39% 变为 −22.90%。现在每次回测都会输出 `data_integrity` 缺口审计。

---

## 4. 快速运行

零第三方依赖：Python ≥ 3.10 标准库，Node.js ≥ 20 标准库。

```bash
python3 -m unittest discover -s tests -v            # 离线单元测试（含伪 LLM，覆盖护栏/短路/裁决变化）
python3 reproduce_backtest_7yr.py [--repair-bars]   # 全周期回测 + 前缀截断检验 + 数据缺口审计
python3 walk_forward.py                             # 样本外检验 → data/walk_forward.json
python3 research/committee_rule_backtest.py         # 委员会降仓规则回测（历史持仓 + 个股日线）
python3 short_etf_agent.py [--codes 159516] [--risk-engine rule|single|debate]
python3 -m http.server 8080 --directory docs        # 本地预览工作台
```

LLM 配置（可选，只从环境变量读取）：`SILICONFLOW_API_KEY` 或 `OPENAI_API_KEY`，以及 `SHORT_AGENT_BASE_URL`、`SHORT_AGENT_MODEL`（默认 `deepseek-ai/DeepSeek-V3`）。调用结果缓存在 `.cache/llm/`，保证评测可复现。

## 5. 目录

```
agents/        orchestrator.py（StepRunner 编排） announcement_risk.py（公告定性+护栏） verdict.py（裁决） llm.py
engine/        js 取证管线 / py 量化引擎
eval/          build_dataset.py  run_eval.py  data/（标注表、压力集）  results/
product/       PRD.md（用户、指标、决策取舍、复盘、路线图）
strategy_spec.json / .md   唯一规则源
reproduce_backtest_7yr.py  walk_forward.py  short_etf_agent.py
tests/         离线单元测试
```

## 6. 已知局限

- 公告只看标题，没有读正文；真实公告的金标尚待人工复核。
- 前瞻模拟盘（`data/short_ledger.json`）仍是旧规则 v0（Top2 / 四维 ≥ 70 / 拥挤度 ≤ 85%），为了不改写前瞻记录而冻结，差异见 strategy_spec.md §4。
- 回测的标的池存在幸存者偏差；样本外区间只有约 2.9 年。

## ⚠️ 合规声明

本项目仅用于投研方法验证和模拟盘记录，**不构成任何证券或基金投资建议，严禁据此向真实券商下单**。
