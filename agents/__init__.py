"""Stateful Multi-Agent Architecture for Short-Term (20d) ETF & Constituent Stock Research."""
from .specs import AGENT_SPECS, get_agent_specs_list
from .orchestrator import MultiAgentOrchestrator, StepRunner
from .announcement_risk import classify as classify_announcements
from .verdict import compute_verdict

__all__ = ["AGENT_SPECS", "get_agent_specs_list", "MultiAgentOrchestrator", "StepRunner",
           "classify_announcements", "compute_verdict"]
