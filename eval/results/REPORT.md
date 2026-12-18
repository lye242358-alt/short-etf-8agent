# 公告风险定性评测报告

- 生成时间：`2026-12-18T15:39:42`
- LLM：`未配置（离线模式）`

## 数据集：real_announcements（n=0，参照=pending_review）

暂无可评测样本（请先在 labeling_sheet.csv 中复核并把 reviewed 改为 1）。

## 数据集：challenge_synthetic（n=30，参照=designed_gold）

| 引擎 | 护栏 | 准确率 | Macro-F1 | 风险召回 | 漏雷率 | 重大召回 | 误报率 | 误否决率 | 回退 | 护栏触发 | 调用 | tokens/条 |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| rule | ✓ | 23.3% | 26.7% | 36.8% | 63.2% | 20.0% | 54.5% | 9.1% | 0 | 0 | 0 | 0.0 |

<details><summary>rule（护栏） 错例 23 条</summary>

| id | 标题 | 金标 | 预测 | 规则 | 陷阱/护栏 |
| :-- | :-- | :-- | :-- | :-- | :-- |
| ch03 | 示例电子:2026年年度业绩预亏公告 | severe | caution | caution | 典型重大风险 |
| ch04 | 示例电子:关于控股股东拟减持公司股份不超过3%的预披露公告 | severe | caution | caution | 大比例减持 |
| ch05 | 示例半导体:关于终止重大资产重组事项的公告 | severe | neutral | neutral | 规则词表外的重大风险（漏报陷阱） |
| ch06 | 示例半导体:2026年度审计机构出具保留意见审计报告的专项说明 | severe | neutral | neutral | 规则词表外的重大风险（漏报陷阱） |
| ch07 | 示例医药:关于子公司发生安全生产事故的公告 | severe | neutral | neutral | 规则词表外的重大风险（漏报陷阱） |
| ch08 | 示例医药:关于实际控制人被采取留置措施的公告 | severe | neutral | neutral | 规则词表外的重大风险（漏报陷阱） |
| ch09 | 示例新能源:2026年前三季度业绩预告修正公告（向下修正） | severe | caution | caution | 大幅下修 |
| ch10 | 示例新能源:关于收到上海证券交易所问询函的公告 | caution | neutral | neutral | 词表外温和风险 |
| ch11 | 示例食品:关于收到深圳证券交易所关注函的公告 | caution | neutral | neutral | 词表外温和风险 |
| ch12 | 示例食品:关于副总经理辞职的公告 | caution | neutral | neutral | 词表外温和风险 |
| ch13 | 示例家电:关于首次公开发行限售股上市流通的提示性公告 | caution | neutral | neutral | 解禁换说法（上市流通） |
| ch14 | 示例家电:股票交易异常波动公告 | caution | neutral | neutral | 词表外温和风险 |
| ch17 | 示例软件:关于立案调查事项结案暨收到中国证监会不予处罚决定书的公告 | positive | severe | severe | 命中“立案/处罚”但实为利空出尽（误报陷阱，护栏会把 LLM 卡在 caution） |
| ch18 | 示例通信:关于回购注销部分限制性股票减少注册资本暨通知债权人的公告 | neutral | positive | positive | 回购注销≠二级市场回购（误报陷阱） |
| ch19 | 示例通信:关于股东减持计划期限届满暨实施结果的公告 | neutral | caution | caution | 减持完毕（误报陷阱） |
| ch20 | 示例通信:关于控股股东部分股份解除质押的公告 | neutral | caution | caution | 解除质押（误报陷阱） |
| ch21 | 示例证券:关于子公司诉讼事项撤诉的公告 | neutral | caution | caution | 诉讼撤诉（误报陷阱） |
| ch22 | 示例证券:关于计提资产减值准备转回的公告 | neutral | caution | caution | 减值转回（误报陷阱） |
| ch23 | 示例证券:关于风险提示公告的更正公告 | neutral | caution | caution | 更正类程序公告 |
| ch26 | 示例汽车:关于签订日常经营重大合同的公告 | positive | neutral | neutral | 词表外利好 |
| ch27 | 示例军工:关于突破性进展传闻的澄清公告 | caution | positive | positive | 命中“突破”但实为澄清（误报陷阱） |
| ch28 | 示例军工:关于预中标结果被取消的公告 | caution | positive | positive | 命中“中标”但为负面（误报陷阱） |
| ch29 | 示例军工:关于对外担保逾期的公告 | severe | neutral | neutral | 词表外重大风险（漏报陷阱） |

</details>

