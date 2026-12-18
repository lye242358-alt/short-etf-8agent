"""离线单元测试（无需 API Key / 网络）：python3 -m unittest discover -s tests -v"""
from __future__ import annotations

import copy
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents.announcement_risk import apply_guardrails, classify, rule_classify  # noqa: E402
from agents.llm import LLMCallRecord, LLMClient, extract_json  # noqa: E402
from agents.orchestrator import MultiAgentOrchestrator  # noqa: E402


class FakeLLM(LLMClient):
    """按标题关键词给出“LLM”标签；critic 对含「减持完毕」的条目提出降级，用于覆盖 debate 分支。"""

    def __init__(self, critic_agrees_deescalation: bool = True):
        super().__init__(api_key="fake", model="fake-llm")
        self.critic_agrees = critic_agrees_deescalation

    def chat(self, messages, role="llm"):
        self.calls.append(LLMCallRecord(role, True, False, 1, 100, 20))
        user = messages[-1]["content"]
        rows = [ln.split("\t") for ln in user.splitlines() if "\t" in ln]
        if role == "analyst":
            out = []
            for r in rows:
                iid, title = r[0], r[-1]
                lab = "severe" if ("立案" in title or "终止重大资产重组" in title) else \
                      "caution" if "减持" in title else \
                      "neutral" if "回购注销" in title else "neutral"
                out.append({"id": iid, "label": lab, "reason": "fake"})
            return json.dumps(out, ensure_ascii=False)
        if role == "critic":
            out = [{"id": r[0], "proposed_label": "neutral", "argument": "减持已完毕"} for r in rows if "实施完毕" in r[1]]
            return json.dumps(out, ensure_ascii=False)
        if role == "judge":
            out = [{"id": r[0], "label": "neutral" if self.critic_agrees else "caution", "reason": "fake judge"} for r in rows]
            return json.dumps(out, ensure_ascii=False)
        return "叙述"


class TestAnnouncementRisk(unittest.TestCase):
    def test_rule_known_false_positive(self):
        self.assertEqual(rule_classify("关于回购注销部分限制性股票的公告")["label"], "positive")  # 规则误报，评测要暴露它
        self.assertEqual(rule_classify("关于收到立案告知书的公告")["label"], "severe")
        self.assertEqual(rule_classify("关于终止重大资产重组的公告")["label"], "neutral")  # 规则漏报

    def test_guardrails(self):
        self.assertEqual(apply_guardrails("severe", "neutral", "debate", True)[0], "caution")
        self.assertEqual(apply_guardrails("caution", "neutral", "single", True)[0], "caution")
        self.assertEqual(apply_guardrails("caution", "neutral", "debate", False)[0], "caution")
        self.assertEqual(apply_guardrails("caution", "neutral", "debate", True)[0], "neutral")
        self.assertEqual(apply_guardrails("neutral", "severe", "single", False)[0], "severe")

    def test_single_and_debate(self):
        items = [{"id": "a", "title": "示例:关于终止重大资产重组的公告"},
                 {"id": "b", "title": "示例:关于股东减持计划实施完毕的公告"},
                 {"id": "c", "title": "示例:关于回购注销限制性股票的公告"}]
        single = {r["id"]: r for r in classify(items, engine="single", client=FakeLLM())}
        self.assertEqual(single["a"]["label"], "severe")       # LLM 补上规则漏报
        self.assertEqual(single["b"]["label"], "caution")      # 单 Agent 不能降级
        self.assertEqual(single["c"]["label"], "neutral")      # 纠正规则误报（positive→neutral 是“降级”但规则非风险类，允许）
        debate = {r["id"]: r for r in classify(items, engine="debate", client=FakeLLM(True))}
        self.assertEqual(debate["b"]["label"], "neutral")      # 反方+裁判一致 → 允许降级
        debate2 = {r["id"]: r for r in classify(items, engine="debate", client=FakeLLM(False))}
        self.assertEqual(debate2["b"]["label"], "caution")

    def test_offline_fallback(self):
        res = classify([{"id": "x", "title": "关于收到立案告知书的公告"}], engine="debate", client=LLMClient())
        self.assertTrue(res[0]["fallback"])
        self.assertEqual(res[0]["label"], "severe")

    def test_extract_json(self):
        self.assertEqual(extract_json('```json\n[{"id":"1"}]\n```'), [{"id": "1"}])


def _sample_target() -> dict:
    latest = json.loads((ROOT / "docs" / "data" / "latest.json").read_text(encoding="utf-8"))
    t = copy.deepcopy((latest.get("committee_targets") or [])[0])
    ev = t.setdefault("part2_eight_role_evidence_pack", {})
    ev["baseline_synergy_verdict"] = ev.get("rule_only_verdict") or ev.get("baseline_synergy_verdict") or {}
    return t


class TestOrchestrator(unittest.TestCase):
    def setUp(self):
        self.t = _sample_target()
        q = self.t.setdefault("part1_quant_verdict", {})
        q["pure_signal_passed"] = True
        q["atr_pct"] = 1.0
        q["crowd_pct"] = 30
        leaders = self.t["part2_eight_role_evidence_pack"]["core_leaders_evidence"]
        for ld in leaders:
            ld.setdefault("technical_alignment", {})["below_ma20"] = False
            ld["pe_ttm"] = 20
            ld["latest_finance_summary"] = {"latest_period": "2026Q3", "metrics": {}}
            ld.setdefault("recent_45d_signals", {})["announcements"] = [{"date": "2026-12-01", "title": "董事会决议公告"}]
        leaders[0]["weight_pct"] = 9.0

    def test_real_step_status_and_rule_mode(self):
        res = MultiAgentOrchestrator(risk_engine="rule", client=LLMClient()).run_target_session(self.t, "2026-12-18")
        s = res["agent_session"]
        self.assertEqual(s["mode"], "deterministic_rule_engine")
        statuses = {p["phase"]: p["status"] for p in s["plan_dag"]}
        self.assertEqual(statuses["LEADER_RESOLUTION"], "completed")
        self.assertEqual(statuses["LEADER_NARRATIVE"], "skipped")
        self.assertEqual(res["final_verdict"]["verdict_code"], "RESONANCE_PASS")

    def test_llm_catches_missed_risk_and_changes_decision(self):
        ld0 = self.t["part2_eight_role_evidence_pack"]["core_leaders_evidence"][0]
        ld0["recent_45d_signals"]["announcements"].append({"date": "2026-12-10", "title": "关于终止重大资产重组的公告"})
        self.t["part2_eight_role_evidence_pack"]["baseline_synergy_verdict"] = {"verdict_code": "RESONANCE_PASS", "recommended_position_ratio": 1.0}
        rule = MultiAgentOrchestrator(risk_engine="rule", client=LLMClient()).run_target_session(copy.deepcopy(self.t), "2026-12-18")
        self.assertEqual(rule["final_verdict"]["verdict_code"], "RESONANCE_PASS")   # 规则漏掉
        llm = MultiAgentOrchestrator(risk_engine="debate", client=FakeLLM()).run_target_session(copy.deepcopy(self.t), "2026-12-18")
        self.assertEqual(llm["final_verdict"]["verdict_code"], "RISK_VETO")
        self.assertIsNotNone(llm["agent_session"]["decision_delta_vs_rule_only"])
        self.assertEqual(llm["agent_session"]["mode"], "hybrid_rule_plus_llm")
        self.assertGreater(llm["agent_session"]["llm_usage"]["calls"], 0)

    def test_quant_blocked_short_circuits_llm(self):
        self.t["part1_quant_verdict"]["pure_signal_passed"] = False
        fake = FakeLLM()
        res = MultiAgentOrchestrator(risk_engine="debate", client=fake).run_target_session(self.t, "2026-12-18")
        self.assertEqual(res["final_verdict"]["verdict_code"], "QUANT_BLOCKED")
        self.assertEqual(res["agent_session"]["announcement_risk_engine"], "rule")
        self.assertEqual(len(fake.calls), 0)


class TestExecCardAndModes(unittest.TestCase):
    def test_card_and_info_mode(self):
        import agents.verdict as V
        from agents.exec_card import build_card, render_cards_md
        t = _sample_target()
        q = t.setdefault("part1_quant_verdict", {})
        q.update(pure_signal_passed=True, atr_pct=1.0, crowd_pct=30)
        leaders = t["part2_eight_role_evidence_pack"]["core_leaders_evidence"]
        for ld in leaders:
            ld.setdefault("technical_alignment", {})["below_ma20"] = True
            ld["pe_ttm"] = 20
            ld["latest_finance_summary"] = {"metrics": {}}
        v = V.compute_verdict(t, leaders, {})
        self.assertEqual(v["verdict_code"], "DIVERGENCE_HALF")
        old = V.CFG["divergence_rule_mode"]
        V.CFG["divergence_rule_mode"] = "info"
        try:
            v2 = V.compute_verdict(t, leaders, {})
            self.assertEqual(v2["verdict_code"], "RESONANCE_PASS")
            self.assertTrue(v2["info_only"])
        finally:
            V.CFG["divergence_rule_mode"] = old
        t["part2_eight_role_evidence_pack"]["baseline_synergy_verdict"] = v
        card = build_card(t)
        self.assertIn("买入", card["action"])
        self.assertEqual(len(card["exit_rules"]), 3)
        self.assertIn("今日执行卡", render_cards_md({"trading_day": "2026-12-18", "committee_targets": [t]}))


if __name__ == "__main__":
    unittest.main()
