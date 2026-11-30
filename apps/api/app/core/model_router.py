"""
Complexity-based LLM model router for Noro Platform (Cost Optimization).

Routes lightweight operational workloads (daily alert triage, daily insights,
simple classifications, SEO meta generation, fact-checking) to the fast/low-cost
model tier (`ANTHROPIC_MODEL_FAST`, default Haiku), reserving the primary model
(`ANTHROPIC_MODEL`, default Sonnet) exclusively for canonical H7/H8 executive
reports and deep strategic diagnostics.
"""
from __future__ import annotations

from typing import Literal

from ..config import settings

ModelTier = Literal["fast", "strategic"]

FAST_TASKS: frozenset[str] = frozenset({
    "alert_triage",
    "daily_insights",
    "classification",
    "seo_meta",
    "factcheck",
    "ai_visibility_summary",
})

STRATEGIC_TASKS: frozenset[str] = frozenset({
    "canonical_weekly_report",
    "canonical_monthly_report",
    "strategic_diagnosis",
    "monthly_report",
    "creative_intelligence",
    "meeting_analysis",
})


def get_task_tier(task_type: str) -> ModelTier:
    """Return 'fast' for lightweight triage/classification tasks, 'strategic' otherwise."""
    key = (task_type or "").strip().lower()
    if key in FAST_TASKS:
        return "fast"
    return "strategic"


def select_model(task_type: str) -> str:
    """Resolve the Anthropic model ID for a given task complexity tier."""
    tier = get_task_tier(task_type)
    if tier == "fast":
        return (getattr(settings, "ANTHROPIC_MODEL_FAST", "") or "claude-haiku-4-5-20251001").strip()
    return (getattr(settings, "ANTHROPIC_MODEL", "") or "claude-sonnet-4-6").strip()
