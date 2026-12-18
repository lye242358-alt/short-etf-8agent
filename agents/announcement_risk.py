"""公告风险定性智能体（Announcement Risk Agent）—— 本项目中 LLM 真正参与决策的环节。

为什么选这个决策点：
- 规则（关键词正则）在公告标题上误报/漏报都很典型：「回购注销限制性股票」被当成利好回购、
  「减持计划实施完毕」被当成新增减持、「收到问询函」「终止重大资产重组」却完全不在词表里。
- 这类判断需要语义理解，而且错误代价不对称（漏掉立案调查远比误报一次严重），适合用
  「LLM 定性 + 规则护栏 + 多角色质询」来做，并且可以离线标注、量化评测。

三种引擎（同一接口，便于 eval/run_eval.py 对比）：
- rule   : 关键词正则（与 engine/js/short-committee-service.mjs 保持同一词表）
- single : 单个 LLM 分析员一次性定性
- debate : 分析员 -> 反方质询员（专找误报/漏报）-> 裁判，三次调用

护栏（guardrails，读取 strategy_spec.json）：
- LLM 可以随时升级风险；
- 规则命中「立案/调查/退市/违规/处罚」的 severe，LLM 最多降到 caution，不能降为 neutral；
- 单 Agent 不得把规则 caution 降级；只有 debate 中反方与裁判一致时才允许降级，并留痕。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .llm import LLMClient, extract_json

SPEC = json.loads((Path(__file__).resolve().parent.parent / "strategy_spec.json").read_text(encoding="utf-8"))
GUARD = SPEC["announcement_risk"]["guardrails"]
LABELS = tuple(SPEC["announcement_risk"]["labels"])
SEVERITY = {"positive": 0, "neutral": 1, "caution": 2, "severe": 3}

# 与 engine/js/short-committee-service.mjs 同步的词表
SEVERE_RE = re.compile(r"(立案|调查|退市|违规|处罚)")
NEGATIVE_RE = re.compile(r"(立案|调查|违规|警示函|处罚|减持|质押|冻结|诉讼|仲裁|预亏|亏损扩大|下修|计提|减值|退市|风险提示|解禁)")
POSITIVE_RE = re.compile(r"(回购|增持|预增|扭亏|中标|大单|获批|突破|分红|派息|新高)")

LABEL_GUIDE = """标签定义（站在「短线 20 个交易日持有该公司所在行业 ETF」的风控视角）：
- severe  ：足以一票否决的重大负面——立案调查、行政处罚/重大违规、退市风险警示、重大业绩预亏或大幅下修、
            控股股东/实控人大比例减持计划、审计非标意见、重大资产重组终止且影响主业、重大安全/质量事故。
- caution ：温和负面或不确定性——一般比例减持计划、股份质押/冻结、限售解禁、资产减值计提、一般诉讼仲裁、
            监管问询/关注函、股价异常波动风险提示、高管离任等。
- neutral ：例行治理与程序性公告——董事会/监事会决议、股东大会通知、业绩说明会、章程修订、常规关联交易、
            回购注销限制性股票（不是二级市场回购）、减持计划实施完毕/期限届满、募集资金常规管理等。
- positive：实质利好——二级市场回购或增持计划、业绩预增/扭亏、重大中标/订单、产品获批、提高分红等。
只依据标题文字判断，信息不足时选更保守但不过度的标签，不得编造标题外事实。"""


def rule_classify(title: str) -> dict:
    t = str(title or "")
    if SEVERE_RE.search(t):
        return {"label": "severe", "reason": f"命中重大风险词：{SEVERE_RE.search(t).group(1)}", "engine": "rule"}
    m = NEGATIVE_RE.search(t)
    if m:
        return {"label": "caution", "reason": f"命中负面词：{m.group(1)}", "engine": "rule"}
    m = POSITIVE_RE.search(t)
    if m:
        return {"label": "positive", "reason": f"命中利好词：{m.group(1)}", "engine": "rule"}
    return {"label": "neutral", "reason": "未命中词表", "engine": "rule"}


def _norm(label) -> str | None:
    s = str(label or "").strip().lower()
    return s if s in LABELS else None


def _items_block(items: list[dict]) -> str:
    return "\n".join(f'{it["id"]}\t{it.get("company") or it.get("symbol") or ""}\t{it["title"]}' for it in items)


def _single_pass(items: list[dict], client: LLMClient, role: str = "analyst") -> dict[str, dict]:
    sys = "你是 A 股公告风险分析员。" + LABEL_GUIDE + '\n只输出 JSON 数组：[{"id":"...","label":"severe|caution|neutral|positive","reason":"<=30字"}]'
    user = "逐条定性以下公告（id\\t公司\\t标题）：\n" + _items_block(items)
    out = extract_json(client.chat([{"role": "system", "content": sys}, {"role": "user", "content": user}], role=role))
    res: dict[str, dict] = {}
    for row in out if isinstance(out, list) else []:
        if isinstance(row, dict) and _norm(row.get("label")) and str(row.get("id")) in {it["id"] for it in items}:
            res[str(row["id"])] = {"label": _norm(row["label"]), "reason": str(row.get("reason") or "")[:80]}
    return res


def _debate(items: list[dict], client: LLMClient) -> dict[str, dict]:
    analyst = _single_pass(items, client, role="analyst")
    if not analyst:
        return {}
    draft = "\n".join(
        f'{it["id"]}\t{it["title"]}\t分析员={analyst.get(it["id"], {}).get("label", "缺失")}（{analyst.get(it["id"], {}).get("reason", "")}）'
        for it in items
    )
    critic_sys = (
        "你是风控反方质询员（Devil's Advocate）。" + LABEL_GUIDE +
        "\n逐条审查分析员结论，专门寻找两类错误：①漏雷（把实质风险判为 neutral/positive）；②误报（把程序性公告、回购注销、减持完毕等判为风险）。"
        '\n只对你不同意的条目输出 JSON 数组：[{"id":"...","proposed_label":"...","argument":"<=40字"}]；全部同意输出 []。'
    )
    critic = extract_json(client.chat(
        [{"role": "system", "content": critic_sys}, {"role": "user", "content": draft}], role="critic"))
    challenges = {str(c["id"]): c for c in (critic if isinstance(critic, list) else [])
                  if isinstance(c, dict) and _norm(c.get("proposed_label"))}
    if not challenges:
        return {k: {**v, "critic_agreed": True} for k, v in analyst.items()}
    judge_sys = (
        "你是裁判。" + LABEL_GUIDE +
        "\n对每条有争议的公告，在分析员与反方之间裁决，可采纳任一方或给出第三个标签。"
        '\n只输出 JSON 数组：[{"id":"...","label":"...","reason":"<=30字","sided_with":"analyst|critic|other"}]'
    )
    disputed = "\n".join(
        f'{cid}\t{next((it["title"] for it in items if it["id"] == cid), "")}\t分析员={analyst.get(cid, {}).get("label")}\t'
        f'反方={c["proposed_label"]}（{c.get("argument", "")}）'
        for cid, c in challenges.items()
    )
    judge = extract_json(client.chat(
        [{"role": "system", "content": judge_sys}, {"role": "user", "content": disputed}], role="judge"))
    final = {k: {**v, "critic_agreed": k not in challenges} for k, v in analyst.items()}
    for row in judge if isinstance(judge, list) else []:
        if isinstance(row, dict) and _norm(row.get("label")) and str(row.get("id")) in challenges:
            cid = str(row["id"])
            final[cid] = {
                "label": _norm(row["label"]),
                "reason": str(row.get("reason") or "")[:80],
                "critic_agreed": _norm(row["label"]) == _norm(challenges[cid]["proposed_label"]),
                "disputed": True,
            }
    return final


def apply_guardrails(rule_label: str, llm_label: str, engine: str, critic_agreed: bool) -> tuple[str, str | None]:
    """返回 (最终标签, 触发的护栏说明或 None)。"""
    r, l = SEVERITY[rule_label], SEVERITY[llm_label]
    if l >= r:
        return llm_label, None  # 升级或一致：总是允许
    if rule_label == "severe":
        floor = GUARD.get("rule_severe_floor", "caution")
        if SEVERITY[llm_label] < SEVERITY[floor]:
            return floor, f"规则命中重大风险词，LLM 最多降至 {floor}"
        return llm_label, None
    if rule_label == "caution" and llm_label in ("neutral", "positive"):
        if engine == "single" and not GUARD.get("single_agent_can_deescalate", False):
            return "caution", "单 Agent 无权降级规则风险"
        if engine == "debate" and not (GUARD.get("debate_can_deescalate_caution", True) and critic_agreed):
            return "caution", "反方未同意，降级被拒"
    return llm_label, None


def classify(items: list[dict], engine: str = "rule", client: LLMClient | None = None,
             guarded: bool = True, batch_size: int = 20) -> list[dict]:
    """items: [{"id","title","company"?,"symbol"?}] -> 每条附带 rule/llm/final 标签。

    LLM 不可用或解析失败的条目会显式回退到 rule，并标注 fallback=True，绝不静默补值。
    """
    client = client or LLMClient.from_env()
    results: list[dict] = []
    llm_out: dict[str, dict] = {}
    if engine in ("single", "debate") and client.available:
        for k in range(0, len(items), batch_size):
            chunk = items[k:k + batch_size]
            llm_out.update(_single_pass(chunk, client) if engine == "single" else _debate(chunk, client))
    for it in items:
        rr = rule_classify(it["title"])
        row = {"id": it["id"], "title": it["title"], "rule_label": rr["label"], "rule_reason": rr["reason"]}
        lo = llm_out.get(it["id"])
        if engine == "rule":
            row.update(engine="rule", label=rr["label"], reason=rr["reason"], fallback=False, guardrail=None)
        elif lo is None:
            row.update(engine=engine, label=rr["label"], reason="LLM 不可用/解析失败，回退规则：" + rr["reason"],
                       fallback=True, guardrail=None)
        else:
            final, note = (apply_guardrails(rr["label"], lo["label"], engine, bool(lo.get("critic_agreed", False)))
                           if guarded else (lo["label"], None))
            row.update(engine=engine, llm_label=lo["label"], label=final, reason=lo.get("reason", ""),
                       fallback=False, guardrail=note, disputed=bool(lo.get("disputed")))
        results.append(row)
    return results


def resolve_engine(requested: str | None, client: LLMClient) -> str:
    """auto：有 Key 走 debate，没有走 rule。"""
    req = (requested or "auto").strip().lower()
    if req == "auto":
        return "debate" if client.available else "rule"
    return req if req in ("rule", "single", "debate") else "rule"
